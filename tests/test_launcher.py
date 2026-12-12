import queue
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from launcher import (
    AnalyzerLauncher,
    default_output_name,
    default_savegame_directory,
    save_directory_signature,
    valid_output_name,
)


class LauncherHelpersTests(unittest.TestCase):
    def test_signature_contains_only_turn_save_files(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            (directory / "111.GM1").write_bytes(b"save")
            (directory / "112.gm2").write_bytes(b"next save")
            (directory / "GAME_BEGIN.GM1").write_bytes(b"start")
            (directory / "notes.txt").write_text("ignore me")

            signature = save_directory_signature(directory)

        self.assertEqual(["111.GM1", "112.GM2"], [item[0] for item in signature])
        self.assertEqual([4, 9], [item[1] for item in signature])

    def test_output_name_cannot_escape_processed_games(self):
        self.assertTrue(valid_output_name("Friday game_01"))
        self.assertFalse(valid_output_name("../outside"))
        self.assertFalse(valid_output_name("nested/game"))
        self.assertFalse(valid_output_name(""))

    def test_default_output_name_replaces_path_punctuation(self):
        self.assertEqual("game_ one", default_output_name(Path("game: one")))

    def test_savegame_directory_comes_from_config(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            config_path = Path(temporary_directory) / "launcher_config.json"
            config_path.write_text(
                '{"default_savegame_directory": " /mnt/c/Heroes games/ "}',
                encoding="utf-8",
            )
            self.assertEqual("/mnt/c/Heroes games/",
                             default_savegame_directory(config_path))
            config_path.write_text("invalid JSON", encoding="utf-8")
            self.assertEqual("", default_savegame_directory(config_path))

    def test_dashboard_ready_does_not_open_browser(self):
        launcher = AnalyzerLauncher.__new__(AnalyzerLauncher)
        launcher.active = True
        launcher.monitoring = False
        launcher.events = queue.Queue()
        launcher.events.put(("dashboard_ready",))
        launcher.status_var = Mock()
        launcher.root = Mock()

        with patch("launcher.webbrowser.open") as open_browser:
            launcher._drain_events()

        open_browser.assert_not_called()
        launcher.status_var.set.assert_called_once_with("Dashboard is running.")

    def test_compare_configuration_rejects_shared_output_name(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            first = Path(temporary_directory) / "first"
            second = Path(temporary_directory) / "second"
            first.mkdir()
            second.mkdir()
            (first / "111.GM1").write_bytes(b"first")
            (second / "111.GM1").write_bytes(b"second")
            launcher = AnalyzerLauncher.__new__(AnalyzerLauncher)
            launcher.path_var = Mock(get=Mock(return_value=str(first)))
            launcher.path2_var = Mock(get=Mock(return_value=str(second)))
            launcher.output_var = Mock(get=Mock(return_value="Game"))
            launcher.output2_var = Mock(get=Mock(return_value="game"))
            launcher.port_var = Mock(get=Mock(return_value="8050"))
            launcher.color1_var = Mock(get=Mock(return_value="Red"))
            launcher.color2_var = Mock(get=Mock(return_value="Blue"))
            with patch("launcher.messagebox.showerror") as error:
                self.assertIsNone(launcher._compare_configuration())
            error.assert_called_once()

    def test_compare_configuration_accepts_distinct_games(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            first = Path(temporary_directory) / "first"
            second = Path(temporary_directory) / "second"
            first.mkdir()
            second.mkdir()
            (first / "111.GM1").write_bytes(b"first")
            (second / "111.GM1").write_bytes(b"second")
            launcher = AnalyzerLauncher.__new__(AnalyzerLauncher)
            launcher.path_var = Mock(get=Mock(return_value=str(first)))
            launcher.path2_var = Mock(get=Mock(return_value=str(second)))
            launcher.output_var = Mock(get=Mock(return_value="First"))
            launcher.output2_var = Mock(get=Mock(return_value="Second"))
            launcher.port_var = Mock(get=Mock(return_value="8050"))
            launcher.color1_var = Mock(get=Mock(return_value="Red"))
            launcher.color2_var = Mock(get=Mock(return_value="Blue"))
            self.assertEqual(((first, "First"), (second, "Second"), 8050),
                             launcher._compare_configuration())

            launcher.color2_var = Mock(get=Mock(return_value="Red"))
            with patch("launcher.messagebox.showerror") as error:
                self.assertIsNone(launcher._compare_configuration())
            error.assert_called_once_with(
                "Invalid graph colors", "Choose two different graph colors.")

    def test_selected_players_are_checked_from_main_form_values(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            for name, colors in (("First", ["Red", "Blue"]),
                                 ("Second", ["Blue", "Green"])):
                output = root / "processed_games" / name
                output.mkdir(parents=True)
                (output / "combined_player_data.json").write_text(json.dumps([
                    {"players": {color: {} for color in colors}}
                ]))
            launcher = AnalyzerLauncher.__new__(AnalyzerLauncher)
            launcher.targets = [(root / "raw1", "First"), (root / "raw2", "Second")]
            launcher.selected_players = ("Red", "Green")
            launcher.status_var = Mock()
            launcher.start_button = Mock()
            launcher.stop_button = Mock()
            with patch("launcher.PROJECT_DIR", root):
                self.assertTrue(launcher._selected_players_available())
                launcher.selected_players = ("Red", "Tan")
                self.assertFalse(launcher._selected_players_available())
            launcher.status_var.set.assert_called_with(
                "Tan was not found in Second. Choose another player.")

    def test_compare_dashboard_receives_selected_graph_colors(self):
        launcher = AnalyzerLauncher.__new__(AnalyzerLauncher)
        launcher.comparing = True
        launcher.dashboard_process = None
        launcher.targets = [(Path("raw1"), "First"), (Path("raw2"), "Second")]
        launcher.selected_players = ("Red", "Green")
        launcher.selected_colors = ("Purple", "Orange")
        launcher.port = 8050
        with patch("launcher.worker_command", return_value=["python", "compare"]), \
             patch("launcher.subprocess.Popen") as popen, \
             patch("launcher.threading.Thread"):
            launcher._restart_dashboard()
        command = popen.call_args.args[0]
        self.assertEqual("#6f3b88", command[command.index("--color1") + 1])
        self.assertEqual("#c76b20", command[command.index("--color2") + 1])
        self.assertEqual("Green", command[command.index("--player2") + 1])


if __name__ == "__main__":
    unittest.main()
