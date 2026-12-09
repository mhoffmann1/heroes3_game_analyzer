

## How to run

### Environment setup

The analyzer requires Python 3.10 or newer. Create the project environment and
install its direct runtime dependencies from the repository root:

```bash
python3 -m venv venv_heroes
venv_heroes/bin/python -m pip install --upgrade pip
venv_heroes/bin/python -m pip install -r requirements.txt
```

The desktop launcher also uses Python's standard `tkinter` module. On Ubuntu or
Debian systems, install it separately if it is not already available:

```bash
sudo apt install python3-tk
```

### Desktop launcher and live dashboard

Start the GUI from the repository root with the project's Python environment:

```bash
venv_heroes/bin/python launcher.py
```

When run from the repository with Python, the launcher's **Savegame directory**
field starts at
`/mnt/c/Users/hoffm/local_games/HoMM 3 Complete/games/`. Change
`default_savegame_directory` in [launcher_config.json](launcher_config.json)
to use another starting location. **Browse…** opens there; select the folder
for a specific game, which contains turn saves such as `111.GM1`. The field
remains editable in the launcher for a one-time choice.

The Windows executable starts with an empty savegame directory unless you put
`launcher_config.json` beside `Heroes3Dashboard.exe`. Use a Windows path in that
file, for example `{"default_savegame_directory": "C:/Games/Heroes3/games"}`.

In the launcher:

1. Choose the game folder where Heroes III writes the turn save files.
2. Give the processed game a name and, if needed, change the dashboard port.
3. Leave **Monitor for new or changed save files** enabled for live play.
4. Click **Process and start dashboard**.

The launcher processes the existing saves and starts the dashboard. Click
**Open dashboard** when you want to view it in your browser. While monitoring
is enabled, the launcher detects new or overwritten turn saves and waits briefly
for Heroes III to finish writing the file. Newly appended turns are processed
incrementally: unchanged historical saves are read
from the cache and only the new save is parsed. If an older save is overwritten,
removed, or inserted out of order, the analyzer automatically performs a safe
full rebuild. The first run after upgrading from an older analyzer version also
builds the incremental cache once.

For a comparison, select **Compare 2 games** in the launcher. Choose two
different savegame folders, give each a different processed game name, and
choose one player and graph color for each game in the launcher. The graph
colors default to red and blue. Click **Process and start
dashboard**. The launcher processes both folders into their own
`processed_games` directories and opens a dashboard showing only those players.
The chart compares their
metrics by game day, and the cards and hero tables show each player's latest
save. The games are treated as independent runs of the same map: each player's
town count is shown against the map's total, so both players can control the
same number of towns at once. Monitoring, when enabled, watches both savegame
folders. The comparison also shows achievements earned by each selected player.
First-to-unlock awards are calculated separately within each game using all
players in that game; the same achievement can therefore appear for both
selected players. The comparison also shows when each selected player first
had Town Portal, Dimension Door, and Fly. The shared discovery map uses light
transparent overlays in the chosen colors at the same game day; overlapping
tiles show both colors. When local map graphics are available, they appear
beneath the overlays. Each game has a hero picker for the selected map day.
Choose heroes to see their last saved positions, with lines between consecutive
saved days on the same level. Hover over a marker for that day's primary skills
and army. Every selected hero's movement line uses that game's chosen graph
color; a larger labeled marker shows the hero's latest saved position.
The map movement control shows both players' selected heroes or either player's
heroes alone; both discovery overlays remain visible in every view.

After processing, the launcher restarts the dashboard and open dashboard tabs
reload automatically. Use **Stop** or close the GUI to stop both monitoring and
the dashboard server.

### Windows executables

Build the apps with **Windows Python** in PowerShell from a Windows checkout.
PyInstaller cannot make Windows executables from Linux or WSL Python. Python is
needed for the build, but not on the computer where the built apps run.

