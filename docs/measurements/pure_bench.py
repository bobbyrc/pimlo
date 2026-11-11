"""Summarise a pimlo run directory up to a play time, read-only, to compare runs at equal play times.

Reads progress.jsonl, progress.json and events.jsonl from RUN_DIR (a missing or damaged file counts as
empty). --until-play SECONDS counts only what had happened by that play time. Each event's play time
comes from interpolating between progress.jsonl samples (play time = the game clock, wall_s). --history
takes turn-history JSONL files (gzip allowed) and adds what the model read and what was discarded.
Writes nothing. --json prints one JSON object instead of one key: value line per field.

Usage:
  python3 docs/measurements/pure_bench.py RUN_DIR [--until-play SECONDS] [--history FILE ...] [--json]
  python3 docs/measurements/pure_bench.py --selftest
"""
import argparse, collections, gzip, json, os, statistics, sys, tempfile, zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from night_bench import _events, _f, _kind, _load_json, _num, thought_jaccard  # noqa: E402

INF = float("inf")
STUCK_REASONS = ("unchanged", "repeat", "goal")
OPS = ("add", "vote", "edit", "merge", "forget", "goal", "routine", "name")
REFUSED = ("not in mapped memory", "memory reads are not available")


def _hms(sec):
    s = int(_f(sec))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _rate(n, hours):
    return round(n / hours, 1) if hours >= 1 / 60 else 0.0


def _dicts(x):
    return [i for i in x if isinstance(i, dict)] if isinstance(x, list) else []


def _strs(x):
    return [i for i in x if isinstance(i, str)] if isinstance(x, list) else []


def _model(e):
    m = e.get("model")
    return m if m is None or isinstance(m, str) else str(m)


def _stats(vals):
    if not vals:
        return {"median": None, "p90": None, "max": None, "n": 0}
    s = sorted(vals)
    return {"median": round(statistics.median(s), 1), "p90": round(s[int(0.9 * (len(s) - 1))], 1),
            "max": round(s[-1], 1), "n": len(s)}


def _by_model(turns, field):
    groups = collections.defaultdict(list)
    for e in turns:
        if _num(e.get(field)):
            groups[_model(e)].append(e[field])
    return {k: _stats(v) for k, v in groups.items()}


def _cutoff(by_wall, S):  # epoch T at play second S; by_wall = [(t, wall_s)] sorted by wall_s
    if not by_wall:
        return -INF  # shortcut: no samples to map play time to epoch, so nothing is counted
    if S <= by_wall[0][1]:
        return by_wall[0][0]
    for (ta, wa), (tb, wb) in zip(by_wall, by_wall[1:]):
        if wa <= S <= wb:
            return ta if wb == wa else ta + (S - wa) / (wb - wa) * (tb - ta)
    return by_wall[-1][0] + (S - by_wall[-1][1])


def _play(by_t, t):  # play second of epoch t; by_t = [(t, wall_s)] sorted by t
    if not by_t:
        return None
    if t <= by_t[0][0]:
        return by_t[0][1]
    if t >= by_t[-1][0]:
        return by_t[-1][1] + (t - by_t[-1][0])
    for (ta, wa), (tb, wb) in zip(by_t, by_t[1:]):
        if ta <= t <= tb:
            return wa if tb == ta else wa + (t - ta) / (tb - ta) * (wb - wa)
    return None


def _at(by_t, t):
    w = _play(by_t, t)
    return None if w is None else _hms(w)


def _op_key(op):
    w = op.split()
    key = w[0].rstrip(":") if w else ""  # goal ops read "goal: <text>"
    return key if key in OPS else "other"


def _vote_down(op):
    return op.startswith("vote ") and " -" in op


def _timeout_problem(e):
    return isinstance(e.get("problems"), list) and any(
        isinstance(p, str) and "timeout_s" in p for p in e["problems"])


def _refused(p):
    return p.startswith("bad read") or any(w in p for w in REFUSED)


