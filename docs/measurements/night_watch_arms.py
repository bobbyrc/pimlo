"""Cumulative coverage of a bench arm at fixed minutes from its start. Usage: python3 arm.py RUN_DIR"""
import json, sys

run = sys.argv[1]
ev = [json.loads(l) for l in open(f"{run}/events.jsonl") if l.strip()]
prog = [json.loads(l) for l in open(f"{run}/progress.jsonl") if l.strip()]
t0 = ev[0]["t"]
rows = []
for m in (15, 30, 60, 90, 120):
    cut = t0 + m * 60
    if cut > ev[-1]["t"] + 30:
        break
    P = [p for p in prog if p["t"] <= cut]
    tiles = {((p.get("state") or {}).get("map_id"), (p.get("state") or {}).get("x"), (p.get("state") or {}).get("y")) for p in P if p.get("state")}
    E = [e for e in ev if e["t"] <= cut]
    rows.append({
        "min": m,
        "turns": sum(1 for e in E if e["kind"] in ("turn", "look")),
        "tiles": len(tiles),
        "maps": len({t[0] for t in tiles}),
        "steps": (P[-1].get("steps") or 0) if P else 0,
        "milestones": (P[-1].get("milestones") or 0) if P else 0, "areas": (P[-1].get("areas") or 0) if P else 0,
        "new_screens": sum(1 for e in E if e["kind"] in ("turn_start", "look_start") and e.get("screen_new")),
        "stuck": sum(1 for e in E if e["kind"] == "stuck"),
        "escalations": sum(1 for e in E if e["kind"] == "escalate"),
    })
for r in rows:
    print(json.dumps(r))
