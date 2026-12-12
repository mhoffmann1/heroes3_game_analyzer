import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

from h3tools import Savefile
from swap_hero import (
    HeroSpan,
    ACTIVE_HERO_TABLE_SUFFIX,
    _get_hero_full_span,
    _get_permanent_primary_skills,
    _balance_hero,
    _apply_balanced_hero,
    _find_source_hero_object_id,
    _place_hero_map_object,
    _reveal_hero_start,
    _register_active_hero,
    swap_hero,
    turn_from_save_filename,
)


def empty_tile():
    return bytes.fromhex("0a6a0000000040000000ffffffff0000000000000000")


class SwapHeroMapObjectTests(unittest.TestCase):
    def test_balance_rounds_army_halves_up_and_uses_artifact_free_growth(self):
        hero = SimpleNamespace(
            name="Pikeman", army=[{"name": "Pikeman", "count": 1}],
            basestats={"attack": 2, "defense": 1, "power": 0, "knowledge": 0},
            stats={"attack": 5, "defense": 1, "power": 0, "knowledge": 0},
        )
        value, rate, multiplier, army, stats = _balance_hero(hero, 30, 1, 4)
        self.assertEqual((60, 0.5, 1.5), (value, rate, multiplier))
        self.assertEqual([(0, "Pikeman", 1, 2)], army)
        self.assertEqual((2, 5, 0.5, 0.5, 1, 6), stats["attack"])
        self.assertEqual(1, stats["defense"][4])

    def test_army_bonus_grows_linearly_over_extra_turns(self):
        hero = SimpleNamespace(
            name="Pikeman", army=[{"name": "Pikeman", "count": 3}],
            basestats={"attack": 0, "defense": 0, "power": 0, "knowledge": 0},
            stats={"attack": 0, "defense": 0, "power": 0, "knowledge": 0},
        )
        value, rate, multiplier, army, _ = _balance_hero(hero, 90, 3, 10)
        self.assertEqual((180, 0.5, 2.5), (value, rate, multiplier))
        self.assertEqual([(0, "Pikeman", 3, 8)], army)

    def test_balanced_real_hero_reparses_with_new_army_and_stats(self):
        source = Path(__file__).resolve().parents[1] / "20102026.GM4"
        save = Savefile(str(source), parse_heroes=False)
        with redirect_stdout(StringIO()):
            _get_hero_full_span(save, "Solmyr")
        hero = next(item for item in save.heroes if item.name == "Solmyr")
        original_army = [stack["count"] for stack in hero.army]
        original_stats = dict(hero.stats)
        original_base = dict(hero.basestats)
        army_value = 1_910_400
        value, rate, multiplier, army, stats = _balance_hero(hero, army_value, 1, 38)
        self.assertEqual((army_value, 1.0, 2.0), (value, rate, multiplier))
        raw = bytearray(save.raw)
        _apply_balanced_hero(raw, hero, army, stats)
        hero.bytes = raw[hero.span[0]:hero.span[1]]
        with redirect_stdout(StringIO()):
            hero.parse()
        self.assertEqual([count * 2 for count in original_army],
                         [stack["count"] for stack in hero.army])
        for stat in ("attack", "defense", "power", "knowledge"):
            self.assertEqual(original_stats[stat] + 1, hero.stats[stat])
            self.assertEqual(original_base[stat] + 1, hero.basestats[stat])

    def test_save_filename_day_week_month_converts_to_turn(self):
        self.assertEqual(turn_from_save_filename("/saves/111.GM1"), 1)
        self.assertEqual(turn_from_save_filename("/saves/322.gm4"), 38)
        self.assertEqual(turn_from_save_filename("/saves/741.GM8"), 28)
        self.assertEqual(turn_from_save_filename("/saves/119.GM2"), 225)

    def test_unrecognized_or_invalid_filename_has_no_turn(self):
        for name in ("arena.GM4", "801.GM4", "151.GM4", "110.GM4",
                     "322.GM9", "322.GM4.bak", "0322.GM4"):
            with self.subTest(name=name):
                self.assertIsNone(turn_from_save_filename(name))

    def test_explicit_source_turn_must_be_positive(self):
        with self.assertRaisesRegex(ValueError, "Source turn must be a positive"):
            swap_hero("source.GM4", "arena.GM4", "Gelu", "out.GM4",
                      daily_income=500, extra_turns=7, source_turn=0)

    def test_source_hero_permanent_stats_come_from_save(self):
        source = Path(__file__).resolve().parents[1] / "20102026.GM4"
        save = Savefile(str(source), parse_heroes=False)
        with redirect_stdout(StringIO()):
            _get_hero_full_span(save, "sOlMyR")

        self.assertEqual(
            _get_permanent_primary_skills(save, "Solmyr"),
            {"attack": 36, "defense": 30, "spell_power": 21, "knowledge": 21},
        )

    def test_prefers_native_hota_hero_object_four_tiles_left_of_position(self):
        raw = bytearray(80)
        span = HeroSpan("Solmyr", 0, 80)
        raw[5:7] = (6).to_bytes(2, "big")
        raw[7:9] = (1).to_bytes(2, "big")
        raw[9:11] = (0).to_bytes(2, "big")

        tiles = [(0, empty_tile(), 22) for _ in range(8 * 8)]
        hero_tile = bytearray(empty_tile())
        hero_tile[7] |= 0x10
        hero_tile[8] = 0x22
        hero_tile[14:18] = (45).to_bytes(4, "little")
        tiles[1 * 8 + 2] = (0, bytes(hero_tile), 22)

        nearer_hero = bytearray(empty_tile())
        nearer_hero[7] |= 0x10
        nearer_hero[8] = 0x22
        nearer_hero[14:18] = (99).to_bytes(4, "little")
        tiles[1 * 8 + 4] = (0, bytes(nearer_hero), 22)
        save = SimpleNamespace(
            raw=raw,
            mapdata={"size": 8, "levels": 1},
            maptiles=tiles,
            heroes=[SimpleNamespace(name="Solmyr", index=45)],
        )

        self.assertEqual(45, _find_source_hero_object_id(save, span))

    def test_prefers_hota_hero_object_two_tiles_left_of_position(self):
        raw = bytearray(80)
        span = HeroSpan("Sylvia", 0, 80)
        raw[5:7] = (3).to_bytes(2, "big")
        raw[7:9] = (2).to_bytes(2, "big")
        raw[9:11] = (0).to_bytes(2, "big")

        tiles = [(0, empty_tile(), 22) for _ in range(16)]
        hero_tile = bytearray(empty_tile())
        hero_tile[7] |= 0x10
        hero_tile[8] = 0x22
        hero_tile[14:18] = (3).to_bytes(4, "little")
        tiles[2 * 4 + 1] = (0, bytes(hero_tile), 22)

        neighbouring_hero = bytearray(empty_tile())
        neighbouring_hero[7] |= 0x10
        neighbouring_hero[8] = 0x22
        neighbouring_hero[14:18] = (9).to_bytes(4, "little")
        tiles[2 * 4 + 0] = (0, bytes(neighbouring_hero), 22)
        save = SimpleNamespace(
            raw=raw,
            mapdata={"size": 4, "levels": 1},
            maptiles=tiles,
            heroes=[SimpleNamespace(name="Sylvia", index=3)],
        )

        self.assertEqual(3, _find_source_hero_object_id(save, span))

    def test_refuses_map_object_for_another_hero(self):
        raw = bytearray(80)
        span = HeroSpan("Solmyr", 0, 80)
        raw[5:7] = (6).to_bytes(2, "big")
        raw[7:9] = (1).to_bytes(2, "big")
        raw[9:11] = (0).to_bytes(2, "big")
        tiles = [(0, empty_tile(), 22) for _ in range(8 * 8)]
        other_hero = bytearray(empty_tile())
        other_hero[8] = 0x22
        other_hero[14:18] = (7).to_bytes(4, "little")
        tiles[1 * 8 + 2] = (0, bytes(other_hero), 22)
        save = SimpleNamespace(
            raw=raw, mapdata={"size": 8, "levels": 1}, maptiles=tiles,
            heroes=[SimpleNamespace(name="Solmyr", index=45)],
        )
        with self.assertRaisesRegex(ValueError, "record ID 45.*nearby hero IDs: \\[7\\]"):
            _find_source_hero_object_id(save, span)

    def test_places_hero_on_empty_fixed_size_tile(self):
        tile = empty_tile()
        raw = bytearray(tile)
        save = SimpleNamespace(
            mapdata={"size": 1, "levels": 1},
            maptiles=[(0, tile, len(tile))],
        )

        tile_index, tile_offset = _place_hero_map_object(
            save, raw, "Gelu", 148, 0, 0, 0
        )

        self.assertEqual((0, 0), (tile_index, tile_offset))
        self.assertEqual(0x22, raw[8])
        self.assertEqual(148, int.from_bytes(raw[14:18], "little"))

    def test_refuses_to_overwrite_existing_object(self):
        tile = bytearray(empty_tile())
        tile[8] = 0x19
        save = SimpleNamespace(
            mapdata={"size": 1, "levels": 1},
            maptiles=[(0, bytes(tile), len(tile))],
        )

        with self.assertRaisesRegex(ValueError, "already contains object type"):
            _place_hero_map_object(save, bytearray(tile), "Gelu", 148, 0, 0, 0)

    def test_reveals_hero_start_only_to_its_owner(self):
        save = SimpleNamespace(
            mapdata={"size": 12, "levels": 2}, map_visibility_section=4,
        )
        raw = bytearray(4 + 2 * 12 * 12 * 2)
        hero_offset = 4 + 2 * (12 * 12 + 6 * 12 + 6)
        raw[hero_offset] = 0b10

        _reveal_hero_start(save, raw, owner=0, x=6, y=6, z=1)

        self.assertEqual(0b11, raw[hero_offset])
        self.assertEqual(0b01, raw[hero_offset + 2 * 5])
        self.assertEqual(0, raw[hero_offset + 2 * (5 * 12 + 5)])
        self.assertEqual(0, raw[4 + 2 * (6 * 12 + 6)])

    def test_registers_confirmed_hota_active_hero_record(self):
        prefix = bytes(22)
        table_offset = len(prefix)
        raw = bytearray(prefix + (0).to_bytes(4, "little") + ACTIVE_HERO_TABLE_SUFFIX)

        found_table, inserted_at = _register_active_hero(
            raw, hero_object_id=0x2E, owner_byte=1, x=11, y=5, z=0
        )

        self.assertEqual(table_offset, found_table)
        self.assertEqual(1, int.from_bytes(raw[table_offset:table_offset + 4], "little"))
        self.assertEqual(
            bytes.fromhex("09012e00000001ff0b000500ff03ff3f00000000"),
            raw[inserted_at:inserted_at + 20],
        )

    def test_registers_second_hero_after_zero_terminated_record(self):
        table_offset = 22
        first_record = bytes.fromhex(
            "09009400000000ff0a000a00ff03ff3f00000000"
        )
        raw = bytearray(
            bytes(table_offset)
            + (1).to_bytes(4, "little")
            + first_record
            + ACTIVE_HERO_TABLE_SUFFIX
        )

        found_table, inserted_at = _register_active_hero(
            raw, hero_object_id=0x2D, owner_byte=1, x=11, y=10, z=0
        )

        self.assertEqual(table_offset, found_table)
        self.assertEqual(2, int.from_bytes(raw[table_offset:table_offset + 4], "little"))
        self.assertEqual(table_offset + 24, inserted_at)
        self.assertEqual(
            bytes.fromhex("09012d00000001ff0b000a00ff03ff3f00000000"),
            raw[inserted_at:inserted_at + 20],
        )

    def test_accepts_map_specific_active_table_marker_values(self):
        suffix = bytearray(ACTIVE_HERO_TABLE_SUFFIX)
        suffix[16] = 7
        suffix[21] = 8
        table_offset = 22
        raw = bytearray(bytes(table_offset) + bytes(4) + suffix)

        found_table, inserted_at = _register_active_hero(
            raw, hero_object_id=0x94, owner_byte=0, x=10, y=10, z=0
        )

        self.assertEqual(table_offset, found_table)
        self.assertEqual(table_offset + 4, inserted_at)
        self.assertEqual(1, int.from_bytes(raw[table_offset:table_offset + 4], "little"))


if __name__ == "__main__":
    unittest.main()
