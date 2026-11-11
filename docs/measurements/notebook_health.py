"""Notebook health and stuck-trip rates for one time window of a pimlo run. Read-only; writes no files.
  1. window: turns, stuck trips and escalations per hour; turns that carried a problem.
  2. trips: the stuck threshold re-simulated at other limits, next to the live rate.
  3. phantoms: vote/edit ops naming an id the model was not shown (archive).
  4. replay: the real notebook ops re-applied to the current Notebook under three rule sets (archive).
     OFFLINE ESTIMATE: a model shown different feedback would have sent different ops.

Get the data: scp apple:.local/share/pimlo/runs/<run>/events.jsonl RUN_DIR/
              scp 'apple:/Volumes/Data/pimlo/history/<run>/turns-*' RUN_DIR/
Run from the repo root: uv run python docs/measurements/notebook_health.py RUN_DIR --from "2026-11-09 23:13" --to "2026-11-10 00:03"
"""

import argparse
import bisect
import collections
import datetime as dt
import gzip
import json
import re
from pathlib import Path

import pimlo.notebook as nbmod
from pimlo.buttons import Press
from pimlo.notebook import KINDS, Entry, Notebook

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

ENTRY = re.compile(r"^([blp])(\d+) \[(\d+)\] (.*)$")
OLD_ID_IN_TEXT = re.compile(r"(?!x)x")  # matches nothing: no stale-id notes before fix 7
KIND_OF = {prefix: kind for kind, prefix in KINDS.items()}


def read_jsonl(path):
    with (gzip.open if path.suffix == ".gz" else open)(path, "rt") as f:
        return [json.loads(line) for line in f if line.strip()]


def load(run):
    events = sorted(read_jsonl(run / "events.jsonl"), key=lambda e: e["t"])
    files = {}
    for p in sorted(run.glob("turns-*.jsonl*")):
        files.setdefault(p.name.removesuffix(".gz"), p)  # the plain copy sorts first
    recs = sorted((r for p in files.values() for r in read_jsonl(p)), key=lambda r: float(r["t"]))
    return events, recs


def section(user):
    """The 'Your notebook:' block of a prompt, up to the recent turns."""
    return user.split("Your notebook:\n", 1)[1].split("\n\nYour recent turns", 1)[0] if "Your notebook:\n" in user else ""


def recent_turns(user):
    return user.split("Your recent turns", 1)[1].split("\n\nIn your last", 1)[0] if "Your recent turns" in user else ""


def problems(user):
    return re.sub(r"current ids:.*", "", user.split("Problems with your last answer:", 1)[1]) if "Problems with your last answer:" in user else ""


def ops_of(rec):
    ans = rec.get("answer")
    ops = ans.get("notebook") if isinstance(ans, dict) else None
    return ops if isinstance(ops, list) else []


def ids_in(user):
    """{id: votes} for the entries this prompt showed."""
    return {m.group(1) + m.group(2): int(m.group(3)) for m in map(ENTRY.match, section(user).splitlines()) if m}


def is_vote_or_edit(op):
    return isinstance(op, dict) and op.get("op") in ("vote", "edit") and isinstance(op.get("id"), str)


def counts(W):
    trips = collections.Counter(e.get("reason") for e in W if e["kind"] == "stuck")
    esc = sum(1 for e in W if e["kind"] == "escalate" and e.get("reason") != "operator")
    return trips, esc


def show_window(W, hrs):
    turns = [e for e in W if e["kind"] == "turn"]
    trips, esc = counts(W)
    print(f"hours {hrs:.2f}  turns {len(turns)}")
    for reason, n in sorted(trips.items(), key=str):
        print(f"stuck trips, reason {reason}: {n} ({n / hrs:.1f}/h)")
    print(f"escalations (not operator): {esc} ({esc / hrs:.1f}/h)")
    kinds, with_problem = collections.Counter(), 0
    for e in turns:
        ps = e.get("problems") or []
        with_problem += bool(ps)
        for p in ps:
            m = re.match(r"(\w+): no entry '", p)
            kinds[f"no entry by {m.group(1)}" if m else "same topic" if "same topic as" in p
                  else "duplicate" if "already known as" in p else "other"] += 1
    print(f"turns with a problem: {with_problem} of {len(turns)} ({with_problem / len(turns):.0%})")
    for kind, n in kinds.most_common():
        print(f"  problems, {kind}: {n}")


def turn_seq(W):
    """One row per turn: presses sent, whether its screen was new or changed, and whether a trip fired."""
    seq = []
    for e in W:
        k = e["kind"]
        if k == "turn_start":
            seq.append({"new": bool(e.get("screen_new")), "chg": bool(e.get("screen_changed")), "p": 0, "trip": False})
        elif seq and k == "turn":
            seq[-1]["p"] += e.get("presses") or 0
        elif seq and k == "fast":
            seq[-1]["p"] += 1
        elif seq and k == "stuck":
            seq[-1]["trip"] = True
    return seq


