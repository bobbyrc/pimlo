# CPU cost of the streamer poll+render path; usage: thought_sync_render_cost.py RUN_DIR POLL_PERIOD_S old|new
import json, sys, time, shutil, tempfile
from dataclasses import replace
from pathlib import Path
from pimlo.overlay import EventFollower, render_layer
from pimlo.streamer import _thinking_s
src = Path(sys.argv[1]); period = float(sys.argv[2]); new_rule = sys.argv[3] == "new"
evs = [json.loads(l) for l in open(src / "events.jsonl")]
tmp = Path(tempfile.mkdtemp()); out = tmp / "events.jsonl"
t0, t1 = evs[0]["t"], evs[-1]["t"]
f = EventFollower(tmp); i = 0; now = t0; renders = polls = 0; poll_cpu = render_cpu = 0.0
last_key = last_th = None; last_render = -1e9
with open(out, "w") as w:
    while now < t1:
        while i < len(evs) and evs[i]["t"] <= now:
            w.write(json.dumps(evs[i]) + "\n"); i += 1
        w.flush()
        c = time.process_time(); s = f.poll(now); poll_cpu += time.process_time() - c; polls += 1
        key = replace(s, uptime_s=float(int(s.uptime_s)))
        if new_rule:
            th = _thinking_s(s, now); due = key != last_key or th != last_th
        else:
            due = key != last_key or (s.thinking_since is not None and now - last_render >= 1.0)
        if due:
            c = time.process_time(); render_layer(s, now); render_cpu += time.process_time() - c; renders += 1
            last_key = key; last_render = now
            if new_rule: last_th = th
        now += period
dur = t1 - t0
print(f"period={period} rule={'new' if new_rule else 'old'} sim_s={dur:.0f} polls/s={polls/dur:.1f} renders/s={renders/dur:.2f} "
      f"poll_ms={1000*poll_cpu/polls:.2f} render_ms={1000*render_cpu/max(1,renders):.1f} "
      f"cpu_ms_per_stream_frame={1000*(poll_cpu+render_cpu)/(dur*30):.2f}")
shutil.rmtree(tmp)
