#!/usr/bin/env python3
"""Tkinter front end for transferring up to four heroes into an arena save."""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from frozen_runtime import app_directory, worker_command

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # Keep imports useful on systems without the Tk package.
    tk = None
    filedialog = messagebox = ttk = None


PROJECT_DIR = app_directory()
DEFAULT_SOURCE_DIRECTORY = Path(
    "/mnt/c/Users/hoffm/local_games/HoMM 3 Complete/games"
)
DEFAULT_ARENA = PROJECT_DIR / "arena.GM4"
DEFAULT_RESULT = PROJECT_DIR / "arena_with_heroes.GM4"
OWNERS = ("Red", "Blue", "Tan", "Green", "Orange", "Purple", "Teal", "Pink")
SAVE_FILE_TYPES = (
    ("Heroes III save files", "*.GM1 *.GM2 *.GM3 *.GM4 *.GM5 *.GM6 *.GM7 *.GM8"),
    ("All files", "*"),
)
MAX_HEROES = 4


@dataclass(frozen=True)
class HeroTransferEntry:
    source: Path
    hero: str
    daily_income: int | None
    owner: str
    turn: int | None


@dataclass(frozen=True)
class TransferConfiguration:
    heroes: tuple[HeroTransferEntry, ...]
    target: Path
    result: Path
    x: int
    y: int
    balance: bool


def valid_income_text(value: str) -> bool:
    """Allow a blank income or a nonnegative whole number while typing."""
    return not value or value.isascii() and value.isdecimal()


def balance_turn_gaps(entries: list[HeroTransferEntry]) -> list[int]:
    """Return each hero's turn gap to the latest user-entered final turn."""
    if any(entry.turn is None for entry in entries):
        raise ValueError("Enter Final turn for every hero to balance them.")
    latest_turn = max(entry.turn for entry in entries)
    return [latest_turn - entry.turn for entry in entries]


def build_swap_command(
    python: str,
    source: Path,
    target: Path,
    hero: str,
    result: Path,
    owner: str,
    x: int,
    y: int,
    daily_income: int | None = None,
    extra_turns: int | None = None,
    source_turn: int | None = None,
) -> list[str]:
    """Build the CLI command used by the GUI."""
    command = worker_command("transfer-hero", "swap_hero.py", python=python) + [
        "--input",
        str(source),
        "--output",
        str(target),
        "--hero",
        hero,
        "--set-owner",
        owner,
        "--set-x",
        str(x),
        "--set-y",
        str(y),
        "--set-z",
        "0",
        "--out",
        str(result),
    ]
    if daily_income is not None and extra_turns is not None:
        command.extend(("--daily-income", str(daily_income), "--extra-turns", str(extra_turns)))
        if source_turn is not None:
            command.extend(("--source-turn", str(source_turn)))
    return command


def next_result_path(completed: Path) -> Path:
    """Return the first unused numbered filename after a completed arena save."""
    match = re.fullmatch(r"(.+)_([2-9][0-9]*)", completed.stem)
    if match:
        stem = match.group(1)
        index = int(match.group(2)) + 1
    else:
        stem = completed.stem
        index = 2

    while True:
        candidate = completed.with_name(f"{stem}_{index}{completed.suffix}")
        if not candidate.exists():
            return candidate
        index += 1


