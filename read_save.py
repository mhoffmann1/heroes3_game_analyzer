import argparse
import copy
import datetime
import json
import logging
import math
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from tqdm import tqdm

import h3tools
import h3tools.metadata as metadata
from h3tools.lib.utopias import Utopia, UtopiaTracker

logger = logging.getLogger('h3_analyzer')

#logger = logging.getLogger(__name__)
#logging.basicConfig(filename='h3parser.log', encoding='utf-8', level=logging.DEBUG)

PLAYER_COLORS = ['Red', 'Blue', 'Tan', 'Green', 'Orange', 'Purple', 'Teal', 'Pink']
MAX_OBELISKS = 48
OBELISK_TRAILING_SIGNATURE = bytes.fromhex("000300000000ff03ff3f")
MINE_RECORD_SIZE = 62
MINE_RECORD_BODY = (b"\xff" * 28) + (b"\x00" * 28)
MINE_TYPES = [
    "sawmills",
    "alchemists_labs",
    "ore_pits",
    "sulfur_dunes",
    "crystal_caverns",
    "gem_ponds",
    "gold_mines",
]
INCREMENTAL_CACHE_VERSION = 6
INCREMENTAL_CACHE_FILENAME = ".incremental_state.json"


def extract_obelisk_data(raw):
    """Extract native HoTA Obelisk count and per-object player visit masks."""
    raw = bytes(raw)
    empty_result = {
        "total": 0,
        "table_offset": None,
        "visited_by_player": {color: 0 for color in PLAYER_COLORS},
        "objects": [],
    }
    if not raw:
        return empty_result

    candidates = []

    # Native HoTA stores one total-count byte followed by a fixed 48-byte
    # Obelisk visit-mask array. Each mask uses one bit per player color. The
    # A signature prefix 13 bytes after that array is stable across the older layout
    # and HoTA 1.8.0. Bytes immediately after the array are intentionally not
    # checked because their layout changed in HoTA 1.8.0. The byte immediately
    # after this prefix is stateful (observed changing from FF to 07, 06, and 00),
    # so it must not be part of the signature.
    signature_offset = 1 + MAX_OBELISKS + 13
    candidate_size = signature_offset + len(OBELISK_TRAILING_SIGNATURE)
    for offset in range(len(raw) - candidate_size + 1):
        total = raw[offset]
        if total > MAX_OBELISKS:
            continue
        if raw[
            offset + signature_offset:offset + candidate_size
        ] != OBELISK_TRAILING_SIGNATURE:
            continue

        masks = raw[offset + 1:offset + 1 + MAX_OBELISKS]
        if any(masks[total:]):
            continue
        candidates.append((offset, total, masks[:total]))

    if len(candidates) != 1:
        logger.warning(
            "Expected one native HoTA Obelisk table, found %s candidate(s).",
            len(candidates),
        )
        return empty_result

    table_offset, total, masks = candidates[0]
    visited_by_player = {
        color: sum(bool(mask & (1 << player_index)) for mask in masks)
        for player_index, color in enumerate(PLAYER_COLORS)
    }
    objects = [
        {
            "index": index,
            "visited_mask": mask,
            "visited_by": [
                color
                for player_index, color in enumerate(PLAYER_COLORS)
                if mask & (1 << player_index)
            ],
        }
        for index, mask in enumerate(masks)
    ]

    logger.debug(
        "Obelisk table found at offset %s: total=%s, visits=%s, masks=%s",
        table_offset,
        total,
        visited_by_player,
        list(masks),
    )
    return {
        "total": total,
        "table_offset": table_offset,
        "visited_by_player": visited_by_player,
        "objects": objects,
    }


def reconcile_obelisk_data(current, previous_state):
    """Preserve cumulative Obelisk visits across transient extraction failures."""
    previous = previous_state if isinstance(previous_state, dict) else {}
    current_valid = current.get("table_offset") is not None
    previous_valid = previous.get("table_offset") is not None

    if not current_valid:
        if not previous_valid:
            current["source"] = "unavailable"
            return current
        carried = copy.deepcopy(previous)
        carried["last_valid_table_offset"] = carried.get("table_offset")
        carried["table_offset"] = None
        carried["source"] = "previous_save"
        logger.warning(
            "Obelisk table is unavailable in the current save; preserving the "
            "last valid cumulative counts: %s.",
            carried.get("visited_by_player", {}),
        )
        return carried

    if previous_valid and previous.get("total") == current.get("total"):
        previous_masks = {
            item.get("index"): int(item.get("visited_mask", 0) or 0)
            for item in previous.get("objects", [])
        }
        for item in current.get("objects", []):
            item["visited_mask"] = int(item.get("visited_mask", 0) or 0) | previous_masks.get(
                item.get("index"), 0
            )
            item["visited_by"] = [
                color
                for player_index, color in enumerate(PLAYER_COLORS)
                if item["visited_mask"] & (1 << player_index)
            ]
        current["visited_by_player"] = {
            color: sum(
                bool(item["visited_mask"] & (1 << player_index))
                for item in current.get("objects", [])
            )
            for player_index, color in enumerate(PLAYER_COLORS)
        }

    current["source"] = "current_save"
    previous_state.clear()
    previous_state.update(copy.deepcopy(current))
    return current


def _empty_mine_counts():
    return {mine_type: 0 for mine_type in MINE_TYPES}


