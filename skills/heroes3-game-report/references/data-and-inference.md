# Save data and inference

`combined_player_data.json` contains snapshots with `filename`, `game_info` and `players`. `combined_data.json` also retains inactive heroes, useful for defeat investigations but not a battle log.

## Turns and series

`346.GM1` means turn 83: `(3−1)*28 + (4−1)*7 + 6`. Use one consistent suffix; autosave suffixes vary between games. Ignore non-numbered saves unless the user identifies one as the final battle state. Endpoints must exist: never silently use an earlier day. Gaps bound an event between saves rather than proving its exact day.

## Fields

| Field | Meaning and caution |
|---|---|
| Hero `primary_skills` | Displayed Attack, Defense, Spell Power and Knowledge, including equipment. |
| `permanent_primary_skills` | Parser estimates excluding equipment; leave unknown if absent. |
| Hero `army_hitpoints`, `army_strength` | Commander-only base unit HP and analyzer strength proxy. |
| Player `total_hitpoints`, `total_strength` | All owned heroes and town garrisons. Transfers can change strength because commanders differ; a transfer alone creates no HP. |
| `secondary_skills` | Named skills with Basic/Advanced/Expert levels; version matters. |
| `spells`, `artifact_spells` | Learned spells versus access from worn artifacts. A backpack scroll is not currently castable. |
| `artifacts.equipped`, `.backpack` | Worn and stored items. `.combined` describes combinations already in equipment; do not count twice. |
| `coords` | End-of-save position `{x,y,z}`, not the path or every stop. |
| `resources` | Current stock, not cumulative income or spending. Changes include trades, rewards, construction and purchases. |
| `tiles_explored`, `fog_of_war` | Revealed area. Grail effects can reveal everything without visiting it. |
| `visited_utopias` | Player-level cleared-bank count; identify the hero only with additional evidence. |

The strength proxy is `sum(AIValue * count) * sqrt((1+.05*A)*(1+.05*D))`. It is not a battle simulator and misses much of the effect of spells, specialties, Armorer, Runes, morale, luck and tactics. Base army HP may differ from combat HP with Elixir or First Aid. Displayed Knowledge does not establish stored mana; over-cap reserves survive equipment changes.

## Optional raw enrichment

`.incremental_state.json` contains `source_directory`. Source saves are read-only. In the analyzer repository:

```python
from h3tools.metadata import Savefile
s = Savefile(str(raw_directory / filename))
h = next(h for h in s.heroes if h.owner == color and h.name == hero_name)
actual_mana = h.stats['mana_left']
```

`hero_visits.visited_object_sites(hero.bytes, complete_map_bonus_objects)` reads fixed-site visit masks. Use complete matched map objects, including undiscovered sites: ordering determines bit indexes. `map_stat_visits.json` can contain manually toggled, undated marks; these do not prove a day. Missing metadata means incomplete evidence, not zero visits.

Inspect the current Map Helper and `game_graphics.py` APIs for map matching. Do not transplant binary offsets or coordinate corrections between maps. Ground artifacts, creature sprites, town entrances and Utopias may use different anchors.

## Transition limits

- Spell transitions establish first recorded knowledge/access, not casting. Town Portal alone differs from Town Portal with Advanced/Expert Earth.
- New inventory establishes possession, not pickup location. Assembly can occur without new components. Transfers between owned heroes are not new loot.
- Vanished neutrals may have joined, fled or been killed. Global unit gains and Diplomacy strengthen a recruitment inference but do not replace a battle log.
- Vanished AI heroes may have been defeated, dismissed, fled or surrendered. Inspect ownership and inactive records before assigning credit.
- Coordinate jumps are compatible with spells or transports but do not prove cast count or travel method.
- HP growth may include town purchases, neutral recruitment, upgrades and captured-town garrisons. Week-boundary growth is a separate opportunity.
- Owning all combination components does not make assembly automatically optimal: slots, speed, initiative and spell access have value.

Compare starting factions, positions, hero availability, skill offers and the player's information then. Label replay knowledge and unequal deadlines. For timing rules, distinguish CPU towns from unowned neutral towns; declaration, eligibility and ready dates can differ.
