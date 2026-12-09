"""Desktop launcher and live save-directory monitor for the analyzer."""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from comparison_colors import COMPARISON_COLORS
from frozen_runtime import app_directory, worker_command

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # Allows helper tests and a useful CLI error on minimal Linux.
    tk = None
    filedialog = messagebox = ttk = None


PROJECT_DIR = app_directory()
CONFIG_PATH = PROJECT_DIR / "launcher_config.json"
SAVE_NAME_PATTERN = re.compile(r"^\d{3}\.GM\d$", re.IGNORECASE)
OUTPUT_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_. -]*$")
PLAYER_ORDER = ("Red", "Blue", "Tan", "Green", "Orange", "Purple", "Teal", "Pink")


def save_directory_signature(directory: Path) -> tuple[tuple[str, int, int], ...]:
    """Return the save files and their write state for inexpensive polling."""
    result = []
    for path in directory.iterdir():
        if not path.is_file() or not SAVE_NAME_PATTERN.match(path.name):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        result.append((path.name.upper(), stat.st_size, stat.st_mtime_ns))
    return tuple(sorted(result))


def valid_output_name(value: str) -> bool:
    """Keep processing output inside the project's processed_games folder."""
    return bool(OUTPUT_NAME_PATTERN.fullmatch(value.strip()))


def default_output_name(directory: Path) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_. -]+", "_", directory.name).strip(" .")
    return cleaned or "live_game"


def default_savegame_directory(config_path: Path = CONFIG_PATH) -> str:
    """Read the optional starting directory for the savegame picker."""
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(config, dict):
        return ""
    directory = config.get("default_savegame_directory")
    return directory.strip() if isinstance(directory, str) else ""