def extract_mine_data(raw, map_size, levels):
    """Extract native HoTA mine ownership records from decompressed save data."""
    raw = bytes(raw)
    owned_by_player = {
        color: {**_empty_mine_counts(), "total_mines": 0, "mine_score": 0}
        for color in PLAYER_COLORS
    }
    empty_result = {
        "total": 0,
        "table_offset": None,
        "owned_by_player": owned_by_player,
        "neutral": {**_empty_mine_counts(), "total_mines": 0},
        "objects": [],
    }
    try:
        map_size = int(map_size)
        levels = int(levels)
    except (TypeError, ValueError):
        return empty_result
    if not raw or map_size <= 0 or levels <= 0:
        return empty_result

    # Native mine entries use a three-byte header, a distinctive fixed body,
    # and three coordinate bytes. Group matching entries at their 62-byte
    # stride, then select the unique longest run as the ownership table.
    record_offsets = set()
    search_at = 0
    while True:
        body_offset = raw.find(MINE_RECORD_BODY, search_at)
        if body_offset < 0:
            break
        search_at = body_offset + 1
        record_offset = body_offset - 3
        record_end = record_offset + MINE_RECORD_SIZE
        if record_offset < 0 or record_end > len(raw):
            continue
        owner, subtype, reserved = raw[record_offset:record_offset + 3]
        x, y, z = raw[record_offset + 59:record_end]
        if (
            owner in (*range(len(PLAYER_COLORS)), 0xFF)
            and subtype < len(MINE_TYPES)
            and reserved == 0
            and x < map_size
            and y < map_size
            and z < levels
        ):
            record_offsets.add(record_offset)

    runs = []
    for offset in sorted(record_offsets):
        if offset - MINE_RECORD_SIZE in record_offsets:
            continue
        run = []
        while offset in record_offsets:
            run.append(offset)
            offset += MINE_RECORD_SIZE
        runs.append(run)

    if not runs:
        logger.warning("No native HoTA mine table was found.")
        return empty_result
    runs.sort(key=lambda run: len(run), reverse=True)
    if len(runs[0]) < 2 or (len(runs) > 1 and len(runs[0]) == len(runs[1])):
        logger.warning(
            "Could not identify a unique native HoTA mine table; longest run sizes: %s.",
            [len(run) for run in runs[:5]],
        )
        return empty_result

    objects = []
    neutral = empty_result["neutral"]
    for index, offset in enumerate(runs[0]):
        owner_index, subtype = raw[offset:offset + 2]
        x, y, z = raw[offset + 59:offset + MINE_RECORD_SIZE]
        mine_type = MINE_TYPES[subtype]
        owner = PLAYER_COLORS[owner_index] if owner_index < len(PLAYER_COLORS) else None
        counts = owned_by_player[owner] if owner else neutral
        counts[mine_type] += 1
        counts["total_mines"] += 1
        objects.append({
            "index": index,
            "owner": owner,
            "type": mine_type,
            "coords": [x, y, z],
        })

    for counts in owned_by_player.values():
        counts["mine_score"] = (
            counts["sawmills"] + counts["ore_pits"]
            + 2 * sum(counts[mine_type] for mine_type in MINE_TYPES
                      if mine_type not in {"sawmills", "ore_pits"})
        )

    logger.debug(
        "Mine table found at offset %s: total=%s, ownership=%s",
        runs[0][0], len(objects), owned_by_player,
    )
    return {
        "total": len(objects),
        "table_offset": runs[0][0],
        "owned_by_player": owned_by_player,
        "neutral": neutral,
        "objects": objects,
    }


def format_player_bitmask(bitmask):
    """Return a readable player list for an 8-bit visited-player mask."""
    if not bitmask:
        return "none"
    players = [
        color
        for color, bit in zip(PLAYER_COLORS, str(bitmask))
        if bit == '1'
    ]
    return ", ".join(players) if players else "none"


def count_new_visit_bits(previous, current):
    """Return how many player bits changed from unvisited to visited."""
    return sum(
        1
        for old_bit, new_bit in zip(str(previous), str(current))
        if old_bit == '0' and new_bit == '1'
    )


def load_savegame(file_path):
    """Load a Heroes 3 savegame file."""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Savegame file '{file_path}' not found.")
    return h3tools.Savefile(file_path)

