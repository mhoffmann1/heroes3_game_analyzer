"""Standalone Map Helper for an already processed Heroes III game."""

import argparse
import hashlib
import json
import logging
import threading
from pathlib import Path

import dash
import pandas as pd
from dash import html

from map_helper import register_map_helper
from game_graphics import active_map_artifacts, active_map_creatures, load_terrain_renderer
from h3tools.metadata import Savefile
from hero_visits import visited_object_sites


logger = logging.getLogger(__name__)


def day_from_save_name(filename):
    name = Path(filename).name.upper()
    if len(name) != 7 or name[3:6] != ".GM" or name[6] not in "12345678":
        return None
    date = name[:3]
    if not date.isdigit():
        return None
    month, week, day = map(int, date)
    if month < 1 or not 1 <= week <= 4 or not 1 <= day <= 7:
        return None
    return (month - 1) * 28 + (week - 1) * 7 + day


def load_latest_players(directory):
    """Read only the rows needed for the standalone map view."""
    source = Path(directory) / "combined_player_data.json"
    with source.open(encoding="utf-8") as handle:
        entries = json.load(handle)
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"No processed saves in {source}")
    game_info = next((entry.get("game_info") for entry in entries
                      if isinstance(entry, dict) and entry.get("game_info")), None)
    if not game_info or not game_info.get("map_size"):
        raise ValueError(f"Map dimensions are missing from {source}")
    rows = {}
    for entry in entries:
        day = day_from_save_name(entry.get("filename", ""))
        if day is None:
            continue
        for color, player in entry.get("players", {}).items():
            row = {"day": day, "player_color": color.capitalize(),
                   "fog_of_war": player.get("fog_of_war", ""),
                   "hero_summary": [hero.get("name") for hero in player.get("heroes") or []
                                    if isinstance(hero, dict) and hero.get("name")],
                   "hero_details": [hero for hero in player.get("heroes") or []
                                    if isinstance(hero, dict) and hero.get("name")],
                   "obelisk_data": entry.get("obelisks"),
                   "town_summary": [
                       {"town_name": town.get("name"), "coords": town.get("coords")}
                       for town in player.get("towns") or []
                   ]}
            previous = rows.get(color)
            if previous is None or day >= previous["day"]:
                rows[color] = row
    if not rows:
        raise ValueError(f"No player exploration data in {source}")
    return pd.DataFrame(rows.values()), game_info


