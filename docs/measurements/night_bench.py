"""One-line health summary of a pimlo run directory, read-only, for the overnight bench log.

Reports play time, milestones reached, areas, stuck trips per hour, escalations, turn failures,
turn latency, the share of turns that press nothing, notebook size and vote totals, and how often
a thought or a notebook entry copies an earlier one. Reads progress.json, progress.jsonl,
events.jsonl and notebook.json from RUN_DIR; a missing or damaged file counts as empty. --jsonl appends the
snapshot to a file you name and never writes into RUN_DIR.

Usage:
  python3 docs/measurements/night_bench.py RUN_DIR [--label NAME] [--jsonl OUT.jsonl]
  python3 docs/measurements/night_bench.py --selftest
"""
import argparse, collections, json, math, os, re, statistics, sys, tempfile, time

STUCK_REASONS = ("repeat", "unchanged", "goal")
REN = {"look": "turn", "look_failed": "turn_failed"}  # runs written before the 2026-11-09 rename


def _f(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0


def _hm(seconds):
    m = int(_f(seconds) // 60)
    return f"{m // 60}:{m % 60:02d}"


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _dicts(x):
    return [i for i in (x if isinstance(x, list) else []) if isinstance(i, dict)]


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _events(path):
    out = []
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                out.append(e)
    return out


def _tiles(path):  # distinct (map_id, x, y) over progress.jsonl lines; ints only
    seen = set()
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return 0
    with f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            st = e.get("state") if isinstance(e, dict) else None
            if not isinstance(st, dict):
                continue
            k = (st.get("map_id"), st.get("x"), st.get("y"))
            if all(type(v) is int for v in k):
                seen.add(k)
    return len(seen)


def _kind(e):
    k = e.get("kind")
    return REN.get(k, k) if isinstance(k, str) else None


def words(s):
    return re.findall(r"[a-z0-9]+", s.lower())


def char3(s):  # character trigrams of the normalised text
    n = " ".join(words(s))
    return collections.Counter(n[i:i + 3] for i in range(len(n) - 2))


def cosine(a, b):
    if not a or not b:
        return 0.0
    dot = sum(v * b[k] for k, v in a.items() if k in b)
    return dot / (math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values())))


def thought_jaccard(a, b):  # same word rule as thought_lag_copying.py
    a = set(re.findall(r"[a-z']+", a.lower()))
    b = set(re.findall(r"[a-z']+", b.lower()))
    return len(a & b) / max(1, len(a | b))


