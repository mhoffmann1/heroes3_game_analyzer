#!/usr/bin/env python3
"""Swap a specific hero's data between two Heroes III (HoTA supported) save files.

Core workflow:
  1) Decompress both .GM2/.Gm1 (gzip) saves.
  2) Locate the hero record by hero name in both saves.
  3) Copy hero bytes 1:1 from input -> output.
  4) Patch owner and map coordinates in the output hero record.
  5) Write the output save back as gzip (.GM2-compatible).

This script relies on the project's h3tools package for version detection
and hero record discovery (regex-based), but performs the actual byte patching
itself.

Notes:
- HoMM3 saves are gzipped; HoTA saves are as well.
- Hero "core" struct in h3tools starts at movement_total; there is a 63-byte
  preamble before that which includes ownership and (likely) map placement.
- Owner byte offset in the 63-byte preamble is assumed to be 0x20 (as used in
  existing code).
- Coordinate offsets are auto-detected heuristically inside the 63-byte
  preamble (or, if needed, inside the whole copied hero block).

Usage:
  python3 swap_hero.py --input in.GM2 --output out.GM2 --hero "Rashka" \
    --set-owner Tan --set-x 10 --set-y 22 --set-z 0 --out out_modified.GM2

"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import re
import sys
from dataclasses import dataclass
from typing import Optional, Tuple, List

from army_cost import calculate_army_cost_gold, unit_gold_costs


# --- Ensure we can import h3tools when running standalone.
# If this script is placed in the repo root, h3tools should resolve naturally.
# If not, allow pointing --h3tools-path.


OWNER_NAME_TO_BYTE = {
    "red": 0,
    "blue": 1,
    "tan": 2,
    "green": 3,
    "orange": 4,
    "purple": 5,
    "teal": 6,
    "pink": 7,
    "none": 255,
}


def turn_from_save_filename(path: str) -> Optional[int]:
    """Read day/week/month from a Heroes III filename such as 322.GM4."""
    match = re.fullmatch(r"([1-7])([1-4])([1-9])\.GM[1-8]", os.path.basename(path), re.IGNORECASE)
    if match is None:
        return None
    day, week, month = map(int, match.groups())
    return (month - 1) * 28 + (week - 1) * 7 + day


@dataclass
class HeroSpan:
    """Span covering a hero record inside uncompressed save bytes."""

    name: str
    start: int  # inclusive
    end: int    # exclusive

    @property
    def length(self) -> int:
        return self.end - self.start


def _read_gzip_bytes(path: str) -> bytearray:
    with gzip.GzipFile(path, "rb") as f:
        return bytearray(f.read())


def _write_gzip_bytes(path: str, raw: bytearray) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with gzip.GzipFile(path, "wb") as f:
        f.write(bytes(raw))


def _load_savefile_with_h3tools(path: str, h3tools_path: Optional[str] = None):
    if h3tools_path:
        sys.path.insert(0, os.path.abspath(h3tools_path))

    import h3tools  # noqa: F401
    from h3tools.metadata import Savefile

    # parse_heroes=False keeps it faster; we call populate_heroes ourselves.
    return Savefile(path, parse_heroes=False)


def _get_hero_full_span(save, hero_name: str) -> HeroSpan:
    """Return the hero span including the 63-byte preamble used by existing code."""
    save.populate_heroes()

    target = None
    for h in save.heroes:
        if h.name.strip().lower() == hero_name.strip().lower():
            target = h
            break

    if not target:
        available = ", ".join([h.name for h in save.heroes[:25]])
        if len(save.heroes) > 25:
            available += f", ... (+{len(save.heroes)-25} more)"
        raise ValueError(f"Hero '{hero_name}' not found. Sample heroes: {available}")
    
    # Existing code in populate_heroes used start-63 to include ownership info.
    target.parse()
    print(f"Hero {hero_name.strip().lower()} properties:\n {target.properties}")
    #print(f"Hero bytes\n: {target.bytes}")

    # Existing code in populate_heroes used start-63 to include ownership info.
    start, end = target.span
    full_start = max(0, start - 63)
    full_end = end
    return HeroSpan(name=target.name, start=full_start, end=full_end)


def _get_permanent_primary_skills(save, hero_name: str) -> dict[str, int]:
    """Return artifact-free stats for a hero parsed from the source save."""
    hero = next(
        (hero for hero in save.heroes if hero.name.strip().lower() == hero_name.strip().lower()),
        None,
    )
    if hero is None:
        raise ValueError(f"Hero '{hero_name}' not found in the source save.")
    return {
        "attack": hero.basestats["attack"],
        "defense": hero.basestats["defense"],
        "spell_power": hero.basestats["power"],
        "knowledge": hero.basestats["knowledge"],
    }


def _balance_hero(hero, daily_income: int, extra_turns: int, source_turn: int):
    """Calculate army and primary-stat gains without changing the parsed hero."""
    if daily_income < 0 or extra_turns < 0 or source_turn < 1:
        raise ValueError("Daily income, extra turns, and source turn must be nonnegative.")
    army = [
        {"name": stack["name"], "count": stack["count"]}
        for stack in hero.army if stack and stack.get("name")
    ]
    army_value = calculate_army_cost_gold(army, unit_gold_costs())
    if army_value is None:
        raise ValueError(f"Cannot price every creature in {hero.name}'s army from unit_stats.json.")
    if army_value == 0 and daily_income:
        raise ValueError(f"Cannot balance {hero.name}: army Gold value is zero.")

    daily_bonus_rate = daily_income / army_value if army_value else 0.0
    multiplier = 1 + daily_bonus_rate * extra_turns
    if not math.isfinite(multiplier):
        raise ValueError(f"Army multiplier for {hero.name} is too large.")

    army_changes = []
    for slot, stack in enumerate(hero.army):
        if not stack or not stack.get("name"):
            continue
        original = stack["count"]
        boosted = original * multiplier
        if not math.isfinite(boosted):
            raise ValueError(f"Balanced {stack['name']} count exceeds the save format limit.")
        adjusted = original if multiplier == 1 else int(boosted + 0.5)
        if adjusted > 2**32 - 1:
            raise ValueError(f"Balanced {stack['name']} count exceeds the save format limit.")
        army_changes.append((slot, stack["name"], original, adjusted))

    stat_changes = {}
    for stat in ("attack", "defense", "power", "knowledge"):
        base = hero.basestats[stat]
        if base < 0:
            raise ValueError(f"Cannot balance {hero.name}: artifact-free {stat} is negative.")
        daily_growth = base / source_turn
        raw_bonus = daily_growth * extra_turns
        rounded_bonus = math.ceil(raw_bonus)
        new_value = hero.stats[stat] + rounded_bonus
        if new_value > 127:
            raise ValueError(f"Balanced {stat} for {hero.name} exceeds the save format limit (127).")
        stat_changes[stat] = (base, hero.stats[stat], daily_growth, raw_bonus, rounded_bonus, new_value)

    return army_value, daily_bonus_rate, multiplier, army_changes, stat_changes


def _apply_balanced_hero(raw: bytearray, hero, army_changes, stat_changes) -> None:
    """Patch only this hero's creature counts and saved primary stats."""
    import h3tools
    from h3tools import metadata

    positions = h3tools.version.adapt(
        "hero_byte_positions", metadata.HERO_BYTE_POSITIONS, version=hero.version
    )
    start, end = hero.span
    for slot, name, original, adjusted in army_changes:
        offset = start + positions["army_counts"] + slot * 4
        if offset + 4 > end or int.from_bytes(raw[offset:offset + 4], "little") != original:
            raise ValueError(f"Army count position changed for {hero.name}'s {name}.")
        raw[offset:offset + 4] = adjusted.to_bytes(4, "little")
    for stat, (_, original, _, _, _, adjusted) in stat_changes.items():
        offset = start + positions[stat]
        if offset >= end or raw[offset] != original:
            raise ValueError(f"Primary stat position changed for {hero.name}'s {stat}.")
        raw[offset] = adjusted


