import json
import unittest
from pathlib import Path

from h3tools import Savefile
from read_save import extract_game_data


ROOT = Path(__file__).resolve().parents[1]


class PermanentStatsExtractionTests(unittest.TestCase):
    def test_processed_hero_includes_stats_without_equipped_artifacts(self):
        save = Savefile(str(ROOT / "20102026.GM4"))
        with (ROOT / "unit_stats.json").open(encoding="utf-8") as source:
            unit_stats = json.load(source)

        data, _ = extract_game_data(save, {}, unit_stats, [])
        solmyr = next(hero for hero in data["heroes"] if hero["name"] == "Solmyr")

        self.assertEqual(
            solmyr["primary_skills"],
            {"attack": 42, "defense": 36, "spell_power": 25, "knowledge": 25},
        )
        self.assertEqual(
            solmyr["permanent_primary_skills"],
            {"attack": 36, "defense": 30, "spell_power": 21, "knowledge": 21},
        )
        json.dumps(solmyr)


if __name__ == "__main__":
    unittest.main()
