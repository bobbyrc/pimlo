# CPU cost of the streamer's panel path, replaying a run's events in simulated time with the streamer's own
# re-render rule (whatever version of pimlo is imported, so the same script measures before and after).
# usage: thought_sync_render_cost.py RUN_DIR POLL_PERIOD_S [HISTORY_JSONL] [--minutes N]
#   HISTORY_JSONL: add turn_early "frames" from the archived replies (hold + wait, times repeat), as the bot sends.
# Prints polls/s, renders/s, CPU ms per poll and per render, and compose + animate CPU per frame (with the game tag
# when the version draws one). CPU time (process_time), so other load on the machine does not count.
import json, sys, time, shutil, statistics, tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np

from pimlo import streamer
from pimlo.overlay import EventFollower, animate, compose, render_layer

args = [a for a in sys.argv[1:] if not a.startswith("--")]
src, period = Path(args[0]), float(args[1])
minutes = float(sys.argv[sys.argv.index("--minutes") + 1]) if "--minutes" in sys.argv else 10.0
evs = [json.loads(l) for l in open(src / "events.jsonl")]
evs = [e for e in evs if e["t"] >= evs[-1]["t"] - minutes * 60]
if len(args) > 2:
    recs = [json.loads(l) for l in open(args[2])]
    start = None
    for i, e in enumerate(evs):
        if e["kind"] == "turn_start":
            start = e["t"]
        elif e["kind"] == "turn_early" and start is not None:
            r = min(recs, key=lambda r: abs(r["t"] - start))
            ps = (r.get("answer") or {}).get("presses") or []
            fr = [(p.get("hold", 1) + p.get("wait", 0)) * max(1, p.get("repeat", 1)) for p in ps]
            if len(fr) == len(e.get("buttons", [])):
                evs[i] = {**e, "frames": fr}

if hasattr(streamer, "_marks"):
    def marks(s, wall):
        return streamer._marks(s, wall)
else:
    def marks(s, wall):
        return streamer._thinking_s(s, wall)

tmp = Path(tempfile.mkdtemp())
for name in ("progress.json", "notebook.json", "run.json", "screens.json"):
    if (src / name).exists():
        shutil.copy(src / name, tmp / name)
out = tmp / "events.jsonl"
t0, t1 = evs[0]["t"], evs[-1]["t"]
frame = np.zeros((144, 160, 3), np.uint8)
f = EventFollower(tmp)
i, now, renders, polls = 0, t0, 0, 0
poll_cpu = render_cpu = 0.0
last_key = last_marks = layer = None
thinking_layer = None
with open(out, "w") as w:
    while now < t1:
        while i < len(evs) and evs[i]["t"] <= now:
            w.write(json.dumps(evs[i]) + "\n")
            i += 1
        w.flush()
        c = time.process_time()
        s = f.poll(now, frame)
        poll_cpu += time.process_time() - c
        polls += 1
        key = replace(s, uptime_s=float(int(s.uptime_s)))
        m = marks(s, now)
        if layer is None or key != last_key or m != last_marks:
            c = time.process_time()
            layer = render_layer(s, now)
            render_cpu += time.process_time() - c
            renders += 1
            last_key, last_marks = key, m
            if getattr(layer, "tag", None) is not None and thinking_layer is None:
                thinking_layer = layer
        now += period
dur = t1 - t0
sample = thinking_layer or layer
comp = []
for k in range(600):
    c = time.process_time()
    o = np.ascontiguousarray(compose(sample.img, frame))
    animate(o, sample, t1 + k / 30)
    o.tobytes()
    comp.append(time.process_time() - c)
comp_ms = 1000 * statistics.mean(comp)
print(json.dumps({
    "version": "marks" if hasattr(streamer, "_marks") else "thinking_s", "sim_s": round(dur), "turns":
    sum(e["kind"] == "turn" for e in evs), "polls_per_s": round(polls / dur, 1), "renders_per_s": round(renders / dur, 2),
    "poll_cpu_ms": round(1000 * poll_cpu / polls, 3), "render_cpu_ms": round(1000 * render_cpu / max(1, renders), 1),
    "panel_cpu_ms_per_frame": round(1000 * (poll_cpu + render_cpu) / (dur * 30), 2),
    "compose_animate_cpu_ms": round(comp_ms, 2), "with_tag": getattr(sample, "tag", None) is not None,
    "frame_cpu_ms_avg": round(comp_ms + 1000 * (poll_cpu + render_cpu) / (dur * 30), 2),
    "worst_frame_cpu_ms": round(comp_ms + 1000 * render_cpu / max(1, renders), 1)}))
shutil.rmtree(tmp)