def snapshot(run_dir, label=None):
    prog = _load_json(os.path.join(run_dir, "progress.json"))
    totals = prog.get("totals") if isinstance(prog.get("totals"), dict) else {}
    events = _events(os.path.join(run_dir, "events.jsonl"))
    nb = _load_json(os.path.join(run_dir, "notebook.json"))

    play_s = _f(totals.get("wall_s"))
    hours = play_s / 3600

    def rate(n):
        return round(n / hours, 1) if hours >= 1 / 60 else 0.0

    turns = [e for e in events if _kind(e) == "turn"]

    reasons = collections.Counter({r: 0 for r in STUCK_REASONS})
    reasons.update(str(e.get("reason")) for e in events if _kind(e) == "stuck")
    stuck_per_h = {r: rate(n) for r, n in reasons.items()}
    stuck_per_h["all"] = rate(sum(reasons.values()))

    escalations = sum(_kind(e) == "escalate" for e in events)
    turn_failures = sum(_kind(e) == "turn_failed" for e in events)
    # A planner timeout is a problem string on a turn (turn_failed is never written in real runs).
    timeouts = sum(
        _kind(e) == "turn"
        and isinstance(e.get("problems"), list)
        and any(isinstance(p, str) and "timeout_s" in p for p in e["problems"])
        for e in events
    ) + sum(
        _kind(e) == "turn_failed"
        and any(w in str(e.get("error") or "").lower() for w in ("timed out", "timeout"))
        for e in events
    )

    lat = [e["latency_s"] for e in turns if _num(e.get("latency_s"))]
    latency_median_s = round(statistics.median(lat), 1) if lat else None
    latency_p90_s = round(sorted(lat)[int(0.9 * (len(lat) - 1))], 1) if lat else None

    no_press_share = None
    if turns:
        no_press = sum(e.get("buttons") is None or e.get("buttons") == [] for e in turns)
        no_press_share = round(no_press / len(turns), 3)

    thoughts = [e["thought"] for e in turns if isinstance(e.get("thought"), str) and e["thought"]]
    thought_near_copy = None
    if thoughts:
        copies = sum(
            any(thought_jaccard(s, p) >= 0.6 for p in thoughts[max(0, i - 6):i])
            for i, s in enumerate(thoughts)
        )
        thought_near_copy = round(copies / len(thoughts), 3)

    entries = _dicts(nb.get("entries"))
    votes = [x["votes"] for x in entries if _num(x.get("votes"))]
    mean_votes = round(statistics.mean(votes), 2) if votes else None
    notebook_near_copy = None
    if entries:
        grams = [char3(str(x.get("text") or "")) for x in entries]
        kinds = [x.get("kind") for x in entries]
        copies = sum(
            any(kinds[j] == kinds[i] and cosine(grams[i], grams[j]) >= 0.45
                for j in range(len(entries)) if j != i)
            for i in range(len(entries))
        )
        notebook_near_copy = round(copies / len(entries), 3)

    reached = sorted(
        (m for m in _dicts(prog.get("milestones")) if isinstance(m.get("reached"), dict)),
        key=lambda m: _f(m["reached"].get("wall_s")),
    )
    milestones = []
    for m in reached:
        r = m["reached"]
        milestones.append({
            "label": m.get("label", m.get("id")),
            "play": _hm(r.get("wall_s")),
            "play_s": _f(r.get("wall_s")),
            "turns": r.get("turns"),
        })

    return {
        "label": label or "run",
        "play_s": play_s,
        "play": _hm(play_s),
        "turns": totals.get("turns"),
        "steps": totals.get("steps"),
        "milestones": milestones,
        "areas": sum(isinstance(a.get("reached"), dict) for a in _dicts(prog.get("areas"))),
        "tiles": _tiles(os.path.join(run_dir, "progress.jsonl")),
        "location": "; ".join(f"{d.get('label')}: {d.get('value')}" for d in _dicts(prog.get("display"))),
        "hours": hours,
        "stuck_per_h": stuck_per_h,
        "escalations_per_h": rate(escalations),
        "escalations": escalations,
        "turn_failures": turn_failures,
        "turn_failures_per_h": rate(turn_failures),
        "timeouts": timeouts,
        "timeouts_per_h": rate(timeouts),
        "latency_median_s": latency_median_s,
        "latency_p90_s": latency_p90_s,
        "no_press_share": no_press_share,
        "entries": len(entries),
        "mean_votes": mean_votes,
        "thought_near_copy": thought_near_copy,
        "notebook_near_copy": notebook_near_copy,
    }


def _pct(x):
    return "—" if x is None else f"{x * 100:.0f}%"


def _v(x):
    return "—" if x is None else str(x)


def _s(x):
    return "—" if x is None else f"{x}s"


def render(snap):
    ms = "; ".join(f"{m['label']} @ {m['play']} / turn {_v(m['turns'])}" for m in snap["milestones"]) or "none"
    sp = snap["stuck_per_h"]
    stuck = " ".join(f"{r}={v:.1f}" for r, v in sp.items() if r != "all") + f" all={sp['all']:.1f}"
    return "\n".join([
        f"### {snap['label']} at {snap['play']} play (turns {_v(snap['turns'])})",
        f"- milestones: {ms}",
        f"- areas {snap['areas']}, tiles {snap['tiles']}, steps {_v(snap['steps'])}, location: {snap['location']}",
        f"- stuck/h: {stuck}; escalations/h {snap['escalations_per_h']:.1f} ({snap['escalations']}); "
        f"turn failures {snap['turn_failures']} ({snap['turn_failures_per_h']:.1f}/h), "
        f"timeouts {snap['timeouts']} ({snap['timeouts_per_h']:.1f}/h)",
        f"- latency median {_s(snap['latency_median_s'])} p90 {_s(snap['latency_p90_s'])}; "
        f"no-press {_pct(snap['no_press_share'])}; entries {snap['entries']}, "
        f"mean votes {_v(snap['mean_votes'])}; near-copy thoughts {_pct(snap['thought_near_copy'])}, "
        f"notebook {_pct(snap['notebook_near_copy'])}",
    ])


