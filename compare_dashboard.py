"""Dashboard comparing one selected player from each processed game."""

from __future__ import annotations

import argparse
import uuid
from html import escape
from pathlib import Path

import dash
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dash import State, dcc, html
from dash.dependencies import Input, Output

from comparison_colors import DEFAULT_COLORS, valid_hex_color
from dashboard import (
    PLAYER_ORDER, build_achievement_awards, configure_homm3_plotly_theme,
    get_achievement_definitions, load_combined_data, metric_label, parse_data,
)
from fog_of_war import (
    OVERVIEW_TILE_SIZE, _hero_hover_text, _hero_position, _hero_track_traces,
)
from game_graphics import load_terrain_renderer


METRICS = (
    "total_army_strength", "total_army_cost_gold", "total_army_hitpoints",
    "gold", "wood", "ore", "mercury", "sulfur", "crystal", "gems",
    "town_count", "total_mines", "tiles_explored", "visited_utopias",
    "visited_obelisks",
)
SPELLS = {"has_tp": "Town Portal", "has_dd": "Dimension Door", "has_fly": "Fly"}


def game_color(game: dict, index: int) -> str:
    return game.get("color", DEFAULT_COLORS[index])


def mixed_color(first: str, second: str) -> str:
    """Use one stable color for tiles explored in both independent games."""
    channels = [round((int(first[i:i + 2], 16) + int(second[i:i + 2], 16)) / 2)
                for i in (1, 3, 5)]
    return "#" + "".join(f"{channel:02x}" for channel in channels)


def hex_color_argument(value: str) -> str:
    if not valid_hex_color(value):
        raise argparse.ArgumentTypeError("Color must be a six-digit hex value, such as #9f1d20")
    return value


def map_town_total(games: list[dict]) -> int | None:
    """Use the first game's map as the shared comparison context."""
    try:
        value = int(games[0].get("game_info", {}).get("total_towns"))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def selected_achievement_awards(
    players: pd.DataFrame, heroes: pd.DataFrame, game_info: dict, player: str
) -> list[dict]:
    """Award achievements using every opponent in this game before filtering."""
    if heroes.empty and "player_color" not in heroes:
        heroes = pd.DataFrame(columns=["day", "player_color", "hero_name"])
    return [award for award in build_achievement_awards(players, heroes, game_info)
            if award["player"] == player]


def load_selected_game(
    directory: Path, player: str
) -> tuple[pd.DataFrame, pd.DataFrame, dict, list[dict]]:
    """Return one player's rows, map metadata, and in-game achievements."""
    if player not in PLAYER_ORDER or player == "None":
        raise ValueError(f"Invalid player: {player}")
    data = load_combined_data(directory)
    heroes, _, _, players, game_info, _, _ = parse_data(data)
    if players.empty or player not in set(players["player_color"]):
        raise ValueError(f"{player} is not present in {directory}")
    game_info = game_info or {}
    awards = selected_achievement_awards(players, heroes, game_info, player)
    players = players[players["player_color"] == player].copy()
    heroes = (heroes[heroes["player_color"] == player].copy()
              if not heroes.empty else heroes.copy())
    filenames = {index: entry.get("filename", "") for index, entry in enumerate(data)}
    if "snapshot_index" in players:
        players["source_save"] = players["snapshot_index"].map(filenames)
    if "snapshot_index" in heroes:
        heroes["source_save"] = heroes["snapshot_index"].map(filenames)
    return players, heroes, game_info, awards


def latest_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """Use the final save snapshot, including games with several saves on one day."""
    if frame.empty:
        return frame
    if "snapshot_index" in frame:
        return frame[frame["snapshot_index"] == frame["snapshot_index"].max()]
    return frame[frame["day"] == frame["day"].max()]


def metric_figure(games: list[dict], metric: str) -> go.Figure:
    figure = go.Figure()
    total_towns = map_town_total(games)
    for index, game in enumerate(games):
        frame = game["players"].dropna(subset=["day"])
        if metric not in frame:
            continue
        values = pd.to_numeric(frame[metric], errors="coerce")
        figure.add_trace(go.Scatter(
            x=frame["day"], y=values, mode="lines+markers",
            name=game["label"], line={"color": game_color(game, index), "width": 3},
            marker={"size": 8, "color": game_color(game, index)},
            hovertemplate=("Day %{x}<br>Towns controlled: %{y:,.0f} of "
                           f"{total_towns}<extra>%{{fullData.name}}</extra>"
                           if metric == "town_count" and total_towns else
                           "Day %{x}<br>%{y:,.0f}<extra>%{fullData.name}</extra>"),
        ))
    figure.update_layout(title=metric_label(metric), xaxis_title="Game day",
                         yaxis_title=metric_label(metric), hovermode="x unified",
                         legend={"orientation": "h", "y": 1.12},
                         margin={"l": 65, "r": 25, "t": 75, "b": 55})
    if metric == "town_count" and total_towns:
        figure.update_yaxes(range=[-0.5, total_towns + 0.5], dtick=1)
    return figure


