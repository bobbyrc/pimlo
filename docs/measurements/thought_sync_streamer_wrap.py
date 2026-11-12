# Runs the real streamer and logs one row per composed stream frame: the frame-bus sequence it read,
# and the overlay state it composed. Writes <run-dir>/composed.jsonl. Arguments pass through to
# pimlo.streamer.main, so this is a drop-in for `python -m pimlo.streamer`.
# Measurement harness; used by thought_sync_replay.py. Never connect to Twitch with it.
import json, sys, time
from pathlib import Path

import pimlo.streamer as streamer
from pimlo.framebus import FrameBus
from pimlo.overlay import EventFollower

cur = {"seq": None, "state": None}
rows: list = []

_read = FrameBus.read


def read(self, *a, **k):
    r = _read(self, *a, **k)
    cur["seq"] = r[0]
    return r


FrameBus.read = read

_poll = EventFollower.poll


def poll(self, *a, **k):
    st = _poll(self, *a, **k)
    cur["state"] = st
    return st


EventFollower.poll = poll

_compose = streamer.compose


def compose(panels, frame, *a, **k):
    st = cur["state"]
    row = {"t": time.time(), "seq": cur["seq"]}
    if st is None:
        row.update(turn_t=None, thinking_since=None, thought=None, buttons=None, turns=None, turn_error=None)
    else:
        row.update(turn_t=st.turn_t, thinking_since=st.thinking_since, thought=(st.thought or "")[:80],
                   buttons=list(st.buttons), turns=st.turns, turn_error=st.turn_error,
                   decision_start=getattr(st, "decision_start", None),
                   shot=getattr(st, "decision_shot", None) is not None)
    rows.append(row)
    return _compose(panels, frame, *a, **k)


streamer.compose = compose

argv = sys.argv[1:]
run_dir = Path(argv[argv.index("--run-dir") + 1])
try:
    streamer.main(argv)
finally:
    with open(run_dir / "composed.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print(f"composed rows={len(rows)} -> {run_dir / 'composed.jsonl'}", file=sys.stderr)