def _reached(prog, key, S):
    out = []
    for m in _dicts(prog.get(key)):
        r = m.get("reached")
        if isinstance(r, dict) and _num(r.get("wall_s")) and (S is None or r["wall_s"] <= S):
            out.append({"label": m.get("label", m.get("id")), "play": _hms(r["wall_s"]),
                        "play_s": _f(r["wall_s"]), "turns": r.get("turns")})
    return sorted(out, key=lambda x: x["play_s"])


def build(run_dir, until=None, history=()):
    """Return (report dict, epoch cutoff T)."""
    def path(name):
        return os.path.join(run_dir, name)

    samples = [e for e in _events(path("progress.jsonl")) if _num(e.get("t")) and _num(e.get("wall_s"))]
    pairs = [(float(s["t"]), float(s["wall_s"])) for s in samples]
    by_wall, by_t = sorted(pairs, key=lambda p: p[1]), sorted(pairs)
    if until is None:
        S, T = (by_wall[-1][1] if by_wall else 0.0), INF
    else:
        S, T = float(until), _cutoff(by_wall, float(until))
    inc = sorted((s for s in samples if s["wall_s"] <= S), key=lambda s: s["wall_s"])
    states = [s.get("state") if isinstance(s.get("state"), dict) else {} for s in inc]
    events = [e for e in _events(path("events.jsonl")) if _num(e.get("t")) and e["t"] <= T]
    prog = _load_json(path("progress.json"))
    hours = S / 3600

    def of(kind):
        return [e for e in events if _kind(e) == kind]

    turns, failed, esc = of("turn"), of("turn_failed"), of("escalate")
    stuck = collections.Counter({r: 0 for r in STUCK_REASONS})
    stuck.update(str(e.get("reason")) for e in of("stuck"))

    timeline, prev = [], None
    for s, state in zip(inc, states):
        m = state.get("map")
        if not isinstance(m, str):
            continue
        if m != prev:
            timeline.append({"play": _hms(s["wall_s"]), "map": m})
        prev = m
    tiles = {k for k in ((x.get("map_id"), x.get("x"), x.get("y")) for x in states)
             if all(type(v) is int for v in k)}

    ops = collections.Counter({k: 0 for k in OPS + ("other",)})
    votes_down = votes_up = 0
    mass, refused = [], []
    for e in turns:
        my = _strs(e.get("notebook_ops"))
        keys = [_op_key(o) for o in my]
        ops.update(keys)
        down = sum(_vote_down(o) for o in my)
        votes_down += down
        votes_up += sum(o.startswith("vote ") and " +" in o for o in my)
        if keys.count("forget") + down >= 5:
            mass.append({"play": _at(by_t, e["t"]), "forgets": keys.count("forget"),
                         "votes_down": down, "model": _model(e)})
        refused.append([p for p in _strs(e.get("problems")) if _refused(p)])
    hits = [p for r in refused for p in r]

    thoughts = [e["thought"] for e in turns if isinstance(e.get("thought"), str) and e["thought"]]
    copies = sum(any(thought_jaccard(s, p) >= 0.6 for p in thoughts[max(0, i - 6):i])
                 for i, s in enumerate(thoughts))
    drops = of("notebook_drop")

    rep = {
        "play_s": round(S, 1), "play": _hms(S), "turns": len(turns),
        "turns_by_model": dict(collections.Counter(_model(e) for e in turns)),
        "milestones": _reached(prog, "milestones", S if until is not None else None),
        "areas": _reached(prog, "areas", S if until is not None else None),
        "steps": inc[-1].get("steps") if inc else None, "tiles": len(tiles),
        "areas_timeline": timeline,
        "stuck": dict(stuck),
        "stuck_per_h": {**{r: _rate(n, hours) for r, n in stuck.items()},
                        "all": _rate(sum(stuck.values()), hours)},
        "escalations": len(esc), "escalations_per_h": _rate(len(esc), hours),
        "escalate_reasons": dict(collections.Counter(str(e.get("reason") or "stuck") for e in esc)),
        "latency": _stats([e["latency_s"] for e in turns if _num(e.get("latency_s"))]),
        "latency_by_model": _by_model(turns, "latency_s"),
        "ttft": _stats([e["ttft_s"] for e in turns if _num(e.get("ttft_s"))]),
        "ttft_by_model": _by_model(turns, "ttft_s"),
        "finish_reasons": dict(collections.Counter(
            "null" if e.get("finish_reason") is None else str(e["finish_reason"]) for e in turns)),
        "cutoffs": sum(e.get("finish_reason") == "length" for e in turns)
        + sum("token limit" in str(e.get("error")) for e in failed),  # cut-off replies log turn_failed
        "turn_failed": len(failed),
        "turn_failed_errors": dict(collections.Counter(str(e.get("error"))[:80] for e in failed)),
        "timeouts": sum(_timeout_problem(e) for e in turns) + sum(
            any(w in str(e.get("error") or "").lower() for w in ("timed out", "timeout")) for e in failed),
        "fatals": len(of("fatal")),
        "fatal_errors": [str(e.get("error"))[:200] for e in of("fatal")],
        "turn_discarded": len(of("turn_discarded")),
        "no_press_share": round(sum(e.get("buttons") is None or e.get("buttons") == [] for e in turns)
                                / len(turns), 3) if turns else None,
        "thought_near_copy": round(copies / len(thoughts), 3) if thoughts else None,
        "notebook_ops": dict(ops), "votes_down": votes_down, "votes_up": votes_up,
        "notebook_drops": len(drops),
        "notebook_drop_ids": sum(len(e["ids"]) if isinstance(e.get("ids"), list) else 0 for e in drops),
        "mass_removal_turns": mass,
        "refused_read_turns": sum(bool(r) for r in refused),
        "refused_read_problems": len(hits),
        "refused_read_examples": [p[:160] for p in hits[:5]],
        "operator": len(of("operator")), "replies": len(of("reply")),
        "models_loaded": [{"play": _at(by_t, e["t"]),
                           "models": [m.get("model") for m in _dicts(e.get("models"))],
                           "loaded": e.get("loaded"), "unloaded": e.get("unloaded")}
                          for e in of("models_loaded")],
        "models_load_failed": len(of("models_load_failed")),
    }
    if history:
        rep.update(history_summary(history, T))
    return rep, T