def spell_unlock_days(heroes: pd.DataFrame) -> dict[str, int | None]:
    """First observed day a selected player's hero has each map spell."""
    result = {}
    for column in SPELLS:
        if heroes.empty or column not in heroes:
            result[column] = None
            continue
        values = heroes[column].map(lambda value: value is True or value == 1
                                     or (isinstance(value, str) and value.lower() == "true"))
        days = pd.to_numeric(heroes.loc[values, "day"], errors="coerce").dropna()
        result[column] = int(days.min()) if not days.empty else None
    return result


def spell_figure(games: list[dict], spell: str) -> go.Figure:
    figure = go.Figure()
    for index, game in enumerate(games):
        unlock = spell_unlock_days(game["heroes"]).get(spell)
        days = sorted(game["players"]["day"].dropna().unique())
        figure.add_trace(go.Scatter(
            x=days, y=[int(unlock is not None and day >= unlock) for day in days],
            mode="lines+markers", name=game["label"],
            line={"color": game_color(game, index), "width": 3, "shape": "hv"},
            marker={"size": 7, "color": game_color(game, index)},
            hovertemplate="Day %{x}<br>%{y}<extra>%{fullData.name}</extra>",
        ))
    figure.update_layout(title=f"{SPELLS[spell]} availability",
                         xaxis_title="Game day", hovermode="x unified",
                         yaxis={"tickmode": "array", "tickvals": [0, 1],
                                "ticktext": ["Not available", "Available"],
                                "range": [-0.1, 1.15]},
                         legend={"orientation": "h", "y": 1.12})
    return figure


def fog_mask_for_day(game: dict, day: int, size: int, levels: int) -> np.ndarray:
    """Use each game's last available save up to the shared selected day."""
    empty = np.zeros((levels, size, size), dtype=bool)
    rows = game["players"]
    rows = rows[pd.to_numeric(rows["day"], errors="coerce") <= day]
    if rows.empty:
        return empty
    fog = rows.iloc[-1].get("fog_of_war")
    expected = size * size * levels
    if not isinstance(fog, str) or len(fog) != expected or set(fog) - {"0", "1"}:
        return empty
    return np.fromiter((tile == "1" for tile in fog), dtype=bool,
                       count=expected).reshape((levels, size, size))


def hero_options_for_day(game: dict, day: int) -> list[dict]:
    """List the selected player's heroes in their latest save by this day."""
    players = game["players"]
    players = players[pd.to_numeric(players["day"], errors="coerce") <= day]
    heroes = game.get("heroes")
    if players.empty or heroes is None or heroes.empty or "hero_name" not in heroes:
        return []
    latest = players.iloc[-1]
    if "snapshot_index" in players and "snapshot_index" in heroes:
        heroes = heroes[heroes["snapshot_index"] == latest["snapshot_index"]]
    else:
        heroes = heroes[heroes["day"] == latest["day"]]
    names = sorted({name for name in heroes["hero_name"]
                    if isinstance(name, str) and name})
    source = game.get("directory")
    source = Path(source).name if source else game.get("label")
    return [{"label": f"{name} · {source}" if source else name,
             "value": name} for name in names]


def hero_history_for_day(game: dict, day: int) -> pd.DataFrame:
    """Keep the last save for each day, matching the main dashboard's tracks."""
    heroes = game.get("heroes")
    if heroes is None or heroes.empty:
        return pd.DataFrame()
    if "snapshot_index" not in heroes or "snapshot_index" not in game["players"]:
        return heroes
    players = game["players"]
    players = players[pd.to_numeric(players["day"], errors="coerce") <= day]
    snapshots = players.drop_duplicates("day", keep="last")["snapshot_index"]
    return heroes[heroes["snapshot_index"].isin(snapshots)]


