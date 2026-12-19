#!/usr/bin/env python3
"""Collect branch-aware Heroes III report evidence using the standard library."""
import argparse
import collections
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

NUMBERED = re.compile(r"^([1-9]\d*)([1-4])([1-7])\.(GM[1-8])$", re.I)
STATS = ("attack", "defense", "spell_power", "knowledge")
KEY_SPELLS = ("Town Portal", "Fly", "Dimension Door", "Resurrection", "View Air", "View Earth", "Prayer", "Clone", "Berserk", "Chain Lightning")


def numbered(filename):
    m = NUMBERED.fullmatch(filename)
    return ((int(m[1])-1)*28+(int(m[2])-1)*7+int(m[3]), m[4].upper()) if m else None


def entries(value):
    return list(value.values()) if isinstance(value, dict) else list(value or [])


def artifacts(hero):
    a = hero.get("artifacts", {})
    return [v for v in list(a.get("equipped", {}).values()) + a.get("backpack", []) if isinstance(v, str)]


def dump_csv(path, rows):
    if not rows:
        path.write_text("")
        return
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    cfg = json.loads(args.config.read_text())
    repo = Path(cfg.get("repository", Path.cwd())).resolve()
    sys.path.insert(0, str(repo))
    facts = {"title": cfg.get("title", "Heroes III game analysis"), "runs": [], "notes": []}
    unit_file = repo / "unit_stats.json"
    facts["units"] = json.loads(unit_file.read_text()).get("units", []) if unit_file.exists() else []
    daily, heroes_csv, milestones, used_ids = [], [], [], set()
    for spec in cfg.get("runs", []):
        run_id = spec["id"]
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", run_id) or run_id in used_ids:
            raise ValueError(f"Invalid or duplicate run ID: {run_id}")
        used_ids.add(run_id)
        folder = Path(spec["directory"]).resolve()
        source = folder / "combined_player_data.json"
        source_bytes = source.read_bytes()
        records = json.loads(source_bytes)
        candidates = [(numbered(r.get("filename", "")), r) for r in records]
        candidates = [(n, r) for n, r in candidates if n]
        if not candidates:
            raise ValueError(f"No numbered snapshots: {folder}")
        suffixes = collections.Counter(n[1] for n, _ in candidates)
        suffix = spec.get("save_suffix")
        suffix = suffix.upper().lstrip(".") if suffix else sorted(suffixes, key=lambda s: (-suffixes[s], s))[0]
        selected = {}
        for (day, series), record in candidates:
            if series != suffix:
                continue
            if day in selected:
                raise ValueError(f"Duplicate day {day} in {run_id}/{suffix}; choose a single branch")
            selected[day] = record
        if not selected:
            raise ValueError(f"Suffix {suffix} has no snapshots in {run_id}")
        end = spec.get("end_day", max(selected))
        if end not in selected:
            raise ValueError(f"Requested day {end} absent in {run_id}/{suffix}; available endpoint {max(selected)}")
        selected = {day: r for day, r in sorted(selected.items()) if day <= end}
        color = spec["player"]
        final = selected[end].get("players", {}).get(color)
        if not final:
            raise ValueError(f"Player {color} absent at {run_id} day {end}")
        final_heroes = entries(final.get("heroes"))
        if not final_heroes:
            raise ValueError(f"No final heroes for {run_id}; select a pre-defeat endpoint")
        hero_name = spec.get("hero") or max(final_heroes, key=lambda h: h.get("army_strength", 0))["name"]
        commander = next((h for h in final_heroes if h["name"] == hero_name), None)
        if commander is None:
            raise ValueError(f"Commander {hero_name} absent at {run_id} day {end}")
        run = {"id": run_id, "label": spec.get("label", run_id), "player": color,
               "source": str(source), "source_sha256": hashlib.sha256(source_bytes).hexdigest(),
               "save_suffix": suffix, "start_day": min(selected), "end_day": end,
               "missing_days": sorted(set(range(min(selected), end+1))-set(selected)),
               "main_hero": commander, "actual_mana": None,
               "final_player": {k: v for k, v in final.items() if k != "fog_of_war"},
               "daily": [], "hero_activity": [], "milestones": [], "notes": []}
        run["final_player"]["heroes"] = final_heroes
        if run["missing_days"]:
            run["notes"].append("Events across missing days are bounded by snapshots, not exactly dated.")
        activity, seen, old_towns = {}, set(), set()
        old_utopias = None

        def event(day, kind, subject, detail=""):
            row = {"run": run_id, "day": day, "event": kind, "subject": subject, "detail": detail}
            run["milestones"].append(row)
            milestones.append(row)

        for day, record in selected.items():
            p = record.get("players", {}).get(color)
            if p is None:
                raise ValueError(f"Missing player {color} on day {day} in {run_id}")
            hs = entries(p.get("heroes"))
            h = next((v for v in hs if v["name"] == hero_name), {})
            info = record.get("game_info", {})
            size, levels = info.get("map_size"), info.get("levels")
            cells = size*size*levels if isinstance(size, int) and isinstance(levels, int) else None
            explored = p.get("tiles_explored")
            row = {"run": run_id, "day": day, "filename": record["filename"],
                   "army_hp": p.get("total_hitpoints"), "army_strength": p.get("total_strength"),
                   "towns": p.get("town_count", len(p.get("towns", []))),
                   "mines": p.get("mines", {}).get("total_mines"), "utopias": p.get("visited_utopias"),
                   "explored_pct": explored/cells*100 if explored is not None and cells else None,
                   "gold": p.get("resources", {}).get("gold"), "gems": p.get("resources", {}).get("gems"),
                   "main_level": h.get("level"), "main_xp": h.get("experience"),
                   "main_hp": h.get("army_hitpoints"), "main_strength": h.get("army_strength")}
            for key in STATS:
                row[key] = h.get("primary_skills", {}).get(key)
                row["permanent_"+key] = h.get("permanent_primary_skills", {}).get(key)
            run["daily"].append(row)
            daily.append(row)
            for v in hs:
                name = v["name"]
                a = activity.setdefault(name, {"name": name, "first_day": day, "last_day": day,
                    "first_xp": v.get("experience"), "last_xp": v.get("experience"),
                    "max_strength": 0, "days_over_150k": 0, "positions": set()})
                a["last_day"], a["last_xp"] = day, v.get("experience")
                strength = v.get("army_strength") or 0
                a["max_strength"] = max(a["max_strength"], strength)
                a["days_over_150k"] += int(strength > 150000)
                pos = v.get("coords", {})
                if isinstance(pos, dict) and all(isinstance(pos.get(k), int) for k in ["x", "y", "z"]):
                    a["positions"].add((pos["x"], pos["y"], pos["z"]))
                heroes_csv.append({"run": run_id, "day": day, "hero": name, "level": v.get("level"),
                    "xp": v.get("experience"), "army_hp": v.get("army_hitpoints"), "army_strength": strength,
                    "coords": json.dumps(pos, separators=(",", ":"))})
                items = [("Hero first recorded", name, "")]
                for spell in KEY_SPELLS:
                    if spell in v.get("spells", []):
                        items.append(("Learned spell first recorded", name, spell))
                    if spell in v.get("spells", []) or spell in v.get("artifact_spells", []):
                        items.append(("Spell access first recorded", name, spell))
                for skill in v.get("secondary_skills", []):
                    if skill.get("level") == "Expert":
                        items.append(("Expert skill first recorded", name, skill["name"]))
                if isinstance(pos, dict) and pos.get("z") == 1:
                    items.append(("Underground endpoint first recorded", name, "Not necessarily first entry"))
                for kind, subject, detail in items:
                    key = (kind, subject, detail)
                    if key not in seen:
                        seen.add(key)
                        event(day, kind, subject, detail)
            towns = {t["name"] for t in p.get("towns", [])}
            for town in sorted(towns-old_towns):
                event(day, "Town ownership recorded", town, "Initial/recaptured if not a new conquest")
            old_towns = towns
            u = p.get("visited_utopias")
            if u is not None and old_utopias is not None and u > old_utopias:
                event(day, "Utopia count increased", color, str(u))
            old_utopias = u
            if row["explored_pct"] is not None and row["explored_pct"] >= 100 and "full-map" not in seen:
                seen.add("full-map")
                event(day, "Full map revealed", color, "Visibility is not physical travel")
        for a in activity.values():
            a["unique_endpoints"] = len(a.pop("positions"))
            a["xp_change"] = a["last_xp"]-a["first_xp"] if a["last_xp"] is not None and a["first_xp"] is not None else None
            run["hero_activity"].append(a)
        manifest_path = folder / ".incremental_state.json"
        try:
            manifest = json.loads(manifest_path.read_text())
            raw_file = Path(manifest["source_directory"]) / selected[end]["filename"]
            from h3tools.metadata import Savefile
            save = Savefile(str(raw_file))
            raw_hero = next(v for v in save.heroes if v.name == hero_name and v.owner == color)
            run["actual_mana"] = raw_hero.stats.get("mana_left")
        except Exception as exc:  # Raw enrichment is optional; retain valid processed evidence.
            run["notes"].append(f"Actual mana unavailable ({type(exc).__name__}); do not infer it from Knowledge.")
        run["trivia_candidates"] = {
            "final_creature_count": sum(v.get("count", 0) for v in commander.get("army", [])),
            "final_level": commander.get("level"), "actual_mana": run["actual_mana"],
            "backpack_combinations_to_review": [v for v in artifacts(commander) if v in ["Elixir of Life", "Ironfist of the Ogre", "Golden Goose", "Bow of the Sharpshooter"] and v in commander.get("artifacts", {}).get("backpack", [])]}
        facts["runs"].append(run)
    if not facts["runs"]:
        raise ValueError("Configuration has no runs")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out/"facts.json").write_text(json.dumps(facts, indent=2), encoding="utf-8")
    for name, rows in [("daily", daily), ("heroes", heroes_csv), ("milestones", milestones)]:
        dump_csv(args.out/f"{name}.csv", rows)
    print(json.dumps({"output": str(args.out.resolve()), "runs": [{"id": r["id"], "day": r["end_day"], "hero": r["main_hero"]["name"], "mana": r["actual_mana"]} for r in facts["runs"]]}))


if __name__ == "__main__":
    main()