def parse_game_info(mapdata, towns):
    """Parse mapdata['name'] and ['desc'] to extract game information, include towns."""
    game_info = {
        "map_name": "",
        "player_names": [],
        "game_date": "",
        "template": "",
        "human_players": 0,
        "computer_players": 0,
        "player_towns": {},
        "map_size": "",
        "levels": 0,
        "map_visibility_base": None,
        "map_visibility_offset": None,
        "map_visibility_section": None,
        "map_visibility_raw_map_size": None,
        "map_visibility_normalized_map_size": None,
        "map_visibility_configured_offsets": None,
        "map_visibility_metadata_file": None,
        "water": "",
        "monsters": 0,
        "expansion": "",
        "towns": [],
        "total_utopias": 0,
        "total_obelisks": 0,
    }
    
    # Parse mapdata['name'] for player names, game date, and template
    name_data = mapdata.get("name", "")
    if name_data:
        try:
            # Split on control chars, keep meaningful text
            parts = re.split(r'\x01|\x02', name_data)
            parts = [p.strip() for p in parts if p.strip() and p != '\x12']
    
            if len(parts) >= 3:
                # Last two fields are always date and template
                game_info["template"] = parts[-1]
                game_info["game_date"] = parts[-2].replace(";", ":")
                game_info["player_names"] = parts[:-2]  # Everything before is player names
            elif parts:
                game_info["player_names"] = parts
        except (AttributeError, TypeError):
            pass
    
    # Parse mapdata['desc'] for map name and other details
    desc_data = mapdata.get("desc", "")
    if desc_data:
        # Extract map name
        try:
            map_name_match = re.search(r"Template was[^,]*", desc_data)
            if map_name_match:
                game_info["map_name"] = map_name_match.group(0)
        except (AttributeError, TypeError):
            pass
        
        # Extract number of human and computer players
        game_info["human_players"] = mapdata.get("humans")
        game_info["computer_players"] = mapdata.get("computers")
        #try:
        #    human_match = re.search(r'humans (\d+)', desc_data, re.IGNORECASE)
        #    if human_match:
        #        game_info["human_players"] = int(human_match.group(1))
        #    comp_match = re.search(r'computers (\d+)', desc_data, re.IGNORECASE)
        #    if comp_match:
        #        game_info["computer_players"] = int(comp_match.group(1))
        #except (AttributeError, TypeError):
        #    pass
        
        # Extract player town choices (e.g., 'red town choice is tower')
        try:
            matches = re.findall(r"(red|blue|tan) town choice is (\w+)", desc_data, re.IGNORECASE)
            game_info["player_towns"] = {player.lower(): faction.capitalize() for player, faction in matches}
        except (AttributeError, TypeError):
            pass
        
        # Extract other details
        game_info["map_size"] = mapdata.get("size")
        game_info["levels"] = mapdata.get("levels")
        game_info["map_visibility_base"] = mapdata.get("map_visibility_base")
        game_info["map_visibility_offset"] = mapdata.get("map_visibility_offset")
        game_info["map_visibility_section"] = mapdata.get("map_visibility_section")
        game_info["map_visibility_raw_map_size"] = mapdata.get("map_visibility_raw_map_size")
        game_info["map_visibility_normalized_map_size"] = mapdata.get("map_visibility_normalized_map_size")
        game_info["map_visibility_configured_offsets"] = mapdata.get("map_visibility_configured_offsets")
        game_info["map_visibility_metadata_file"] = mapdata.get("map_visibility_metadata_file")
        game_info["water"] = mapdata.get("water")
        game_info["monsters"] = mapdata.get("monsters")
        try:
            expansion_match = re.search(r'HotA (\d+\.\d+\.\d+)', desc_data, re.IGNORECASE)
            if expansion_match:
                game_info["expansion"] = f"Horn of the Abyss {expansion_match.group(1)}"
        except (AttributeError, TypeError):
            pass
    
    # Add town data
    try:
        game_info["towns"] = towns
        #logger.debug("Parsed %d towns: %s", len(towns), [t["name"] for t in towns])
    except (AttributeError, TypeError, KeyError) as e:
        logger.warning("Failed to parse town data: %s", e)

    return game_info

def calculate_army_strength(army, attack_skill, defense_skill, unit_stats):
    """Calculate army strength: sum(AI_Value * count) * H, where H = sqrt((1 + 0.05 * A) * (1 + 0.05 * D))."""
    # Calculate hero strength (H)
    H = math.sqrt((1 + 0.05 * attack_skill) * (1 + 0.05 * defense_skill))
    
    # Sum AI Values * counts
    total_ai_value = 0
    for unit in army:
        unit_name = unit.get("name", "")
        unit_count = unit.get("count", 0)
        for unit_stat in unit_stats["units"]:
            if unit_stat["Name"] == unit_name:
                ai_value = unit_stat.get("AIValue",0)
                break
        total_ai_value += ai_value * unit_count
    
    # Army strength = total AI Value * H
    return round(total_ai_value * H, 2)

def calculate_army_hitpoints(army, unit_stats):
    total_hitpoints = 0
    for unit in army:
        unit_name = unit.get("name", "")
        unit_count = unit.get("count", "")
        for unit_stat in unit_stats["units"]:
            if unit_stat["Name"] == unit_name:
                unit_hp = unit_stat.get("HP",0)
                break
        total_hitpoints += (unit_hp * unit_count)
    return total_hitpoints

def calculate_army_levels(army, unit_stats):
    army_levels = defaultdict(int)
    for unit in army:
        unit_name = unit.get("name", "")
        unit_count = unit.get("count", "")
        for unit_stat in unit_stats["units"]:
            if unit_stat["Name"] == unit_name:
                army_levels[str(unit_stat["Level"])] += unit_count
    return army_levels

def add_army_unit_levels(army, unit_stats):
    """Return army stacks enriched with their normalized source tier labels."""
    levels_by_name = {
        unit.get("Name"): unit.get("Level")
        for unit in unit_stats.get("units", [])
    }
    return [
        {
            **unit,
            "level": levels_by_name.get(unit.get("name")),
        }
        for unit in army
    ]


def extract_hero_artifacts(hero):
    """Return a JSON-safe snapshot of a hero's worn and backpack artifacts."""
    equipment = getattr(hero, "equipment", {}) or {}
    inventory = getattr(hero, "inventory", []) or []
    artifact_slots = metadata.Store.get(
        "artifact_slots", version=getattr(hero, "version", None)
    )
    combined = [
        {
            "name": artifact,
            "primary_slot": location,
            "occupied_slots": list(artifact_slots.get(artifact, [])),
        }
        for location, artifact in equipment.items()
        if artifact and len(artifact_slots.get(artifact, [])) > 1
    ]
    return {
        "equipped": {
            slot: artifact
            for slot, artifact in equipment.items()
            if artifact
        },
        "backpack": [artifact for artifact in inventory if artifact],
        "combined": combined,
    }