def _parse_owner(owner: str) -> int:
    b = OWNER_NAME_TO_BYTE.get(owner.strip().lower())
    if b is None:
        raise ValueError(
            "Invalid --set-owner. Use one of: "
            + ", ".join(sorted({k.title() for k in OWNER_NAME_TO_BYTE.keys()}))
        )
    return b


def _find_coord_candidates(
    raw: bytearray,
    start: int,
    end: int,
    map_size: int,
) -> List[Tuple[int, Tuple[int, int, int]]]:
    """Find likely (x,y,z) triplets within [start,end). Returns list of (offset,(x,y,z))."""
    out = []
    if map_size <= 0:
        return out
    lim = min(end, len(raw))
    for off in range(start, max(start, lim - 2)):
        x = raw[off]
        y = raw[off + 1]
        z = raw[off + 2]
        if z not in (0, 1):
            continue
        if x >= map_size or y >= map_size:
            continue
        # Avoid obvious filler patterns
        if x == 0xFF and y == 0xFF:
            continue
        out.append((off, (x, y, z)))
    return out


def _choose_best_coord_offset(
    candidates: List[Tuple[int, Tuple[int, int, int]]],
    hero_full_start: int,
) -> Optional[int]:
    """Heuristic: prefer candidates close to hero_full_start + 0x24 (typical object coord area)."""
    if not candidates:
        return None
    preferred = hero_full_start + 0x24
    candidates_sorted = sorted(candidates, key=lambda t: abs(t[0] - preferred))
    return candidates_sorted[0][0]


