"""Measure whether each press's visible result (the "(changed)" / "(no change)" marks) reached the model.

Read-only. Reads events.jsonl and progress.jsonl from RUN_DIR (a missing or damaged line counts as
empty). Each turn_start carries press_outcomes: for the previous turn's presses, whether the screen
changed over each press. The next turn's thought is checked for references to those marks and for
credit claims ("pressing START confirmed ..."), classified against the marks. --history takes
turn-history JSONL files (gzip allowed) and counts the prompts that carried marks. Writes nothing.

Usage:
  uv run python docs/measurements/press_outcomes_bench.py RUN_DIR [--until-play SECONDS]
      [--history FILE ...] [--examples 8] [--json]
  uv run python docs/measurements/press_outcomes_bench.py --selftest
"""
import argparse, collections, json, os, re, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from night_bench import _events, _kind, _num  # noqa: E402
from pure_bench import _hms, _history, _play  # noqa: E402
from ps2_bench import _parts  # noqa: E402

HOUR = 3600
BTN = r"(UP|DOWN|LEFT|RIGHT|START|MODE|A|B|C|X|Y|Z)"  # uppercase only: "a menu" is not button A
VERB_WORDS = (r"confirmed|worked|opened|closed|advanced|moved|selected|dismissed|triggered|brought|caused|"
              r"made|changed|took|led|started|entered|exited|toggled|activated")
VERBS = f"({VERB_WORDS})"  # capturing: only used where BTN comes first, so BTN stays group 1
CLAIM_RES = [
    re.compile(rf"(?i:pressing|pressed|press|tapping|tapped)\s+(?i:the\s+)?\b{BTN}\b(?:\s+(?i:button))?"
               rf"[^.!?\n]{{0,40}}?\b(?i:{VERBS})\b"),
    re.compile(rf"\b{BTN}\b(?:\s+(?i:button))?\s+(?:(?i:press)\s+)?(?:(?i:has|have|had|just)\s+)?"
               rf"(?i:{VERBS})\b"),
    re.compile(rf"\b(?i:from|after|via)\s+(?i:pressing)\s+(?i:the\s+)?\b{BTN}\b"),  # "after pressing UP"
    re.compile(rf"\b(?i:{VERB_WORDS})\s+(?i:by)\s+(?i:pressing)\s+(?i:the\s+)?\b{BTN}\b"),  # "advanced by pressing B"
]
MARK_RE = re.compile(r"\(changed\)|\(no change\)|\bno change\b|\bmarked\b|\bmarks?\b", re.I)
STRICT_RE = re.compile(r"\(changed\)|\(no change\)", re.I)
PHRASE_RES = {
    "nothing_unusual": re.compile(r"nothing unusual", re.I),
    "box_stuck": re.compile(r"(won't|will not|doesn't|does not|didn't|did not|can't|cannot)\s+"
                            r"(close|dismiss|go away|disappear)|still (open|says|showing|displayed|there)|"
                            r"close (this|the) (box|dialog|dialogue|text)", re.I),
    "untried": re.compile(r"untried|haven't tried|not tried|untested", re.I),
    "door": re.compile(r"enter|door", re.I),
}


VS_KEYS = ("mark_changed_turn_changed", "mark_changed_turn_same",
           "mark_no_change_turn_changed", "mark_no_change_turn_same")


class _Tab:  # counts per bucket: h1 = play < 3600 s, h2 = 3600 <= play < 7200, total = all
    def __init__(self):
        self.c = {k: collections.Counter() for k in ("h1", "h2", "total")}

    def add(self, play, **inc):
        b = "h1" if play < HOUR else "h2" if play < 2 * HOUR else None
        for k in filter(None, (b, "total")):
            self.c[k].update(inc)

    def count(self):
        return {k: self.c[k]["n"] for k in self.c}


def _share(c):
    return {"presses": c["presses"], "changed": c["changed"], "no_change": c["no_change"],
            "changed_share": round(c["changed"] / c["presses"], 3) if c["presses"] else None}


def _btns(e):  # a missing or non-list buttons field is no presses
    b = e.get("buttons")
    return b if isinstance(b, list) else []


def _names(b):
    return _parts(b) if isinstance(b, str) else []


def _text(e):
    t = e.get("thought")
    return t if isinstance(t, str) else ""


def _marks_ok(m, btns):  # valid only as one bool per previous press, in order
    return m if isinstance(m, list) and len(m) == len(btns) and all(isinstance(x, bool) for x in m) else None