def simulate(seq, limit, all_presses, hrs):
    """The stuck rule: a trip after `limit` presses with no new screen; two trips in a row escalate."""
    count = trips = esc = run_trips = 0
    for s in seq:
        if s["new"]:
            count = run_trips = 0
        count += s["p"] if all_presses or not s["chg"] else 0
        if count >= limit:
            trips, run_trips, count = trips + 1, run_trips + 1, 0
        if run_trips >= 2:
            esc, run_trips = esc + 1, 0
    return trips / hrs, esc / hrs


def show_trips(W, hrs):
    seq = turn_seq(W)
    rows = [i for i, s in enumerate(seq) if s["trip"]]
    late = sum(1 for i in rows if (next((j for j in range(i + 1, len(seq)) if seq[j]["new"]), None) or 10**9) - i > 30)
    print(f"trips with no new screen within 30 turns after them (or none in window): "
          f"{late} of {len(rows)} ({late / max(1, len(rows)):.0%})")
    print(f"{'limit':>6}  {'all presses: trips/h':>21} {'esc/h':>6}   {'no-change presses: trips/h':>27} {'esc/h':>6}")
    for limit in (20, 30, 40, 60, 80, 120):
        t_all, e_all = simulate(seq, limit, True, hrs)
        t_chg, e_chg = simulate(seq, limit, False, hrs)
        print(f"{limit:>6}  {t_all:>21.1f} {e_all:>6.1f}   {t_chg:>27.1f} {e_chg:>6.1f}")
    trips, esc = counts(W)
    print(f"{'live':>6}  {sum(trips.values()) / hrs:>21.1f} {esc / hrs:>6.1f}")


def show_phantoms(recs):
    top = collections.Counter()  # prefix -> largest id number seen in any prompt notebook
    for r in recs:
        for i in ids_in(r["user"]):
            top[i[0]] = max(top[i[0]], int(i[1:]))
    where, when, total = collections.Counter(), collections.Counter(), 0
    for r in recs:
        shown = ids_in(r["user"])
        for op in ops_of(r):
            if not is_vote_or_edit(op) or op["id"] in shown:
                continue
            total += 1
            pat = re.compile(r"\b" + re.escape(op["id"]) + r"\b")
            seen = [name for name, txt in (("entry text", section(r["user"])), ("recent turns", recent_turns(r["user"])),
                                           ("problems", problems(r["user"]))) if pat.search(txt)]
            where[" + ".join(seen) or "nowhere"] += 1
            m = re.fullmatch(r"([blp])(\d+)", op["id"])
            when["never given out" if not m or int(m.group(2)) > top[m.group(1)] else "given out before"] += 1
    print(f"vote/edit ops on an id missing from that prompt's notebook: {total}")
    for name, n in where.most_common():
        print(f"  id visible in: {name}: {n}")
    for name, n in when.most_common():
        print(f"  {name}: {n}")


def first_counters(recs):
    """Id counters at the first archived turn: the lowest number of each prefix handed out later."""
    first = ids_in(recs[0]["user"])
    later = set().union(*(set(ids_in(r["user"])) for r in recs[1:]))
    new = later - set(first)
    out = {}
    for p in KINDS.values():
        nums = [int(i[1:]) for i in new if i[0] == p]
        out[p] = min(nums) if nums else 1 + max([int(i[1:]) for i in first if i[0] == p] or [0])
    return out


def _press(s):
    m = re.match(r"(\S+) hold (\d+) wait (\d+)", s)
    if m:
        return Press(frozenset(m.group(1).split("+")), int(m.group(2)), int(m.group(3)))
    nums = re.findall(r"\d+", s)
    return Press(frozenset(), 0, int(nums[-1]) if nums else 30)


def parse(user, t0):
    """Rebuild the Notebook as the first prompt showed it. Goal, routines and named values count toward the cap."""
    nb, mode = Notebook(platform=GB), None
    for line in section(user).splitlines():
        if line.startswith("Goal: "):
            nb.goal = "" if line[6:] == "(none)" else line[6:]
        elif not line:
            mode = None  # a blank line ends the notebook; the screen notes after it are not routines
        elif line.rstrip(":").lower().rstrip("s") in KINDS:
            mode = "e"
        elif line == "Routines:":
            mode = "r"
        elif line.startswith("Named values: "):
            nb.named.update({k: int(v, 16) for k, v in (kv.split("=") for kv in line[14:].split(", "))})
        elif mode == "e" and (m := ENTRY.match(line)):
            pre, num, votes, rest = m.groups()
            body = rest[:-1] if rest.endswith(")") else rest
            text, _, evidence = body.rpartition(" (")
            if not text:
                text, evidence = rest, ""
            created = t0 - 10000 + len(nb.entries) + 1
            nb.entries[pre + num] = Entry(pre + num, KIND_OF[pre], text, evidence, int(votes), created, created)
        elif mode == "r" and ": " in line:
            name, presses = line.split(": ", 1)
            nb.routines[name] = [_press(s) for s in presses.split(", ")]
    return nb


