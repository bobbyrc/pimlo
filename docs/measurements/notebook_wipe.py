"""Replay a run's notebook ops through pimlo.notebook.Notebook and attribute every entry removal.

Usage: uv run python docs/measurements/notebook_wipe.py <events.jsonl> <turns.jsonl> [<notebook.json>]
       [--from H:MM] [--to H:MM] [--turns]

<turns.jsonl> is the run's history archive (turns-*.jsonl, gunzipped and concatenated in order). The replay
follows events.jsonl: a non-operator `escalate` halves votes (bot.py calls halve_votes on a stuck escalation),
each `turn` applies the matching archived answer's notebook ops, then enforce_cap. It checks itself against the
run's notebook_drop events and, if given, the final notebook.json.
"""
import collections
import json
import sys

from pimlo.notebook import Notebook

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))


def hms(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def parse_hm(v: str) -> float:
    h, m = v.split(":")
    return int(h) * 3600 + int(m) * 60


def main(argv):
    opt = {a: argv[i + 1] for i, a in enumerate(argv) if a in ("--from", "--to")}
    args = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] not in opt)]
    events = [json.loads(l) for l in open(args[0])]
    records = [json.loads(l) for l in open(args[1])]
    t0 = next(e["t"] for e in events if e["kind"] == "resumed_play")
    lo, hi = parse_hm(opt.get("--from", "0:00")), parse_hm(opt.get("--to", "99:00"))
    nb = Notebook(platform=GB)
    ri = 0
    turn = 0
    by_cause = collections.Counter()
    by_cause_model = collections.Counter()
    drops_replay, drops_logged = [], []
    timeline = []  # (play_s, turn, n_entries)
    halvings = halved_down = 0
    at_one_by_halving = set()  # entries whose latest drop to 1 vote came from a halving
    killed_after_halving = 0
    removals = []  # (play_s, turn, model, escalated, cause, id, votes_before, text, thought)
    for e in events:
        k = e["kind"]
        if k == "escalate" and e.get("reason") != "operator":
            pre = {i: x.votes for i, x in nb.entries.items()}
            if nb.halve_votes():
                halvings += 1
                for i, x in nb.entries.items():
                    if x.votes < pre[i]:
                        halved_down += 1
                        at_one_by_halving.add(i) if x.votes == 1 else None
        elif k == "notebook_drop":
            drops_logged += e["ids"]
        elif k == "turn":
            r = records[ri]
            ri += 1
            turn += 1
            assert r["model"] == e["model"], (turn, r["model"], e["model"])
            ops = r["answer"].get("notebook") or []
            before = {i: (x.votes, x.text) for i, x in nb.entries.items()}
            nb.apply(ops, e["t"])
            for i, x in nb.entries.items():
                if i in at_one_by_halving and (x.votes != 1 or before.get(i, (0,))[0] != 1):
                    at_one_by_halving.discard(i)
            gone_ops = set(before) - set(nb.entries)
            dropped = nb.enforce_cap()
            drops_replay += dropped
            ps = e["t"] - t0
            model = "esc" if e.get("escalated") else "slow"
            for i in sorted(gone_ops | set(dropped)):
                how = nb.tombstones[i].how if i in nb.tombstones else "?"
                if i in at_one_by_halving:
                    killed_after_halving += 1
                    at_one_by_halving.discard(i)
                by_cause[how] += 1
                by_cause_model[(how, model)] += 1
                if lo <= ps <= hi:
                    removals.append((ps, turn, model, how, i, before[i][0], before[i][1], r["answer"].get("thought", ""), ops))
            timeline.append((ps, turn, len(nb.entries)))
    print(f"turns replayed: {turn} (archive records {len(records)})")
    print(f"cap drops: replay {drops_replay} vs logged {drops_logged}: {'MATCH' if drops_replay == drops_logged else 'DIFFER'}")
    if len(args) > 2:
        final = json.load(open(args[2]))
        want = {x["id"]: (x["votes"], x["text"]) for x in final["entries"]}
        got = {i: (x.votes, x.text) for i, x in nb.entries.items()}
        print(f"final notebook: {'MATCH' if want == got else 'DIFFER'} ({len(got)} replayed, {len(want)} saved)")
    print(f"halvings that acted: {halvings}, votes lowered by them: {halved_down}; "
          f"removed entries whose last fall to 1 vote was a halving: {killed_after_halving}")
    print("removals by cause:", dict(by_cause))
    print("removals by cause and model:", dict(by_cause_model))
    print("\nentries every 5 min of play:")
    nxt = 0
    for ps, t, n in timeline:
        if ps >= nxt:
            print(f"  {hms(ps)} turn {t}: {n} entries")
            nxt += 300
    print(f"\nremovals between {hms(lo)} and {hms(min(hi, timeline[-1][0]))}: {len(removals)}")
    for ps, t, model, how, i, v, text, thought, ops in removals:
        print(f"  {hms(ps)} turn {t} {model} {how} {i} (had {v} votes): {text[:90]!r}")
        if "--turns" in argv:
            print(f"      thought: {thought[:200]!r}")
            print(f"      ops: {json.dumps(ops)[:400]}")


if __name__ == "__main__":
    main(sys.argv[1:])