def _patch_owner_and_coords(
    raw: bytearray,
    hero_span: HeroSpan,
    owner_byte: Optional[int],
    x: Optional[int],
    y: Optional[int],
    z: Optional[int],
    map_size: int,
) -> Tuple[Optional[int], Optional[int]]:
    """Patch owner and coords in-place. Returns (owner_offset, coord_offset_used_for_primary_xy).

    Coordinate patching is deterministic based on empirical header layout:

    - The hero record "span" starts at (original_start - 63). This is the same 63-byte preamble
      used by the existing parser to read ownership at offset 0x20.

    - The 58-byte "hero header" (where coordinates live) begins 58 bytes before original_start.
      Therefore, relative to hero_span.start (which is original_start-63), header58_start is +5.

    Within that 58-byte header:
      * primary X: header[0:2]  big-endian u16
      * primary Y: header[2:4]  big-endian u16
      * level   Z: header[4:6]  big-endian u16 (0=surface, 1=underground)
      * secondary X: header[8:10] little-endian u16
      * secondary Y+flags: header[10:12] little-endian u16, where low byte is Y and high byte contains flags.
        In observed saves, the underground bit is 0x04 in that high-byte flags.

    We patch BOTH primary and secondary encodings and toggle only the underground bit in flags.
    """
    owner_offset = None
    coord_offset = None

    # Owner offset derived from existing code: preamble byte at 0x20.
    if owner_byte is not None:
        owner_offset = hero_span.start + 0x20
        if owner_offset < len(raw):
            raw[owner_offset] = owner_byte
        else:
            raise ValueError("Owner offset beyond file length; unexpected save layout.")

    if x is None or y is None or z is None:
        return owner_offset, coord_offset

    if z not in (0, 1):
        raise ValueError("--set-z must be 0 (surface) or 1 (underground).")
    if map_size and (x >= map_size or y >= map_size or x < 0 or y < 0):
        raise ValueError(f"Coordinates out of map bounds (size={map_size}): x={x}, y={y}.")

    # header58_start = (original_start - 58) = (original_start - 63) + 5 = hero_span.start + 5
    header58_start = hero_span.start + 5
    if header58_start < 0 or header58_start + 58 > len(raw):
        raise ValueError("Cannot patch coords: computed hero header offsets out of bounds.")

    # Primary coords (big-endian u16)
    raw[header58_start + 0 : header58_start + 2] = int(x).to_bytes(2, "big")
    raw[header58_start + 2 : header58_start + 4] = int(y).to_bytes(2, "big")
    raw[header58_start + 4 : header58_start + 6] = int(z).to_bytes(2, "big")

    # Secondary coords
    raw[header58_start + 8 : header58_start + 10] = int(x).to_bytes(2, "little")

    # Secondary Y low byte + flags high byte
    y_low_off = header58_start + 10
    flags_off = header58_start + 11
    existing_flags = raw[flags_off]

    UNDERGROUND_FLAG = 0x04
    if z == 1:
        new_flags = existing_flags | UNDERGROUND_FLAG
    else:
        new_flags = existing_flags & (~UNDERGROUND_FLAG & 0xFF)

    raw[y_low_off] = int(y) & 0xFF
    raw[flags_off] = new_flags

    # For reporting/debugging, coord_offset points at the start of primary x
    coord_offset = header58_start

    return owner_offset, coord_offset


