"""Harness-credit simulation for pimlo notebook entries: recorded notebook vs P1 and P2 credit worlds.

Policy (per run, constants below): a new entry starts at START votes. A play turn that uses an entry (id in the
thought, or a shared 4-word sequence with its text) credits it: a new next screen adds GAIN votes (capped at
VOTE_CAP) and resets its dry count; any other outcome (None too) is a dry use, and every DRY_STEP dry uses cost
one vote. At 0 votes the entry is removed (credit). Recorded removals forgotten, merged and other are followed
(model). The CAP_CHARS notebook cap evicts the lowest-vote, least recently confirmed entry outside the PROTECTED
newest (cap). P1 ignores the model's vote ops; P2 applies them (model_vote). A removed id never returns in a world.
"recorded" is the notebook as the run showed it. Reasons come from the recorded turns.

Metrics, counted over earlier play turns only (the prompt is read before the turn's credit):
  (a) barren share: entries with >= BARREN_USES uses and no new-screen use, as a share of the prompt notebook,
      averaged over play turns with >= 1 entry; also barren, entries and chars per play turn.
  (b) kept after a new screen: each (entry, turn) event where a play turn's outcome is new and the entry was used;
      kept when the entry is in that world's prompt notebook LATER turns on (events without such a turn are left
      out). Also the first event per entry only.
Pass marks: P1 and P2 barren share <= 0.5 x recorded (n/a when recorded is 0); kept share >= 0.90.

Rerun:
  uv run python docs/measurements/2026-11-learning-aids/credit_sim.py --scr SCR \\
      --out-json SCR/out/credit_sim.json --out-md SCR/out/credit_sim.md
  uv run python docs/measurements/2026-11-learning-aids/credit_sim.py --selftest
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "2026-11-learning-loop"))

import entry_outcomes as eo
from metrics import ID_RE, derive, grams4, load_drops, load_turns

START, GAIN, DRY_STEP, VOTE_CAP = 2, 2, 5, 20
CAP_CHARS, PROTECTED, LATER, BARREN_USES = 6000, 5, 50, 10
MODEL_REASONS = ("forgotten", "merged", "other")
WORLDS = ("recorded", "P1", "P2")
REMOVALS = ("credit", "cap", "model", "model_vote")


def size_of(entries) -> int:
    return sum(len(f"{e['id']} [{e['votes']}] {e['text']}") + 1 for e in entries)


def used_by(entries, thought: str) -> list[dict]:
    """The rule of entry_outcomes.used_entries, applied to any entry list."""
    ids, grams = set(ID_RE.findall(thought)), grams4(thought)
    return [e for e in entries if e["id"] in ids or (grams & grams4(e["text"]))]


class World:
    def __init__(self, name: str, reasons: dict):
        self.name, self.reasons = name, reasons
        self.sim: dict[str, dict] = {}
        self.gone: set[str] = set()
        self.removed: collections.Counter = collections.Counter()
        self.ever: set[str] = set()
        self.last_ids: set[str] = set()
        self.reused = 0
        self.stats: dict[str, list[int]] = {}  # recorded world only: id -> [uses, news]
        self.why: dict[str, str] = {}  # sim world only: removed id -> reason

    def remove(self, eid: str, reason: str) -> None:
        self.sim.pop(eid)
        self.gone.add(eid)
        self.removed[reason] += 1
        self.why[eid] = reason

    def sync(self, idx: int, rec: dict) -> None:
        for e in (rec["nb"] or {}).get("entries", []):
            eid, cur = e["id"], self.sim.get(e["id"])
            if eid in self.gone:
                continue
            if cur is None:
                self.sim[eid] = {"id": eid, "kind": e["kind"], "text": e["text"], "votes": START, "dry": 0,
                                 "uses": 0, "news": 0, "created": idx, "confirmed": idx}
            elif cur["text"] != e["text"]:
                cur["text"], cur["confirmed"] = e["text"], idx

    def model_removals(self, idx: int) -> None:
        for eid in list(self.sim):
            x = self.reasons.get(eid)
            if x and x["last"] == idx - 1 and x["reason"] in MODEL_REASONS:
                self.remove(eid, "model")

    def cap(self) -> None:
        while self.sim and size_of(self.sim.values()) > CAP_CHARS:
            by_age = sorted(self.sim.values(), key=lambda e: (e["created"], e["id"]))
            evictable = by_age[:-PROTECTED] or by_age[:1]
            self.remove(min(evictable, key=lambda e: (e["votes"], e["confirmed"]))["id"], "cap")

    def prompt(self, idx: int, rec: dict) -> list[dict]:
        if self.name == "recorded":
            entries = []
            for e in (rec["nb"] or {}).get("entries", []):
                uses, news = self.stats.get(e["id"], (0, 0))
                entries.append({**e, "uses": uses, "news": news})
        else:
            self.sync(idx, rec)
            self.model_removals(idx)
            self.cap()
            entries = list(self.sim.values())
        ids = {e["id"] for e in entries}
        self.reused += len((ids - self.last_ids) & self.ever)  # an id back after absence
        self.ever |= ids
        self.last_ids = ids
        return entries

    def used_ids(self, rec: dict, entries: list[dict]) -> list[str]:
        if self.name == "recorded":
            return [e["id"] for e in eo.used_entries(rec)]
        return [e["id"] for e in used_by(entries, rec["thought"] or "")]

    def credit(self, ids: list[str], outcome: str | None, idx: int) -> None:
        for eid in ids:
            if self.name == "recorded":
                s = self.stats.setdefault(eid, [0, 0])
                s[0] += 1
                s[1] += outcome == "new"
                continue
            e = self.sim.get(eid)
            if e is None:
                continue
            e["uses"] += 1
            if outcome == "new":
                e["news"] += 1
                e["votes"] = min(VOTE_CAP, e["votes"] + GAIN)
                e["dry"], e["confirmed"] = 0, idx
                continue
            e["dry"] += 1
            if e["dry"] == DRY_STEP:
                e["votes"] -= 1
                e["dry"] = 0
            if e["votes"] <= 0:
                self.remove(eid, "credit")

    def model_votes(self, ops: list[dict]) -> None:
        for o in ops:
            eid, d = o.get("id"), o.get("delta")
            if o.get("op") != "vote" or eid not in self.sim or isinstance(d, bool) or not isinstance(d, (int, float)):
                continue
            e = self.sim[eid]
            e["votes"] = min(VOTE_CAP, e["votes"] + d)
            if e["votes"] <= 0:
                self.remove(eid, "model_vote")


def play_world(turns: list[dict], reasons: dict, name: str):
    """One world over the recorded turns: (world, prompt ids per turn, events, play rows)."""
    w = World(name, reasons)
    prompt_ids, events, play_rows = [], [], []
    for idx, rec in enumerate(turns):
        entries = w.prompt(idx, rec)
        prompt_ids.append({e["id"] for e in entries})
        if eo.is_play(rec):
            barren = sum(e["uses"] >= BARREN_USES and e["news"] == 0 for e in entries)
            play_rows.append((len(entries), barren, size_of(entries)))
            outcome = eo.outcome(turns, idx)
            ids = w.used_ids(rec, entries)
            if outcome == "new":
                events += [(eid, idx) for eid in ids]
            w.credit(ids, outcome, idx)
        if name == "P2":
            w.model_votes(rec["ops"])
    return w, prompt_ids, events, play_rows


def lost_before_new(rec_events: list, sim_pids: list[set], why: dict) -> dict:
    """Recorded new-screen events whose entry the sim world had already removed by that turn, by sim reason."""
    seen = set()
    out = {"lost": collections.Counter(), "lost_entries": collections.Counter()}
    for eid, idx in rec_events:
        gone = eid not in sim_pids[idx]
        if gone:
            out["lost"][why[eid]] += 1
        if eid not in seen:
            seen.add(eid)
            if gone:
                out["lost_entries"][why[eid]] += 1
    return out


def summarize(w: World, n: int, prompt_ids: list[set], events: list, play_rows: list) -> dict:
    ev = [(eid, idx) for eid, idx in events if idx + LATER < n]
    first: dict[str, int] = {}
    for eid, idx in ev:
        first.setdefault(eid, idx)

    def kept(pairs) -> int:
        return sum(eid in prompt_ids[idx + LATER] for eid, idx in pairs)

    shares = [b / ne for ne, b, _ in play_rows if ne]
    return {
        "barren_sum": sum(shares), "barren_n": len(shares),
        "barren_count_sum": sum(b for _, b, _ in play_rows), "entries_sum": sum(ne for ne, _, _ in play_rows),
        "chars_sum": sum(c for _, _, c in play_rows), "play_turns": len(play_rows),
        "events": len(ev), "kept": kept(ev), "first_events": len(first), "first_kept": kept(first.items()),
        "ever": len(w.ever), "removed": {k: w.removed[k] for k in REMOVALS}, "reused": w.reused,
    }


def analyse(scr: Path) -> dict:
    results: dict = {}
    for run in eo.RUNS:
        turns = load_turns(scr, run)
        derive(turns, [], [])
        reasons = eo.entry_reasons(turns, load_drops(scr, run))
        results[run], sims = {}, {}
        for name in WORLDS:
            w, pids, ev, rows = play_world(turns, reasons, name)
            sims[name] = (w, pids, ev)
            s = results[run][name] = summarize(w, len(turns), pids, ev, rows)
            print(f"[{run}] {name}: play={s['play_turns']} events={s['events']} kept={s['kept']} "
                  f"removed={s['removed']} reused={s['reused']}")
        rec_events = sims["recorded"][2]
        results[run]["lost"] = {
            "events": len(rec_events),
            "entries": len({eid for eid, _ in rec_events}),
            **{name: lost_before_new(rec_events, sims[name][1], sims[name][0].why) for name in ("P1", "P2")},
        }
    return results


def pool(results: dict) -> dict:
    out = {}
    for name in WORLDS:
        agg: dict = {"removed": collections.Counter()}
        for run in results:
            for k, v in results[run][name].items():
                if k == "removed":
                    agg["removed"].update(v)
                else:
                    agg[k] = agg.get(k, 0) + v
        agg["removed"] = dict(agg["removed"])
        out[name] = agg
    return out


def ratio(a, b):
    return a / b if b else None


def barren_share(s):
    return ratio(s["barren_sum"], s["barren_n"])


def kept_share(s):
    return ratio(s["kept"], s["events"])


def first_share(s):
    return ratio(s["first_kept"], s["first_events"])


def per_turn(key):
    return lambda s: ratio(s[key], s["play_turns"])


def f3(v) -> str:
    return "-" if v is None else f"{v:.3f}"


def f0(v) -> str:
    return "-" if v is None else f"{v:.0f}"


def a_pass(rec, p) -> str:
    if rec is None or p is None:
        return "-"
    if rec == 0:
        return "n/a"
    return "PASS" if p <= 0.5 * rec else "FAIL"


def b_pass(share, events) -> str:
    if not events:
        return "n/a"
    return "PASS" if share >= 0.90 else "FAIL"


def block(title: str, header: list[str], rows: list[list]) -> list[str]:
    return [f"### {title}", "", "| " + " | ".join(header) + " |", "|" + "---|" * len(header),
            *("| " + " | ".join(map(str, r)) + " |" for r in rows), ""]


def render(results: dict, pooled: dict) -> str:
    runs = list(results) + ["pooled"]
    H_VALS = ["run", "recorded", "P1", "P2"]
    H_PASS = H_VALS + ["pass recorded", "pass P1", "pass P2"]

    def get(run: str, w: str) -> dict:
        return pooled[w] if run == "pooled" else results[run][w]

    def values(fn, fmt=f3) -> list[list]:
        return [[run, *(fmt(fn(get(run, w))) for w in WORLDS)] for run in runs]

    def with_pass(fn, marks) -> list[list]:
        rows = []
        for run in runs:
            ss = [get(run, w) for w in WORLDS]
            vals = [fn(s) for s in ss]
            rows.append([run, *map(f3, vals), *marks(vals, ss)])
        return rows

    def a_marks(vals, ss):
        return ["-"] + [a_pass(vals[0], v) for v in vals[1:]]

    def b_marks(key):
        return lambda vals, ss: [b_pass(v, s[key]) for v, s in zip(vals, ss)]

    consts = (f"START={START} GAIN={GAIN} DRY_STEP={DRY_STEP} VOTE_CAP={VOTE_CAP} CAP_CHARS={CAP_CHARS} "
              f"PROTECTED={PROTECTED} LATER={LATER} BARREN_USES={BARREN_USES}")
    lines = ["# Credit simulation (harness credit, P1 and P2 vs recorded)", "",
             (f"Constants: {consts}. Reasons come from the recorded turns. Shares are fractions. "
              "Pass marks follow the module docstring."), ""]
    lines += block("(a) Barren share (mean over play turns with >= 1 entry)", H_PASS,
                   with_pass(barren_share, a_marks))
    lines += block("(a) Barren entries per play turn", H_VALS, values(per_turn("barren_count_sum")))
    lines += block("(a) Notebook entries per play turn", H_VALS, values(per_turn("entries_sum")))
    lines += block("(a) Prompt notebook chars per play turn", H_VALS, values(per_turn("chars_sum"), f0))
    lines += block("(b) Kept after a new screen (all events)", H_PASS, with_pass(kept_share, b_marks("events")))
    lines += block("(b) Kept / events", H_VALS, values(lambda s: f"{s['kept']} / {s['events']}", str))
    lines += block("(b) Per entry, first event only: kept share", H_PASS,
                   with_pass(first_share, b_marks("first_events")))
    lines += block("(b) Per entry, first event only: kept / entries", H_VALS,
                   values(lambda s: f"{s['first_kept']} / {s['first_events']}", str))
    rows = [[run, w, s["ever"], *(s["removed"][k] for k in REMOVALS), s["reused"]]
            for run in results for w in WORLDS for s in [results[run][w]]]
    lines += block("Entries ever seen, removals by reason, ids back after absence (pooled row omitted)",
                   ["run", "world", "ever seen", *REMOVALS, "re-added"], rows)
    def lost_rows(field: str, n_key: str) -> list[list]:
        rows = []
        for run in [*results, "pooled"]:
            ls = [results[r]["lost"] for r in results] if run == "pooled" else [results[run]["lost"]]
            p1, p2 = collections.Counter(), collections.Counter()
            for x in ls:
                p1.update(x["P1"][field])
                p2.update(x["P2"][field])
            rows.append([run, sum(x[n_key] for x in ls), sum(p1.values()), *(p1[k] for k in REMOVALS),
                         sum(p2.values()), *(p2[k] for k in REMOVALS)])
        return rows

    def lost_header(n: str) -> list[str]:
        return ["run", n, "P1 lost", *(f"P1 {k}" for k in REMOVALS), "P2 lost", *(f"P2 {k}" for k in REMOVALS)]

    lines += block("Lost before a new screen: recorded new-screen events whose entry the sim had already removed",
                   lost_header("recorded events"), lost_rows("lost", "events"))
    lines += block("Lost before a new screen, per distinct entry (first recorded event of each entry)",
                   lost_header("recorded entries"), lost_rows("lost_entries", "entries"))
    return "\n".join(lines) + "\n"


# ---- selftest -------------------------------------------------------------------------------------------------

def rec(entries=(), thought="", presses=("A",), ops=(), new=False) -> dict:
    return {"thought": thought, "presses": list(presses), "error": None, "review": False, "ops": list(ops),
            "nb": {"goal": "", "entries": [dict(e) for e in entries]}, "frame_px": "a",
            "_fp_new": new, "_cluster": 1}


def selftest() -> None:
    L1 = {"id": "l1", "kind": "lesson", "text": "Stand still to wait for the timer", "votes": 2}

    def chain(outs):
        """Play turns with outcomes outs ('new' or 'same'), then one closing record that is not play."""
        return [rec([L1], "use l1", presses=("A",) if k < len(outs) else (),
                    new=k > 0 and outs[k - 1] == "new") for k in range(len(outs) + 1)]

    # 1. Used 10 times, no new screen: removed by credit at the 10th use.
    w, pids, _, _ = play_world(chain(["same"] * 10), {}, "P1")
    assert "l1" in pids[9] and "l1" not in pids[10] and w.removed["credit"] == 1, w.removed
    # 2. Used once, a new screen, then 15 dry uses: 2 + 2 - 3 = 1 vote, kept.
    w, _, _, _ = play_world(chain(["same", "new"] + ["same"] * 15), {}, "P1")
    assert w.sim["l1"]["votes"] == 1 and not w.removed and w.sim["l1"]["uses"] == 17, w.removed
    # 3. Cap: seven 1000-char entries; the two oldest go, the five newest stay.
    w = World("P1", {})
    for k in range(7):
        w.sync(k, rec([{"id": f"b{k}", "kind": "belief", "text": "x" * 1000, "votes": 2}]))
    w.cap()
    assert sorted(w.sim) == [f"b{k}" for k in range(2, 7)] and w.removed["cap"] == 2, sorted(w.sim)
    # 4. Forgotten in the recorded run: removed (model) on the next turn.
    recs = [rec([L1], "x", ops=[{"op": "forget", "id": "l1"}]), rec([], "x", presses=())]
    w, pids, _, _ = play_world(recs, eo.entry_reasons(recs, []), "P1")
    assert "l1" in pids[0] and "l1" not in pids[1] and w.removed["model"] == 1, w.removed
    # 5. A model vote of -2 removes in P2 only.
    recs = [rec([L1], "x", ops=[{"op": "vote", "id": "l1", "delta": -2}]), rec([], "x", presses=())]
    w2, _, _, _ = play_world(recs, {}, "P2")
    w1, _, _, _ = play_world(recs, {}, "P1")
    assert w2.removed["model_vote"] == 1 and not w1.removed, (w2.removed, w1.removed)
    # 6. used_by agrees with entry_outcomes.used_entries (an id hit and a 4-word hit).
    r = rec([L1, {"id": "b3", "kind": "belief", "text": "Press the A button now", "votes": 2}],
            thought="wait for the timer to finish, see b3")
    assert [e["id"] for e in used_by(r["nb"]["entries"], r["thought"])] == \
        [e["id"] for e in eo.used_entries(r)] == ["l1", "b3"]
    # 7. Lost before a new screen: 10 dry uses remove l1 (credit) before its new-screen use at turn 10.
    recs = chain(["same"] * 10 + ["new"])
    _, _, rev, _ = play_world(recs, {}, "recorded")
    w1, p1ids, _, _ = play_world(recs, {}, "P1")
    got = lost_before_new(rev, p1ids, w1.why)
    assert ("l1", 10) in rev and got["lost"] == collections.Counter({"credit": 1}) \
        and got["lost_entries"] == collections.Counter({"credit": 1}), got
    print("selftest OK (7 checks)")


def main() -> None:
    ap = argparse.ArgumentParser(description="Harness-credit simulation for pimlo notebook entries.")
    ap.add_argument("--scr", type=Path, help="scratchpad with out/*.turns.jsonl and runs/")
    ap.add_argument("--out-json", type=Path)
    ap.add_argument("--out-md", type=Path)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        selftest()
        return
    if not (args.scr and args.out_json and args.out_md):
        ap.error("--scr, --out-json and --out-md are required")
    results = analyse(args.scr)
    pooled = pool(results)
    constants = {k: globals()[k] for k in ("START", "GAIN", "DRY_STEP", "VOTE_CAP", "CAP_CHARS", "PROTECTED",
                                           "LATER", "BARREN_USES")}
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps({"constants": constants, "runs": results, "pooled": pooled},
                                        indent=1, default=str))
    args.out_md.write_text(render(results, pooled))
    print(f"wrote {args.out_json} and {args.out_md}")


if __name__ == "__main__":
    main()