class ProcessedGameData:
    """Reload complete processed snapshots when their source file changes."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.source = self.directory / "combined_player_data.json"
        self.lock = threading.Lock()
        before = self._signature()
        self.players, self.game_info = load_latest_players(self.directory)
        self.signature = self._signature()
        if before != self.signature:
            raise ValueError("Processed data changed during startup; please try again")
        self.revision = 0

    def _signature(self):
        stat = self.source.stat()
        return stat.st_mtime_ns, stat.st_size

    def get(self):
        with self.lock:
            try:
                signature = self._signature()
                if signature != self.signature:
                    players, game_info = load_latest_players(self.directory)
                    if self._signature() != signature:
                        raise ValueError("Processed data changed during reload")
                    if (int(game_info["map_size"]) != int(self.game_info["map_size"])
                            or int(game_info.get("levels") or 1) != int(self.game_info.get("levels") or 1)):
                        raise ValueError("Processed map dimensions changed; restart the Map Helper")
                    self.players = players
                    self.signature = signature
                    self.revision += 1
            except (OSError, ValueError, TypeError, KeyError) as exc:
                # A processor may be halfway through writing the JSON. Keep
                # the last complete snapshot and retry on the next poll.
                logger.warning("Map data refresh deferred: %s", exc)
            return self.players, self.revision


def create_app(directory, *, player, game_dir=None, graphics=True):
    directory = Path(directory).resolve()
    data = ProcessedGameData(directory)
    players, game_info = data.players, data.game_info
    renderer = None
    graphics_info = "Terrain graphics disabled."
    if graphics:
        renderer, source = load_terrain_renderer(directory, int(game_info["map_size"]),
                                                 int(game_info.get("levels") or 1), game_dir)
        graphics_info = (f"Terrain graphics: {Path(source).name}" if renderer else
                         f"Exploration grid: {source}")

    image_cache = {}
    cache_lock = threading.Lock()
    object_cache = {"signature": None, "creatures": getattr(renderer, "creatures", []),
                    "artifacts": getattr(renderer, "artifacts", [])}
    object_lock = threading.Lock()
    visit_cache = {"signature": None, "players": None}
    visit_lock = threading.Lock()

    def hero_visit_provider():
        if renderer is None:
            return None
        if not (directory / ".incremental_state.json").is_file():
            return None
        with visit_lock:
            try:
                state = json.loads((directory / ".incremental_state.json").read_text(encoding="utf-8"))
                save_path = Path(state["source_directory"]) / state["saves"][-1]["filename"]
                stat = save_path.stat()
                signature = (str(save_path), stat.st_mtime_ns, stat.st_size)
                if signature != visit_cache["signature"]:
                    save = Savefile(str(save_path), parse_heroes=False)
                    if (int(save.mapdata["size"]) != int(game_info["map_size"])
                            or int(save.mapdata["levels"]) != int(game_info.get("levels") or 1)):
                        raise ValueError("Visit save map dimensions do not match")
                    save.populate_heroes()
                    players = {}
                    for hero in save.heroes:
                        if hero.owner in save.owner_colors.values():
                            players.setdefault(hero.owner, {})[hero.name] = visited_object_sites(
                                hero.bytes, renderer.bonuses)
                    visit_cache.update(signature=signature, players=players)
            except (OSError, EOFError, ValueError, KeyError, IndexError, TypeError) as exc:
                logger.warning("Hero visit refresh deferred: %s", exc)
                return None
            return visit_cache["players"]

    def refresh_map_objects():
        if renderer is None or not (directory / ".incremental_state.json").is_file():
            return
        with object_lock:
            try:
                state = json.loads((directory / ".incremental_state.json").read_text(encoding="utf-8"))
                save_path = Path(state["source_directory"]) / state["saves"][-1]["filename"]
                stat = save_path.stat()
                signature = (str(save_path), stat.st_mtime_ns, stat.st_size)
                if signature != object_cache["signature"]:
                    save = Savefile(str(save_path), parse_heroes=False)
                    if (int(save.mapdata["size"]) != int(game_info["map_size"])
                            or int(save.mapdata["levels"]) != int(game_info.get("levels") or 1)):
                        raise ValueError("Map object save dimensions do not match")
                    tiles = [tile for _offset, tile, _length in save.maptiles]
                    size = int(game_info["map_size"])
                    levels = int(game_info.get("levels") or 1)
                    shift = getattr(renderer, "creature_tile_shift", 0)
                    creatures = active_map_creatures(
                        tiles, getattr(renderer, "creature_templates", []), shift, size, levels)
                    artifacts = active_map_artifacts(
                        tiles, getattr(renderer, "artifact_templates", []), shift, size, levels)
                    object_cache.update(signature=signature, creatures=creatures,
                                        artifacts=artifacts)
            except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
                logger.warning("Map object markers refresh deferred: %s", exc)

    def creature_provider():
        refresh_map_objects()
        return object_cache["creatures"]

    def artifact_provider():
        refresh_map_objects()
        return object_cache["artifacts"]

    def graphics_provider(mask, level, player):
        if renderer is None:
            return None
        key = (level, hashlib.blake2b(mask[level].tobytes(), digest_size=16).digest())
        with cache_lock:
            if key not in image_cache:
                image_cache[key] = renderer.render_data_url(mask, level)
                if len(image_cache) > 4:
                    image_cache.pop(next(iter(image_cache)))
            return image_cache[key]

    app = dash.Dash(__name__, title="Heroes III Map Helper")
    app.layout = html.Div([
        html.Div([
            html.H1("Heroes III Map Helper", style={"marginBottom": "4px"}),
            html.Div(directory.name, style={"opacity": 0.8}),
            html.Div(graphics_info, style={"opacity": 0.8, "fontSize": "14px", "marginTop": "5px"}),
        ], style={"padding": "8px 18px", "background": "#342b21", "color": "#f6e9c9"}),
        html.Main(register_map_helper(app, players, game_info, directory,
                                      graphics_provider=graphics_provider,
                                      transport_provider=(lambda: renderer.transports) if renderer else None,
                                      bonus_provider=(lambda: renderer.bonuses) if renderer else None,
                                      artifact_provider=artifact_provider if renderer else None,
                                      artifact_icon_provider=(lambda pin: renderer.artifact_icon_data_url(
                                          {"artifact_id": pin.get("artifact_id"),
                                           "name": pin.get("sprite_name")}))
                                      if renderer and hasattr(renderer, "artifact_icon_data_url") else None,
                                      utopia_provider=(lambda: renderer.utopias) if renderer else None,
                                      obelisk_provider=(lambda: getattr(renderer, "obelisks", [])) if renderer else None,
                                      creature_provider=creature_provider if renderer else None,
                                      hero_visit_provider=hero_visit_provider,
                                      default_player=player, data_provider=data.get,
                                      refresh_interval_ms=5000, lock_player=True),
                  style={"width": "100%", "boxSizing": "border-box", "margin": "0 auto",
                         "padding": "8px 18px"}),
    ], style={"minHeight": "100vh", "background": "#e9e0cd", "color": "#30271d"})
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_dir", help="Processed game directory containing combined_player_data.json")
    parser.add_argument("--port", type=int, default=8051, help="Port (default: 8051)")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--game-dir", help="Heroes III installation directory containing Data/H3sprite.lod")
    parser.add_argument("--player", required=True,
                        help="Player shown throughout this session, for example Blue (case-insensitive)")
    parser.add_argument("--no-graphics", action="store_true", help="Use the exploration grid only")
    args = parser.parse_args()
    try:
        app = create_app(args.input_dir, game_dir=args.game_dir,
                         graphics=not args.no_graphics, player=args.player)
    except ValueError as exc:
        parser.error(str(exc))
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()