def comparison_fog_figure(
    games: list[dict], day: int, renderer=None,
    selected_heroes: tuple[list[str], list[str]] | None = None,
    movement_view: str = "both",
) -> go.Figure:
    """Overlay each game's explored tiles and selected hero movement tracks."""
    info = games[0].get("game_info", {})
    size = int(info.get("map_size") or 36)
    levels = int(info.get("levels") or 1)
    masks = [fog_mask_for_day(game, day, size, levels) for game in games]
    union = masks[0] | masks[1]
    only_first = masks[0] & ~masks[1]
    only_second = masks[1] & ~masks[0]
    both = masks[0] & masks[1]
    colors = [game_color(game, index) for index, game in enumerate(games)]
    tile = OVERVIEW_TILE_SIZE
    gap = tile * 5
    figure = go.Figure()
    for level in range(levels):
        x_offset = level * (size * tile + gap)
        if renderer is not None:
            figure.add_trace(go.Image(
                source=renderer.render_overview_data_url(union, level, tile_size=tile),
                x0=x_offset, y0=0, dx=1, dy=1, hoverinfo="skip"))
        else:
            figure.add_shape(type="rect", x0=x_offset, y0=0,
                             x1=x_offset + size * tile, y1=size * tile,
                             fillcolor="#ddd8ca", line={"width": 0}, layer="below")
        centers = [position * tile + tile / 2 for position in range(size)]
        for visible, color, label in (
            (only_first, colors[0], games[0]["label"]),
            (only_second, colors[1], games[1]["label"]),
            (both, mixed_color(*colors),
             f"Both: {games[0]['label']} and {games[1]['label']}"),
        ):
            values = np.where(visible[level], 1.0, np.nan)
            figure.add_trace(go.Heatmap(
                z=values, x=[x_offset + x for x in centers], y=centers,
                colorscale=[[0, color], [1, color]], zmin=0, zmax=1,
                opacity=0.36, showscale=False, name=label,
                showlegend=False,
                hovertemplate=f"Explored by {escape(label)}<extra></extra>",
            ))
        figure.add_annotation(x=x_offset + size * tile / 2, y=-tile,
                              text="Ground" if level == 0 else "Underground",
                              showarrow=False, yanchor="bottom")
    selections = selected_heroes or ([], [])
    visible_players = {"both": {0, 1}, "game1": {0}, "game2": {1}}.get(
        movement_view, {0, 1})
    outline_traces = []
    route_traces = []
    current_traces = []
    for index, game in enumerate(games):
        if index not in visible_players:
            continue
        available = {option["value"] for option in hero_options_for_day(game, day)}
        chosen = [name for name in selections[index] or [] if name in available]
        if not chosen:
            continue
        history = hero_history_for_day(game, day)
        player = game.get("player")
        if player is None and not history.empty and "player_color" in history:
            player = history.iloc[0]["player_color"]
        if player is None:
            continue
        color = game_color(game, index)
        traces = _hero_track_traces(
            history, player, day, chosen, {name: color for name in chosen},
            masks[index], tile, gap,
        )
        legend_names = set()
        for trace in traces:
            if trace.mode == "lines+markers":
                trace.name = f"{game['label']} · {trace.name}"
                trace.legendgroup = trace.name
                trace.showlegend = trace.name not in legend_names
                legend_names.add(trace.name)
                trace.marker.line.color = "#ffffff"
                trace.marker.line.width = 2
                trace.text = [f"{escape(game['label'])}<br>{label}" if label else None
                              for label in trace.text]
                route_traces.append(trace)
            else:
                outline_traces.append(trace)
        for name in chosen:
            hero_rows = history[history["hero_name"] == name]
            if hero_rows.empty:
                continue
            row = hero_rows.sort_values("day", kind="stable").iloc[-1]
            position = _hero_position(row.get("coords"), size, levels)
            if position is None:
                continue
            x, y, level = position
            if not masks[index][level, y, x]:
                continue
            x_offset = level * (size * tile + gap)
            hover = _hero_hover_text(row, name, int(row["day"]), level, x, y)
            current_traces.append(go.Scatter(
                x=[x_offset + x * tile + tile / 2],
                y=[y * tile + tile / 2],
                mode="markers+text", name=f"{game['label']} · {name} current",
                text=[name], textposition="top center",
                textfont={"color": color, "size": 12},
                marker={"size": 18, "color": color,
                        "line": {"color": "#ffffff", "width": 2}},
                hovertemplate=f"{escape(game['label'])}<br>{hover}<extra></extra>",
                showlegend=False,
            ))
    # Two independent games can put both selected heroes on the same tile.
    # Separate their large current-position markers so neither hides the other.
    positions = {}
    for trace in current_traces:
        position = (trace.x[0], trace.y[0])
        positions.setdefault(position, []).append(trace)
    for traces in positions.values():
        if len(traces) < 2:
            continue
        for offset, trace in zip(np.linspace(-6, 6, len(traces)), traces):
            trace.x = [trace.x[0] + offset]
    for trace in (*outline_traces, *route_traces, *current_traces):
        figure.add_trace(trace)
    figure.update_layout(
        title=f"Exploration through day {day} · {games[0]['label']}: "
              f"{int(masks[0].sum()):,} tiles · {games[1]['label']}: "
              f"{int(masks[1].sum()):,} tiles · Both: "
              f"{int((masks[0] & masks[1]).sum()):,}",
        xaxis={"visible": False, "range": [0, levels * size * tile + (levels - 1) * gap]},
        yaxis={"visible": False, "autorange": "reversed", "scaleanchor": "x"},
        dragmode="pan", margin={"t": 75, "l": 0, "r": 0, "b": 65},
        legend={"orientation": "h", "y": -0.02},
        plot_bgcolor="#eee4c9",
    )
    return figure


