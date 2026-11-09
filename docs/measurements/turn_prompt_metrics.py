#!/usr/bin/env python3
"""Summarise one measurement window of a pimlo run from its events.jsonl.

Metrics, one line each:
  window            start, end, and how many minutes of events the window actually covers.
  turns             count of "turn" events, plus turn_failed and escalate counts.
  per turn          mean and median prompt tokens, mean and median latency, mean completion tokens.
  notebook ops      adds by kind, vote+, vote-, forget, edit, merge, goal, routine, name, fast,
                    clear_fast, and adds per turn.
  duplicates        problems containing "already known as" (rejected duplicate adds).
  add errors        problems starting "add:" that are not duplicates.
  evicted by cap    total ids in notebook_drop events.
  share_voted_down  vote- / max(1, accepted adds), where accepted = adds - duplicates - add errors.
  Laya use          name ops, fast ops, fast events, handback events and their reasons.
  progress          stuck count; screen_changed rate over turn_start events that carry the field;
                    distinct screens = --status-end - --status-start (admin /status screens_seen).
  notebook          with --notebook: entry counts by kind, entries with votes >= 5, named, fast.
  examples          up to 8 evenly spread add-op texts from the window.

Usage:
  python3 docs/measurements/turn_prompt_metrics.py EVENTS [--start T] [--minutes 16]
      [--notebook NOTEBOOK_JSON] [--status-start N --status-end N] [--json]
  python3 docs/measurements/turn_prompt_metrics.py --selftest

Python 3.9+ standard library only; no pimlo import needed.
"""

import argparse
import collections
import json
import re
import statistics
import sys
import tempfile
import os

ADD_RE = re.compile(r"^add (\w+):\s*(.*)$", re.S)
VOTE_RE = re.compile(r"^vote \S+ ([+-]?\d+)")
# (prefix, counter name) for the notebook ops that are not adds or votes.
PREFIX_OPS = [
    ("forget ", "forget"),
    ("edit ", "edit"),
    ("merge ", "merge"),
    ("goal:", "goal"),
    ("routine ", "routine"),
    ("name ", "name"),
    ("fast", "fast"),
    ("clear fast", "clear_fast"),
]
DUP_MARK = "already known as"
EXAMPLE_COUNT = 8
# Kinds written before the look -> turn rename; readers map them, writers never do.
OLD_KINDS = {"look_start": "turn_start", "look": "turn", "look_failed": "turn_failed",
             "look_discarded": "turn_discarded", "look_png_failed": "turn_png_failed"}


