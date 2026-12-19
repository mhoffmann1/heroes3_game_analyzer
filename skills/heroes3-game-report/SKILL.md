---
name: heroes3-game-report
description: Analyze Heroes III or HotA processed save histories and produce shareable PDF reports with evidence-based diagrams, strategy commentary, and game-specific trivia. Use for selected player colors in one processed game, separate playthroughs, or replay branches.
---

# Heroes III Game Report

Explain how a campaign developed, what worked, what cost tempo, and what to change next time. Diagrams are central to the deliverable. Support single-player reports without requiring opponent data.

## Establish the runs

Use the supplied directories and colors. Read [data-and-inference.md](references/data-and-inference.md) before extracting evidence.

- For one processed game, use its `combined_player_data.json` and make one run per color the user selects, all pointing to that same directory. Check that each color exists in the snapshots; if the colors were not supplied, ask which to include. Compare them on the same save suffix and numbered endpoint. See the [single-game configuration](references/report-workflow.md#one-processed-game-multiple-colors).
- Analyze only the selected colors. A shared game history supports a direct comparison of development and position, but does not by itself establish the outcome of an unrecorded battle. If the game is still in progress, label the last save as a current position rather than a final result.
- Confirm the numbered endpoint. A directory name such as `_replay` does not prove which branch is original.
- Keep each branch separate. Distinguish shared-turn development from unequal final endpoints and actual battles from hypothetical matchups.
- Record user-reported outcome, attacker, terrain and opening spells. Do not transplant an opening onto a different loadout.
- Infer routine choices from evidence. Ask only for missing information that changes the analysis while continuing independent work.

## Collect evidence

Write a configuration following [report-workflow.md](references/report-workflow.md), then run:

```bash
python3 <skill>/scripts/collect_evidence.py --config <runs.json> --out <report-directory>
```

The helper exports facts and CSVs, selects a consistent save suffix, checks endpoints, and attempts to obtain final actual mana through the repository parser when raw saves are available. Missing fields remain unknown.

Enrich only claims that need additional evidence. Visit masks can date stat-site visits; raw object state can establish removals. Processed totals alone cannot supply either. Preserve archived evidence before reprocessing an overwritten branch. Process an empty target folder only after identifying its matching raw source.

## Interpret the playthrough

Choose useful windows, usually turns 1–28, 29–56 and the remaining finish. Explain cause and consequence with dates and examples:

- Expansion, economy, resource bottlenecks, spending and available stock.
- Sustained fighting heroes, converters, recruiters, stat collectors, scouts and couriers. One large transferred army does not establish an independent fighter.
- Learned versus artifact-granted spells, magic-school levels, learning delays and actual mana preparation.
- Discovery before collection, Libraries, Utopias, Grail effects, major AI eliminations and special heroes.
- Upgrades, army consolidation, equipped versus backpack artifacts, slot tradeoffs and the timing rule.

Support criticism with a feasible alternative using information available then. Distinguish decisions from availability, skill offers, starting conditions and hindsight. Verify version-specific mechanics against installed game assets or official HotA documentation as needed.

When odds are requested, give a broad, explicitly subjective assessment of the specified armies and conditions, with uncertainties. The strength ratio is not a calibrated win probability: it misses specialties, magic, skills, initiative and tactics. Do not invent odds for reports without a battle.

## Make it diagram-rich

```bash
python3 <skill>/scripts/make_figures.py --facts <report-directory>/facts.json --out <report-directory>/figures
```

The helper creates offline vector figures for growth, expansion, exploration, hero levels, primary stats, final stacks, army distribution, resource stocks and spell access when supported. Scales adapt to the input; nothing assumes Red/Blue, turn 77 or a specific map.

For substantial full-game reports, aim for roughly 8–12 useful figures, interleaved with the analysis. Use fewer for sparse histories. Each should answer a different question; remove filler or redundant charts. Add custom SVG diagrams for hero-role contributions, reward milestones, replay forks or surface/underground endpoints when they help.

Prefer grouped bars and small multiples over radar charts. Label units, actual turns, endpoints and kingdom totals versus commander-only values. Keep missing days and shorter runs visible; do not extend them. Grail visibility is not physical travel. Creature headcounts across different types are not equal fighting value. Coordinate jumps do not prove spell casts.

Read [report-workflow.md](references/report-workflow.md) for composition, the figure index and rendering. Use the supplied print stylesheet or adapt an existing report. Printable SVG charts do not require image generation or an inline visualization service.

## Add trivia and produce the PDF

Include around 4–8 brief, enjoyable facts derived from these saves: surprising mana reserves, levels versus stats, army headcounts, converter output, early reward leads, or unused backpack combinations. Recalculate every fact. Explain unrealized income and equipment tradeoffs; never reuse an old duel's names or quantities unchecked.

Keep HTML self-contained with inline SVG, no external scripts/fonts, and no private machine paths in the shared PDF. Include compact source/mechanics notes and the limits of estimated odds.

```bash
python3 <skill>/scripts/render_pdf.py --html <report.html> --output <report.pdf> --preview-dir <previews>
```

The renderer checks page/footer overlap for explicit pages, SVG text bounds, missing images and horizontal overflow before printing. It uses a fresh browser profile, removes browser headers, validates the PDF and replaces the destination only after success. Pass `--browser-no-sandbox` only in an isolated environment that needs it. If OS restrictions block Chrome, use the tool's normal approval mechanism for the exact local rendering action; do not change unrelated security settings.

Inspect rendered pages containing dense charts, long tables and trivia. Fix concrete clipping, collisions or unreadable labels and rerender. Check chart values against CSVs and endpoint identities. Deliver the PDF link with a short summary; retain HTML and evidence beside it for updates.
