import sys
import queue
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import swap_hero_gui
from swap_hero_gui import (
    PROJECT_DIR, HeroTransferEntry, HeroTransferGUI, TransferConfiguration,
    balance_turn_gaps, build_swap_command, next_result_path, valid_income_text,
)


class SwapHeroGUICommandTests(unittest.TestCase):
    def test_configuration_collects_only_completed_hero_rows(self):
        def variable(value):
            return SimpleNamespace(get=lambda: value)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "arena.GM4"
            target.touch()
            sources = [root / "111.GM4", root / "322.GM4"]
            for source in sources:
                source.touch()
            gui = HeroTransferGUI.__new__(HeroTransferGUI)
            gui.hero_rows = [
                {"source": variable(str(source)), "hero": variable(hero),
                 "income": variable(income), "turn": variable(turn),
                 "owner": variable(owner)}
                for source, hero, income, turn, owner in (
                    (sources[0], "Gelu", "500", "35", "Red"),
                    (sources[1], "Solmyr", "", "42", "Blue"),
                )
            ]
            gui.hero_rows.append({
                "source": variable(""), "hero": variable(""),
                "income": variable(""), "turn": variable(""),
                "owner": variable("Red"),
            })
            gui.target_var = variable(str(target))
            gui.result_var = variable(str(root / "result.GM4"))
            gui.x_var = variable("10")
            gui.y_var = variable("15")
            gui.balance_var = variable(False)

            config = gui._configuration()

            self.assertEqual(2, len(config.heroes))
            self.assertEqual(["Gelu", "Solmyr"], [entry.hero for entry in config.heroes])
            self.assertEqual([500, None], [entry.daily_income for entry in config.heroes])
            self.assertEqual([35, 42], [entry.turn for entry in config.heroes])

    def test_daily_income_accepts_only_nonnegative_whole_numbers(self):
        for value in ("", "0", "12345"):
            self.assertTrue(valid_income_text(value))
        for value in ("-1", "1.5", "12 Gold", " 10", "١٠"):
            self.assertFalse(valid_income_text(value))

    def test_balance_gaps_use_entered_final_turn(self):
        entries = [
            HeroTransferEntry(Path("111.GM4"), "Gelu", 500, "Red", 35),
            HeroTransferEntry(Path("322.GM4"), "Solmyr", 1000, "Blue", 42),
            HeroTransferEntry(Path("222.GM4"), "Rissa", 0, "Tan", 37),
        ]
        self.assertEqual([7, 0, 5], balance_turn_gaps(entries))
        with self.assertRaises(ValueError):
            balance_turn_gaps(entries + [HeroTransferEntry(Path("other.GM4"), "X", None, "Red", None)])

    def test_batch_transfers_all_heroes_and_publishes_only_final_result(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            arena = root / "arena.GM4"
            arena.write_bytes(b"arena")
            first = root / "111.GM4"
            second = root / "322.GM4"
            first.touch()
            second.touch()
            result = root / "result.GM4"
            config = TransferConfiguration(
                heroes=(
                    HeroTransferEntry(first, "Gelu", 500, "Red", 1),
                    HeroTransferEntry(second, "Solmyr", 1000, "Blue", 38),
                ), target=arena, result=result, x=10, y=15, balance=False,
            )
            commands = []

            class FinishedProcess:
                stdout = ("copied\n",)

                def wait(self):
                    return 0

            def fake_popen(command, **kwargs):
                commands.append(command)
                target = Path(command[command.index("--output") + 1])
                output = Path(command[command.index("--out") + 1])
                output.write_bytes(target.read_bytes() + b"+hero")
                self.assertFalse(result.exists())
                return FinishedProcess()

            gui = HeroTransferGUI.__new__(HeroTransferGUI)
            gui.events = queue.Queue()
            gui.process = None
            gui.cancel_requested = threading.Event()
            with patch.object(swap_hero_gui.subprocess, "Popen", side_effect=fake_popen):
                gui._run_transfers(config)

            self.assertEqual(b"arena+hero+hero", result.read_bytes())
            self.assertEqual(["Gelu", "Solmyr"], [
                command[command.index("--hero") + 1] for command in commands
            ])
            self.assertEqual(["10", "11"], [
                command[command.index("--set-x") + 1] for command in commands
            ])
            self.assertEqual(["Red", "Blue"], [
                command[command.index("--set-owner") + 1] for command in commands
            ])
            self.assertEqual(
                Path(commands[0][commands[0].index("--out") + 1]),
                Path(commands[1][commands[1].index("--output") + 1]),
            )
            self.assertEqual(("done", 0), list(gui.events.queue)[-1])

    def test_failed_second_hero_keeps_existing_result(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            arena = root / "arena.GM4"
            arena.write_bytes(b"arena")
            result = root / "result.GM4"
            result.write_bytes(b"old result")
            entries = tuple(
                HeroTransferEntry(root / f"{name}.GM4", hero, None, "Red", turn)
                for name, hero, turn in (("111", "Gelu", 1), ("322", "Solmyr", 38))
            )
            config = TransferConfiguration(entries, arena, result, 10, 15, False)
            attempts = []

            class FinishedProcess:
                stdout = ("attempted\n",)

                def __init__(self, code):
                    self.code = code

                def wait(self):
                    return self.code

            def fake_popen(command, **kwargs):
                attempts.append(command)
                Path(command[command.index("--out") + 1]).write_bytes(b"intermediate")
                return FinishedProcess(0 if len(attempts) == 1 else 1)

            gui = HeroTransferGUI.__new__(HeroTransferGUI)
            gui.events = queue.Queue()
            gui.process = None
            gui.cancel_requested = threading.Event()
            with patch.object(swap_hero_gui.subprocess, "Popen", side_effect=fake_popen):
                gui._run_transfers(config)

            self.assertEqual(2, len(attempts))
            self.assertEqual(b"old result", result.read_bytes())
            self.assertEqual(("done", 1), list(gui.events.queue)[-1])

    def test_balance_starts_transfer_and_logs_turn_gaps(self):
        entries = (
            HeroTransferEntry(Path("111.GM4"), "Gelu", 500, "Red", 1),
            HeroTransferEntry(Path("322.GM4"), "Solmyr", 1000, "Blue", 38),
        )
        config = TransferConfiguration(entries, Path("arena.GM4"), Path("out.GM4"), 10, 15, True)
        gui = HeroTransferGUI.__new__(HeroTransferGUI)
        gui.transfer_running = False
        gui._configuration = lambda: config
        log = []
        gui._set_log = lambda value: log.clear()
        gui._append_log = log.append
        gui.status_var = type("Status", (), {"set": lambda self, value: None})()
        gui.run_button = SimpleNamespace(configure=lambda **kwargs: None)
        gui.add_hero_button = SimpleNamespace(configure=lambda **kwargs: None)
        gui.cancel_requested = threading.Event()

        with patch.object(swap_hero_gui.threading, "Thread") as thread:
            gui.start_transfer()

        self.assertIn("Gelu: turn 1, 37 turn(s) behind", "".join(log))
        self.assertIn("Solmyr: turn 38, 0 turn(s) behind", "".join(log))
        self.assertTrue(gui.transfer_running)
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()

    def test_balance_requires_income_for_earlier_hero(self):
        entries = (
            HeroTransferEntry(Path("111.GM4"), "Gelu", None, "Red", 1),
            HeroTransferEntry(Path("322.GM4"), "Solmyr", None, "Blue", 38),
        )
        config = TransferConfiguration(entries, Path("arena.GM4"), Path("out.GM4"), 10, 15, True)
        gui = HeroTransferGUI.__new__(HeroTransferGUI)
        gui.transfer_running = False
        gui._configuration = lambda: config
        gui._set_log = lambda value: None
        with patch.object(swap_hero_gui.messagebox, "showerror") as error, patch.object(
            swap_hero_gui.threading, "Thread"
        ) as thread:
            gui.start_transfer()
        self.assertIn("Gelu", error.call_args.args[1])
        thread.assert_not_called()

    def test_balance_requires_manually_entered_final_turns(self):
        entries = (
            HeroTransferEntry(Path("111.GM4"), "Gelu", 500, "Red", None),
            HeroTransferEntry(Path("322.GM4"), "Solmyr", 1000, "Blue", 42),
        )
        config = TransferConfiguration(entries, Path("arena.GM4"), Path("out.GM4"), 10, 15, True)
        gui = HeroTransferGUI.__new__(HeroTransferGUI)
        gui.transfer_running = False
        gui._configuration = lambda: config
        gui._set_log = lambda value: None
        with patch.object(swap_hero_gui.messagebox, "showerror") as error, patch.object(
            swap_hero_gui.threading, "Thread"
        ) as thread:
            gui.start_transfer()
        self.assertIn("Final turn", error.call_args.args[1])
        thread.assert_not_called()

    def test_balanced_batch_passes_bonus_only_to_earlier_hero(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            arena = root / "arena.GM4"
            arena.write_bytes(b"arena")
            entries = (
                HeroTransferEntry(root / "111.GM4", "Gelu", 500, "Red", 35),
                HeroTransferEntry(root / "322.GM4", "Solmyr", None, "Blue", 42),
            )
            config = TransferConfiguration(entries, arena, root / "result.GM4", 10, 15, True)
            commands = []

            class FinishedProcess:
                stdout = ()

                def wait(self):
                    return 0

            def fake_popen(command, **kwargs):
                commands.append(command)
                Path(command[command.index("--out") + 1]).write_bytes(b"next")
                return FinishedProcess()

            gui = HeroTransferGUI.__new__(HeroTransferGUI)
            gui.events = queue.Queue()
            gui.process = None
            gui.cancel_requested = threading.Event()
            with patch.object(swap_hero_gui.subprocess, "Popen", side_effect=fake_popen):
                gui._run_transfers(config)

            self.assertEqual("500", commands[0][commands[0].index("--daily-income") + 1])
            self.assertEqual("7", commands[0][commands[0].index("--extra-turns") + 1])
            self.assertEqual("35", commands[0][commands[0].index("--source-turn") + 1])
            self.assertNotIn("--daily-income", commands[1])
            self.assertNotIn("--source-turn", commands[1])
            self.assertEqual(("done", 0), list(gui.events.queue)[-1])

    def test_builds_surface_transfer_command(self):
        command = build_swap_command(
            "/project/venv/bin/python",
            Path("/saves/source.GM2"),
            Path("/project/arena.GM4"),
            "Sir Mullich",
            Path("/tmp/result.GM4"),
            "Blue",
            12,
            15,
        )

        self.assertEqual("/project/venv/bin/python", command[0])
        self.assertEqual(str(PROJECT_DIR / "swap_hero.py"), command[2])
        self.assertEqual("Sir Mullich", command[command.index("--hero") + 1])
        self.assertEqual("Blue", command[command.index("--set-owner") + 1])
        self.assertEqual("12", command[command.index("--set-x") + 1])
        self.assertEqual("15", command[command.index("--set-y") + 1])
        self.assertEqual("0", command[command.index("--set-z") + 1])
        self.assertEqual(str(Path("/tmp/result.GM4")), command[command.index("--out") + 1])

    def test_suggests_unused_numbered_result_for_chained_transfer(self):
        with TemporaryDirectory() as directory:
            completed = Path(directory) / "test2709.GM4"
            completed.touch()
            (Path(directory) / "test2709_2.GM4").touch()

            self.assertEqual(
                Path(directory) / "test2709_3.GM4",
                next_result_path(completed),
            )

    def test_increments_existing_result_number(self):
        with TemporaryDirectory() as directory:
            completed = Path(directory) / "arena_2.GM4"
            completed.touch()

            self.assertEqual(
                Path(directory) / "arena_3.GM4",
                next_result_path(completed),
            )

    def test_frozen_transfer_command_uses_executable(self):
        with patch.object(sys, "frozen", True, create=True):
            command = build_swap_command(
                "Heroes3SwapHeroes.exe", Path("source.GM2"), Path("arena.GM4"),
                "Sir Mullich", Path("result.GM4"), "Blue", 12, 15,
            )

        self.assertEqual(
            ["Heroes3SwapHeroes.exe", "--worker-transfer-hero"], command[:2]
        )


if __name__ == "__main__":
    unittest.main()