def _write(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        if isinstance(obj, str):
            f.write(obj)
        else:
            json.dump(obj, f)


def selftest():
    with tempfile.TemporaryDirectory() as d:
        _write(os.path.join(d, "progress.json"), {
            "totals": {"wall_s": 7200, "turns": 4, "steps": None},
            "display": [{"key": "loc", "label": "Location", "value": "Route 1"}],
            "milestones": [
                {"id": "starter", "label": "Got starter", "kind": "story",
                 "reached": {"t": 1.0, "wall_s": 3600, "emulated_s": 3600, "turns": 100, "presses": 50}},
                {"id": "badge", "label": "Badge", "kind": "story", "reached": None},
            ],
            "areas": [{"id": "route1", "label": "Route 1",
                       "reached": {"t": 1.0, "wall_s": 100, "emulated_s": 100, "turns": 5, "presses": 3}}],
        })
        turns = [("I walk up to the door", ["UP"], 2), ("I walk up to the door now", [], 4),
                 ("Open the menu", ["A"], 6), ("", [], 8)]
        events = [{"t": 1.0 + i, "kind": "turn", "thought": th, "buttons": b, "latency_s": lat, "model": "m"}
                  for i, (th, b, lat) in enumerate(turns)]
        events += [{"t": 15.0, "kind": "turn", "thought": "Zebra quartz vexing jumps", "buttons": ["B"],
                    "latency_s": 5, "model": "m",
                    "problems": ["your reply was cut off after its presses (planner call exceeded timeout_s); "
                                 "the rest of it was lost"]},
                   {"t": 16.0, "kind": "turn", "thought": "Inspect the notebook list", "buttons": ["START"],
                    "latency_s": 10, "model": "m", "problems": ["vote: no entry 'l1'"]},
                   {"t": 10.0, "kind": "stuck", "reason": "repeat"},
                   {"t": 11.0, "kind": "stuck", "reason": "goal"},
                   {"t": 12.0, "kind": "escalate"},
                   {"t": 13.0, "kind": "turn_failed", "error": "planner: timed out after 180s"},
                   {"t": 14.0, "kind": "turn_failed", "error": "HTTP 500"}]
        with open(os.path.join(d, "events.jsonl"), "w", encoding="utf-8") as f:
            for e in events:
                f.write(json.dumps(e) + "\n")
            f.write("not json\n")
        with open(os.path.join(d, "progress.jsonl"), "w", encoding="utf-8") as f:
            for line in ({"state": {"map_id": 1, "x": 2, "y": 3}}, {"state": {"map_id": 1, "x": 2, "y": 3}},
                         {"state": {"map_id": 1, "x": 2, "y": 4}}, {"t": 1.0}):
                f.write(json.dumps(line) + "\n")
        _write(os.path.join(d, "notebook.json"), {"entries": [
            {"id": "l1", "kind": "lesson", "text": "Press A at the door to open it", "votes": 4},
            {"id": "l2", "kind": "lesson", "text": "Press A at the door to open it now", "votes": 2},
            {"id": "b1", "kind": "belief", "text": "The sky is blue", "votes": 6},
        ]})

        s = snapshot(d, "selftest")
        assert s["play"] == "2:00", s["play"]
        assert len(s["milestones"]) == 1 and s["milestones"][0]["play"] == "1:00"
        assert s["milestones"][0]["turns"] == 100
        assert s["areas"] == 1, s["areas"]
        assert s["stuck_per_h"]["all"] == 1.0 and s["stuck_per_h"]["repeat"] == 0.5, s["stuck_per_h"]
        assert s["escalations_per_h"] == 0.5, s["escalations_per_h"]
        assert s["no_press_share"] == round(2 / 6, 3), s["no_press_share"]
        assert s["latency_median_s"] == 5.5, s["latency_median_s"]
        assert s["mean_votes"] == 4.0, s["mean_votes"]
        assert s["thought_near_copy"] == round(1 / 5, 3), s["thought_near_copy"]
        assert s["notebook_near_copy"] == round(2 / 3, 3), s["notebook_near_copy"]
        assert s["tiles"] == 2, s["tiles"]
        assert s["turn_failures"] == 2, s["turn_failures"]
        assert s["timeouts"] == 2, s["timeouts"]
        assert s["timeouts_per_h"] == 1.0, s["timeouts_per_h"]
        render(s)
    print("selftest ok")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Summarise a pimlo run directory (read-only).")
    ap.add_argument("run_dir", nargs="?", help="pimlo run directory (runs/<id>)")
    ap.add_argument("--label", help="name for the snapshot (default: run dir name)")
    ap.add_argument("--jsonl", help="append the snapshot as one JSON line to this file")
    ap.add_argument("--selftest", action="store_true", help="run built-in checks on a temp run dir")
    a = ap.parse_args(argv)
    if a.selftest:
        selftest()
        return 0
    if not a.run_dir:
        ap.error("RUN_DIR is required (or use --selftest)")
    snap = snapshot(a.run_dir, a.label or os.path.basename(os.path.normpath(a.run_dir)))
    print(render(snap))
    if a.jsonl:
        with open(a.jsonl, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), **snap}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