```powershell
py -3.12 -m venv .venv-windows
.\.venv-windows\Scripts\python.exe -m pip install -r requirements.txt -r requirements-build.txt
powershell -ExecutionPolicy Bypass -File .\scripts\build_windows.ps1
```

The build creates three app folders under `dist\windows\`:

| App | Executable | How to use it |
| --- | --- | --- |
| Dashboard | `Heroes3Dashboard\Heroes3Dashboard.exe` | Double-click, choose the raw saves folder, then click **Process and start dashboard**. Click **Open dashboard** to view it. |
| Hero transfer | `Heroes3SwapHeroes\Heroes3SwapHeroes.exe` | Double-click, choose the source and arena saves, then transfer the hero. |
| Map Helper | `Heroes3MapHelper\Heroes3MapHelper.exe` | Double-click, choose the dashboard's processed game folder and a player, then click **Start Map Helper** and **Open map**. |

Keep each complete app folder, including its `_internal` folder. Put the folders
somewhere writable: the dashboard stores processed games beside its executable,
and the hero transfer app proposes result saves beside its executable. The
console windows display logs and should stay open while the apps run. Map Helper
can also be started from PowerShell with a processed game path and `--player`,
using the same options as `map_helper_app.py`.

After committing and pushing these changes to `windows-support`, the
**Build Windows apps** GitHub Actions workflow builds these folders and provides
them as the `heroes3-windows-apps` run artifact.

Enable **Show Fog of War Exploration** in the dashboard to draw terrain, roads,
rivers, and static obstacles from the matching `.h3m` map and installed game
assets. Choose a player and day to see only the area explored by that player
on that day. Drag to pan and scroll to zoom. Autoplay advances one day every
1.5 seconds. **Show hero movement** lists the chosen player's heroes on the
selected day; the list changes as heroes appear or leave. Check a hero to see
that hero's saved positions up to the selected day. Each hero gets a separate
color, with markers and straight lines between consecutive saved days on the
same map level. Missing days and changes between Surface and Underground break
the line. The lines show displacement between saves, not the route traveled
during a turn; portals and Town Portal can make a line jump. The map expands to
the dashboard width and scales its height with the map's aspect ratio.
Hover over a hero marker to see that turn's location, A/D/P/K primary stats,
and army stacks with their creature counts.
When a matching map or assets are unavailable, the view falls back
to its colored exploration grid. The terrain and scenery come from the original
map, so changes to map objects during play may not appear. The standalone Map
Helper remains a separate app.

In the dashboard's **Hero Metrics Over Time**, select **Army cost (gold)** to
track each hero's army at the listed recruitment prices. **Player Metrics Over
Time** offers **Total army cost (gold)**, which adds hero armies and town
garrisons. Both metrics use the Gold portion of each unit's price in
`unit_stats.json`; extra resources such as gems are excluded. Existing
processed games can show these metrics from their stored army snapshots.

Each newly processed save records a hero's artifact-free Attack, Defense,
Power, and Knowledge under `permanent_primary_skills` in the processed game
JSON. These values retain permanent gains from levels and map objects.
The next processing run rebuilds older snapshots to include this field.

To decompress single save for manual analysys:

```bash
python decompress_gm.py saves/red_3cities.GM2 --output-bin saves/red_3cities.bin
python3.10 read_save.py /mnt/c/Users/hoffm/local_games/HoMM\ 3\ Complete/games/HotA\ Random/addy1986/2025.10.28\ 20\;45\ kerberos_x3_adv/ --output Addy_Marcin_kerbos
```

To generate json files from single savefile:

```bash
python3 read_save.py saves/244.GM2
```

To generate json files for entire game:

```bash
python3 read_save.py games/2024.11.05_2139_default -o 2024_11_05
```

To run dashboard:

```bash
python3.10 dashboard.py processed_games/Addy_Marcin_kerbos/

