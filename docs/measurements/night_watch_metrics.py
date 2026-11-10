"""Night-watch snapshot metrics. Usage: python3 nw.py RUN_DIR WINDOW_MIN [OUT_JSON]"""
import collections, json, re, statistics, sys, time

run, win = sys.argv[1], float(sys.argv[2]) * 60
STOP = set("a an the i to of and or in on at is it my me be for from with this that then so as by am are should will need now".split())
MAP = {"look": "turn", "look_start": "turn_start", "look_failed": "turn_failed", "look_discarded": "turn_discarded"}

ev = []
for l in open(f"{run}/events.jsonl"):
    try:
        e = json.loads(l)
    except ValueError:
        continue
    e["kind"] = MAP.get(e["kind"], e["kind"])
    ev.append(e)
now = ev[-1]["t"]
since = now - win
W = [e for e in ev if e["t"] >= since]
hrs = win / 3600
K = collections.Counter(e["kind"] for e in W)
turns = [e for e in W if e["kind"] == "turn"]
starts = [e for e in W if e["kind"] == "turn_start"]
lat = [e["latency_s"] for e in turns if "latency_s" in e]
presses = [len(e.get("buttons") or []) for e in turns]
stuck = collections.Counter(e.get("reason", "?") for e in W if e["kind"] == "stuck")
esc = sum(1 for e in starts if e.get("escalated"))
new_screens = sum(1 for e in starts if e.get("screen_new"))

def ws(s):
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP}

th = [e.get("thought") or "" for e in turns]
sets = [ws(t) for t in th]
near = [max((len(sets[i] & sets[j]) / len(sets[i] | sets[j]) if sets[i] | sets[j] else 1.0
             for j in range(max(0, i - 6), i)), default=0) >= 0.6 for i in range(len(th))]
big = collections.Counter()
for t in th:
    w = [x for x in re.findall(r"[a-z0-9]+", t.lower()) if x not in STOP]
    big.update({f"{a} {b} {c}" for a, b, c in zip(w, w[1:], w[2:])})

prog = []
for l in open(f"{run}/progress.jsonl"):
    try:
        prog.append(json.loads(l))
    except ValueError:
        pass
pw = [p for p in prog if p["t"] >= since]
tiles = {((p.get("state") or {}).get("map_id"), (p.get("state") or {}).get("x"), (p.get("state") or {}).get("y")) for p in pw}
maps = collections.Counter((p.get("state") or {}).get("map") for p in pw)
p0, p1 = (pw[0], pw[-1]) if pw else (prog[-1], prog[-1])
nb = json.load(open(f"{run}/notebook.json"))
drops = sum(len(e.get("ids", [])) for e in W if e["kind"] == "notebook_drop")
ops = collections.Counter(o.split()[0] for e in turns for o in (e.get("notebook_ops") or []))
probs = sum(1 for e in turns if e.get("problems"))
goals = collections.Counter(e.get("goal") for e in turns)
gap = max((b["t"] - a["t"] for a, b in zip(turns, turns[1:])), default=0)
r = {
    "at": time.strftime("%H:%M", time.localtime(now)), "window_min": win / 60,
    "turns_total": p1["turns"], "turns": len(turns), "turns_per_h": round(len(turns) / hrs),
    "lat_med": round(statistics.median(lat), 1) if lat else None,
    "lat_p90": round(sorted(lat)[int(len(lat) * .9)], 1) if lat else None,
    "max_turn_gap_s": round(gap),
    "stuck_per_h": {k: round(v / hrs, 1) for k, v in stuck.items()},
    "esc_per_h": round(esc / hrs, 1), "timeouts_per_h": round(sum(1 for e in turns if any("timeout" in str(x) for x in (e.get("problems") or []))) / hrs, 1), "new_screen_share": round(new_screens / max(1, len(starts)), 2),
    "nopress_share": round(sum(1 for p in presses if p == 0) / max(1, len(presses)), 2),
    "mean_presses": round(statistics.mean(presses), 2) if presses else None,
    "steps_delta": (p1.get("steps") or 0) - (p0.get("steps") or 0), "milestones": p1["milestones"], "areas": p1["areas"],
    "tiles_in_window": len(tiles), "tiles_per_h": round(len(tiles) / hrs, 1), "steps_per_h": round(((p1.get("steps") or 0) - (p0.get("steps") or 0)) / hrs, 1), "maps": dict(maps.most_common(4)),
    "loc": f'{p1["state"].get("map")} ({p1["state"].get("x")},{p1["state"].get("y")})',
    "party": p1["state"].get("party"), "flags": p1["state"].get("event_flags_set"),
    "nearcopy6": round(sum(near) / max(1, len(near)), 2),
    "themes": big.most_common(5),
    "nb_chars": len(json.dumps(nb.get("entries", []))), "nb_entries": len(nb.get("entries", [])),
    "nb_mean_votes": round(statistics.mean([x.get("votes", 0) for x in nb.get("entries", [])] or [0]), 2),
    "nb_routines": len(nb.get("routines", [])), "nb_named": len(nb.get("named", [])),
    "nb_ops": dict(ops), "nb_dropped": drops, "turns_with_problems": round(probs / max(1, len(turns)), 2),
    "goal_top": goals.most_common(2), "goal_now": nb.get("goal"),
    "kinds": {k: K[k] for k in ("history_failed", "progress_suspect", "fatal", "start", "resume", "turn_failed", "operator", "command") if K[k]},
}
print(json.dumps(r, indent=1, default=str))
if len(sys.argv) > 3:
    json.dump(r, open(sys.argv[3], "w"), default=str)