def cut(text, limit=140):
    text = str(text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def fmt(value, spec=""):
    return "n/a" if value is None else format(value, spec)


def r3(value):
    return None if value is None else round(value, 3)


def load_events(path):
    events = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            t, kind = obj.get("t"), obj.get("kind")
            if isinstance(t, bool) or not isinstance(t, (int, float)) or not isinstance(kind, str):
                continue
            obj["t"] = float(t)
            obj["kind"] = OLD_KINDS.get(kind, kind)
            events.append(obj)
    return events


def numbers(items, field):
    out = []
    for item in items:
        value = item.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out.append(float(value))
    return out


def strings(items, field):
    out = []
    for item in items:
        for value in item.get(field) or []:
            if isinstance(value, str):
                out.append(value)
    return out


def spread(items, count):
    if len(items) <= count:
        return list(items)
    indices = [round(i * (len(items) - 1) / (count - 1)) for i in range(count)]
    return [items[i] for i in indices]


def pick_window(events, start, minutes):
    if start is None:
        starts = [e["t"] for e in events if e["kind"] == "start"]
        if starts:
            start = min(starts)
        elif events:
            start = min(e["t"] for e in events)
        else:
            raise SystemExit("no events in the file and no --start given")
    end = start + minutes * 60
    inside = [e for e in events if start <= e["t"] < end]
    return start, end, inside


def summarise(events, start=None, minutes=16.0, status_start=None, status_end=None):
    start, end, inside = pick_window(events, start, minutes)
    by_kind = collections.defaultdict(list)
    for event in inside:
        by_kind[event["kind"]].append(event)

    turns = by_kind["turn"]
    covered = (max(e["t"] for e in inside) - start) / 60 if inside else 0.0

    # Notebook ops and problems from every turn in the window.
    ops = strings(turns, "notebook_ops")
    problems = strings(turns, "problems")
    adds = collections.Counter()
    add_texts = []
    counts = collections.Counter()
    for op in ops:
        match = ADD_RE.match(op)
        if match:
            adds[match.group(1)] += 1
            add_texts.append({"kind": match.group(1), "text": match.group(2)})
            continue
        if op.startswith("vote "):
            vote = VOTE_RE.match(op)
            if vote and int(vote.group(1)) < 0:
                counts["vote_minus"] += 1
            elif vote and int(vote.group(1)) > 0:
                counts["vote_plus"] += 1
            continue
        for prefix, name in PREFIX_OPS:
            if op.startswith(prefix):
                counts[name] += 1
                break

    total_adds = sum(adds.values())
    duplicates = sum(1 for p in problems if DUP_MARK in p)
    add_errors = sum(1 for p in problems if p.startswith("add:") and DUP_MARK not in p)
    accepted = total_adds - duplicates - add_errors
    share = counts["vote_minus"] / max(1, accepted)

    latency = numbers(turns, "latency_s")
    prompt = numbers(turns, "prompt_tokens")
    completion = numbers(turns, "completion_tokens")

    handbacks = by_kind["handback"]
    reasons = collections.Counter(str(e.get("reason")) for e in handbacks)
    samples = [e["screen_changed"] for e in by_kind["turn_start"]
               if isinstance(e.get("screen_changed"), bool)]
    screen_rate = sum(samples) / len(samples) if samples else None
    distinct = None
    if status_start is not None and status_end is not None:
        distinct = status_end - status_start

    return {
        "window": {
            "start": start,
            "end": end,
            "minutes_covered": r3(covered),
            "events": len(inside),
        },
        "turns": {
            "count": len(turns),
            "turn_failed": len(by_kind["turn_failed"]),
            "escalate": len(by_kind["escalate"]),
            "prompt_tokens_mean": r3(statistics.mean(prompt)) if prompt else None,
            "prompt_tokens_median": r3(statistics.median(prompt)) if prompt else None,
            "latency_s_mean": r3(statistics.mean(latency)) if latency else None,
            "latency_s_median": r3(statistics.median(latency)) if latency else None,
            "completion_tokens_mean": r3(statistics.mean(completion)) if completion else None,
        },
        "notebook_ops": {
            "adds_total": total_adds,
            "add_belief": adds["belief"],
            "add_lesson": adds["lesson"],
            "add_place": adds["place"],
            "adds_per_turn": r3(total_adds / len(turns)) if turns else None,
            "vote_plus": counts["vote_plus"],
            "vote_minus": counts["vote_minus"],
            "forget": counts["forget"],
            "edit": counts["edit"],
            "merge": counts["merge"],
            "goal": counts["goal"],
            "routine": counts["routine"],
            "name": counts["name"],
            "fast": counts["fast"],
            "clear_fast": counts["clear_fast"],
        },
        "problems": {
            "duplicates": duplicates,
            "add_errors": add_errors,
            "accepted_adds": accepted,
            "share_voted_down": r3(share),
        },
        "evicted_by_cap": sum(len(e.get("ids") or []) for e in by_kind["notebook_drop"]),
        "laya": {
            "name_ops": counts["name"],
            "fast_ops": counts["fast"],
            "fast_events": len(by_kind["fast"]),
            "handback_events": len(handbacks),
            "handback_reasons": dict(reasons),
        },
        "progress": {
            "stuck": len(by_kind["stuck"]),
            "screen_changed_rate": r3(screen_rate),
            "screen_changed_samples": len(samples),
            "distinct_screens": distinct,
        },
        "examples": spread(add_texts, EXAMPLE_COUNT),
    }


def notebook_summary(path):
    with open(path, encoding="utf-8") as fh:
        nb = json.load(fh)
    if not isinstance(nb, dict):
        raise SystemExit("notebook file is not a JSON object: %s" % path)
    entries = [e for e in nb.get("entries") or [] if isinstance(e, dict)]
    strong = [e for e in entries
              if isinstance(e.get("votes"), (int, float)) and e["votes"] >= 5]
    return {
        "entries": len(entries),
        "by_kind": dict(collections.Counter(str(e.get("kind")) for e in entries)),
        "strong": [{"id": e.get("id"), "votes": e.get("votes"), "text": e.get("text") or "",
                    "evidence": e.get("evidence") or ""} for e in strong],
        "named": nb.get("named") or {},
        "fast": nb.get("fast"),
    }


def format_text(r):
    w, lk, no, pr = r["window"], r["turns"], r["notebook_ops"], r["problems"]
    la, pg = r["laya"], r["progress"]
    lines = [
        "Window",
        "  start %s  end %s  covered %s of the window (%d events)"
        % (fmt(w["start"], ".1f"), fmt(w["end"], ".1f"),
           fmt(w["minutes_covered"], ".2f") + " min", w["events"]),
        "Turns",
        "  turns %d   turn_failed %d   escalate %d"
        % (lk["count"], lk["turn_failed"], lk["escalate"]),
        "  prompt tokens   mean %s   median %s"
        % (fmt(lk["prompt_tokens_mean"], ".1f"), fmt(lk["prompt_tokens_median"], ".1f")),
        "  latency s       mean %s   median %s"
        % (fmt(lk["latency_s_mean"], ".2f"), fmt(lk["latency_s_median"], ".2f")),
        "  completion tok  mean %s" % fmt(lk["completion_tokens_mean"], ".1f"),
        "Notebook ops",
        "  adds %d (belief %d, lesson %d, place %d)   adds per turn %s"
        % (no["adds_total"], no["add_belief"], no["add_lesson"], no["add_place"],
           fmt(no["adds_per_turn"], ".2f")),
        "  vote+ %d  vote- %d  forget %d  edit %d  merge %d  goal %d  routine %d"
        % (no["vote_plus"], no["vote_minus"], no["forget"], no["edit"], no["merge"],
           no["goal"], no["routine"]),
        "  name %d  fast %d  clear_fast %d" % (no["name"], no["fast"], no["clear_fast"]),
        "Problems",
        "  duplicate adds %d (\"already known as\")   add errors %d   accepted adds %d"
        % (pr["duplicates"], pr["add_errors"], pr["accepted_adds"]),
        "  share_voted_down %s  (vote- / max(1, accepted adds))"
        % fmt(pr["share_voted_down"], ".2f"),
        "Evicted by cap: %d ids" % r["evicted_by_cap"],
        "Laya",
        "  name ops %d   fast ops %d   fast events %d   handback events %d"
        % (la["name_ops"], la["fast_ops"], la["fast_events"], la["handback_events"]),
        "  handback reasons: %s"
        % (", ".join("%s=%d" % kv for kv in sorted(la["handback_reasons"].items())) or "none"),
        "Progress",
        "  stuck %d   screen_changed %s (n=%d)   distinct screens %s"
        % (pg["stuck"], fmt(pg["screen_changed_rate"], ".2f") if pg["screen_changed_samples"]
           else "n/a", pg["screen_changed_samples"], fmt(pg["distinct_screens"])),
        "Examples (add ops, evenly spread)",
    ]
    for ex in r["examples"]:
        lines.append('  - [%s] "%s"' % (ex["kind"], cut(ex["text"])))
    if not r["examples"]:
        lines.append("  none")
    if "notebook" in r:
        nb = r["notebook"]
        lines += [
            "Notebook",
            "  entries %d (%s)" % (nb["entries"], ", ".join(
                "%s %d" % kv for kv in sorted(nb["by_kind"].items())) or "none"),
            "  entries with votes >= 5:",
        ]
        for e in nb["strong"]:
            lines.append("    %s [%s] %s | %s"
                         % (e["id"], e["votes"], cut(e["text"]), cut(e["evidence"])))
        if not nb["strong"]:
            lines.append("    none")
        lines.append("  named: %s" % cut(json.dumps(nb["named"], ensure_ascii=False,
                                                     sort_keys=True), 400))
        fast = nb["fast"]
        question = fast.get("question", fast) if isinstance(fast, dict) else fast
        lines.append("  fast question: %s" % cut(json.dumps(question, ensure_ascii=False), 400))
    return "\n".join(lines)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def selftest():
    base = 1000.0
    turn_common = {"model": "m", "expect": "", "buttons": [], "escalated": False}
    rows = [
        {"t": 900.0, "kind": "turn", "notebook_ops": ["add belief: outside window"],
         "problems": [], "latency_s": 9.0, "prompt_tokens": 9999, "completion_tokens": 9999},
        {"t": base, "kind": "start"},
        {"t": 1010.0, "kind": "turn_start", "screen_changed": True},
        dict(turn_common, t=1020.0, kind="turn",
             notebook_ops=["add lesson: press A to confirm", "add belief: hall is north",
                           "vote l3 -1", "name x = C0F3"],
             problems=[], latency_s=2.0, prompt_tokens=100, completion_tokens=20),
        {"t": 1030.0, "kind": "fast"},
        {"t": 1040.0, "kind": "handback", "reason": "stuck_twice"},
        {"t": 1050.0, "kind": "stuck"},
        {"t": 1060.0, "kind": "turn_start", "screen_changed": False},
        {"t": 1070.0, "kind": "notebook_drop", "ids": ["l9", "b4"]},
        dict(turn_common, t=1080.0, kind="turn",
             notebook_ops=["add place: town", "add lesson: walk left", "vote l3 -1",
                           "fast: is it a door?", "forget b2"],
             problems=["add: already known as l3", "add: bad shape"],
             latency_s=4.0, prompt_tokens=None, completion_tokens=40),
        {"t": 1090.0, "kind": "turn_failed"},
        {"t": 1095.0, "kind": "escalate", "reason": "operator"},
    ]
    lines = [json.dumps(r) for r in rows] + ["not json", json.dumps({"kind": "turn"})]
    with tempfile.TemporaryDirectory() as tmp:
        events_path = os.path.join(tmp, "events.jsonl")
        with open(events_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        notebook_path = os.path.join(tmp, "notebook.json")
        with open(notebook_path, "w", encoding="utf-8") as fh:
            json.dump({"entries": [
                {"id": "l3", "kind": "lesson", "text": "x", "evidence": "e", "votes": 6},
                {"id": "b1", "kind": "belief", "text": "y", "evidence": "", "votes": 2},
            ], "named": {"x": "C0F3"}, "fast": None}, fh)

        events = load_events(events_path)
        check(len(events) == len(rows), "parser kept %d events, want %d" % (len(events), len(rows)))
        mixed_path = os.path.join(tmp, "mixed.jsonl")
        reverse = {new: old for old, new in OLD_KINDS.items()}
        with open(mixed_path, "w", encoding="utf-8") as fh:
            for i, row in enumerate(rows):
                if i < len(rows) // 2:  # the first half of the file is from an old run
                    row = dict(row, kind=reverse.get(row["kind"], row["kind"]))
                fh.write(json.dumps(row) + "\n")
        check(summarise(load_events(mixed_path)) == summarise(events),
              "old and new kind names must summarise the same")
        r = summarise(events)
        nb = notebook_summary(notebook_path)
        r["notebook"] = nb
        format_text(r)

    lk, no, pr = r["turns"], r["notebook_ops"], r["problems"]
    check(r["window"]["start"] == base, "window start should be the start event")
    check(abs(r["window"]["minutes_covered"] - 95 / 60) < 0.01, "minutes covered wrong")
    check(lk["count"] == 2, "turns count %r" % lk["count"])
    check(lk["turn_failed"] == 1 and lk["escalate"] == 1, "turn_failed/escalate wrong")
    check(lk["prompt_tokens_mean"] == 100 and lk["prompt_tokens_median"] == 100,
          "prompt tokens should ignore None")
    check(lk["latency_s_mean"] == 3.0 and lk["latency_s_median"] == 3.0, "latency wrong")
    check(lk["completion_tokens_mean"] == 30, "completion mean wrong")
    check(no["adds_total"] == 4, "adds_total %r" % no["adds_total"])
    check((no["add_lesson"], no["add_belief"], no["add_place"]) == (2, 1, 1),
          "add kinds wrong")
    check(no["adds_per_turn"] == 2.0, "adds per turn wrong")
    check((no["vote_minus"], no["vote_plus"]) == (2, 0), "votes wrong")
    check((no["forget"], no["name"], no["fast"]) == (1, 1, 1), "forget/name/fast wrong")
    check(pr["duplicates"] == 1 and pr["add_errors"] == 1, "duplicates/add errors wrong")
    check(pr["accepted_adds"] == 2 and pr["share_voted_down"] == 1.0, "share wrong")
    check(r["evicted_by_cap"] == 2, "evicted wrong")
    check(r["laya"]["fast_events"] == 1 and r["laya"]["handback_events"] == 1, "laya events")
    check(r["laya"]["handback_reasons"] == {"stuck_twice": 1}, "handback reasons")
    check(r["progress"]["stuck"] == 1, "stuck wrong")
    check(r["progress"]["screen_changed_rate"] == 0.5, "screen_changed rate wrong")
    check(r["progress"]["distinct_screens"] is None, "distinct screens without status args")
    check(len(r["examples"]) == 4 and r["examples"][0]["text"] == "press A to confirm",
          "examples wrong")
    check(nb["entries"] == 2 and nb["by_kind"] == {"lesson": 1, "belief": 1},
          "notebook counts wrong")
    check([e["id"] for e in nb["strong"]] == ["l3"], "notebook strong entries wrong")
    print("selftest ok")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Summarise one measurement window of a pimlo events.jsonl.")
    parser.add_argument("events", nargs="?", help="path to events.jsonl")
    parser.add_argument("--start", type=float,
                        help="window start, unix seconds (default: first 'start' event)")
    parser.add_argument("--minutes", type=float, default=16.0,
                        help="window length in minutes (default 16)")
    parser.add_argument("--notebook", help="notebook.json to summarise")
    parser.add_argument("--status-start", type=int,
                        help="screens_seen from admin /status at window start")
    parser.add_argument("--status-end", type=int,
                        help="screens_seen from admin /status at window end")
    parser.add_argument("--json", action="store_true",
                        help="print one JSON object instead of the text report")
    parser.add_argument("--selftest", action="store_true",
                        help="run the built-in checks and exit")
    args = parser.parse_args(argv)

    if args.selftest:
        selftest()
        return 0
    if not args.events:
        parser.error("EVENTS is required")

    result = summarise(load_events(args.events), args.start, args.minutes,
                       args.status_start, args.status_end)
    if args.notebook:
        result["notebook"] = notebook_summary(args.notebook)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(format_text(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