```

### Map Helper

Map Helper is a standalone browser app that shows one player's explored map
from a processed game. It no longer appears in the dashboard. Start it from
the repository root:

```bash
venv_heroes/bin/python map_helper_app.py "processed_games/YOUR_GAME" --player Blue
```

Open <http://127.0.0.1:8051/>. The `--player` option is required and stays
fixed until you restart the app. For automatic updates, keep `launcher.py`
running in the background with **Monitor for new or changed save files** enabled
and pointed at the **raw savegame directory**. The launcher processes each new
save into `processed_games/YOUR_GAME`; Map Helper checks that processed data
every five seconds. Running Map Helper alone does not process new saves. A
matching original map and local game assets enable terrain graphics and
automatic pins for transports, stat, level, morale/luck, and mana sites, Dragon Utopias, Obelisks, and
creature stacks still present in the latest processed save, with level 1–7
subgroups inside one Creature category.
Creature markers can be added to a separate gold **Favourites** category. Enter
optional stack size and total joining gold there; the sidebar sums entered
gold amounts and drops favourites when their stacks disappear from the save.
The rendered map also shows game sprites for discovered towns, Obelisks, stat sites,
Trees of Knowledge, and mana sites.
Town pins come from processed saves. Covered tiles stay hidden.
Choose a hero to see that hero's visits to standard stat sites and Trees of
Knowledge from the latest raw save. Visited markers can be hidden on the map.
Colosseum of the Magi and Scholar visits still require manual marks, saved in
the processed game. Clicking one of those markers toggles its manual visit.
Selecting a pin keeps the map viewport; **Show selected on map** centers it on demand.
The selected hero's panel shows current primary stats, possible per-stat maxima
from discovered unvisited sites, and visited percentages for each site type.
The right sidebar lists visited counts for each discovered stat-site type.
The **Stat area of interest** toggle draws ranked rectangles around clusters
of discovered, unvisited stat sites from that hero's latest saved position.

See the [Map Helper user guide](docs/map_helper.md) for setup, map controls,
adding and editing pins, automatic categories, startup options, and
troubleshooting. The [graphics feasibility notes](docs/map_graphics_feasibility.md)
describe how the map renderer works and its current limits.

## Transfer heroes between save files

`swap_hero.py` copies one hero from a source Heroes III: Horn of the Abyss save
into a target save. It transfers the hero's stats, army, artifacts, inventory,
spells, skills, experience, and other data, then assigns the requested owner and
places the hero on the adventure map.

The original files are not modified. The result is written to the path supplied
with `--out`.

### Requirements

- Run the script from the repository root.
- Use the project's Python environment. In this repository it is
  `venv_heroes`.
- Source and target saves should come from the same compatible HoTA/game
  version. The script refuses to copy records of different sizes.
- Hero hiring must be enabled in the target scenario, and the heroes you plan
  to import must be available in its hero pool.
- The destination map tile must be empty.
- Only surface placement (`--set-z 0`) is currently supported.

Placing a hero reveals the surrounding five-tile radius to its assigned player
in the target save, so that player can see the new starting position.

Back up important saves before testing modified files in the game.

The repository includes `arena.GM4`, a known-good target save with hero hiring
enabled. It was successfully tested with heroes assigned to Red, Blue, and Tan
for three consecutive playable turns. Keep this file unchanged and write each
result to a different `--out` path.

### Basic command

```bash
venv_heroes/bin/python swap_hero.py \
  --input SOURCE_SAVE.GM4 \
  --output TARGET_SAVE.GM4 \
  --hero "Hero name" \
  --set-owner Red \
  --set-x 10 \
  --set-y 10 \
  --set-z 0 \
  --out MODIFIED_SAVE.GM4