def _compact(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"), default=str)


def build(run_dir, until=None, history=(), examples=8):
    def path(name):
        return os.path.join(run_dir, name)

    by_t = sorted((float(s["t"]), float(s["wall_s"])) for s in _events(path("progress.jsonl"))
                  if _num(s.get("t")) and _num(s.get("wall_s")))
    timed = []
    for e in sorted((e for e in _events(path("events.jsonl")) if _num(e.get("t"))), key=lambda e: e["t"]):
        p = _play(by_t, e["t"])
        if p is not None and (until is None or p <= until):
            timed.append((p, e))

    marks, unknown, all_no, turns = _Tab(), _Tab(), _Tab(), _Tab()
    vs = _Tab()  # one-press previous turns: the mark against this turn's screen_changed
    per10 = collections.defaultdict(lambda: [0, 0])  # 600 s bucket -> [presses, changed]
    by_button, changed_by_button = collections.Counter(), collections.Counter()
    last_start = None
    refs, strict, late = _Tab(), _Tab(), collections.deque(maxlen=examples)
    refs_first = []
    credit = {k: _Tab() for k in ("claims", "turns", "prev_changed", "prev_no_change", "prev_unknown", "older")}
    credit_ex = {"prev_no_change": [], "older": [], "prev_changed": []}
    credit_cap = {"prev_no_change": examples, "older": examples, "prev_changed": 3}
    phrases = {k: _Tab() for k in PHRASE_RES}

    prev_turn, ctx_btns, ctx_marks = None, [], None  # the reader turn's context: last turn_start's
    for p, e in timed:
        kind = _kind(e)
        if kind == "turn_start":
            last_start = p
            btns = _btns(prev_turn) if prev_turn is not None else []
            marks_list = _marks_ok(e.get("press_outcomes"), btns)
            if btns:
                if marks_list is None:
                    unknown.add(p, n=1)
                else:
                    changed = sum(marks_list)
                    marks.add(p, presses=len(marks_list), changed=changed, no_change=len(marks_list) - changed)
                    if marks_list and not changed:
                        all_no.add(p, n=1)
                    if len(btns) == 1 and isinstance(e.get("screen_changed"), bool):
                        mark = "changed" if marks_list[0] else "no_change"
                        same = "changed" if e["screen_changed"] else "same"
                        vs.add(p, **{f"mark_{mark}_turn_{same}": 1})
                    bucket = per10[int(p // 600)]
                    bucket[0] += len(marks_list)
                    bucket[1] += changed
                    for b, m in zip(btns, marks_list):
                        for name in _names(b):
                            by_button[name] += 1
                            changed_by_button[name] += m
            ctx_btns, ctx_marks = btns, marks_list
        elif kind == "turn":
            thought = _text(e)
            turns.add(p, n=1)
            if MARK_RE.search(thought):
                refs.add(p, n=1)
                item = {"play": _hms(p), "thought": thought[:300]}
                if len(refs_first) < examples:
                    refs_first.append(item)
                late.append(item)
            if STRICT_RE.search(thought):
                strict.add(p, n=1)
            for name, rx in PHRASE_RES.items():
                if rx.search(thought):
                    phrases[name].add(p, n=1)
            claimed = sorted({m.group(1) for rx in CLAIM_RES for m in rx.finditer(thought)})
            if claimed:
                credit["turns"].add(p, n=1)
            for x in claimed:
                idx = [i for i, b in enumerate(ctx_btns) if x in _names(b)]
                if not idx:
                    cls = "older"
                elif ctx_marks is None:
                    cls = "prev_unknown"
                elif any(ctx_marks[i] for i in idx):
                    cls = "prev_changed"
                else:
                    cls = "prev_no_change"
                credit["claims"].add(p, n=1)
                credit[cls].add(p, n=1)
                if cls in credit_cap and len(credit_ex[cls]) < credit_cap[cls]:
                    credit_ex[cls].append({"play": _hms(p), "button": x, "prev_buttons": ctx_btns,
                                           "prev_marks": ctx_marks, "thought": thought[:300]})
            prev_turn = e

    rep = {
        "turns": turns.count(),
        "marks": {k: _share(marks.c[k]) for k in ("h1", "h2", "total")},
        "marks_unknown": unknown.count(),
        "marks_per_10min": [] if last_start is None else [
            [per10.get(b, [0, 0])[0],
             round(per10[b][1] / per10[b][0], 3) if per10.get(b, [0])[0] else None]
            for b in range(int(last_start // 600) + 1)],
        "marks_by_button": {name: {"n": n, "changed_share": round(changed_by_button[name] / n, 3)}
                            for name, n in by_button.most_common()},
        "marks_turn_all_no_change": all_no.count(),
        "marks_vs_turn": {k: {key: vs.c[k][key] for key in VS_KEYS} for k in ("h1", "h2", "total")},
        "mark_refs": refs.count(),
        "mark_refs_examples": refs_first,
        "mark_refs_examples_late": list(late),
        "mark_refs_strict": strict.count(),
        "credit": {k: v.count() for k, v in credit.items()},
        "credit_examples": credit_ex,
        "phrases": {k: v.count() for k, v in phrases.items()},
    }
    if history:
        recs = sorted((r for f in history for r in _history(f) if _num(r.get("t"))), key=lambda r: r["t"])
        prompts, with_marks = _Tab(), _Tab()
        for r in recs:
            p = _play(by_t, r["t"])
            if p is None or (until is not None and p > until):
                continue
            prompts.add(p, n=1)
            user = r["user"] if isinstance(r.get("user"), str) else ""
            if "(changed)" in user or "(no change)" in user:
                with_marks.add(p, n=1)
        rep["prompts"] = prompts.count()
        rep["prompts_with_marks"] = with_marks.count()
    return rep


def render(rep):
    return "\n".join(f"{k}: {_compact(v)}" for k, v in rep.items())


def selftest():
    base = 1_800_000_000.0

    def write(d, name, rows):
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows) + "garbage {\n")  # a bad line is skipped

    with tempfile.TemporaryDirectory() as d:
        write(d, "progress.jsonl", [{"t": base, "wall_s": 0}, {"t": base + 5000, "wall_s": 5000}])
        write(d, "events.jsonl", [
            {"t": base + 10, "kind": "turn", "model": "m", "buttons": ["UP", "A+B", "START"], "thought": "start"},
            {"t": base + 11, "kind": "turn_start", "press_outcomes": [True, False, False]},
            {"t": base + 12, "kind": "turn", "buttons": ["C"],
             "thought": "Pressing START confirmed the name. The (no change) marks show B did nothing. "
                        "A menu appeared after pressing UP."},
            {"t": base + 13, "kind": "turn_start", "press_outcomes": None},
            {"t": base + 4000, "kind": "turn", "buttons": ["X"],
             "thought": "There seems to be nothing unusual here. Y worked."},
            {"t": base + 4001, "kind": "turn_start", "press_outcomes": [False], "screen_changed": True},
        ])
        write(d, "turns-1.jsonl", [
            {"t": base + 10, "user": "UP (changed), A+B (no change)"},
            {"t": base + 12, "user": "a prompt without marks"},
        ])
        hist = os.path.join(d, "turns-1.jsonl")
        rep = build(d, history=[hist])
        json.dumps(rep, default=str)

        assert rep["turns"]["total"] == 3, rep["turns"]
        assert rep["marks"]["total"] == {"presses": 4, "changed": 1, "no_change": 3, "changed_share": 0.25}, rep["marks"]
        assert rep["marks"]["h2"]["presses"] == 1, rep["marks"]  # the [false] turn_start at play 4001
        assert rep["marks_unknown"]["total"] == 1, rep["marks_unknown"]
        assert rep["credit"]["claims"]["total"] == 3, rep["credit"]
        assert rep["credit"]["prev_no_change"]["total"] == 1, rep["credit"]
        assert rep["credit"]["prev_changed"]["total"] == 1, rep["credit"]
        assert rep["credit"]["older"]["total"] == 1, rep["credit"]
        assert rep["credit_examples"]["prev_no_change"][0]["button"] == "START"
        assert rep["mark_refs"]["total"] == 1, rep["mark_refs"]
        assert rep["mark_refs_strict"]["total"] == 1, rep["mark_refs_strict"]
        assert rep["phrases"]["nothing_unusual"] == {"h1": 0, "h2": 1, "total": 1}, rep["phrases"]
        assert rep["marks_by_button"]["A"]["n"] == 1, rep["marks_by_button"]
        vs_total = rep["marks_vs_turn"]["total"]
        assert vs_total == {"mark_changed_turn_changed": 0, "mark_changed_turn_same": 0,
                            "mark_no_change_turn_changed": 1, "mark_no_change_turn_same": 0}, vs_total
        assert rep["marks_turn_all_no_change"]["total"] == 1, rep["marks_turn_all_no_change"]
        assert rep["marks_per_10min"][0] == [3, 0.333], rep["marks_per_10min"]
        assert rep["prompts"]["total"] == 2 and rep["prompts_with_marks"]["total"] == 1, rep["prompts"]

        def claims(text):
            return sorted({m.group(1) for rx in CLAIM_RES for m in rx.finditer(text)})

        assert claims("Time to confirm by pressing A.") == [], claims("Time to confirm by pressing A.")
        assert claims("It advanced by pressing B.") == ["B"], claims("It advanced by pressing B.")
        assert claims("A menu appeared after pressing UP.") == ["UP"]

        cut = build(d, until=3000)
        assert cut["turns"]["total"] == 2, cut["turns"]
        assert cut["phrases"]["nothing_unusual"]["total"] == 0, cut["phrases"]
    print("selftest ok")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("run_dir", nargs="?")
    ap.add_argument("--until-play", type=float, metavar="SECONDS")
    ap.add_argument("--history", nargs="+", default=[], metavar="FILE")
    ap.add_argument("--examples", type=int, default=8)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.run_dir:
        ap.error("RUN_DIR is required")
    rep = build(args.run_dir, args.until_play, args.history, args.examples)
    print(json.dumps(rep, ensure_ascii=False, default=str) if args.json else render(rep))


if __name__ == "__main__":
    main()
