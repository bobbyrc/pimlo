"""Thought length, one-sentence share and latency per window (the PR A comparison)."""
import json, sys, statistics as st
path, cuts = sys.argv[1], [float(x) for x in sys.argv[2:]]
xs = []
for l in open(path):
    try: e = json.loads(l)
    except ValueError: continue
    if e.get("kind") == "turn" and e.get("thought"): xs.append(e)
for lo, hi in zip(cuts, cuts[1:] + [1e18]):
    w = [e for e in xs if lo <= e["t"] < hi]
    if not w: continue
    n = sorted(len(e["thought"]) for e in w)
    one = sum(e["thought"].count(". ") == 0 for e in w)  # no sentence break inside the text
    print(f"window {lo:.0f}-{hi if hi < 1e17 else 'end'}: turns {len(w)}, median chars {st.median(n)}, p90 chars {n[int(.9 * len(n))]}, "
          f"one sentence {100 * one / len(w):.0f}%, median latency {st.median(e['latency_s'] for e in w):.1f} s")