class HeroTransferGUI:
    """Collect transfer settings and run swap_hero.py without blocking Tk."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.process: subprocess.Popen[str] | None = None
        self.pending_result: Path | None = None
        self.pending_count = 0
        self.transfer_running = False
        self.cancel_requested = threading.Event()
        self.hero_rows: list[dict] = []

        self.target_var = tk.StringVar(value=str(DEFAULT_ARENA))
        self.x_var = tk.StringVar(value="10")
        self.y_var = tk.StringVar(value="10")
        self.result_var = tk.StringVar(value=str(DEFAULT_RESULT))
        self.balance_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="Add one to four heroes to transfer.")

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self._drain_events)

    def _build_ui(self) -> None:
        self.root.title("Heroes III Arena Hero Transfer")
        self.root.minsize(850, 670)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        form = ttk.Frame(self.root, padding=16)
        form.grid(row=0, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)

        self.heroes_frame = ttk.LabelFrame(form, text="Heroes to transfer", padding=8)
        self.heroes_frame.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        self.heroes_frame.columnconfigure(0, weight=1)
        self.add_hero_row()
        self.add_hero_button = ttk.Button(
            form, text="Add another hero", command=self.add_hero_row
        )
        self.add_hero_button.grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 10))

        self._path_row(
            form,
            row=2,
            label="Arena/base save",
            variable=self.target_var,
            command=self.choose_target,
        )

        ttk.Label(form, text="First arena position").grid(
            row=3, column=0, sticky="w", padx=(0, 10), pady=5
        )
        coords = ttk.Frame(form)
        coords.grid(row=3, column=1, columnspan=2, sticky="w", pady=5)
        ttk.Label(coords, text="X").pack(side="left")
        ttk.Spinbox(coords, from_=0, to=255, textvariable=self.x_var, width=5).pack(
            side="left", padx=(5, 14)
        )
        ttk.Label(coords, text="Y").pack(side="left")
        ttk.Spinbox(coords, from_=0, to=255, textvariable=self.y_var, width=5).pack(
            side="left", padx=(5, 14)
        )
        ttk.Label(coords, text="Surface level").pack(side="left")
        ttk.Label(form, text="Each next hero is placed one tile to the right.").grid(
            row=4, column=1, columnspan=2, sticky="w"
        )

        self._path_row(
            form,
            row=5,
            label="Result save",
            variable=self.result_var,
            command=self.choose_result,
            button_text="Save as…",
        )

        ttk.Checkbutton(
            form, text="Balance heroes", variable=self.balance_var
        ).grid(row=6, column=0, columnspan=3, sticky="w", pady=(8, 0))

        self.run_button = ttk.Button(
            form, text="Transfer heroes", command=self.start_transfer
        )
        self.run_button.grid(row=7, column=0, columnspan=3, sticky="w", pady=(14, 0))

        log_frame = ttk.Frame(self.root, padding=(16, 0, 16, 16))
        log_frame.grid(row=1, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(1, weight=1)
        ttk.Label(log_frame, textvariable=self.status_var).grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )
        self.log = tk.Text(log_frame, height=14, wrap="word", state="disabled")
        self.log.grid(row=1, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scrollbar.set)

        self.hero_rows[0]["hero_entry"].focus_set()

    def add_hero_row(self) -> None:
        if len(self.hero_rows) >= MAX_HEROES:
            return
        row_number = len(self.hero_rows) + 1
        frame = ttk.Frame(self.heroes_frame)
        frame.grid(row=row_number - 1, column=0, sticky="ew", pady=4)
        frame.columnconfigure(1, weight=1)
        source_var = tk.StringVar()
        hero_var = tk.StringVar()
        income_var = tk.StringVar()
        turn_var = tk.StringVar()
        owner_var = tk.StringVar(value=OWNERS[0])
        row = {
            "frame": frame, "source": source_var, "hero": hero_var,
            "income": income_var, "turn": turn_var, "owner": owner_var,
        }
        row["label"] = ttk.Label(frame, text=f"Hero {row_number}", width=8)
        row["label"].grid(row=0, column=0, sticky="w")
        ttk.Entry(frame, textvariable=source_var).grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(frame, text="Browse…", command=lambda: self.choose_source(row)).grid(
            row=0, column=2, padx=4
        )
        if row_number > 1:
            ttk.Button(frame, text="Remove", command=lambda: self.remove_hero_row(row)).grid(
                row=0, column=3, padx=(8, 0)
            )
        details = ttk.Frame(frame)
        details.grid(row=1, column=1, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Label(details, text="Name").pack(side="left")
        row["hero_entry"] = ttk.Entry(details, textvariable=hero_var, width=20)
        row["hero_entry"].pack(side="left", padx=(5, 14))
        ttk.Label(details, text="Daily income").pack(side="left")
        ttk.Entry(
            details, textvariable=income_var, width=9, validate="key",
            validatecommand=(self.root.register(valid_income_text), "%P"),
        ).pack(side="left", padx=(5, 14))
        ttk.Label(details, text="Final turn (balance)").pack(side="left")
        ttk.Entry(
            details, textvariable=turn_var, width=6, validate="key",
            validatecommand=(self.root.register(valid_income_text), "%P"),
        ).pack(side="left", padx=(5, 14))
        ttk.Label(details, text="Owner").pack(side="left")
        ttk.Combobox(
            details, textvariable=owner_var, values=OWNERS, state="readonly", width=8
        ).pack(side="left", padx=(5, 0))
        self.hero_rows.append(row)
        if hasattr(self, "add_hero_button"):
            self.add_hero_button.configure(
                state="disabled" if len(self.hero_rows) >= MAX_HEROES else "normal"
            )

    def remove_hero_row(self, row: dict) -> None:
        if self.transfer_running or row not in self.hero_rows or len(self.hero_rows) == 1:
            return
        self.hero_rows.remove(row)
        row["frame"].destroy()
        for index, remaining in enumerate(self.hero_rows):
            remaining["frame"].grid_configure(row=index)
            remaining["label"].configure(text=f"Hero {index + 1}")
        self.add_hero_button.configure(state="normal")

    @staticmethod
    def _path_row(
        parent,
        row: int,
        label: str,
        variable,
        command,
        button_text: str = "Browse…",
    ) -> None:
        ttk.Label(parent, text=label).grid(
            row=row, column=0, sticky="w", padx=(0, 10), pady=5
        )
        ttk.Entry(parent, textvariable=variable).grid(
            row=row, column=1, sticky="ew", pady=5
        )
        ttk.Button(parent, text=button_text, command=command).grid(
            row=row, column=2, padx=(8, 0), pady=5
        )

    def choose_source(self, row: dict) -> None:
        current = row["source"].get()
        initial_directory = self._initial_directory(current)
        if not current.strip() and DEFAULT_SOURCE_DIRECTORY.is_dir():
            initial_directory = str(DEFAULT_SOURCE_DIRECTORY)
        selected = filedialog.askopenfilename(
            title="Choose the save containing the hero",
            initialdir=initial_directory,
            filetypes=SAVE_FILE_TYPES,
        )
        if selected:
            row["source"].set(selected)

    def choose_target(self) -> None:
        selected = filedialog.askopenfilename(
            title="Choose the arena or base save",
            initialdir=self._initial_directory(self.target_var.get()),
            filetypes=SAVE_FILE_TYPES,
        )
        if selected:
            target = Path(selected)
            self.target_var.set(str(target))
            self.result_var.set(str(next_result_path(target)))

    def choose_result(self) -> None:
        current = Path(self.result_var.get()).expanduser()
        selected = filedialog.asksaveasfilename(
            title="Choose where to write the modified save",
            initialdir=str(current.parent),
            initialfile=current.name,
            defaultextension=".GM4",
            filetypes=SAVE_FILE_TYPES,
        )
        if selected:
            self.result_var.set(selected)

    @staticmethod
    def _initial_directory(value: str) -> str:
        path = Path(value).expanduser()
        if path.is_dir():
            return str(path)
        if path.parent.is_dir():
            return str(path.parent)
        return str(PROJECT_DIR)

    def _configuration(self) -> TransferConfiguration | None:
        target = Path(self.target_var.get().strip()).expanduser()
        result = Path(self.result_var.get().strip()).expanduser()
        heroes = []
        for number, row in enumerate(self.hero_rows, start=1):
            source_text = row["source"].get().strip()
            hero = row["hero"].get().strip()
            income_text = row["income"].get().strip()
            turn_text = row["turn"].get().strip()
            if not any((source_text, hero, income_text, turn_text)):
                continue
            source = Path(source_text).expanduser()
            if not source.is_file():
                messagebox.showerror("Invalid source", f"Choose an existing source save for hero {number}.")
                return None
            if not hero:
                messagebox.showerror("Missing hero", f"Enter the name of hero {number}.")
                return None
            if not valid_income_text(income_text):
                messagebox.showerror("Invalid daily income", f"Hero {number} income must be a nonnegative whole number.")
                return None
            try:
                daily_income = int(income_text) if income_text else None
            except ValueError:
                messagebox.showerror("Invalid daily income", f"Hero {number} income is too large.")
                return None
            try:
                turn = int(turn_text) if turn_text and valid_income_text(turn_text) else None
            except ValueError:
                turn = None
            if turn_text and (turn is None or turn < 1):
                messagebox.showerror("Invalid final turn", f"Hero {number} final turn must be a positive whole number.")
                return None
            owner = row["owner"].get()
            if owner not in OWNERS:
                messagebox.showerror("Invalid owner", f"Choose a player color for hero {number}.")
                return None
            source = source.resolve()
            heroes.append(HeroTransferEntry(
                source=source, hero=hero,
                daily_income=daily_income,
                owner=owner, turn=turn,
            ))
        if not heroes:
            messagebox.showerror("Missing heroes", "Add at least one source save and hero name.")
            return None
        if len({entry.hero.casefold() for entry in heroes}) != len(heroes):
            messagebox.showerror("Duplicate hero", "Each hero name can only be transferred once.")
            return None
        if self.balance_var.get() and len(heroes) > 1 and any(entry.turn is None for entry in heroes):
            messagebox.showerror("Missing final turn", "Enter Final turn for every hero to balance them.")
            return None
        if not target.is_file():
            messagebox.showerror("Invalid arena", "Choose an existing arena or base save file.")
            return None
        try:
            x = int(self.x_var.get())
            y = int(self.y_var.get())
        except ValueError:
            messagebox.showerror("Invalid position", "X and Y must be whole numbers.")
            return None
        if x < 0 or y < 0 or x + len(heroes) - 1 > 255 or y > 255:
            messagebox.showerror("Invalid position", "All hero coordinates must fit between 0 and 255.")
            return None
        if not result.name or not result.parent.is_dir():
            messagebox.showerror("Invalid result", "Choose a result path in an existing folder.")
            return None

        target = target.resolve()
        result = result.resolve()
        if result == target or result in {entry.source for entry in heroes}:
            messagebox.showerror(
                "Unsafe result path",
                "The result must be a new file; source and arena saves are never overwritten.",
            )
            return None
        if result.exists() and not messagebox.askyesno(
            "Replace result?", f"The result file already exists:\n\n{result}\n\nReplace it?"
        ):
            return None
        return TransferConfiguration(
            heroes=tuple(heroes), target=target, result=result,
            x=x, y=y, balance=self.balance_var.get(),
        )

    def start_transfer(self) -> None:
        if self.transfer_running:
            return
        config = self._configuration()
        if config is None:
            return
        self._set_log("")
        if config.balance and len(config.heroes) > 1:
            try:
                gaps = balance_turn_gaps(list(config.heroes))
            except ValueError as exc:
                messagebox.showerror("Cannot balance heroes", str(exc))
                return
            for entry, gap in zip(config.heroes, gaps):
                if gap and entry.daily_income is None:
                    messagebox.showerror(
                        "Missing daily income",
                        f"Enter Daily income for {entry.hero} to balance {gap} extra turn(s).",
                    )
                    return
            latest = max(entry.turn for entry in config.heroes)
            self._append_log(f"Latest final turn: {latest}\n")
            for entry, gap in zip(config.heroes, gaps):
                self._append_log(
                    f"{entry.hero}: turn {entry.turn}, {gap} turn(s) behind, "
                    f"daily income {entry.daily_income if entry.daily_income is not None else 'not provided'}\n"
                )
        self._append_log(
            f"Transferring {len(config.heroes)} hero(es) into {config.target.name}…\n\n"
        )
        self.status_var.set("Transfer in progress…")
        self.run_button.configure(state="disabled")
        self.add_hero_button.configure(state="disabled")
        self.transfer_running = True
        self.cancel_requested.clear()
        self.pending_result = config.result
        self.pending_count = len(config.heroes)
        threading.Thread(target=self._run_transfers, args=(config,), daemon=True).start()

    def _run_transfers(self, config: TransferConfiguration) -> None:
        try:
            with tempfile.TemporaryDirectory(prefix="heroes3_transfer_", dir=config.result.parent) as temporary:
                target = config.target
                gaps = (
                    balance_turn_gaps(list(config.heroes))
                    if config.balance and len(config.heroes) > 1
                    else [0] * len(config.heroes)
                )
                for index, entry in enumerate(config.heroes):
                    if self.cancel_requested.is_set():
                        self.events.put(("done", -1))
                        return
                    step_result = Path(temporary) / f"step_{index + 1}{config.result.suffix}"
                    command = build_swap_command(
                        sys.executable, entry.source, target, entry.hero, step_result,
                        entry.owner, config.x + index, config.y,
                        daily_income=entry.daily_income if gaps[index] else None,
                        extra_turns=gaps[index] if gaps[index] else None,
                        source_turn=entry.turn if gaps[index] else None,
                    )
                    self.events.put((
                        "log", f"\nHero {index + 1}/{len(config.heroes)}: {entry.hero} "
                        f"→ ({config.x + index}, {config.y}, 0); "
                        f"daily income: {entry.daily_income if entry.daily_income is not None else 'not provided'}\n",
                    ))
                    process = subprocess.Popen(
                        command,
                        cwd=PROJECT_DIR,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        bufsize=1,
                    )
                    self.process = process
                    assert process.stdout is not None
                    for line in process.stdout:
                        self.events.put(("log", line))
                    return_code = process.wait()
                    self.process = None
                    if return_code != 0:
                        self.events.put(("log", f"Transfer stopped at {entry.hero} (exit {return_code}).\n"))
                        self.events.put(("done", return_code))
                        return
                    target = step_result
                if self.cancel_requested.is_set():
                    self.events.put(("done", -1))
                    return
                os.replace(target, config.result)
                self.events.put(("log", f"\nFinal save: {config.result}\n"))
            self.events.put(("done", 0))
        except Exception as exc:
            self.events.put(("log", f"Could not run transfer: {exc}\n"))
            self.events.put(("done", -1))
        finally:
            self.process = None

    def _drain_events(self) -> None:
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self._append_log(str(value))
            elif kind == "done":
                self.transfer_running = False
                self.run_button.configure(state="normal")
                self.add_hero_button.configure(
                    state="disabled" if len(self.hero_rows) >= MAX_HEROES else "normal"
                )
                if value == 0:
                    self._prepare_next_transfer()
                    self.status_var.set(
                        "Transfer complete. The new arena is ready for more heroes."
                    )
                    messagebox.showinfo(
                        "Transfer complete",
                        "All heroes were transferred. The result is now selected "
                        "as the arena/base save.",
                    )
                else:
                    self.status_var.set("Transfer failed. See the log for details.")
                    self.pending_result = None
        self.root.after(100, self._drain_events)

    def _prepare_next_transfer(self) -> None:
        completed = self.pending_result
        self.pending_result = None
        if completed is None:
            return
        self.target_var.set(str(completed))
        self.result_var.set(str(next_result_path(completed)))
        for row in self.hero_rows[1:]:
            row["frame"].destroy()
        self.hero_rows = self.hero_rows[:1]
        first = self.hero_rows[0]
        first["hero"].set("")
        first["income"].set("")
        self.balance_var.set(False)
        self.add_hero_button.configure(state="normal")
        try:
            self.x_var.set(str(int(self.x_var.get()) + self.pending_count))
        except ValueError:
            pass
        self.pending_count = 0

    def _set_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.insert("end", text)
        self.log.configure(state="disabled")

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def close(self) -> None:
        self.cancel_requested.set()
        process = self.process
        if process is not None and process.poll() is None:
            process.terminate()
        self.root.destroy()


def main() -> None:
    if getattr(sys, "frozen", False) and len(sys.argv) > 1:
        if sys.argv[1] == "--worker-transfer-hero":
            sys.argv.pop(1)
            from swap_hero import main as transfer_hero

            transfer_hero()
            return
    if tk is None:
        raise SystemExit(
            "The hero transfer GUI needs tkinter. Install python3-tk (Linux) or "
            "use a Python.org Windows installation, then run swap_hero_gui.py again."
        )
    root = tk.Tk()
    HeroTransferGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
