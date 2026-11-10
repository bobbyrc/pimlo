"""Per-turn timeline: classify what started each turn and whether the previous turn's presses had run."""
import json, sys, datetime, collections
path, since = sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 0
REN = {"look_start": "turn_start", "look": "turn", "look_failed": "turn_failed", "look_discarded": "turn_discarded"}
evs = []
for line in open(path):
    try: e = json.loads(line)
    except ValueError: continue
    e["kind"] = REN.get(e.get("kind"), e.get("kind"))
    if e.get("t", 0) >= since: evs.append(e)
rows, last_turn, last_start, between = [], None, None, []
for e in evs:
    k = e["kind"]
    if k == "turn_start":
        gap_turn = e["t"] - last_turn["t"] if last_turn else None
        gap_start = e["t"] - last_start["t"] if last_start else 0.0
        kinds = collections.Counter(x["kind"] for x in between)
        npress = last_turn.get("presses", 0) if last_turn else 0
        if last_turn is None: cls = "first"
        elif kinds.get("operator"): cls = "operator"
        elif kinds.get("handback"): cls = "handback"
        elif kinds.get("turn_failed"): cls = "after_fail"
        elif kinds.get("stuck") and npress: cls = "stuck, no settle"  # the stuck path never waits for the presses
        elif gap_turn < 0.1 and npress: cls = "IMMEDIATE(timer)" if gap_start >= 29.9 else "IMMEDIATE(?)"
        elif gap_turn < 0.1: cls = "no_presses"
        elif gap_start >= 29.9 and kinds.get("fast"): cls = "timer(fast)"
        else: cls = "settled"
        rows.append(dict(t=e["t"], cls=cls, gap_turn=gap_turn, gap_start=gap_start, npress=npress,
                         esc=e.get("escalated"), changed=e.get("screen_changed"), fast=kinds.get("fast", 0), stuck=kinds.get("stuck", 0)))
        last_start, between = e, []
    elif k == "turn":
        last_turn = e; between.append(e)
    else:
        between.append(e)
c = collections.Counter(r["cls"] for r in rows)
print("turn_starts", len(rows), dict(c))
imm = [r for r in rows if r["cls"].startswith(("IMMEDIATE", "stuck"))]
print("started without the settle %.1f%%" % (100 * len(imm) / max(1, len(rows))))
for r in imm[:15]:
    print(datetime.datetime.fromtimestamp(r["t"]).strftime("%H:%M:%S"), r)
if "-v" in sys.argv:
    for r in rows: print(datetime.datetime.fromtimestamp(r["t"]).strftime("%H:%M:%S"), r["cls"], "gap_turn=%.2f" % (r["gap_turn"] or 0), "presses", r["npress"])