def _get_hero_coords(raw: bytearray, hero_span: HeroSpan) -> Tuple[int, int, int]:
    """Read the primary map coordinates from a hero's 63-byte preamble."""
    header_start = hero_span.start + 5
    return tuple(
        int.from_bytes(raw[header_start + offset:header_start + offset + 2], "big")
        for offset in (0, 2, 4)
    )


def _find_source_hero_object_id(save, hero_span: HeroSpan) -> int:
    """Find this hero's map object, excluding neighboring heroes' objects."""
    hero = next((item for item in save.heroes
                 if item.name.strip().casefold() == hero_span.name.strip().casefold()), None)
    if hero is None or not isinstance(hero.index, int) or not 0 <= hero.index <= 0xFF:
        raise ValueError(f"Could not determine the hero record ID for '{hero_span.name}'.")
    hero_id = hero.index
    x, y, z = _get_hero_coords(save.raw, hero_span)
    map_size = int(save.mapdata.get("size") or 0)
    levels = int(save.mapdata.get("levels") or 0)
    if not (0 <= x < map_size and 0 <= y < map_size and 0 <= z < levels):
        raise ValueError(
            f"Hero '{hero_span.name}' is not active on the source map: "
            f"coordinates are ({x},{y},{z})."
        )

    # Native HoTA saves can store the hero's visitable position up to four
    # tiles to the right of the adventure-map object's sprite anchor. Check
    # the widest confirmed layout first, then retain the shorter layouts used
    # by older saves and saves produced by this tool.
    candidates = (
        (x - 4, y),
        (x - 3, y),
        (x - 2, y),
        (x - 1, y),
        (x, y),
        (x - 4, y - 1),
        (x - 3, y - 1),
        (x - 2, y - 1),
        (x - 1, y - 1),
        (x, y - 1),
    )
    nearby_ids = []
    for tile_x, tile_y in candidates:
        if not (0 <= tile_x < map_size and 0 <= tile_y < map_size):
            continue
        tile_index = z * map_size * map_size + tile_y * map_size + tile_x
        _, tile, _ = save.maptiles[tile_index]
        if len(tile) >= 18 and tile[8] == 0x22:
            tile_id = int.from_bytes(tile[14:18], "little")
            if tile_id == hero_id:
                return hero_id
            nearby_ids.append(tile_id)

    raise ValueError(
        f"Could not find the source map object for hero '{hero_span.name}' "
        f"(record ID {hero_id}) near ({x},{y},{z}); nearby hero IDs: {nearby_ids}."
    )


def _place_hero_map_object(
    save,
    raw: bytearray,
    hero_name: str,
    hero_object_id: int,
    x: int,
    y: int,
    z: int,
) -> Tuple[int, int]:
    """Create a fixed-size Hero object on an otherwise empty target map tile."""
    map_size = int(save.mapdata.get("size") or 0)
    levels = int(save.mapdata.get("levels") or 0)
    if not (0 <= x < map_size and 0 <= y < map_size and 0 <= z < levels):
        raise ValueError(
            f"Target coordinates out of bounds for map {map_size}x{map_size} "
            f"with {levels} level(s): ({x},{y},{z})."
        )

    tile_index = z * map_size * map_size + y * map_size + x
    tile_offset, tile, tile_size = save.maptiles[tile_index]
    if tile_size != 22 or len(tile) != 22:
        raise ValueError(
            f"Cannot place '{hero_name}' at ({x},{y},{z}): target tile has "
            f"variable size {tile_size}; refusing to resize the map tile block."
        )
    if tile[8] != 0x00:
        raise ValueError(
            f"Cannot place '{hero_name}' at ({x},{y},{z}): target tile already "
            f"contains object type 0x{tile[8]:02x}."
        )

    patched = bytearray(tile)
    patched[7] |= 0x10             # Adventure-map object present.
    patched[8] = 0x22              # Hero object type.
    patched[9] = 0x00
    patched[10:14] = b"\xff" * 4
    patched[14:18] = int(hero_object_id).to_bytes(4, "little")
    patched[18:22] = b"\x00" * 4  # No additional object definitions.
    raw[tile_offset:tile_offset + tile_size] = patched
    return tile_index, tile_offset