def extract_game_data(
    save, ai_values, unit_stats, dragon_utopia_state, obelisk_state=None
):
    """Extract stats for all heroes and towns in the savegame."""
    heroes = []
    utopias_summary = []

    try:
        for i, hero in enumerate(save.heroes):
            try:
                # Get stats dictionary
                stats = getattr(hero, "stats", {})
                # Get spells available in spell book
                spells = getattr(hero, "spells", {})

                ARTIFACT_SPELLS = metadata.Store.get("artifact_spells", version='hota')
                #artifact_spells0 = set(y for x in hero.original.get("equipment", {}).values()
                #           for y in ARTIFACT_SPELLS.get(x, [])) if hero else set()
                artifact_spells  = set(y for x in hero.equipment.values()
                           for y in ARTIFACT_SPELLS.get(x, [])) if hero else set()
                #print(artifact_spells)
                
                # Get hero name and faction
                hero_name = getattr(hero, "name", "Unknown")
                
                # Get army, filtering out empty slots
                army = [
                    {"name": unit["name"], "count": unit["count"]}
                    for unit in getattr(hero, "army", [])
                    if unit and unit.get("name")
                ]
                army = add_army_unit_levels(army, unit_stats)
                
                # Get primary skills for army strength calculation
                attack_skill = stats.get("attack", 0)
                defense_skill = stats.get("defense", 0)
                
                # Calculate army stats
                army_strength = calculate_army_strength(army, attack_skill, defense_skill, unit_stats)
                army_hitpoints = calculate_army_hitpoints(army, unit_stats)
                army_levels = calculate_army_levels(army, unit_stats)
                
                hero_data = {
                    "name": hero_name,
                    "level": stats.get("level", 0),
                    "experience": stats.get("exp", 0),
                    "primary_skills": {
                        "attack": attack_skill,
                        "defense": defense_skill,
                        "spell_power": stats.get("power", 0),
                        "knowledge": stats.get("knowledge", 0)
                    },
                    "permanent_primary_skills": {
                        "attack": hero.basestats["attack"],
                        "defense": hero.basestats["defense"],
                        "spell_power": hero.basestats["power"],
                        "knowledge": hero.basestats["knowledge"],
                    },
                    "secondary_skills": [
                        {"name": skill.name, "level": skill.level}
                        for skill in getattr(hero, "skills", [])
                        if hasattr(skill, "name") and skill.name
                    ],
                    "owner": hero.owner,
                    "army": army,
                    "army_strength": army_strength,
                    "army_hitpoints": army_hitpoints,
                    "army_levels": army_levels,
                    "artifacts": extract_hero_artifacts(hero),
                    "spells": list(spells),
                    "artifact_spells": list(artifact_spells),
                    "has_dd": spell_known("Dimension Door", spells) or spell_known("Dimension Door", artifact_spells),
                    "has_fly": spell_known("Fly", spells) or spell_known("Fly", artifact_spells),
                    "has_tp": spell_known("Town Portal", spells) or spell_known("Town Portal", artifact_spells),
                    "coords": hero.coords
                }
                heroes.append(hero_data)
            except AttributeError as e:
                logger.warning("Failed to extract data for hero %s: %s", getattr(hero, 'name', 'Unknown'), e)
                continue
    except AttributeError:
        raise AttributeError("Savefile object does not have 'heroes' attribute. Check h3tools library compatibility.")
    
    # Parse game info from mapdata and towns
    mapdata = getattr(save, "mapdata", {})
    towns = getattr(save, "towns", [])

    #print(f"towns: {towns}")
    for town in towns:
        town['army_strength'] = calculate_army_strength(town['garrison'], 0, 0, unit_stats)
        town['army_hitpoints'] = calculate_army_hitpoints(town['garrison'], unit_stats)
        town['army_levels'] = calculate_army_levels(town['garrison'], unit_stats)

    resources = getattr(save, "player_resources")
    #logger.debug("Retrieved %d towns from save.towns: %s", len(towns), [t["name"] for t in towns])
    game_info = parse_game_info(mapdata, towns)
    obelisk_data = extract_obelisk_data(getattr(save, "raw", b""))
    if obelisk_state is not None:
        obelisk_data = reconcile_obelisk_data(obelisk_data, obelisk_state)
    game_info["total_obelisks"] = obelisk_data["total"]
    mine_data = extract_mine_data(
        getattr(save, "raw", b""),
        mapdata.get("size", 0),
        mapdata.get("levels", 1),
    )
    
    # Utopia data:
    # If dragon_utopia_state is empty - then extract info from map tiles and put into dragon_utopia_state
    # If dragon_utopia_state is not empty, extract only the tiles from map that contain dragon utopias and update dragon_utopia_state

    tracker = UtopiaTracker()

    if not dragon_utopia_state:
        logger.debug(f"Extracting Dragon Utopias from map files...")
        
        if not save.maptiles:
            logger.debug("No valid map tiles found.")
        else:
            logger.debug(f"Checking {len(save.maptiles)} tiles.")
        for idx, (offset, tile, size) in enumerate(save.maptiles):
            #logger.debug(f"Tile {idx} @ offset {offset} ({size} bytes): {tile.hex()}")
            if Utopia.is_dragon_utopia(tile):
                utopia = Utopia(idx,tile,save.mapdata['size'])
                dragon_utopia_state.append(utopia)
                logger.debug(
                    "Discovered Utopia at %s, %s: visited_bitmask=%s (%s), conquered=%s",
                    utopia.x_coord,
                    utopia.y_coord,
                    utopia.visited_bitmask,
                    format_player_bitmask(utopia.visited_bitmask),
                    utopia.conquered,
                )

        game_info['total_utopias'] = len(dragon_utopia_state)

        logger.debug(f"Utopias found: {len(dragon_utopia_state)}")

        # Run this to see Dragon Utopia details on map
        # Should go to logs
        
        for utopia in dragon_utopia_state:
            utopia_summary = utopia.get_info()
            logger.debug(f"Utopia: {utopia_summary}")
            utopias_summary.append(utopia_summary)
    else:
        current_utopia_tiles = [
            idx
            for idx, (_, tile, _) in enumerate(save.maptiles)
            if Utopia.is_dragon_utopia(tile)
        ]
        logger.debug(
            "Current save has %s Dragon Utopia tile signatures; tracking %s Utopias from previous saves.",
            len(current_utopia_tiles),
            len(dragon_utopia_state),
        )
        for index, utopia in enumerate(dragon_utopia_state):

        # Check if Utopia become conquered, if yes check the visited status (if changed from previous state). If unganched and visited by only 1 player: assign this player
        # Otherwise mark Utopia as conquered by unknown (the 9th player)
        # Logic for applying Player to Utopia if he concuered it

        #Continue from here!!!
            if utopia.offset >= len(save.maptiles):
                logger.warning(
                    "Cannot update Utopia at %s, %s: stored tile index %s is outside current maptiles length %s.",
                    utopia.x_coord,
                    utopia.y_coord,
                    utopia.offset,
                    len(save.maptiles),
                )
                continue

            tile_file_offset, current_tile, current_tile_size = save.maptiles[utopia.offset]
            if not Utopia.is_dragon_utopia(current_tile):
                if Utopia.is_hero(current_tile):
                    logger.info(
                        "Deferring Utopia at %s, %s: a hero currently occupies its map tile "
                        "(tile index=%s, file offset=%s). Its previous state will be preserved "
                        "until the Utopia is visible again.",
                        utopia.x_coord,
                        utopia.y_coord,
                        utopia.offset,
                        tile_file_offset,
                    )
                else:
                    logger.warning(
                        "Skipping Utopia at %s, %s: stored tile index %s unexpectedly points to "
                        "object type 0x%02x (file offset=%s, tile_size=%s, tile_hex=%s). "
                        "Map tile extraction may be misaligned.",
                        utopia.x_coord,
                        utopia.y_coord,
                        utopia.offset,
                        current_tile[Utopia.OBJECT_TYPE_OFFSET] if len(current_tile) > Utopia.OBJECT_TYPE_OFFSET else 0,
                        tile_file_offset,
                        current_tile_size,
                        current_tile.hex(),
                    )
                continue

            visited_this_turn = Utopia.get_visited_players(current_tile)
            conquered = Utopia.check_utopia_status(current_tile)
            logger.debug(
                "Utopia at %s, %s state: previous visited_bitmask=%s (%s), "
                "current visited_bitmask=%s (%s), previous conquered=%s, current conquered=%s, "
                "tile_index=%s, file_offset=%s, tile_hex=%s",
                utopia.x_coord,
                utopia.y_coord,
                utopia.visited_bitmask,
                format_player_bitmask(utopia.visited_bitmask),
                visited_this_turn,
                format_player_bitmask(visited_this_turn),
                utopia.conquered,
                conquered,
                utopia.offset,
                tile_file_offset,
                current_tile.hex(),
            )
            if visited_this_turn == "11111111" and visited_this_turn != utopia.visited_bitmask:
                logger.warning(
                    "Suspicious Utopia visit mask at %s, %s: previous=%s (%s), current=%s (%s), "
                    "conquered previous/current=%s/%s, tile_index=%s, file_offset=%s, tile_hex=%s",
                    utopia.x_coord,
                    utopia.y_coord,
                    utopia.visited_bitmask,
                    format_player_bitmask(utopia.visited_bitmask),
                    visited_this_turn,
                    format_player_bitmask(visited_this_turn),
                    utopia.conquered,
                    conquered,
                    utopia.offset,
                    tile_file_offset,
                    current_tile.hex(),
            )
            if conquered != utopia.conquered:
                logger.info(f"Utopia at {utopia.x_coord}, {utopia.y_coord} was looted this turn.")
                # Check who conquered utopia:
                # 1. Was there new visitor?
                if visited_this_turn != utopia.visited_bitmask:
                    new_visit_bits = count_new_visit_bits(utopia.visited_bitmask, visited_this_turn)
                    new_visitor =  find_single_new_bit(utopia.visited_bitmask, visited_this_turn)
                    if new_visitor < 8:
                        tracker.increment(new_visitor)
                        dragon_utopia_state[index].conquered = conquered
                        dragon_utopia_state[index].conqueredby = new_visitor
                        logger.info(f"{PLAYER_COLORS[new_visitor]} conquered Utopia at {utopia.x_coord}, {utopia.y_coord}")
                        dragon_utopia_state[index].visited_bitmask = visited_this_turn
                    else:
                        logger.warning(
                            "Ignoring suspicious Utopia visit mask jump at %s, %s: previous=%s (%s), "
                            "current=%s (%s), new_bits=%s, tile_index=%s, file_offset=%s, tile_hex=%s",
                            utopia.x_coord,
                            utopia.y_coord,
                            utopia.visited_bitmask,
                            format_player_bitmask(utopia.visited_bitmask),
                            visited_this_turn,
                            format_player_bitmask(visited_this_turn),
                            new_visit_bits,
                            utopia.offset,
                            tile_file_offset,
                            current_tile.hex(),
                        )
                else:
                # 2. If no new visitor, check if there is only one visitor
                    dragon_utopia_state[index].conquered = conquered
                    old_visitor = find_single_one(utopia.visited_bitmask)
                    if old_visitor < 8:
                        tracker.increment(old_visitor)
                        dragon_utopia_state[index].conqueredby = old_visitor
                        logger.info(f"{PLAYER_COLORS[old_visitor]} conquered Utopia at {utopia.x_coord}, {utopia.y_coord}")
                    else:
                        logger.info(f"There are 2 or more players that already had access to conquered Utopia, unable to determine who conquered it")
                 
    # Return both heroes and game info
    return {
        "heroes": heroes,
        "game_info": game_info,
        "resources": resources,
        "utopias": utopias_summary,
        "obelisks": obelisk_data,
        "mines": mine_data,
    }, tracker 