class AnalyzerLauncher:
    POLL_MS = 1000
    SETTLE_SECONDS = 2.0

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.events: queue.Queue[tuple] = queue.Queue()
        self.processing_process: subprocess.Popen[str] | None = None
        self.dashboard_process: subprocess.Popen[str] | None = None
        self.processing = False
        self.active = False
        self.monitoring = False
        self.changed_at = 0.0
        self.pending_targets: list[tuple[Path, str]] = []
        self.signatures: dict[Path, tuple] = {}
        self.changed_targets: set[Path] = set()
        self.selected_players: tuple[str, str] | None = None
        self.selected_colors: tuple[str, str] | None = None

        self.mode_var = tk.StringVar(value="single")
        self.path_var = tk.StringVar(value=default_savegame_directory())
        self.output_var = tk.StringVar(value="live_game")
        self.path2_var = tk.StringVar(value=self.path_var.get())
        self.output2_var = tk.StringVar(value="game_2")
        self.player1_var = tk.StringVar(value="Red")
        self.player2_var = tk.StringVar(value="Blue")
        self.color1_var = tk.StringVar(value="Red")
        self.color2_var = tk.StringVar(value="Blue")
        self.port_var = tk.StringVar(value="8050")
        self.live_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Choose a savegame directory to begin.")

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self._drain_events)
        self.root.after(self.POLL_MS, self._poll_directory)

    def _build_ui(self) -> None:
        self.root.title("Heroes III Game Analyzer")
        self.root.minsize(720, 550)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        form = ttk.Frame(self.root, padding=16)
        form.grid(row=0, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)

        modes = ttk.Frame(form)
        modes.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        ttk.Radiobutton(modes, text="Single game", variable=self.mode_var,
                        value="single", command=self._update_mode).pack(side="left")
        ttk.Radiobutton(modes, text="Compare 2 games", variable=self.mode_var,
                        value="compare", command=self._update_mode).pack(side="left", padx=18)

        ttk.Label(form, text="Game 1 savegame directory").grid(
            row=1, column=0, sticky="w", padx=(0, 10), pady=5
        )
        ttk.Entry(form, textvariable=self.path_var).grid(
            row=1, column=1, sticky="ew", pady=5
        )
        ttk.Button(form, text="Browse…", command=self.choose_directory).grid(
            row=1, column=2, padx=(8, 0), pady=5
        )

        ttk.Label(form, text="Game 1 processed name").grid(
            row=2, column=0, sticky="w", padx=(0, 10), pady=5
        )
        ttk.Entry(form, textvariable=self.output_var).grid(
            row=2, column=1, sticky="ew", pady=5
        )

        self.compare_widgets = []
        for row, label, variable, browse in (
            (3, "Game 2 savegame directory", self.path2_var, True),
            (4, "Game 2 processed name", self.output2_var, False),
        ):
            widget = ttk.Label(form, text=label)
            widget.grid(row=row, column=0, sticky="w", padx=(0, 10), pady=5)
            self.compare_widgets.append(widget)
            widget = ttk.Entry(form, textvariable=variable)
            widget.grid(row=row, column=1, sticky="ew", pady=5)
            self.compare_widgets.append(widget)
            if browse:
                widget = ttk.Button(form, text="Browse…", command=self.choose_second_directory)
                widget.grid(row=row, column=2, padx=(8, 0), pady=5)
                self.compare_widgets.append(widget)

        for row, label, variable, color_var in (
            (5, "Game 1 player", self.player1_var, self.color1_var),
            (6, "Game 2 player", self.player2_var, self.color2_var),
        ):
            widget = ttk.Label(form, text=label)
            widget.grid(row=row, column=0, sticky="w", padx=(0, 10), pady=5)
            self.compare_widgets.append(widget)
            widget = ttk.Combobox(form, textvariable=variable, values=PLAYER_ORDER,
                                  state="readonly", width=18)
            widget.grid(row=row, column=1, sticky="w", pady=5)
            self.compare_widgets.append(widget)
            color_frame = ttk.Frame(form)
            color_frame.grid(row=row, column=2, sticky="w", padx=(8, 0), pady=5)
            ttk.Label(color_frame, text="Graph color").pack(side="left", padx=(0, 5))
            ttk.Combobox(color_frame, textvariable=color_var,
                         values=tuple(COMPARISON_COLORS), state="readonly",
                         width=10).pack(side="left")
            self.compare_widgets.append(color_frame)

        ttk.Label(form, text="Dashboard port").grid(
            row=7, column=0, sticky="w", padx=(0, 10), pady=5
        )
        ttk.Entry(form, textvariable=self.port_var, width=10).grid(
            row=7, column=1, sticky="w", pady=5
        )

        ttk.Checkbutton(
            form,
            text="Monitor for new or changed save files",
            variable=self.live_var,
        ).grid(row=8, column=1, sticky="w", pady=(8, 5))

        buttons = ttk.Frame(form)
        buttons.grid(row=9, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        self.start_button = ttk.Button(
            buttons, text="Process and start dashboard", command=self.start
        )
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(
            buttons, text="Stop", command=self.stop, state="disabled"
        )
        self.stop_button.pack(side="left", padx=8)
        ttk.Button(buttons, text="Open dashboard", command=self.open_dashboard).pack(
            side="left"
        )

        log_frame = ttk.Frame(self.root, padding=(16, 0, 16, 16))
        log_frame.grid(row=1, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(1, weight=1)
        ttk.Label(log_frame, textvariable=self.status_var).grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )
        self.log = tk.Text(log_frame, height=16, wrap="word", state="disabled")
        self.log.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scrollbar.set)
        self._update_mode()

    def _update_mode(self) -> None:
        for widget in self.compare_widgets:
            if self.mode_var.get() == "compare":
                widget.grid()
            else:
                widget.grid_remove()

    def choose_directory(self) -> None:
        current = self.path_var.get().strip()
        initial_directory = Path(current).expanduser() if current else Path.home()
        if not initial_directory.is_dir():
            initial_directory = Path.home()
        selected = filedialog.askdirectory(
            title="Choose the Heroes III savegame directory",
            initialdir=str(initial_directory),
        )
        if selected:
            directory = Path(selected)
            self.path_var.set(str(directory))
            self.output_var.set(default_output_name(directory))

    def choose_second_directory(self) -> None:
        current = self.path2_var.get().strip()
        initial = Path(current).expanduser() if current else Path.home()
        selected = filedialog.askdirectory(
            title="Choose the second Heroes III savegame directory",
            initialdir=str(initial if initial.is_dir() else Path.home()),
        )
        if selected:
            directory = Path(selected)
            self.path2_var.set(str(directory))
            self.output2_var.set(default_output_name(directory))

    def _configuration(self) -> tuple[Path, str, int] | None:
        directory = Path(self.path_var.get().strip()).expanduser()
        output_name = self.output_var.get().strip()
        try:
            port = int(self.port_var.get())
        except ValueError:
            port = 0

        if not directory.is_dir():
            messagebox.showerror("Invalid directory", "Choose an existing savegame directory.")
            return None
        if not save_directory_signature(directory):
            messagebox.showerror(
                "No saves found",
                "The directory contains no turn saves named like 111.GM1.",
            )
            return None
        if not valid_output_name(output_name):
            messagebox.showerror(
                "Invalid game name",
                "Use letters, numbers, spaces, dots, hyphens, or underscores.",
            )
            return None
        if not 1 <= port <= 65535:
            messagebox.showerror("Invalid port", "The port must be between 1 and 65535.")
            return None
        return directory.resolve(), output_name, port

    def _compare_configuration(self) -> tuple[tuple[Path, str], tuple[Path, str], int] | None:
        first = self._configuration()
        if first is None:
            return None
        directory, name, port = first
        second = Path(self.path2_var.get().strip()).expanduser()
        second_name = self.output2_var.get().strip()
        if not second.is_dir():
            messagebox.showerror("Invalid directory", "Choose an existing second savegame directory.")
            return None
        if not save_directory_signature(second):
            messagebox.showerror("No saves found", "The second directory contains no turn saves named like 111.GM1.")
            return None
        if not valid_output_name(second_name):
            messagebox.showerror("Invalid game name", "Use letters, numbers, spaces, dots, hyphens, or underscores.")
            return None
        if directory == second.resolve() or name.casefold() == second_name.casefold():
            messagebox.showerror("Duplicate game", "Choose two different directories and processed game names.")
            return None
        colors = (self.color1_var.get(), self.color2_var.get())
        if any(color not in COMPARISON_COLORS for color in colors) or colors[0] == colors[1]:
            messagebox.showerror("Invalid graph colors", "Choose two different graph colors.")
            return None
        return (directory, name), (second.resolve(), second_name), port

    def start(self) -> None:
        comparing = self.mode_var.get() == "compare"
        config = self._compare_configuration() if comparing else self._configuration()
        if config is None:
            return
        if comparing:
            first, second, self.port = config
            self.targets = [first, second]
            self.directory, self.output_name = first
            self.selected_players = (self.player1_var.get(), self.player2_var.get())
            self.selected_colors = (self.color1_var.get(), self.color2_var.get())
        else:
            self.directory, self.output_name, self.port = config
            self.targets = [(self.directory, self.output_name)]
            self.selected_players = None
            self.selected_colors = None
        self.comparing = comparing
        self.pending_targets = list(self.targets)
        self.signatures = {directory: save_directory_signature(directory)
                           for directory, _ in self.targets}
        self.changed_targets.clear()
        self.active = True
        self.monitoring = self.live_var.get()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        for directory, name in self.targets:
            self._append_log(f"Processing {directory} → processed_games/{name}\n")
        self._begin_processing()

    def _begin_processing(self) -> None:
        if self.processing:
            return
        if not self.pending_targets:
            return
        directory, output_name = self.pending_targets.pop(0)
        self.processing = True
        self.status_var.set(f"Processing {output_name}…")
        command = worker_command("process-saves", "read_save.py") + [
            str(directory),
            "--output",
            output_name,
        ]
        threading.Thread(
            target=self._run_processing, args=(command,), daemon=True
        ).start()

    def _run_processing(self, command: list[str]) -> None:
        try:
            process = subprocess.Popen(
                command,
                cwd=PROJECT_DIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            self.processing_process = process
            assert process.stdout is not None
            for line in process.stdout:
                self.events.put(("log", line))
            return_code = process.wait()
        except Exception as exc:
            self.events.put(("log", f"Could not run processor: {exc}\n"))
            return_code = -1
        finally:
            self.processing_process = None
        self.events.put(("processing_done", return_code))

    def _processing_done(self, return_code: int) -> None:
        self.processing = False
        if not self.active:
            return
        if return_code != 0:
            self.status_var.set("Processing failed. See the log for details.")
            self.active = False
            self.pending_targets.clear()
            self.start_button.configure(state="normal")
            self.stop_button.configure(state="disabled")
            return

        if self.pending_targets:
            self._begin_processing()
            return

        if self.comparing and not self._selected_players_available():
            return

        self.status_var.set("Processing complete; starting dashboard…")
        self._restart_dashboard()
        if not self.monitoring:
            self.start_button.configure(state="normal")

    def _selected_players_available(self) -> bool:
        assert self.selected_players is not None
        for (_, name), selected in zip(self.targets, self.selected_players):
            path = PROJECT_DIR / "processed_games" / name / "combined_player_data.json"
            try:
                snapshots = json.loads(path.read_text(encoding="utf-8"))
                colors = {color.capitalize() for entry in snapshots
                          for color in entry.get("players", {})}
            except (OSError, ValueError, TypeError) as exc:
                self.status_var.set(f"Could not read players from {name}: {exc}")
                self.active = False
                self.monitoring = False
                self.start_button.configure(state="normal")
                self.stop_button.configure(state="disabled")
                return False
            if selected not in colors:
                self.status_var.set(f"{selected} was not found in {name}. Choose another player.")
                self.active = False
                self.monitoring = False
                self.start_button.configure(state="normal")
                self.stop_button.configure(state="disabled")
                return False
        return True

    def _restart_dashboard(self) -> None:
        self._terminate(self.dashboard_process)
        if self.comparing:
            assert self.selected_players is not None
            assert self.selected_colors is not None
            command = worker_command("compare-dashboard", "compare_dashboard.py") + [
                str(PROJECT_DIR / "processed_games" / self.targets[0][1]),
                str(PROJECT_DIR / "processed_games" / self.targets[1][1]),
                "--player1", self.selected_players[0],
                "--player2", self.selected_players[1],
                "--color1", COMPARISON_COLORS[self.selected_colors[0]],
                "--color2", COMPARISON_COLORS[self.selected_colors[1]],
                "--port", str(self.port), "--live-reload",
            ]
        else:
            output_dir = PROJECT_DIR / "processed_games" / self.output_name
            command = worker_command("dashboard", "dashboard.py") + [
                str(output_dir), "--port", str(self.port), "--live-reload",
            ]
        try:
            self.dashboard_process = subprocess.Popen(
                command,
                cwd=PROJECT_DIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except Exception as exc:
            self._append_log(f"Could not start dashboard: {exc}\n")
            self.status_var.set("Dashboard failed to start.")
            return
        threading.Thread(target=self._read_dashboard_log, daemon=True).start()
        threading.Thread(target=self._wait_for_dashboard, daemon=True).start()

    def _read_dashboard_log(self) -> None:
        process = self.dashboard_process
        if process is None or process.stdout is None:
            return
        for line in process.stdout:
            self.events.put(("log", f"[dashboard] {line}"))

    def _wait_for_dashboard(self) -> None:
        url = self.dashboard_url
        for _ in range(60):
            process = self.dashboard_process
            if process is None or process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(url, timeout=0.5):
                    self.events.put(("dashboard_ready",))
                    return
            except Exception:
                time.sleep(0.25)
        self.events.put(("dashboard_failed",))

    @property
    def dashboard_url(self) -> str:
        port = getattr(self, "port", self.port_var.get() or "8050")
        return f"http://127.0.0.1:{port}"

    def open_dashboard(self) -> None:
        webbrowser.open(self.dashboard_url)

    def _poll_directory(self) -> None:
        if self.monitoring:
            now = time.monotonic()
            for directory, name in self.targets:
                try:
                    signature = save_directory_signature(directory)
                except OSError as exc:
                    self._append_log(f"Could not scan {directory}: {exc}\n")
                    continue
                if signature != self.signatures.get(directory):
                    self.signatures[directory] = signature
                    self.changed_targets.add(directory)
                    self.changed_at = now
                    self.status_var.set("Save change detected; waiting for the file to settle…")
            if self.changed_targets and now - self.changed_at >= self.SETTLE_SECONDS:
                for target in self.targets:
                    if target[0] in self.changed_targets and target not in self.pending_targets:
                        self.pending_targets.append(target)
                        self._append_log(f"New or changed save detected in {target[1]}. Refreshing…\n")
                self.changed_targets.clear()
                self._begin_processing()
        self.root.after(self.POLL_MS, self._poll_directory)

    def _drain_events(self) -> None:
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            kind = event[0]
            if kind == "log":
                self._append_log(event[1])
            elif kind == "processing_done":
                self._processing_done(event[1])
            elif kind == "dashboard_ready":
                if not self.active:
                    continue
                self.status_var.set(
                    "Dashboard is running"
                    + (" and monitoring saves." if self.monitoring else ".")
                )
            elif kind == "dashboard_failed":
                if self.active:
                    self.status_var.set("Dashboard did not become ready. See the log.")
        self.root.after(100, self._drain_events)

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    @staticmethod
    def _terminate(process: subprocess.Popen[str] | None) -> None:
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()

    def stop(self) -> None:
        self.active = False
        self.monitoring = False
        self.pending_targets.clear()
        self.changed_targets.clear()
        self._terminate(self.processing_process)
        self._terminate(self.dashboard_process)
        self.processing_process = None
        self.dashboard_process = None
        self.processing = False
        self.status_var.set("Stopped.")
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")

    def close(self) -> None:
        self.stop()
        self.root.destroy()


def main() -> None:
    if getattr(sys, "frozen", False) and len(sys.argv) > 1:
        worker = sys.argv[1]
        if worker == "--worker-process-saves":
            sys.argv.pop(1)
            from read_save import main as process_saves

            process_saves()
            return
        if worker == "--worker-dashboard":
            sys.argv.pop(1)
            from dashboard import main as run_dashboard

            run_dashboard()
            return
        if worker == "--worker-compare-dashboard":
            sys.argv.pop(1)
            from compare_dashboard import main as run_compare_dashboard

            run_compare_dashboard()
            return
    if tk is None:
        raise SystemExit(
            "The launcher needs tkinter. Install python3-tk (Linux) or use a "
            "Python.org Windows installation, then run launcher.py again."
        )
    root = tk.Tk()
    AnalyzerLauncher(root)
    root.mainloop()


if __name__ == "__main__":
    main()
