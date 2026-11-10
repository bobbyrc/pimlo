"""How often a thought copies one of the previous 6 thoughts (word Jaccard >= 0.6), per window."""
import json, sys, re
path = sys.argv[1]; cuts = [float(x) for x in sys.argv[2:]]
REN = {"look": "turn"}
ths = []
for l in open(path):
    try: e = json.loads(l)
    except ValueError: continue
    if REN.get(e.get("kind"), e.get("kind")) == "turn" and e.get("thought"): ths.append((e["t"], e["thought"]))
w = lambda s: set(re.findall(r"[a-z']+", s.lower()))
def jac(a, b): a, b = w(a), w(b); return len(a & b) / max(1, len(a | b))
for lo, hi in zip(cuts, cuts[1:] + [1e18]):
    xs = [(i, t, s) for i, (t, s) in enumerate(ths) if lo <= t < hi]
    if not xs: continue
    cp = sum(max((jac(s, ths[j][1]) for j in range(max(0, i - 6), i)), default=0) >= 0.6 for i, t, s in xs)
    still = sum(bool(re.match(r"\W*(i am |i'm )?still\b|.*\bstill (stuck|in)\b", s, re.I)) for _, _, s in xs)
    print(f"window {lo:.0f}-{hi if hi < 1e17 else 'end'}: turns {len(xs)}, copies a recent thought {100*cp/len(xs):.0f}%, says 'still' {100*still/len(xs):.0f}%")