def find_single_one(bitmask: str) -> int | None:
    """
    Takes an 8-character string of '0' and '1'.
    If there's exactly one '1', returns its index (0-based).
    Otherwise, returns 8.
    """
    count = bitmask.count('1')
    if count == 1:
        return bitmask.index('1')
    return 8

def find_single_new_bit(previous: str, current: str) -> int | None:
    """
    Returns the index where a single bit changed from '0' to '1'.
    If more than one such change occurred, return None.

    :param previous: Original 8-bit string (e.g., '00101000')
    :param current: New 8-bit string (e.g., '10111000')
    :return: Index of the new '1' or None
    """
    diffs = [i for i in range(8) if previous[i] == '0' and current[i] == '1']
    return diffs[0] if len(diffs) == 1 else 8


def spell_known(spell, spell_source):
    return spell in spell_source

def save_to_json(data, output_file):
    """Save hero stats and game info to a JSON file."""
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
    logger.info("Hero stats, game info, and town data saved to '%s'", output_file)

def aggregate_player_data(json_data, utopia_tracker):

    players = {}
    colors = PLAYER_COLORS + ['None']

    
    visited_utopias_summary = utopia_tracker.as_dict()
    logger.debug(f"Tracker data acquired for players: {visited_utopias_summary}")
    
    # Initialize player data structure
    for color in colors:
        players[color] = {
            'heroes': [],
            'towns': [],
            'visited_utopias': 0,
            'visited_obelisks': 0,
            'resources': {},
            'mines': {**_empty_mine_counts(), 'total_mines': 0, 'mine_score': 0},
        }
    
    # Aggregate heroes by owner
    for hero in json_data['heroes']:
        owner = hero['owner'] if hero['owner'] else 'None'
        if owner in players:
            players[owner]['heroes'].append(hero)
        else:
            players['None']['heroes'].append(hero)
    
    # Aggregate towns by owner
    for town in json_data['game_info']['towns']:
        owner = town['owner']
        if owner in players:
            players[owner]['towns'].append(town)
        else:
            players['None']['towns'].append(town)
    
    # Aggregate resources and map exploration info by color
    for resource in json_data['resources']:
        color = resource['color']
        if color in players:
            players[color]['resources'] = resource['resources']
            players[color]['tiles_explored'] = resource['tiles_explored']
            players[color]['fog_of_war'] = resource['fog_of_war']
    
    # Preserve game_info header and add total towns count
    game_info = {k: v for k, v in json_data['game_info'].items() if k != 'towns'}
    game_info['total_towns'] = len(json_data['game_info']['towns'])

    # Count number of controlled towns per player
    for player in colors:
        players[player]['town_count'] = len(players[player]['towns'])
        players[player]['total_strength'] = get_total_army_strength(players[player])
        players[player]['total_hitpoints'] = get_total_army_hitpoints(players[player])
        players[player]['heroes_strength'] = get_army_heroes_strength(players[player])
        players[player]['garrison_strength'] = get_army_garrison_strength(players[player])
        #players[player]['army_levels_towns'] = get_army_levels_from_towns(players[player])

        if player != 'None':
            players[player]['visited_utopias'] = visited_utopias_summary[player]
            players[player]['visited_obelisks'] = json_data.get(
                'obelisks', {}
            ).get('visited_by_player', {}).get(player, 0)
            players[player]['mines'].update(
                json_data.get('mines', {}).get('owned_by_player', {}).get(player, {})
            )
    
    utopias = {}
    for i, utopia in enumerate(json_data['utopias']):
        utopias[i] = utopia

    return {
        'game_info': game_info,
        'players': players,
        'utopias': utopias,
        'obelisks': json_data.get('obelisks', {}),
        'mines': json_data.get('mines', {}),
                
    }

