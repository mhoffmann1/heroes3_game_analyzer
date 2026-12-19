#!/usr/bin/env python3
"""Draw adaptive, offline SVG figures from collect_evidence.py output."""
import argparse
import html
import json
import math
from pathlib import Path

PALETTE = ["#a43e47", "#245c9e", "#167b72", "#86528f"]
INK, MUTED, GRID = "#24374b", "#516376", "#dce3e9"
W = 800


def esc(s):
    return html.escape(str(s))


def label(x, y, value, size=13, anchor="start", color=INK):
    size = max(14, size)  # About 8.8 pt when the 800-unit chart prints at 178 mm.
    return f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" text-anchor="{anchor}" fill="{color}">{esc(value)}</text>'


def line(x1, y1, x2, y2, color=GRID, width=1, dash=""):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{color}" stroke-width="{width}"{d}/>'


def compact(n):
    if abs(n) >= 1e6:
        return f"{n/1e6:.2f}m"
    if abs(n) >= 1000:
        return f"{n/1000:.1f}k"
    return f"{n:g}"


def short(s, n=23):
    return s if len(s) <= n else s[:n-1]+"…"


def nice_step(span):
    raw = max(span/4, 0.0001)
    base = 10**math.floor(math.log10(raw))
    return next(v*base for v in [1, 2, 2.5, 5, 10] if v*base >= raw)


def legend(runs):
    out = []
    for i, r in enumerate(runs):
        x = 20 + i*195
        out.extend([line(x, 15, x+22, 15, r["color"], 3, "5 3" if i%2 else ""), label(x+28, 19, short(r["label"]), 12)])
    return out


def series_chart(runs, key, unit):
    valid = [(r, [(d["day"], d[key]) for d in r["daily"] if isinstance(d.get(key), (int, float))]) for r in runs]
    valid = [(r, points) for r, points in valid if points]
    if not valid:
        return None
    left, right, top, bottom = 68, 620, 55, 269
    lo_day = min(p[0] for _, points in valid for p in points)
    hi_day = max(p[0] for _, points in valid for p in points)
    vals = [p[1] for _, points in valid for p in points]
    step = nice_step(max(vals)-min(0, min(vals)))
    lo = math.floor(min(0, min(vals))/step)*step
    hi = max(lo+step, math.ceil(max(vals)/step)*step)
    x = lambda d: left+(d-lo_day)/max(1, hi_day-lo_day)*(right-left)
    y = lambda n: bottom-(n-lo)/(hi-lo)*(bottom-top)
    out = legend([r for r, _ in valid])+[label(left, 43, unit, 12, color=MUTED)]
    for i in range(round((hi-lo)/step)+1):
        v = lo+i*step
        out.extend([line(left, y(v), right, y(v)), label(left-8, y(v)+4, compact(v), 12, "end", MUTED)])
    ticks = sorted({round(lo_day+(hi_day-lo_day)*i/5) for i in range(6)})
    for d in ticks:
        out.extend([line(x(d), bottom, x(d), bottom+4), label(x(d), bottom+22, d, 12, "middle", MUTED)])
    out.append(label((left+right)/2, 315, "Turn", 12, "middle", MUTED))
    endpoints = []
    for i, (r, points) in enumerate(valid):
        segments, segment, prev = [], [], None
        for day, val in points:
            if prev is not None and day != prev+1:
                segments.append(segment)
                segment = []
            segment.append((day, val))
            prev = day
        segments.append(segment)
        for segment in segments:
            coords = " ".join(f"{x(d):.2f},{y(v):.2f}" for d, v in segment)
            dash = ' stroke-dasharray="5 3"' if i%2 else ""
            out.append(f'<polyline points="{coords}" fill="none" stroke="{r["color"]}" stroke-width="2.6"{dash}/>')
            for d, v in [segment[0], segment[-1]]:
                out.append(f'<circle cx="{x(d):.2f}" cy="{y(v):.2f}" r="3" fill="{r["color"]}"/>')
        day, val = points[-1]
        endpoints.append((y(val), r, day, val))
    endpoints.sort(key=lambda a: a[0])
    positions = []
    for desired_y, _, _, _ in endpoints:
        positions.append(max(top+3, desired_y, positions[-1]+18 if positions else top+3))
    if positions and positions[-1] > bottom-3:
        positions = [p-(positions[-1]-(bottom-3)) for p in positions]
    for ly, (_, r, day, val) in zip(positions, endpoints):
        out.extend([line(x(day), y(val), right+8, ly, r["color"]), label(right+12, ly+4, f"{short(r['label'], 13)}: {compact(val)}", 12, color=r["color"])])
    return 325, out


