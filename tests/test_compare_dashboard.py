import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from compare_dashboard import (
    achievement_rows, comparison_fog_figure, create_app, fog_mask_for_day,
    hero_options_for_day, hex_color_argument, latest_rows, load_selected_game,
    metric_figure, selected_achievement_awards,
    spell_figure, spell_unlock_days,
)


class CompareDashboardTests(unittest.TestCase):
    def test_selected_player_is_isolated_from_other_players(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory)
            snapshots = [
                {"filename": "111.GM1", "savetime": 1,
                 "game_info": {"map_size": 36}, "utopias": {},
                 "players": {
                     "Red": {"resources": {"gold": 100}, "heroes": [], "towns": []},
                     "Blue": {"resources": {"gold": 999}, "heroes": [], "towns": []},
                 }},
                {"filename": "112.GM1", "savetime": 2,
                 "game_info": {"map_size": 36}, "utopias": {},
                 "players": {
                     "Red": {"resources": {"gold": 200}, "heroes": [], "towns": []},
                     "Blue": {"resources": {"gold": 888}, "heroes": [], "towns": []},
                 }},
            ]
            (path / "combined_player_data.json").write_text(json.dumps(snapshots))
            players, heroes, game_info, awards = load_selected_game(path, "Red")
            self.assertEqual([100, 200], players["gold"].tolist())
            self.assertEqual(["111.GM1", "112.GM1"], players["source_save"].tolist())
            self.assertTrue(heroes.empty)
            self.assertEqual(36, game_info["map_size"])
            self.assertIsInstance(awards, list)
            with self.assertRaisesRegex(ValueError, "not present"):
                load_selected_game(path, "Green")

    def test_latest_rows_uses_snapshot_when_day_is_shared(self):
        frame = pd.DataFrame([
            {"day": 2, "snapshot_index": 1, "gold": 100},
            {"day": 2, "snapshot_index": 2, "gold": 200},
        ])
        self.assertEqual([200], latest_rows(frame)["gold"].tolist())

    def test_comparison_names_identify_games_even_for_same_player_color(self):
        games = [
            {"label": "First · Red", "game_info": {"total_towns": 16},
             "players": pd.DataFrame([
                {"day": 1, "total_army_strength": 100, "gold": 10,
                 "town_count": 10, "total_mines": 0}]), "heroes": pd.DataFrame()},
            {"label": "Second · Red", "game_info": {"total_towns": 16},
             "players": pd.DataFrame([
                {"day": 1, "total_army_strength": 200, "gold": 20,
                 "town_count": 10, "total_mines": 1}]), "heroes": pd.DataFrame()},
        ]
        figure = metric_figure(games, "total_army_strength")
        self.assertEqual(["First · Red", "Second · Red"],
                         [trace.name for trace in figure.data])
        self.assertEqual([100, 200], [trace.y[0] for trace in figure.data])
        towns = metric_figure(games, "town_count")
        self.assertEqual([10, 10], [trace.y[0] for trace in towns.data])
        self.assertEqual([-0.5, 16.5], list(towns.layout.yaxis.range))
        self.assertNotEqual("dash", towns.data[1].line.dash)
        self.assertIn("of 16", towns.data[0].hovertemplate)
        app = create_app(games)
        self.assertIsNotNone(app.layout)

    def test_spell_unlock_days_and_solid_availability_lines(self):
        games = [
            {"label": "First", "players": pd.DataFrame({"day": [1, 2, 3]}),
             "heroes": pd.DataFrame([
                 {"day": 1, "has_tp": False, "has_dd": False, "has_fly": False},
                 {"day": 2, "has_tp": True, "has_dd": False, "has_fly": False},
             ])},
            {"label": "Second", "players": pd.DataFrame({"day": [1, 2, 3]}),
             "heroes": pd.DataFrame([
                 {"day": 3, "has_tp": True, "has_dd": True, "has_fly": False},
             ])},
        ]
        self.assertEqual(2, spell_unlock_days(games[0]["heroes"])["has_tp"])
        self.assertIsNone(spell_unlock_days(games[0]["heroes"])["has_fly"])
        figure = spell_figure(games, "has_tp")
        self.assertEqual([0, 1, 1], list(figure.data[0].y))
        self.assertEqual([0, 0, 1], list(figure.data[1].y))
        self.assertTrue(all(trace.line.dash != "dash" for trace in figure.data))

    def test_shared_fog_map_keeps_runs_independent_and_shows_overlap(self):
        games = [
            {"label": "First", "game_info": {"map_size": 2, "levels": 1},
             "players": pd.DataFrame([
                 {"day": 1, "fog_of_war": "1000"},
                 {"day": 3, "fog_of_war": "1100"},
             ])},
            {"label": "Second", "players": pd.DataFrame([
                {"day": 2, "fog_of_war": "0100"},
                {"day": 3, "fog_of_war": "0110"},
            ])},
        ]
        self.assertEqual(2, int(fog_mask_for_day(games[0], 2, 2, 1).sum() +
                                fog_mask_for_day(games[1], 2, 2, 1).sum()))
        figure = comparison_fog_figure(games, 3)
        self.assertEqual(3, len(figure.data))
        self.assertEqual([1, 1, 1],
                         [int(pd.notna(trace.z).sum()) for trace in figure.data])
        self.assertIn("Both: First and Second", figure.data[2].hovertemplate)
        self.assertIn("Both: 1", figure.layout.title.text)
        self.assertEqual(0.36, figure.data[0].opacity)

    def test_selected_colors_apply_to_both_graphs_and_map(self):
        games = [
            {"label": "First", "color": "#2f7d3b",
             "game_info": {"map_size": 2, "levels": 1},
             "players": pd.DataFrame([{"day": 1, "gold": 10,
                                       "fog_of_war": "1000"}]),
             "heroes": pd.DataFrame([{"day": 1, "has_tp": True}])},
            {"label": "Second", "color": "#6f3b88",
             "players": pd.DataFrame([{"day": 1, "gold": 20,
                                       "fog_of_war": "0100"}]),
             "heroes": pd.DataFrame([{"day": 1, "has_tp": False}])},
        ]
        self.assertEqual(["#2f7d3b", "#6f3b88"],
                         [trace.line.color for trace in metric_figure(games, "gold").data])
        self.assertEqual(["#2f7d3b", "#6f3b88"],
                         [trace.line.color for trace in spell_figure(games, "has_tp").data])
        self.assertEqual(["#2f7d3b", "#6f3b88", "#4f5c62"],
                         [trace.colorscale[0][1] for trace in comparison_fog_figure(games, 1).data])
        self.assertEqual("#2f7d3b", hex_color_argument("#2f7d3b"))

    def test_selected_hero_tracks_stay_with_their_own_game(self):
        games = []
        for label, player, y in (("First", "Red", 0), ("Second", "Blue", 1)):
            games.append({
                "label": label, "player": player, "color": "#9f1d20" if y == 0 else "#244d9b",
                "game_info": {"map_size": 3, "levels": 1},
                "players": pd.DataFrame([
                    {"day": day, "snapshot_index": day, "fog_of_war": "111111111"}
                    for day in (1, 2, 3)
                ]),
                "heroes": pd.DataFrame([
                    {"day": day, "snapshot_index": day, "player_color": player,
                     "hero_name": "Gelu", "coords": [day - 1, y, "Surface"],
                     "attack": day, "defense": 1, "power": 1, "knowledge": 1,
                     "army": [{"name": "Pikeman", "count": day}]}
                    for day in (1, 2, 3)
                ]),
            })
        self.assertEqual([{"label": "Gelu · First", "value": "Gelu"}],
                         hero_options_for_day(games[0], 2))
        figure = comparison_fog_figure(games, 3, selected_heroes=(["Gelu"], ["Gelu"]))
        tracks = [trace for trace in figure.data if getattr(trace, "mode", None) == "lines+markers"]
        self.assertEqual(["First · Gelu", "Second · Gelu"], [trace.name for trace in tracks])
        self.assertEqual([4, 12, 20], list(tracks[0].x))
        self.assertEqual([4, 12, 20], list(tracks[1].x))
        self.assertEqual([4, 4, 4], list(tracks[0].y))
        self.assertEqual([12, 12, 12], list(tracks[1].y))
        self.assertIn("Pikeman: 3", tracks[0].text[-1])
        self.assertIn("Second", tracks[1].text[-1])
        self.assertEqual("#9f1d20", tracks[0].line.color)
        self.assertEqual("#244d9b", tracks[1].line.color)
        current = [trace for trace in figure.data
                   if getattr(trace, "mode", None) == "markers+text"]
        self.assertEqual(["First · Gelu current", "Second · Gelu current"],
                         [trace.name for trace in current])
        self.assertEqual([20], list(current[0].x))
        self.assertEqual([4], list(current[0].y))
        self.assertEqual(18, current[0].marker.size)
        self.assertEqual("#9f1d20", current[0].marker.color)

        for view, expected in (("game1", "First"), ("game2", "Second")):
            filtered = comparison_fog_figure(
                games, 3, selected_heroes=(["Gelu"], ["Gelu"]),
                movement_view=view)
            self.assertEqual(3, sum(trace.type == "heatmap" for trace in filtered.data))
            self.assertEqual(
                [f"{expected} · Gelu"],
                [trace.name for trace in filtered.data
                 if getattr(trace, "mode", None) == "lines+markers"],
            )
            self.assertEqual(
                [f"{expected} · Gelu current"],
                [trace.name for trace in filtered.data
                 if getattr(trace, "mode", None) == "markers+text"],
            )

    def test_same_tile_current_positions_remain_visible_for_both_games(self):
        games = []
        for label, player, hero, x in (
            ("First", "Red", "Creyle", 0),
            ("Second", "Blue", "Solmyr", 2),
        ):
            games.append({
                "label": label, "player": player,
                "game_info": {"map_size": 3, "levels": 1},
                "players": pd.DataFrame([
                    {"day": day, "snapshot_index": day, "fog_of_war": "111111111"}
                    for day in (1, 2)
                ]),
                "heroes": pd.DataFrame([
                    {"day": 1, "snapshot_index": 1, "player_color": player,
                     "hero_name": hero, "coords": [x, 0, "Surface"]},
                    {"day": 2, "snapshot_index": 2, "player_color": player,
                     "hero_name": hero, "coords": [1, 0, "Surface"]},
                ]),
            })
        figure = comparison_fog_figure(
            games, 2, selected_heroes=(["Creyle"], ["Solmyr"]))
        routes = [trace for trace in figure.data
                  if getattr(trace, "mode", None) == "lines+markers"]
        self.assertEqual(["First · Creyle", "Second · Solmyr"],
                         [trace.name for trace in routes])
        self.assertEqual([4, 12], list(routes[0].x))
        self.assertEqual([20, 12], list(routes[1].x))
        current = [trace for trace in figure.data
                   if getattr(trace, "mode", None) == "markers+text"]
        self.assertEqual([6, 18], [trace.x[0] for trace in current])
        self.assertEqual([4, 4], [trace.y[0] for trace in current])

    def test_multiple_heroes_share_their_players_color(self):
        first = {
            "label": "First", "player": "Red", "color": "#2f7d3b",
            "game_info": {"map_size": 2, "levels": 1},
            "players": pd.DataFrame([
                {"day": 1, "fog_of_war": "1111"},
                {"day": 2, "fog_of_war": "1111"},
            ]),
            "heroes": pd.DataFrame([
                {"day": day, "player_color": "Red", "hero_name": name,
                 "coords": [day - 1, y, "Surface"]}
                for name, y in (("Gelu", 0), ("Sandro", 1))
                for day in (1, 2)
            ]),
        }
        second = {
            "label": "Second", "player": "Blue", "color": "#6f3b88",
            "players": pd.DataFrame([{"day": 2, "fog_of_war": "0000"}]),
            "heroes": pd.DataFrame(),
        }
        figure = comparison_fog_figure(
            [first, second], 2, selected_heroes=(["Gelu", "Sandro"], []))
        tracks = [trace for trace in figure.data
                  if getattr(trace, "mode", None) == "lines+markers"]
        self.assertEqual({"Gelu", "Sandro"},
                         {trace.name.rsplit(" · ", 1)[-1] for trace in tracks})
        self.assertEqual({"#2f7d3b"}, {trace.line.color for trace in tracks})
        current = [trace for trace in figure.data
                   if getattr(trace, "mode", None) == "markers+text"]
        self.assertEqual(2, len(current))
        self.assertEqual({"#2f7d3b"}, {trace.marker.color for trace in current})

    def test_hero_picker_uses_latest_save_for_selected_day(self):
        game = {
            "players": pd.DataFrame([
                {"day": 2, "snapshot_index": 1},
                {"day": 2, "snapshot_index": 2},
                {"day": 3, "snapshot_index": 3},
            ]),
            "heroes": pd.DataFrame([
                {"day": 2, "snapshot_index": 1, "hero_name": "Old"},
                {"day": 2, "snapshot_index": 2, "hero_name": "New"},
                {"day": 3, "snapshot_index": 3, "hero_name": "Later"},
            ]),
        }
        self.assertEqual(["New"], [option["value"]
                                   for option in hero_options_for_day(game, 2)])
        self.assertEqual(["Later"], [option["value"]
                                     for option in hero_options_for_day(game, 3)])

    def test_relative_achievements_use_opponents_from_own_game(self):
        players = pd.DataFrame([
            {"day": 5, "player_color": "Red", "total_army_strength": 200_000,
             "gold": 0},
            {"day": 5, "player_color": "Blue", "total_army_strength": 100_000,
             "gold": 20_000},
        ])
        heroes = pd.DataFrame(columns=["day", "player_color", "hero_name"])
        awards = selected_achievement_awards(players, heroes, {}, "Red")
        self.assertIn("Poor but Dangerous", {award["key"] for award in awards})
        self.assertTrue(all(award["player"] == "Red" for award in awards))

    def test_same_achievement_can_be_earned_in_both_games(self):
        award = {"key": "First Expansion", "player": "Red", "day": 7, "points": 1}
        games = [
            {"game_info": {}, "awards": [award]},
            {"game_info": {}, "awards": [{**award, "player": "Blue", "day": 9}]},
        ]
        row = next(row for row in achievement_rows(games)
                   if row.children[0].children == "First Expansion")
        self.assertIn("Day 7", row.children[1].children)
        self.assertIn("Day 9", row.children[2].children)


if __name__ == "__main__":
    unittest.main()