def get_total_army_hitpoints(player):
    total_army_hitpoints = 0
    total_army_hitpoints += get_army_hitpoints_heroes(player)
    total_army_hitpoints += get_army_hitpoints_garrison(player)
    return total_army_hitpoints

def get_army_hitpoints_heroes(player):
    heroes_army_hitpoints = 0
    for hero in player['heroes']:
        heroes_army_hitpoints += hero['army_hitpoints']
    return heroes_army_hitpoints

def get_army_hitpoints_garrison(player):
    garrison_army_hitpoints = 0
    for town in player['towns']:
        garrison_army_hitpoints += town['army_hitpoints']
    return garrison_army_hitpoints

#def get_army_levels_from_towns(player):
#    garrison_army_strength = 0.0
#    for town in player['towns']:
#        garrison_army_strength += town['army_strength']
#    return round(garrison_army_strength, 2)

def get_total_army_strength(player):
    total_army_strength = 0.0

    total_army_strength += get_army_heroes_strength(player)    
    total_army_strength += get_army_garrison_strength(player)

    return round(total_army_strength, 2)

def get_army_heroes_strength(player):
    heroes_army_strength = 0.0
    for hero in player['heroes']:
        heroes_army_strength += hero['army_strength']
    return round(heroes_army_strength, 2)

def get_army_garrison_strength(player):
    garrison_army_strength = 0.0
    for town in player['towns']:
        garrison_army_strength += town['army_strength']
    return round(garrison_army_strength, 2)

def setup_logger(logfile):
    logger = logging.getLogger('h3_analyzer')
    logger.setLevel(logging.DEBUG)

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_formatter = logging.Formatter('%(message)s')
    console_handler.setFormatter(console_formatter)

    # File handler
    file_handler = logging.FileHandler(logfile, mode='w')
    file_handler.setLevel(logging.DEBUG)
    file_formatter = logging.Formatter('%(asctime)s - %(message)s')
    file_handler.setFormatter(file_formatter)

    # Add handlers if not already added
    if not logger.handlers:
        logger.addHandler(console_handler)
        logger.addHandler(file_handler)

    return logger