def grouped_bars(runs, names, values, units):
    left, right, top = 215, 690, 45
    max_value = max((values(r, name) or 0 for r in runs for name in names), default=0)
    step = max(1, nice_step(max_value))
    maximum = max(step, math.ceil(max_value/step)*step)
    x = lambda v: left+v/maximum*(right-left)
    row_height = len(runs)*15+12
    height = top+len(names)*row_height+40
    out = legend(runs)
    for tick in range(round(maximum/step)+1):
        v = step*tick
        out.extend([line(x(v), top-8, x(v), height-38), label(x(v), height-17, compact(v), 12, "middle", MUTED)])
    for i, name in enumerate(names):
        y = top+i*row_height
        out.append(label(left-12, y+13, short(name, 25), 12, "end"))
        for j, r in enumerate(runs):
            v = values(r, name)
            if v is None:
                continue
            width = x(v)-left
            if width > 0:
                out.append(f'<rect x="{left}" y="{y+j*15}" width="{width:.2f}" height="10" fill="{r["color"]}"/>')
            out.append(label(x(v)+6, y+j*15+10, compact(v), 11, color=r["color"]))
    return height, out


def stats_panels(runs, field):
    stats = [("attack", "Attack"), ("defense", "Defense"), ("spell_power", "Spell Power"), ("knowledge", "Knowledge")]
    values = [r["main_hero"].get(field, {}).get(k) for r in runs for k, _ in stats]
    if not any(isinstance(v, (int, float)) for v in values):
        return None
    maximum = max(1, max(v for v in values if isinstance(v, (int, float))))
    out = legend(runs)
    panel_h = 78+len(runs)*25
    for idx, (key, title) in enumerate(stats):
        px, py = 15+(idx%2)*395, 35+(idx//2)*panel_h
        out.append(label(px, py+17, title, 15))
        for j, r in enumerate(runs):
            v = r["main_hero"].get(field, {}).get(key)
            yy = py+37+j*25
            out.append(label(px+110, yy+11, short(r["label"], 14), 11, "end"))
            if v is None:
                out.append(label(px+125, yy+11, "Unknown", 11, color=MUTED))
            else:
                width = v/maximum*205
                out.append(f'<rect x="{px+120}" y="{yy}" width="{width:.2f}" height="15" fill="{r["color"]}"/>')
                out.append(label(px+127+width, yy+12, v, 12, color=r["color"]))
    return 45+panel_h*2, out


def spell_chart(run):
    accesses = {m["detail"]: m["day"] for m in run["milestones"] if m["event"] == "Spell access first recorded" and m["subject"] == run["main_hero"]["name"]}
    learned = {m["detail"]: m["day"] for m in run["milestones"] if m["event"] == "Learned spell first recorded" and m["subject"] == run["main_hero"]["name"]}
    if not accesses:
        return None
    start, end = run["start_day"], run["end_day"]
    x = lambda d: 220+(d-start)/max(1, end-start)*500
    out = [label(20, 20, run["label"]+" · "+run["main_hero"]["name"], 14), label(20, 43, "Filled circle: first access; diamond: later learned", 12, color=MUTED)]
    for i, (name, day) in enumerate(sorted(accesses.items(), key=lambda a: (a[1], a[0]))):
        yy = 66+i*29
        out.extend([label(205, yy+5, name, 12, "end"), line(x(start), yy, x(end), yy)])
        out.append(f'<circle cx="{x(day):.2f}" cy="{yy}" r="4" fill="{run["color"]}"/>')
        out.append(label(x(day)+8, yy-5, day, 11, color=run["color"]))
        if name in learned and learned[name] != day:
            px = x(learned[name])
            out.append(f'<path d="M {px} {yy-5} l 5 5 l -5 5 l -5 -5 z" fill="{run["color"]}"/>')
    yy = 75+len(accesses)*29
    out.extend([label(x(start), yy, start, 12), label(x(end), yy, end, 12, "end"), label(470, yy, "Turn", 12, "middle")])
    return yy+12, out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--facts", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    facts = json.loads(args.facts.read_text())
    runs = facts["runs"]
    for i, r in enumerate(runs):
        r["color"] = PALETTE[i%len(PALETTE)]
    args.out.mkdir(parents=True, exist_ok=True)
    index, fragments = [], []

    def save(name, title, caption, result):
        if result is None:
            return
        height, body = result
        content = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {height}" role="img" aria-labelledby="{name}-title {name}-desc" style="font-family:DejaVu Sans,Arial,sans-serif"><title id="{name}-title">{esc(title)}</title><desc id="{name}-desc">{esc(caption)}</desc>'+"".join(body)+"</svg>"
        (args.out/f"{name}.svg").write_text(content, encoding="utf-8")
        index.append({"id": name, "title": title, "caption": caption, "file": f"{name}.svg", "evidence": str(args.facts.resolve())})
        fragments.append(f'<figure id="figure-{name}"><h3>{esc(title)}</h3>{content}<figcaption>{esc(caption)}</figcaption></figure>')

    for offset in range(0, len(runs), 4):
        batch = runs[offset:offset+4]
        suffix = f"-{offset//4+1}" if len(runs)>4 else ""
        for key, title, unit, caption in [
            ("army_hp", "Kingdom army growth", "Base army HP", "All owned heroes and town garrisons. Transfers alone do not create HP; combat modifiers are excluded."),
            ("towns", "Town control", "Owned towns", "End-of-save ownership; captures and losses may occur within a turn."),
            ("explored_pct", "Map revelation", "Explored map (%)", "Revealed area, not physical distance traveled. Grail effects can cause abrupt jumps."),
            ("main_level", "Commander development", "Hero level", "The final commander tracked backward, not whichever hero was strongest each day."),
            ("gold", "Gold available", "Gold stock", "Resource stock, not cumulative income or spending."),
            ("gems", "Gem availability", "Gem stock", "Resource stock; changes include trades, rewards, construction, upgrades and recruitment.")]:
            save(key+suffix, title, caption, series_chart(batch, key, unit))
        save("permanent-stats"+suffix, "Final permanent primary stats", "Equipment excluded. Unknown values are not zero.", stats_panels(batch, "permanent_primary_skills"))
        save("displayed-stats"+suffix, "Final displayed primary stats", "Stats with the saved equipment. Passive combat effects are not fully represented.", stats_panels(batch, "primary_skills"))
        armies = {r["id"]: {} for r in batch}
        for r in batch:
            for a in r["main_hero"].get("army", []):
                armies[r["id"]][a["name"]] = armies[r["id"]].get(a["name"], 0)+a["count"]
        names = sorted({n for army in armies.values() for n in army})
        for chunk in range(0, len(names), 8):
            save(f"final-stacks{suffix}-{chunk//8+1}", "Final commander stacks", "Compare the same unit type across runs. Different creature types do not have equal combat value.", grouped_bars(batch, names[chunk:chunk+8], lambda r, n: armies[r["id"]].get(n, 0), "Creatures"))
    for r in runs:
        hs = sorted(r["final_player"].get("heroes", []), key=lambda h: h.get("army_hitpoints", 0), reverse=True)[:8]
        vals = {h["name"]: h.get("army_hitpoints") for h in hs}
        save("army-allocation-"+r["id"], r["label"]+": army allocation", "Up to eight largest endpoint hero armies; garrisons excluded. Holding troops does not prove an independent combat role.", grouped_bars([r], list(vals), lambda run, n: vals[n], "HP"))
        save("spell-access-"+r["id"], "Commander spell access", "First recorded availability, not first cast. Later loss of artifact-provided access is not shown.", spell_chart(r))
    (args.out/"index.json").write_text(json.dumps(index, indent=2))
    (args.out/"figures.html").write_text("\n".join(fragments), encoding="utf-8")
    print(json.dumps({"figures": len(index), "output": str(args.out.resolve())}))


if __name__ == "__main__":
    main()
