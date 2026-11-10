"""Measurement only: how often a thought says the bot is in a dialogue while the screen it was given
has no text box (bottom third of the screen mostly light). Uses the pairs built by sheets.py's logic."""
import json, sys, glob, re
import numpy as np
from PIL import Image
live = sys.argv[1]
evs = [json.loads(l) for l in open(f"{live}/events.jsonl")]
starts = [e for e in evs if e["kind"] == "turn_start"]; turns = [e for e in evs if e["kind"] == "turn"]
n = box = said = stale = 0
for d in sorted(glob.glob(f"{live}/turn-*")):
    mt = float(d.split("turn-")[1]); st = min(starts, key=lambda e: abs(e["t"] - mt))
    tu = next((e for e in turns if e["t"] > st["t"]), None)
    if abs(st["t"] - mt) > 1 or tu is None: continue
    g = np.asarray(Image.open(f"{d}/turn.png").convert("L"))
    has_box = (g[-130:-10, 20:-20] > 200).mean() > 0.5
    says = bool(re.search(r"dialog|conversation|text box|textbox", tu["thought"], re.I))
    n += 1; box += has_box; said += says; stale += says and not has_box
print(f"turns {n}; text box on screen {box}; thought says dialogue {said}; says dialogue with no text box {stale}")