```

Arguments:

- `--input` is the source save containing the developed hero.
- `--output` is the target or base save that will receive the hero.
- `--hero` is the hero's name, matched case-insensitively.
- `--set-owner` accepts `Red`, `Blue`, `Tan`, `Green`, `Orange`, `Purple`,
  `Teal`, or `Pink`.
- `--set-x`, `--set-y`, and `--set-z` select the destination tile. All three
  must be supplied together. Coordinates are zero-based.
- `--out` is the new save file to create.

Despite its name, `--output` is an input file: it is the unmodified base save.
Only `--out` is written.
The transfer log also prints the source hero's `permanent_primary_skills`
(Attack, Defense, Spell Power, Knowledge) without equipped artifact bonuses.
The same line appears in the transfer GUI log.
For save names in `DWM.GM1` through `DWM.GM8` format, the log also shows the
source and target turns. `D` is day (1–7), `W` is week (1–4), and `M` is month
(1–9); for example, `322.GM4` is turn 38. Other filenames show an unknown
turn, and the transfer still proceeds.

### Import multiple heroes

The script transfers one hero per run. To import several heroes, use the output
from each command as the target of the next command. Give every hero a different
empty tile.

This example uses the included `arena.GM4` target and imports Gelu, Solmyr, and
Rissa at `(10,10)`, `(11,10)`, and `(12,10)`:

```bash
venv_heroes/bin/python swap_hero.py \
  --input debug_saves/kerberos.GM2 \
  --output arena.GM4 \
  --hero Gelu --set-owner Red \
  --set-x 10 --set-y 10 --set-z 0 \
  --out arena_step1.GM4

venv_heroes/bin/python swap_hero.py \
  --input debug_saves/lipcowka.GM2 \
  --output arena_step1.GM4 \
  --hero Solmyr --set-owner Blue \
  --set-x 11 --set-y 10 --set-z 0 \
  --out arena_step2.GM4

venv_heroes/bin/python swap_hero.py \
  --input debug_saves/kerberos.GM2 \
  --output arena_step2.GM4 \
  --hero Rissa --set-owner Tan \
  --set-x 12 --set-y 10 --set-z 0 \
  --out arena_with_heroes.GM4
```

Copy the final file into the Heroes III saves directory and load it in HoTA.
The intermediate files are useful for diagnosing which transfer failed.

### Troubleshooting

- `Hero ... not found`: check the spelling and confirm that the source save
  contains that hero.
- `Hero record length mismatch`: the saves likely use incompatible game or
  HoTA versions.
- `target tile already contains object`: choose another empty coordinate.
- `variable size ... refusing to resize`: the selected tile contains additional
  map data; choose a normal empty tile.
- `already active`: that hero has already been placed in the target save.
- Save crashes while loading: confirm that hero hiring is enabled in the target
  scenario, that the hero is available there, and that every destination tile
  was empty.

Run the transfer tests with:

```bash
venv_heroes/bin/python -m unittest tests/test_swap_hero.py
```

### Hero transfer GUI

Start the graphical front end from the repository root:

```bash
venv_heroes/bin/python swap_hero_gui.py
```

Add up to four heroes with **Add another hero**. For each hero, choose a source
save, enter the hero name, optional nonnegative whole-number daily income,
the hero's actual final turn for balancing, and new owner. Choose the first empty surface tile; subsequent heroes are placed
one tile to its right. **Transfer heroes** processes the rows in order and
writes the final save only if every transfer succeeds. The included `arena.GM4`
is the default base save. After success, the result becomes the next base save.

**Balance heroes** starts unchecked. Enter each hero's actual **Final turn**;
the latest entered turn sets the comparison point. Enter Daily income for each
hero with an earlier final turn; heroes at the latest turn transfer unchanged. For an earlier hero,
the tool values the current army in Gold using the same creature prices as the
dashboard, then multiplies every stack by
`1 + (daily_income / army_gold_value) * extra_turns`. Creature counts are
rounded to whole numbers, with halves rounded upward. Each primary stat gains
`ceil(artifact_free_stat / final_turn * extra_turns)`; equipped artifact
bonuses are preserved. The log shows the army value, rate, multiplier, stack
counts, and per-stat growth and bonuses. Balancing requires an army with a
nonzero Gold value if Daily income is positive.

## Current state

Working for single and multiplayer games.


## To do


## issues


## Ideas