def _reveal_hero_start(save, raw: bytearray, owner: int, x: int, y: int, z: int) -> None:
    """Reveal the hero's starting area to its owner in the target save."""
    if not 0 <= owner < 8:
        raise ValueError("An active hero must have one of the eight player owners.")
    size = int(save.mapdata["size"])
    levels = int(save.mapdata["levels"])
    visibility_start = save.map_visibility_section
    visibility_end = visibility_start + 2 * size * size * levels
    if visibility_start <= 0 or visibility_end > len(raw):
        raise ValueError("Could not locate the target map visibility data.")
    for tile_y in range(max(0, y - 5), min(size, y + 6)):
        for tile_x in range(max(0, x - 5), min(size, x + 6)):
            if (tile_x - x) ** 2 + (tile_y - y) ** 2 > 25:
                continue
            offset = visibility_start + 2 * (z * size * size + tile_y * size + tile_x)
            raw[offset] |= 1 << owner


ACTIVE_HERO_TABLE_SUFFIX = bytes.fromhex(
    "00000000ffffffff00000000010000000800000000060000000000ffffffff0064"
)


def _find_active_hero_table(raw: bytearray) -> Tuple[int, int]:
    """Locate HoTA's counted table of 20-byte active-hero instance records."""
    raw_bytes = bytes(raw)
    suffix_starts = []
    search_from = 0
    while True:
        suffix_start = raw_bytes.find(ACTIVE_HERO_TABLE_SUFFIX[:16], search_from)
        if suffix_start < 0:
            break
        suffix_end = suffix_start + len(ACTIVE_HERO_TABLE_SUFFIX)
        candidate = raw_bytes[suffix_start:suffix_end]
        if (
            len(candidate) == len(ACTIVE_HERO_TABLE_SUFFIX)
            and candidate[17:21] == ACTIVE_HERO_TABLE_SUFFIX[17:21]
            and candidate[22:] == ACTIVE_HERO_TABLE_SUFFIX[22:]
        ):
            # Bytes 16 and 21 vary with map/player configuration.
            suffix_starts.append(suffix_start)
        search_from = suffix_start + 1

    if not suffix_starts:
        raise ValueError("Could not locate the active-hero table suffix in the target save.")

    candidates = []
    for suffix_start in suffix_starts:
        for count in range(65):
            table_offset = suffix_start - 4 - count * 20
            if table_offset < 0:
                continue
            if int.from_bytes(raw[table_offset:table_offset + 4], "little") != count:
                continue
            records = [
                raw[table_offset + 4 + index * 20:table_offset + 24 + index * 20]
                for index in range(count)
            ]
            if all(len(record) == 20 and record[0] == 0x09 and record[1] < 8 for record in records):
                candidates.append((table_offset, count))

    if not candidates:
        raise ValueError(
            "Could not find a valid counted active-hero table before its suffix."
        )

    # A record ends with four zero bytes.  Once the table contains a hero,
    # those bytes also look like a valid empty-table count immediately before
    # the suffix.  The real table is therefore the valid candidate containing
    # the greatest number of complete records.
    largest_count = max(count for _, count in candidates)
    largest = [candidate for candidate in candidates if candidate[1] == largest_count]
    if len(largest) != 1:
        raise ValueError(
            f"Active-hero table is ambiguous: found {len(largest)} valid "
            f"candidates with {largest_count} record(s)."
        )
    return largest[0]


