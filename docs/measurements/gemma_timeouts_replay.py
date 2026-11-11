"""Replay archived turn prompts to gemma on aspen, streaming with a token cap; save each streamed reply.

Usage: uv run python docs/measurements/gemma_timeouts_replay.py <run history dir> <out dir> <max_tokens> <t1,t2,...>
Each t is a turn record time; the nearest record is replayed, 20 s apart.
"""
import base64, io, json, sys, time
from pathlib import Path
import numpy as np
from PIL import Image
from pimlo.config import load_settings
from pimlo.planner_client import PlannerClient, PlannerError
from pimlo.replay import iter_records
from pimlo.screen import grid_png
from pimlo import slow_brain

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

hist, out_dir, max_tokens = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
targets = [float(x) for x in sys.argv[4].split(",")]
s = load_settings()
client = PlannerClient("http://100.64.0.1:1234", "google/gemma-4-26b-a4b-qat", s.bonsai_server_api_key, 150)
recs = list(iter_records([hist]))
for tgt in targets:
    rec = min(recs, key=lambda r: abs(r["t"] - tgt))
    png = base64.b64decode(rec["frame"]["png"])
    frame = np.array(Image.open(io.BytesIO(png)).convert("RGB"))
    img = grid_png(frame, every=GB.grid_px)
    system = rec["system"]["text"] if isinstance(rec["system"], dict) else rec["system"]
    user = rec["user"]
    last = [""]
    t0 = time.monotonic()
    try:
        res = client.complete_json(system, user, img, slow_brain.schema(GB.buttons), max_tokens=max_tokens, reasoning="off",
                                   on_partial=lambda p: last.__setitem__(0, p))
        status = f"ok ct={res.completion_tokens} lat={res.latency_s:.1f}"
    except PlannerError as e:
        status = f"error {e} after {time.monotonic()-t0:.1f}s"
    print(round(rec["t"], 1), status, "chars", len(last[0]))
    (out_dir / f"out-{int(rec['t'])}-{max_tokens}.txt").write_text(last[0])
    time.sleep(20)