def _history(path):  # records of one turn-history file; gzip detected by its magic bytes
    try:
        with open(path, "rb") as f:
            gz = f.read(2) == b"\x1f\x8b"
        with (gzip.open if gz else open)(path, "rt", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except (OSError, EOFError, zlib.error):
        return []
    out = []
    for line in text.splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def history_summary(files, T):
    recs = [r for f in files for r in _history(f) if _num(r.get("t")) and r["t"] <= T]
    answers = [r.get("answer") for r in recs]
    reads = [a["read"] for a in answers if isinstance(a, dict) and isinstance(a.get("read"), list) and a["read"]]
    starts = collections.Counter(
        str(i["start"]).upper().removeprefix("0X")
        for lst in reads for i in lst if isinstance(i, dict) and i.get("start") is not None)
    discarded = collections.Counter(str(r["error"])[:60] for r in recs if r.get("error") is not None)
    return {"history_records": len(recs), "reads": len(reads),
            "read_requests": sum(len(lst) for lst in reads),
            "read_starts": dict(starts.most_common(15)), "discarded_records": dict(discarded)}


def render(rep):
    return "\n".join(
        f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, separators=(',', ':'), default=str)}"
        for k, v in rep.items())


def _jl(path, rows, raw=()):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
        for line in raw:
            f.write(line + "\n")