def _register_active_hero(
    raw: bytearray,
    hero_object_id: int,
    owner_byte: int,
    x: int,
    y: int,
    z: int,
) -> Tuple[int, int]:
    """Append a confirmed HoTA 1.8 active-hero instance record."""
    if z != 0:
        raise ValueError("Active-hero records for underground placement are not yet understood.")
    if not 0 <= owner_byte < 8:
        raise ValueError("An active hero must have one of the eight player owners.")
    if not 0 <= hero_object_id <= 0xFF:
        raise ValueError("Hero object ID does not fit the HoTA active-hero record.")

    table_offset, count = _find_active_hero_table(raw)
    records_end = table_offset + 4 + count * 20
    existing_ids = {
        raw[table_offset + 4 + index * 20 + 2]
        for index in range(count)
    }
    if hero_object_id in existing_ids:
        raise ValueError(f"Hero object ID {hero_object_id} is already active in the target save.")

    record = (
        bytes((0x09, owner_byte, hero_object_id))
        + b"\x00\x00\x00"
        + bytes((owner_byte, 0xFF))
        + int(x).to_bytes(2, "little")
        + int(y).to_bytes(2, "little")
        + bytes.fromhex("ff03ff3f00000000")
    )
    raw[table_offset:table_offset + 4] = (count + 1).to_bytes(4, "little")
    raw[records_end:records_end] = record
    return table_offset, records_end



def swap_hero(
    input_path: str,
    output_path: str,
    hero_name: str,
    out_path: str,
    set_owner: Optional[str] = None,
    set_x: Optional[int] = None,
    set_y: Optional[int] = None,
    set_z: Optional[int] = None,
    h3tools_path: Optional[str] = None,
    daily_income: Optional[int] = None,
    extra_turns: Optional[int] = None,
    source_turn: Optional[int] = None,
) -> None:
    if source_turn is not None and source_turn < 1:
        raise ValueError("Source turn must be a positive whole number.")
    source_turn = source_turn if source_turn is not None else turn_from_save_filename(input_path)
    if (daily_income is None) != (extra_turns is None):
        raise ValueError("Balance requires both daily income and extra turns.")
    if daily_income is not None and source_turn is None:
        raise ValueError("Balance requires --source-turn or a DWM.GM1–GM8 source save filename.")
    in_save = _load_savefile_with_h3tools(input_path, h3tools_path=h3tools_path)
    out_save = _load_savefile_with_h3tools(output_path, h3tools_path=h3tools_path)

    in_raw = in_save.raw
    out_raw = out_save.raw

    in_span = _get_hero_full_span(in_save, hero_name)
    out_span = _get_hero_full_span(out_save, hero_name)
    permanent_primary_skills = _get_permanent_primary_skills(in_save, hero_name)

    source_hero_object_id = _find_source_hero_object_id(in_save, in_span)

    if in_span.length != out_span.length:
        raise ValueError(
            f"Hero record length mismatch for '{in_span.name}'. "
            f"input_len={in_span.length}, output_len={out_span.length}. "
            "This typically indicates different game/mod versions or a changed hero record format."
        )

    balance_lines = []
    if daily_income is not None:
        source_hero = next(hero for hero in in_save.heroes if hero.name == in_span.name)
        army_value, rate, multiplier, army_changes, stat_changes = _balance_hero(
            source_hero, daily_income, extra_turns, source_turn
        )
        _apply_balanced_hero(in_raw, source_hero, army_changes, stat_changes)
        balance_lines.extend((
            f"Balance: source turn {source_turn}, extra turns {extra_turns}, daily income {daily_income} Gold",
            f"Army value {army_value} Gold; daily bonus rate {rate:.8f}; multiplier {multiplier:.8f}",
        ))
        balance_lines.extend(
            f"Army {name}: {original} → {adjusted}"
            for _, name, original, adjusted in army_changes
        )
        balance_lines.extend(
            f"{stat.title()}: base {base}, daily growth {growth:.8f}, "
            f"raw bonus {raw_bonus:.8f}, rounded bonus +{bonus}, "
            f"saved stat {original} → {adjusted}"
            for stat, (base, original, growth, raw_bonus, bonus, adjusted) in stat_changes.items()
        )

    # Copy hero bytes 1:1.
    out_raw[out_span.start:out_span.end] = in_raw[in_span.start:in_span.end]

    # Patch owner/coords in output.
    owner_byte = _parse_owner(set_owner) if set_owner is not None else None

    map_size = 0
    try:
        map_size = int(out_save.mapdata.get("size") or 0)
    except Exception:
        map_size = 0

    owner_off, coord_off = _patch_owner_and_coords(
        out_raw,
        out_span,
        owner_byte=owner_byte,
        x=set_x,
        y=set_y,
        z=set_z,
        map_size=map_size,
    )

    map_tile = None
    registry_entry = None
    if set_x is not None and set_y is not None and set_z is not None:
        map_tile = _place_hero_map_object(
            out_save,
            out_raw,
            hero_name=in_span.name,
            hero_object_id=source_hero_object_id,
            x=set_x,
            y=set_y,
            z=set_z,
        )
        effective_owner = owner_byte if owner_byte is not None else out_raw[out_span.start + 0x20]
        _reveal_hero_start(out_save, out_raw, effective_owner, set_x, set_y, set_z)
        registry_entry = _register_active_hero(
            out_raw,
            hero_object_id=source_hero_object_id,
            owner_byte=effective_owner,
            x=set_x,
            y=set_y,
            z=set_z,
        )

    _write_gzip_bytes(out_path, out_raw)

    msg = [
        f"Copied hero '{in_span.name}' bytes: input[{in_span.start}:{in_span.end}] -> output[{out_span.start}:{out_span.end}]",
        f"Source hero final turn: {source_turn if source_turn is not None else 'unknown (filename does not match day-week-month convention)'}",
        f"Source hero permanent_primary_skills: {json.dumps(permanent_primary_skills)}",
        *balance_lines,
        f"Wrote modified save: {out_path}",
    ]
    if owner_off is not None:
        msg.append(f"Patched owner at 0x{owner_off:X} to {owner_byte}")
    if coord_off is not None:
        msg.append(f"Patched coords at 0x{coord_off:X} to ({set_x},{set_y},{set_z})")
    if map_tile is not None:
        tile_index, tile_offset = map_tile
        msg.append(
            f"Created hero map object ID {source_hero_object_id} at tile index "
            f"{tile_index} (0x{tile_offset:X})"
        )
    if registry_entry is not None:
        registry_offset, entry_offset = registry_entry
        msg.append(
            f"Registered active hero at table 0x{registry_offset:X}; "
            f"inserted 20-byte instance record at 0x{entry_offset:X}"
        )

    print("\n".join(msg))


