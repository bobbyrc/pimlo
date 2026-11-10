"""Presses per turn by local hour for 9B turns. Usage: python3 docs/measurements/turn_speed_hourly.py <events.jsonl>"""
import collections, json, sys, time

by = collections.defaultdict(list)
for line in open(sys.argv[1]):
    e = json.loads(line)
    if e["kind"] in ("turn", "look") and (e.get("model") or "").endswith("9b"):
        by[time.strftime("%H", time.localtime(e["t"]))].append(len(e.get("buttons") or []))
for hour, xs in sorted(by.items()):
    c = collections.Counter(xs)
    n = len(xs)
    print(hour, n, "mean %.2f" % (sum(xs) / n), " >=3: %.0f%%" % (100 * sum(v for k, v in c.items() if k >= 3) / n),
          " 0: %.0f%%" % (100 * c[0] / n))