def selftest():
    with tempfile.TemporaryDirectory() as d:
        def p(name):
            return os.path.join(d, name)

        _jl(p("progress.jsonl"), [
            {"t": 1000, "wall_s": 0, "state": {}},
            {"t": 1100, "wall_s": 100, "state": {"map_id": 1, "map": "A", "x": 1, "y": 1}},
            {"t": 1300, "wall_s": 200, "steps": 5, "state": {"map_id": 2, "map": "B", "x": 1, "y": 1}},
        ])
        with open(p("progress.json"), "w", encoding="utf-8") as f:
            json.dump({"milestones": [], "areas": [
                {"id": "a1", "label": "Area 1", "reached": {"t": 1100, "wall_s": 150, "turns": 3}},
                {"id": "a2", "label": "Area 2", "reached": {"t": 1250, "wall_s": 250, "turns": 5}},
            ]}, f)
        _jl(p("events.jsonl"), [
            {"kind": "turn", "t": 1050, "latency_s": 2, "ttft_s": 1, "finish_reason": "stop",
             "model": "m1", "thought": "go up the stairs now", "buttons": ["UP"]},
            {"kind": "turn", "t": 1200, "latency_s": 4, "ttft_s": None, "finish_reason": "length",
             "model": "m2", "thought": "go up the stairs now please", "buttons": ["UP"],
             "problems": ["bad read {\"start\": \"0x0058\"}: address 0x0058 is not in mapped memory; "
                          "readable: C000-DFFF"],
             "notebook_ops": ["forget l1", "forget l2", "vote l3 -1", "vote l4 -1", "vote l5 -1",
                              "add lesson: x", "goal: x"]},
            {"kind": "stuck", "t": 1060, "reason": "unchanged"},
            {"kind": "escalate", "t": 1070},
            {"kind": "turn_failed", "t": 1250, "error": "planner call failed: reply hit the 1024-token limit"},
            {"kind": "fatal", "t": 1400, "error": "boom"},
        ], raw=["not json"])

        rep, T = build(d, 150)
        assert T == 1200.0, T
        assert rep["play"] == "0:02:30", rep["play"]
        assert rep["turns"] == 2, rep["turns"]
        assert len(rep["areas"]) == 1, rep["areas"]
        assert rep["tiles"] == 1, rep["tiles"]
        assert rep["cutoffs"] == 1, rep["cutoffs"]
        assert rep["refused_read_turns"] == 1, rep["refused_read_turns"]
        assert rep["fatals"] == 0, rep["fatals"]
        assert len(rep["mass_removal_turns"]) == 1, rep["mass_removal_turns"]
        assert rep["thought_near_copy"] == 0.5, rep["thought_near_copy"]
        assert rep["notebook_ops"]["goal"] == 1 and rep["notebook_ops"]["other"] == 0, rep["notebook_ops"]
        assert rep["ttft"]["n"] == 1, rep["ttft"]

        rep, _ = build(d, None)
        assert rep["fatals"] == 1, rep["fatals"]
        assert rep["cutoffs"] == 2 and rep["turn_failed"] == 1, rep
        assert len(rep["areas"]) == 2, rep["areas"]
        assert rep["tiles"] == 2, rep["tiles"]
        assert [a["map"] for a in rep["areas_timeline"]] == ["A", "B"], rep["areas_timeline"]

        hist = p("history.jsonl.gz")
        with gzip.open(hist, "wt", encoding="utf-8") as f:
            f.write(json.dumps({"t": 1100, "answer": {"read": [{"start": "0xC0F3", "length": 4}]},
                                "error": None}) + "\n")
            f.write(json.dumps({"t": 1150, "answer": None, "error": "discarded: paused"}) + "\n")
        rep, _ = build(d, 150, [hist])
        assert rep["history_records"] == 2, rep["history_records"]
        assert rep["reads"] == 1 and rep["read_requests"] == 1, rep
        assert "C0F3" in rep["read_starts"], rep["read_starts"]
        assert len(rep["discarded_records"]) == 1, rep["discarded_records"]
        render(rep)
    print("selftest ok")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Summarise a pimlo run directory up to a play time (read-only).")
    ap.add_argument("run_dir", nargs="?", help="pimlo run directory (runs/<id>)")
    ap.add_argument("--until-play", type=float, metavar="SECONDS", help="count only up to this play time")
    ap.add_argument("--history", nargs="+", metavar="FILE", help="turn-history JSONL file(s), gzip allowed")
    ap.add_argument("--json", action="store_true", help="print one JSON object")
    ap.add_argument("--selftest", action="store_true", help="run built-in checks on a temp run dir")
    a = ap.parse_args(argv)
    if a.selftest:
        selftest()
        return 0
    if not a.run_dir:
        ap.error("RUN_DIR is required (or use --selftest)")
    rep, _ = build(a.run_dir, a.until_play, a.history or ())
    print(json.dumps(rep, ensure_ascii=False, default=str) if a.json else render(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