def source_file_fingerprint(path):
    """Return the inexpensive identity used to detect rewritten save files."""
    stat = os.stat(path)
    return {
        "filename": os.path.basename(path),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def build_source_manifest(input_path, files):
    """Describe the ordered source saves and the optional game-start marker."""
    start_files = sorted(Path(input_path).glob("GAME_BEGIN.GM*"))
    start_fingerprint = (
        source_file_fingerprint(start_files[0]) if start_files else None
    )
    return {
        "version": INCREMENTAL_CACHE_VERSION,
        "source_directory": str(Path(input_path).resolve()),
        "start_file": start_fingerprint,
        "saves": [
            source_file_fingerprint(os.path.join(input_path, filename))
            for filename in files
        ],
    }


def reusable_save_count(cached_manifest, current_manifest, cached_filenames):
    """Return the unchanged cached prefix length, or zero for a full rebuild."""
    if not isinstance(cached_manifest, dict):
        return 0
    if cached_manifest.get("version") != INCREMENTAL_CACHE_VERSION:
        return 0
    if cached_manifest.get("source_directory") != current_manifest["source_directory"]:
        return 0
    if cached_manifest.get("start_file") != current_manifest["start_file"]:
        return 0

    cached_saves = cached_manifest.get("saves")
    current_saves = current_manifest["saves"]
    if not isinstance(cached_saves, list) or not cached_saves:
        return 0
    if len(cached_saves) > len(current_saves):
        return 0
    if cached_saves != current_saves[:len(cached_saves)]:
        return 0
    if cached_filenames != [entry["filename"] for entry in cached_saves]:
        return 0
    return len(cached_saves)


def load_json_if_present(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None


def restore_utopia_counts(utopia_tracker, cached_counts):
    """Restore cumulative Utopia counts from incremental state."""
    for player in utopia_tracker.player_names:
        utopia_tracker.counts[player] = int(
            cached_counts.get(player, 0) or 0
        )


def serialize_utopia_state(dragon_utopia_state):
    """Serialize the cross-turn state needed for the next appended save."""
    return [
        {
            "offset": utopia.offset,
            "underground": utopia.underground,
            "x_coord": utopia.x_coord,
            "y_coord": utopia.y_coord,
            "visited_bitmask": utopia.visited_bitmask,
            "conquered": utopia.conquered,
            "conqueredby": utopia.conqueredby,
        }
        for utopia in dragon_utopia_state
    ]


def restore_utopia_state(serialized_state):
    """Recreate Utopia state without reparsing any historical save."""
    restored = []
    for item in serialized_state:
        utopia = Utopia.__new__(Utopia)
        utopia.offset = item["offset"]
        utopia.underground = item["underground"]
        utopia.x_coord = item["x_coord"]
        utopia.y_coord = item["y_coord"]
        utopia.visited_bitmask = item["visited_bitmask"]
        utopia.conquered = item["conquered"]
        utopia.conqueredby = item.get("conqueredby")
        restored.append(utopia)
    return restored

def main():

    # Build default filename prefix with current date
    date_prefix = datetime.now().strftime("%d-%m-%Y")
    default_output = f"{date_prefix}_game_stat"

    parser = argparse.ArgumentParser(
        description="Extract hero stats, game info, and town data from Heroes 3 savegame(s) to JSON."
    )
    parser.add_argument(
        "input",
        help="Path to a Heroes 3 savegame file or a directory containing savegame files"
    )
    parser.add_argument(
        "--output", "-o",
        default=default_output,
        help=f"Output file prefix or directory (default: {default_output})"
    )
    args = parser.parse_args()

    args.output = os.path.join('processed_games', args.output)

    # Configure logging

    logger = setup_logger('h3_analyzer.log')
    #logging.basicConfig(level=logging.DEBUG, format="%(levelname)s: %(message)s")
    #logger = logging.getLogger(__name__)

    utopia_tracker = UtopiaTracker()
    obelisk_state = {}

    try:
        # Load AI unit values
        try:
            with open(Path(__file__).resolve().parent / "creature_ai_values.json", "r") as f:
                ai_values = json.load(f)
            with open(Path(__file__).resolve().parent / "unit_stats.json", "r") as f:
                unit_stats = json.load(f)
                
        except FileNotFoundError:
            logger.error("creature_ai_values.json not found in current directory")
            sys.exit(1)
        except json.JSONDecodeError:
            logger.error("creature_ai_values.json is not a valid JSON file")
            sys.exit(1)

        input_path = args.input
        dragon_utopia_state = []

        if os.path.isfile(input_path):
            # Single file mode
            logger.info(f"Processing single savegame: {input_path}")
            raw_data, player_data = process_file(
                input_path,
                ai_values,
                unit_stats,
                dragon_utopia_state,
                args.output,
                utopia_tracker,
                obelisk_state=obelisk_state,
            )

            # Save raw data
            save_to_json(raw_data, args.output)
            logger.info(f"Raw data saved to {args.output}")

            # Save player aggregated data
            player_output = args.output.replace(".json", "_player.json")
            save_to_json(player_data, player_output)
            logger.info(f"Aggregated player data saved to {player_output}")

        elif os.path.isdir(input_path):
            # Batch processing mode
            logger.info(f"Processing savegame directory: {input_path}")
            pattern = re.compile(r"^\d{3}\.GM\d$", re.IGNORECASE)

            files = sorted([
                f for f in os.listdir(input_path)
                if pattern.match(f)
            ])

            if not files:
                logger.error("No valid savegame files found in the directory.")
                sys.exit(1)

            os.makedirs(args.output, exist_ok=True)

            all_raw_data = []
            all_player_data = []
            combined_output = os.path.join(args.output, "combined_data.json")
            combined_player_output = os.path.join(args.output, "combined_player_data.json")
            cache_output = os.path.join(args.output, INCREMENTAL_CACHE_FILENAME)
            current_manifest = build_source_manifest(input_path, files)
            cached_manifest = load_json_if_present(cache_output)
            cached_raw_data = load_json_if_present(combined_output)
            cached_player_data = load_json_if_present(combined_player_output)

            reusable_count = 0
            cache_has_runtime_state = (
                isinstance(cached_manifest, dict)
                and isinstance(cached_manifest.get("utopia_state"), list)
                and isinstance(cached_manifest.get("utopia_counts"), dict)
                and isinstance(cached_manifest.get("obelisk_state"), dict)
            )
            if (
                cache_has_runtime_state
                and isinstance(cached_raw_data, list)
                and isinstance(cached_player_data, list)
            ):
                cached_filenames = [
                    entry.get("filename") for entry in cached_player_data
                ]
                if (
                    len(cached_raw_data) == len(cached_player_data)
                    and [entry.get("filename") for entry in cached_raw_data]
                    == cached_filenames
                ):
                    reusable_count = reusable_save_count(
                        cached_manifest, current_manifest, cached_filenames
                    )

            if reusable_count:
                all_raw_data = cached_raw_data
                all_player_data = cached_player_data
                restore_utopia_counts(
                    utopia_tracker, cached_manifest["utopia_counts"]
                )
                dragon_utopia_state.extend(
                    restore_utopia_state(cached_manifest["utopia_state"])
                )
                obelisk_state.update(cached_manifest["obelisk_state"])
                last_save_ctime = os.path.getctime(
                    os.path.join(input_path, files[reusable_count - 1])
                )
                previous_known_turn_time = all_player_data[-1].get("savetime", 60)
                logger.info(
                    "Reusing %s unchanged save(s); %s new save(s) need processing.",
                    reusable_count,
                    len(files) - reusable_count,
                )

            else:
                if cached_manifest:
                    logger.info(
                        "Save history changed or cache is incompatible; rebuilding all saves."
                    )
                start_file = list(Path(input_path).glob("GAME_BEGIN.GM*"))
                if start_file:
                    last_save_ctime = os.path.getctime(start_file[0])
                else:
                    fallback = list(Path(input_path).glob("111.GM*"))
                    if fallback:
                        last_save_ctime = os.path.getctime(fallback[0]) - 180
                    else:
                        raise FileNotFoundError("Neither GAME_BEGIN.GM* nor 111.GM* found in input_path")
                previous_known_turn_time = 60

            processing_failed = False
            files_to_process = files[reusable_count:]
            for filename in tqdm(files_to_process, desc="Processing saves"):
                filepath = os.path.join(input_path, filename)
                try:
                    raw_data, player_data = process_file(
                        filepath,
                        ai_values,
                        unit_stats,
                        dragon_utopia_state,
                        os.path.join(args.output, filename + ".json"),
                        utopia_tracker,
                        save_individual=False,
                        obelisk_state=obelisk_state,
                    )

                    # Get file creation timestamp 
                    ctime = os.path.getctime(filepath)
                    #created = datetime.datetime.fromtimestamp(ctime)

                    raw_data["filename"] = filename
                    player_data["filename"] = filename
                    turn_time = ctime - last_save_ctime
                    if turn_time > 7200 or turn_time < 0:
                        turn_time = previous_known_turn_time
                    player_data["savetime"] = turn_time
                    last_save_ctime = ctime
                    previous_known_turn_time = turn_time

                    all_raw_data.append(raw_data)
                    all_player_data.append(player_data)

                except Exception as e:
                    logger.error(f"Failed to process {filename}: {e}")
                    processing_failed = True
                    break

            if processing_failed:
                if reusable_count:
                    logger.error(
                        "Incremental update failed; the previous combined data was preserved."
                    )
                    sys.exit(1)
                logger.warning(
                    "The partial full-rebuild output will not be cached for incremental reuse."
                )

            save_to_json(all_raw_data, combined_output)
            logger.info(f"Combined raw data saved to {combined_output}")

            save_to_json(all_player_data, combined_player_output)
            logger.info(f"Combined player data saved to {combined_player_output}")

            if not processing_failed:
                current_manifest["utopia_state"] = serialize_utopia_state(
                    dragon_utopia_state
                )
                current_manifest["utopia_counts"] = utopia_tracker.as_dict()
                current_manifest["obelisk_state"] = obelisk_state
                save_to_json(current_manifest, cache_output)
                logger.info(
                    "Incremental cache saved; future appended turns will skip old saves."
                )

        else:
            logger.error("Input path is neither a file nor a directory.")
            sys.exit(1)

    except Exception as e:
        logger.error("Unhandled error: %s", str(e))
        sys.exit(1)


def process_file(
    filepath,
    ai_values,
    unit_stats,
    dragon_utopia_state,
    output_file,
    utopia_tracker,
    save_individual=True,
    obelisk_state=None,
):
    logger.debug(f"Loading save: {filepath}")
    save = load_savegame(filepath)
    logger.debug(f"Extracting game data...")
    raw_data, tracker_update = extract_game_data(
        save,
        ai_values,
        unit_stats,
        dragon_utopia_state,
        obelisk_state=obelisk_state,
    )
    utopia_tracker.merge(tracker_update)
    player_data = aggregate_player_data(raw_data, utopia_tracker)

    if save_individual:
        # Save raw data
        save_to_json(raw_data, output_file)
        #logging.info(f"Data saved to {output_file}")

        # Save player aggregated data
        player_output = output_file.replace(".json", "_player.json")
        save_to_json(player_data, player_output)
        #logging.info(f"Aggregated player data saved to {player_output}")

    return raw_data, player_data


def save_to_json(data, filename):
    with open(filename, "w") as f:
        json.dump(data, f, indent=2)

if __name__ == "__main__":
    main()