def main() -> None:
    p = argparse.ArgumentParser(description="Copy a specific hero record from one HoMM3/HoTA save to another.")
    p.add_argument("--input", required=True, help="Input save (.GM2) to copy hero from")
    p.add_argument("--output", required=True, help="Output/base save (.GM2) to modify")
    p.add_argument("--hero", required=True, help="Existing hero name to copy (case-insensitive)")
    p.add_argument("--out", required=True, help="Path for modified output save (.GM2)")

    p.add_argument("--set-owner", default=None, help="New owner: Red/Blue/Tan/Green/Orange/Purple/Teal/Pink/None")
    p.add_argument("--set-x", type=int, default=None, help="New X coordinate")
    p.add_argument("--set-y", type=int, default=None, help="New Y coordinate")
    p.add_argument("--set-z", type=int, default=None, help="New Z level: 0 surface, 1 underground")
    p.add_argument("--daily-income", type=int, default=None, help="Gold income per source turn for balancing")
    p.add_argument("--extra-turns", type=int, default=None, help="Turns to catch up for balancing")
    p.add_argument("--source-turn", type=int, default=None,
                   help="Actual final turn for the source hero; overrides the save filename")

    p.add_argument(
        "--h3tools-path",
        default=None,
        help="Optional path to the project root (where the h3tools package is).",
    )

    args = p.parse_args()

    # If any of x/y/z is provided, require all three.
    coords = [args.set_x, args.set_y, args.set_z]
    if any(v is not None for v in coords) and not all(v is not None for v in coords):
        raise SystemExit("If setting coordinates, you must provide --set-x, --set-y, and --set-z together.")
    if (args.daily_income is None) != (args.extra_turns is None):
        raise SystemExit("Balancing requires both --daily-income and --extra-turns.")

    swap_hero(
        input_path=args.input,
        output_path=args.output,
        hero_name=args.hero,
        out_path=args.out,
        set_owner=args.set_owner,
        set_x=args.set_x,
        set_y=args.set_y,
        set_z=args.set_z,
        h3tools_path=args.h3tools_path,
        daily_income=args.daily_income,
        extra_turns=args.extra_turns,
        source_turn=args.source_turn,
    )


if __name__ == "__main__":
    main()