def replay(recs, events, old_rules, drop_echoed):
    saved = nbmod.HALVE_EVERY, nbmod._ID_IN_TEXT
    if old_rules:
        nbmod.HALVE_EVERY, nbmod._ID_IN_TEXT = 0, OLD_ID_IN_TEXT  # halve on every escalation; no id-in-text check
    try:
        return _replay(recs, events, drop_echoed)
    finally:
        nbmod.HALVE_EVERY, nbmod._ID_IN_TEXT = saved


def _replay(recs, events, drop_echoed):
    starts = [e["t"] for e in events if e["kind"] == "turn_start"]
    stuck_escs = [e["t"] for e in events if e["kind"] == "escalate" and e.get("reason") != "operator"]
    nb = parse(recs[0]["user"], float(recs[0]["t"]))
    nb._next = first_counters(recs)
    c, hist, removed, max_votes, matched = collections.Counter(), collections.Counter(), collections.Counter(), 0, 0
    for r in recs:
        t = float(r["t"])
        k = bisect.bisect_right(starts, t + 0.5) - 1  # the turn_start this turn belongs to
        if k >= 0 and any(abs(x - starts[k]) < 1 for x in stuck_escs) and nb.halve_votes():
            c["halvings"] += 1
        for e in nb.entries.values():
            hist[e.votes] += 1
            max_votes = max(max_votes, e.votes)
        matched += set(nb.entries) == set(ids_in(r["user"]))
        ops = ops_of(r)
        if drop_echoed:  # assumption: a vote/edit on a gone id that only the recent-turns echo shows is not sent
            ops = [op for op in ops if not (is_vote_or_edit(op) and op["id"] not in nb.entries and
                                            re.search(r"\b" + re.escape(op["id"]) + r"\b", recent_turns(r["user"])) and
                                            not re.search(r"\b" + re.escape(op["id"]) + r"\b", section(r["user"])))]
        c["missing"] += sum(1 for op in ops if is_vote_or_edit(op) and op["id"] not in nb.entries)
        before = set(nb.entries)
        errs = nb.apply(ops, t)
        nb.enforce_cap()
        for gone in before - set(nb.entries):
            tomb = nb.tombstones.get(gone)
            removed[tomb.how if tomb else "unknown"] += 1
        c["cite"] += sum("you cited gone ids" in e for e in errs)
        c["repeat"] += sum("it repeats" in e for e in errs)
    total = sum(hist.values()) or 1
    return {"halvings": c["halvings"], "share": [hist[1] / total, hist[2] / total,
                                                 sum(v for k2, v in hist.items() if k2 >= 3) / total],
            "max": max_votes, "removed": removed, "missing": c["missing"], "cite": c["cite"],
            "repeat": c["repeat"], "matched": matched, "turns": len(recs),
            "final": sorted(collections.Counter(e.votes for e in nb.entries.values()).items())}


def show_replay(recs, events):
    print("OFFLINE ESTIMATE: replays the model's real ops; a model shown different feedback would have sent different ops")
    print(f"{'scenario':<24}{'halvings':>9}{'@1':>7}{'@2':>7}{'@3+':>7}{'max':>5}"
          f"  {'removed: voted out/dropped/merged/forgotten':<44}{'missing-id ops':>15}{'stale-cite notes':>17}{'repeat':>8}")
    results = []
    for name, old, echo in [("before (old rules)", True, False), ("after (fixes 2,3,6,7)", False, False),
                            ("after + fix 1 estimate", False, True)]:
        r = replay(recs, events, old, echo)
        results.append((name, r))
        rem, (s1, s2, s3) = r["removed"], r["share"]
        removed = f"{rem['voted out']}/{rem['dropped']}/{rem['merged']}/{rem['forgotten']}"
        print(f"{name:<24}{r['halvings']:>9}{s1:>7.0%}{s2:>7.0%}{s3:>7.0%}{r['max']:>5}"
              f"  {removed:<44}{r['missing']:>15}{r['cite']:>17}{r['repeat']:>8}")
    for name, r in results:
        print(f"{name}: final vote histogram {r['final']}; replay had the real prompt's entry ids "
              f"on {r['matched']} of {r['turns']} turns")


def main():
    p = argparse.ArgumentParser(description="Notebook health for one time window of a pimlo run (read-only).")
    p.add_argument("run_dir", type=Path)
    p.add_argument("--from", dest="start", required=True, help='local time, e.g. "2026-11-09 23:13"')
    p.add_argument("--to", dest="end", required=True, help='local time, e.g. "2026-11-10 00:03"')
    a = p.parse_args()
    t0, t1 = dt.datetime.fromisoformat(a.start).timestamp(), dt.datetime.fromisoformat(a.end).timestamp()
    events, recs = load(a.run_dir)
    W = [e for e in events if t0 <= e["t"] < t1]
    first, last = (dt.datetime.fromtimestamp(float(r["t"])).strftime("%H:%M") for r in (recs[0], recs[-1]))
    print("== 1. window")
    show_window(W, (t1 - t0) / 3600)
    print("== 2. trips")
    show_trips(W, (t1 - t0) / 3600)
    print(f"== 3. phantoms (archive: {len(recs)} turns, {first} to {last})")
    show_phantoms(recs)
    print("== 4. replay (archive)")
    show_replay(recs, events)


if __name__ == "__main__":
    main()
