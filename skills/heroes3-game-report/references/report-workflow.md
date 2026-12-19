# Configuration and rendering

## Configuration

Paths are relative to the shell working directory. Use absolute paths when working elsewhere.

```json
{
  "title": "Campaign review",
  "repository": "/path/to/heroes3_game_analyzer",
  "runs": [
    {"id":"red", "label":"Red final", "directory":"processed_games/red-game", "player":"Red", "end_day":77, "hero":"Creyle"},
    {"id":"blue", "label":"Blue final", "directory":"processed_games/blue-game", "player":"Blue", "end_day":77, "hero":"Solmyr"}
  ]
}
```

Only `id`, `directory`, `player` are required per run. IDs must be unique. Defaults: label = ID, endpoint = last numbered day, hero = strongest at endpoint. Explicitly select the hero when the strongest is a courier. Optional `save_suffix` chooses `GM1`, `GM2`, etc. Single-run reports use the same schema with one entry. Each branch gets its own ID and source.

## One processed game, multiple colors

For a report comparing selected players within one game, point each run at the same processed directory and set `player` to the corresponding color. For example, when the user selects Red and Blue:

```json
{
  "title": "Red and Blue in one game",
  "repository": "/path/to/heroes3_game_analyzer",
  "runs": [
    {"id":"red", "label":"Red", "directory":"/path/to/processed_games/game", "player":"Red", "save_suffix":"GM2"},
    {"id":"blue", "label":"Blue", "directory":"/path/to/processed_games/game", "player":"Blue", "save_suffix":"GM2"}
  ]
}
```

Use only the colors requested. Check that both runs resolve to the same numbered endpoint; set the same `end_day` on both if the report is for an earlier snapshot. The collector reads each color separately from the shared snapshots and produces comparable daily series. Describe the latest save as an interim position when the game has no recorded outcome. Keep hypothetical battles separate from observed campaign results.

## Helper outputs

`collect_evidence.py` writes `facts.json`, `daily.csv`, `heroes.csv`, `milestones.csv`. Facts include source hashes, endpoints, gaps, final heroes and players, optional actual mana, spell/skill milestones, hero activity and trivia candidates. It generates no recommendations or win probabilities. The collector looks for `unit_stats.json` in the configured repository for optional unit metadata.

`make_figures.py` writes standalone SVGs, an embeddable `figures.html` and `index.json` with captions. Figure families:

1. Kingdom army HP.
2. Town control.
3. Explored map percentage.
4. Final commander's level.
5. Gold stock.
6. Gem stock.
7. Final permanent primary stats, four small panels.
8. Final displayed primary stats, four small panels.
9. Commander stack headcounts grouped by type.
10. Army HP allocation across endpoint heroes.
11. Main-hero key spell-access timeline.

Select meaningful charts; blank or unsupported measures are omitted. For crowded comparisons, split runs or unit types into readable panels. SVGs are print assets, not an automatic narrative report. Add custom hero-role, reward, branch or coordinate diagrams when supported.

## Authoring

Embed `assets/print.css` inside `<style>` and SVGs inline. Do not load remote fonts/scripts. The source should remain usable offline. Cover run identities, verdict, stages, roles, key rewards, spells, economy, recruitment, final loadout, feasible improvements, optional requested odds and four to eight save-derived trivia facts. Keep figures near their interpretations.

Use A4, normally 10–11 pt text and at least 8.5–9 pt chart labels. Let long sections paginate naturally. Fixed-height pages require checked bounds; overflow can contaminate the next page. Keep charts and short tables together; repeat headers for long tables. Avoid decorative cover pages that displace useful content.

Every figure needs a title, units, series identity and a short interpretation. Leave missing days and shorter histories visible. Do not mix win-probability estimates with measured-stat scales.

## PDF

```bash
python3 <skill>/scripts/render_pdf.py --html report.html --output report.pdf --preview-dir /tmp/report-preview
```

The renderer checks layout and uses a temporary Chrome profile and PDF. Both modern and older Chrome switches suppress headers: older Chrome may ignore `--no-pdf-header-footer` but understand `--print-to-pdf-no-header`.

Use `--browser <path>` if autodetection fails. `--browser-no-sandbox` is only for an isolated environment that needs it. If OS restrictions block required socket operations, rerun the exact render command using the normal escalation mechanism instead of changing unrelated flags.

Ghostscript (`gs`), when installed, produces page previews. Otherwise use another installed renderer. Inspect dense chart, table and trivia pages. Rerender after a material change. Check values against CSVs and the intended branch labels. Once bounds, readable figures, endpoint identity and the final PDF are verified, deliver it without additional optional experiments.