def _number(value: object) -> str:
    number = pd.to_numeric(value, errors="coerce")
    return f"{number:,.0f}" if pd.notna(number) else "—"


def achievement_rows(games: list[dict]) -> list:
    """Show each game's own first-to-unlock results on a shared award list."""
    definitions = list(get_achievement_definitions(games[0].get("game_info")))
    known = {definition[0] for definition in definitions}
    definitions.extend(definition for definition in get_achievement_definitions(
        games[1].get("game_info")) if definition[0] not in known)
    award_indexes = [{award["key"]: award for award in game.get("awards", [])}
                     for game in games]
    rows = []
    for name, description, _column, _threshold, points in definitions:
        cells = []
        for awards in award_indexes:
            award = awards.get(name)
            cells.append(html.Td(
                f"Day {award['day']} · +{award['points']}" if award else "—"
            ))
        rows.append(html.Tr([html.Td(name, title=description), *cells]))
    return rows


def create_app(games: list[dict], live_reload: bool = False) -> dash.Dash:
    configure_homm3_plotly_theme()
    app = dash.Dash(__name__)
    info = games[0].get("game_info", {})
    size = int(info.get("map_size") or 36)
    levels = int(info.get("levels") or 1)
    renderer = None
    terrain_status = "Colored exploration grid"
    if games[0].get("directory"):
        renderer, source = load_terrain_renderer(games[0]["directory"], size, levels)
        terrain_status = f"Map terrain: {Path(source).name}" if renderer else terrain_status
    days = sorted({int(day) for game in games for day in game["players"]["day"].dropna()})
    spell_days = [spell_unlock_days(game["heroes"]) for game in games]
    if live_reload:
        version = uuid.uuid4().hex

        @app.server.get("/_h3_dashboard_version")
        def dashboard_version_endpoint():
            return {"version": version}

    card_style = {"background": "#faf4e0", "border": "1px solid #b99a5b",
                  "borderRadius": "8px", "padding": "16px", "flex": "1 1 270px"}
    cards = []
    total_towns = map_town_total(games)
    for index, game in enumerate(games):
        latest = latest_rows(game["players"]).iloc[-1]
        cards.append(html.Div([
            html.H2(game["label"], style={"color": game_color(game, index), "marginTop": 0}),
            html.Div(f"Latest save: day {_number(latest['day'])}"),
            html.Div(f"Army strength: {_number(latest.get('total_army_strength'))}"),
            html.Div(f"Gold: {_number(latest.get('gold'))}"),
            html.Div(f"Towns controlled: {_number(latest.get('town_count'))}"
                     + (f" / {total_towns}" if total_towns else "")),
            html.Div(f"Mines: {_number(latest.get('total_mines'))}"),
        ], style=card_style))

    hero_sections = []
    for index, game in enumerate(games):
        heroes = latest_rows(game["heroes"])
        if not heroes.empty:
            heroes = heroes.sort_values("army_strength", ascending=False)
        rows = [html.Tr([html.Td(row.get("hero_name", "—")),
                         html.Td(_number(row.get("level"))),
                         html.Td(_number(row.get("army_strength"))),
                         html.Td(_number(row.get("army_cost_gold")))])
                for _, row in heroes.iterrows()]
        hero_sections.append(html.Div([
            html.H3(game["label"], style={"color": game_color(game, index)}),
            html.Table([
                html.Thead(html.Tr([html.Th("Hero"), html.Th("Level"),
                                    html.Th("Army strength"), html.Th("Army cost (gold)")])),
                html.Tbody(rows or [html.Tr(html.Td("No heroes in the latest save", colSpan=4))]),
            ], style={"width": "100%", "textAlign": "left", "borderSpacing": "10px"}),
        ], style=card_style))

    latest_players = [latest_rows(game["players"]).iloc[-1] for game in games]
    metric_rows = [html.Tr([
        html.Td(metric_label(metric)),
        *[html.Td(_number(latest.get(metric))
                  + (f" / {total_towns}" if metric == "town_count" and total_towns else ""))
          for latest in latest_players],
    ]) for metric in METRICS]
    award_totals = [sum(award["points"] for award in game.get("awards", []))
                    for game in games]

    app.layout = html.Div([
        html.H1("Compare 2 games", style={"marginBottom": "4px"}),
        html.P("The games are independent runs of the same map. Both players can control the same number of towns. Chart lines compare their progress on the same game-day axis."),
        html.Div(cards, style={"display": "flex", "gap": "16px", "flexWrap": "wrap"}),
        html.H2("Latest save comparison"),
        html.Table([
            html.Thead(html.Tr([html.Th("Metric"),
                                html.Th(games[0]["label"]), html.Th(games[1]["label"])])),
            html.Tbody(metric_rows),
        ], style={"width": "100%", "background": "#faf4e0", "borderSpacing": "10px",
                  "textAlign": "left"}),
        html.H2("Metrics over time"),
        dcc.Dropdown(id="compare_metric", clearable=False,
                     options=[{"label": metric_label(metric), "value": metric}
                              for metric in METRICS], value="total_army_strength",
                     style={"maxWidth": "350px"}),
        dcc.Graph(id="compare_chart"),
        html.H2("Adventure map spells"),
        html.P("First saved day when a hero from each selected player had the spell. Availability remains unlocked on later days."),
        html.Table([
            html.Thead(html.Tr([html.Th("Spell"),
                                html.Th(games[0]["label"]), html.Th(games[1]["label"])])),
            html.Tbody([html.Tr([html.Td(label),
                *[html.Td(f"Day {result[column]}" if result[column] is not None else "—")
                  for result in spell_days]])
                for column, label in SPELLS.items()]),
        ], style={"width": "100%", "background": "#faf4e0", "borderSpacing": "10px",
                  "textAlign": "left"}),
        dcc.Dropdown(id="compare_spell", clearable=False,
                     options=[{"label": label, "value": column}
                              for column, label in SPELLS.items()],
                     value="has_tp", style={"maxWidth": "350px", "marginTop": "18px"}),
        dcc.Graph(id="compare_spell_chart"),
        html.H2("Map discovery"),
        html.P("A shared view of the same map at the selected game day. Each player's explored tiles use their chosen color; tiles explored in both games use a mixed color. Each game uses its latest available save up to that day."),
        html.Div([
            html.Span("■ ", style={"color": game_color(games[0], 0)}), games[0]["label"],
            html.Span("   ■ ", style={"color": game_color(games[1], 1), "marginLeft": "14px"}),
            games[1]["label"],
            html.Span(f" · {terrain_status}", style={"marginLeft": "14px"}),
        ]),
        html.P("Choose heroes present in each player's latest save by the selected day. Markers show their last saved positions, primary skills, and armies; lines connect consecutive saved days on the same level."),
        html.Div([
            html.Div([
                html.Label(f"{games[0]['label']} heroes"),
                dcc.Dropdown(id="compare_hero1", multi=True,
                             options=hero_options_for_day(games[0], max(days)), value=[]),
            ], style={"flex": "1 1 300px"}),
            html.Div([
                html.Label(f"{games[1]['label']} heroes"),
                dcc.Dropdown(id="compare_hero2", multi=True,
                             options=hero_options_for_day(games[1], max(days)), value=[]),
            ], style={"flex": "1 1 300px"}),
        ], style={"display": "flex", "gap": "16px", "flexWrap": "wrap",
                  "margin": "16px 0"}),
        html.Div([
            html.Label("Show hero movements: "),
            dcc.RadioItems(
                id="compare_movement_view",
                options=[
                    {"label": "Both players", "value": "both"},
                    {"label": f"{games[0]['label']} only", "value": "game1"},
                    {"label": f"{games[1]['label']} only", "value": "game2"},
                ],
                value="both", inline=True,
                labelStyle={"marginRight": "18px"},
            ),
        ], style={"margin": "12px 0"}),
        dcc.Graph(id="compare_fog_map", config={"scrollZoom": True},
                  style={"width": "100%", "height": "min(75vh, 850px)"}),
        dcc.Slider(id="compare_fog_day", min=min(days), max=max(days), step=1,
                   value=max(days), marks={day: str(day) for day in days}),
        html.H2("Achievements"),
        html.P("Each game awards first-to-unlock achievements among its own players. Both selected players may earn the same achievement in their separate games."),
        html.P(f"Achievement points: {games[0]['label']} {_number(award_totals[0])} · "
               f"{games[1]['label']} {_number(award_totals[1])}"),
        html.Table([
            html.Thead(html.Tr([html.Th("Achievement"),
                                html.Th(games[0]["label"]), html.Th(games[1]["label"])])),
            html.Tbody(achievement_rows(games)),
        ], style={"width": "100%", "background": "#faf4e0", "borderSpacing": "10px",
                  "textAlign": "left"}),
        html.H2("Heroes in the latest save"),
        html.Div(hero_sections, style={"display": "flex", "gap": "16px", "flexWrap": "wrap"}),
        dcc.Interval(id="compare_reload", interval=2500, n_intervals=0,
                     disabled=not live_reload),
        html.Div(id="compare_reload_output", style={"display": "none"}),
    ], style={"fontFamily": "Georgia, serif", "color": "#2d261c",
              "background": "#eee4c9", "minHeight": "100vh", "padding": "24px",
              "maxWidth": "1400px", "margin": "auto"})

    @app.callback(Output("compare_chart", "figure"), Input("compare_metric", "value"))
    def update_chart(metric):
        return metric_figure(games, metric)

    @app.callback(Output("compare_spell_chart", "figure"), Input("compare_spell", "value"))
    def update_spells(spell):
        return spell_figure(games, spell)

    @app.callback(
        Output("compare_hero1", "options"), Output("compare_hero1", "value"),
        Output("compare_hero2", "options"), Output("compare_hero2", "value"),
        Input("compare_fog_day", "value"),
        State("compare_hero1", "value"), State("compare_hero2", "value"),
    )
    def update_hero_options(day, selected1, selected2):
        options = [hero_options_for_day(game, day) for game in games]
        available = [{option["value"] for option in group} for group in options]
        return (options[0], [name for name in selected1 or [] if name in available[0]],
                options[1], [name for name in selected2 or [] if name in available[1]])

    @app.callback(
        Output("compare_fog_map", "figure"), Input("compare_fog_day", "value"),
        Input("compare_hero1", "value"), Input("compare_hero2", "value"),
        Input("compare_movement_view", "value"),
    )
    def update_fog(day, selected1, selected2, movement_view):
        return comparison_fog_figure(
            games, day, renderer, (selected1, selected2), movement_view)

    if live_reload:
        app.clientside_callback(
            """function(n) {
                fetch('/_h3_dashboard_version').then(r => r.json()).then(data => {
                    if (!window.h3CompareVersion) window.h3CompareVersion = data.version;
                    else if (window.h3CompareVersion !== data.version) location.reload();
                });
                return '';
            }""",
            Output("compare_reload_output", "children"),
            Input("compare_reload", "n_intervals"),
        )
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare players from two processed games")
    parser.add_argument("game1", type=Path)
    parser.add_argument("game2", type=Path)
    parser.add_argument("--player1", required=True)
    parser.add_argument("--player2", required=True)
    parser.add_argument("--color1", type=hex_color_argument, default=DEFAULT_COLORS[0])
    parser.add_argument("--color2", type=hex_color_argument, default=DEFAULT_COLORS[1])
    parser.add_argument("--port", type=int, default=8050)
    parser.add_argument("--live-reload", action="store_true")
    args = parser.parse_args()
    if args.color1.lower() == args.color2.lower():
        parser.error("Choose two different comparison colors")
    games = []
    for directory, player, color in (
        (args.game1, args.player1, args.color1),
        (args.game2, args.player2, args.color2),
    ):
        players, heroes, game_info, awards = load_selected_game(directory, player)
        games.append({"label": f"{directory.name} · {player}",
                      "players": players, "heroes": heroes,
                      "game_info": game_info, "awards": awards,
                      "directory": directory, "color": color, "player": player})
    create_app(games, live_reload=args.live_reload).run(
        host="127.0.0.1", port=args.port, debug=False)


if __name__ == "__main__":
    main()
