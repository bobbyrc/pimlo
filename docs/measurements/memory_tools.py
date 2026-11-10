"""Diagnose a bot that repeats the same ideas, and test cheap "screen key" schemes.

Inputs, from one run directory (~/.local/share/pimlo/runs/<id>/):
  events.jsonl       the bot's event log (read with stuck_analysis.load_events)
  progress.jsonl     progress samples; each line has t and state.map_id, state.x, state.y
  notebook.json      the bot's notebook: entries with id, kind, text, votes, created
  snapshot-*.state   emulator save state; keys only, RAM is read and never written

Commands:
  thoughts EVENTS PROGRESS --since T [--until T] [--k 20] [--bucket 1800] [--theme NAME=REGEX]
                                       turn thoughts per time bucket: repetition, tiles, goals
  topics NOTEBOOK [--family SUBSTR] [--threshold 0.45]
                                       near-duplicate entries and an add-time rejection simulation
  keys SNAPSHOT [--steps 3000] [--seed 1] [--still 600]
                                       walk the game and score screen-key schemes (needs emulator)
  --selftest                           checks of the helpers (no emulator)

--rom and --integration go before or after `keys`.

A screen key is a short fingerprint of a frame. The bot needs one to tell that it has seen a
screen before. A good key is the same for the same place (standing still gives one key) and
different for different places (few keys shared between tiles).

This lives under docs/ on purpose: `keys` reads RAM names from the game integration, which product
code under src/pimlo must never import.
"""

import argparse
import bisect
import collections
import hashlib
import json
import random
import re
import statistics
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stuck_analysis as sa  # load_events (maps old kinds), _local, _pos, emulator, defaults

STOP = frozenset("i the to am a and my need or at in of on it is that this by as me an if from but not t "
                 "while then before after have which did so be was with for its are has been will can should "
                 "when just there their them they you your requires require".split())
IDS = re.compile(r"\b[blp]\d+\b")  # notebook ids cited in a thought, e.g. p359, l2031
BUTTONS = ["UP", "DOWN", "LEFT", "RIGHT", "A", "B"]
WEIGHTS = [22, 22, 22, 22, 7, 5]
BYTES = {"sha1": 20, "t40x36q4": 360, "t20x18q4": 90, "t10x9q8": 34, "dhash64": 8, "dhash64_h4": 8}
FUZZY_MAX_DIST = 4
SAMPLE_WINDOW_S = 90
SIM_THEME = 0.6


def words(s):
    return re.findall(r"[a-z0-9]+", s.lower())


def content_words(s):
    return {w for w in words(s) if w not in STOP}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 1.0


def char3(s) -> collections.Counter:  # character trigrams of the normalised text
    n = " ".join(words(s))
    return collections.Counter(n[i:i + 3] for i in range(len(n) - 2))


def cosine(a: collections.Counter, b: collections.Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b[k] for k, v in a.items() if k in b)
    return dot / (np.sqrt(sum(v * v for v in a.values())) * np.sqrt(sum(v * v for v in b.values())))


def _med(xs):
    return statistics.median(xs) if xs else None


def _fmt(x, nd=2):
    return "-" if x is None else f"{x:.{nd}f}"


def _share(flags):
    return sum(1 for f in flags if f) / len(flags) if flags else None


def stuck_why(stuck_events):
    """Counts of stuck trips by reason, e.g. 'goal:2 ?:1'; events without a reason count as '?'."""
    if not stuck_events:
        return "-"
    counts = collections.Counter(e.get("reason") or "?" for e in stuck_events)
    return " ".join(f"{k}:{v}" for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def esc_turns(turn_events):
    """Share of turns that ran on the escalation model."""
    return _fmt(_share([bool(e.get("escalated")) for e in turn_events]))


def rate(n, hours):
    return f"{n / hours:.1f}" if hours > 0 else "-"


def table(header, rows):
    cells = [[str(c) for c in header]] + [[str(c) for c in r] for r in rows]
    widths = [max(len(r[i]) for r in cells) for i in range(len(header))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in cells)


def similarity_series(thoughts, k):
    """sim[i] = best Jaccard of thought i's content words against the k thoughts before it."""
    sets = [content_words(t) for t in thoughts]
    return [
        max((jaccard(sets[i], sets[j]) for j in range(max(0, i - k), i)), default=0.0)
        for i in range(len(sets))
    ]


def simulate_adds(entries, threshold, same_kind):
    """Keep an entry unless its char-trigram cosine to a kept entry reaches threshold.

    Returns (kept, rejected) where rejected is a list of (entry, closest_kept, cos).
    """
    kept, grams, rejected = [], [], []
    for e in entries:
        g = char3(e["text"])
        best, best_c = None, -1.0
        for k, kg in zip(kept, grams):
            if same_kind and k.get("kind") != e.get("kind"):
                continue
            c = cosine(g, kg)
            if c > best_c:
                best, best_c = k, c
        if best is not None and best_c >= threshold:
            rejected.append((e, best, best_c))
        else:
            kept.append(e)
            grams.append(g)
    return kept, rejected


def _grey(frame):
    return frame.astype(np.float32).mean(axis=2)


def _pool(grey, b):
    h, w = grey.shape
    return grey.reshape(h // b, b, w // b, b).mean(axis=(1, 3))


def _levels(frame, block, n):
    return np.clip((_pool(_grey(frame), block) * n) // 256, 0, n - 1).astype(np.uint8).tobytes()


def _sha1(frame):
    return hashlib.sha1(frame.tobytes()).digest()


def _dhash(frame):
    img = Image.fromarray(_grey(frame).astype(np.uint8)).resize((9, 8), Image.Resampling.BOX)
    a = np.asarray(img)
    key = 0
    for bit in (a[:, 1:] > a[:, :-1]).flatten():
        key = (key << 1) | int(bit)
    return key


# Each scheme takes a frame (144x160x3 uint8) and returns a hashable key.
SCHEMES = {
    "sha1": _sha1,
    "t40x36q4": lambda f: _levels(f, 4, 4),
    "t20x18q4": lambda f: _levels(f, 8, 4),
    "t10x9q8": lambda f: _levels(f, 16, 8),
    "dhash64": _dhash,
    "dhash64_h4": _dhash,  # the raw hash; fuzzy_keys() merges near ones
}


def screen_keys(frame):
    return {name: fn(frame) for name, fn in SCHEMES.items()}


def fuzzy_keys(hashes):
    """Map each hash to the first earlier key within FUZZY_MAX_DIST bits, else make it a key."""
    reps, out = [], []
    for h in hashes:
        for r in reps:
            if bin(h ^ r).count("1") <= FUZZY_MAX_DIST:
                out.append(r)
                break
        else:
            reps.append(h)
            out.append(h)
    return out


def canonical(name, keys):
    return fuzzy_keys(keys) if name == "dhash64_h4" else keys


def load_samples(path):
    """(t, (map_id, x, y)) per progress line, sorted by time; unusable lines are skipped."""
    samples = []
    for line in path.read_text().splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        st = obj.get("state") if isinstance(obj, dict) else None
        if not isinstance(st, dict) or "t" not in obj or not all(k in st for k in ("map_id", "x", "y")):
            continue
        samples.append((obj["t"], (st["map_id"], st["x"], st["y"])))
    samples.sort(key=lambda s: s[0])
    return samples


def nearest_tile(times, samples, t):
    if not times:
        return None
    i = bisect.bisect_left(times, t)
    j = min((k for k in (i - 1, i) if 0 <= k < len(times)), key=lambda k: abs(times[k] - t))
    return samples[j][1] if abs(times[j] - t) <= SAMPLE_WINDOW_S else None


def cmd_thoughts(args):
    events = [e for e in sa.load_events(args.events) if args.since <= e["t"] <= args.until]
    turns = [e for e in events if e["kind"] == "turn"]
    samples = load_samples(args.progress)
    times = [s[0] for s in samples]
    thoughts = [e.get("thought") or "" for e in turns]
    goals = [e.get("goal") or "" for e in turns]
    tiles = [nearest_tile(times, samples, e["t"]) for e in turns]
    sim = similarity_series(thoughts, args.k)
    print(f"turns {len(turns)}")
    if turns:
        print(
            f"first {sa._local(turns[0]['t'], '%Y-%m-%d %H:%M')} "
            f"last {sa._local(turns[-1]['t'], '%Y-%m-%d %H:%M')}"
        )

    def bidx(t):
        return int((t - args.since) // args.bucket)

    nb = max((bidx(e["t"]) for e in events), default=-1) + 1
    tb = [bidx(e["t"]) for e in turns]
    by_bucket = collections.defaultdict(list)
    for i, b in enumerate(tb):
        by_bucket[b].append(i)
    goal_changes = collections.Counter(
        tb[i] for i in range(1, len(turns)) if tb[i] == tb[i - 1] and goals[i] != goals[i - 1]
    )
    kind_counts = {k: collections.Counter(bidx(e["t"]) for e in events if e["kind"] == k)
                   for k in ("stuck", "escalate")}
    stuck_by_bucket = collections.defaultdict(list)
    for e in events:
        if e["kind"] == "stuck":
            stuck_by_bucket[bidx(e["t"])].append(e)
    exact_dup, seen = [], set()
    for th in thoughts:
        exact_dup.append(th in seen)
        seen.add(th)

    print("\nper bucket")
    rows = []
    for b in range(nb):
        idx = by_bucket[b]
        ids = collections.Counter()
        for i in idx:
            ids.update(set(IDS.findall(thoughts[i])))
        rows.append([
            sa._local(args.since + b * args.bucket, "%H:%M"),
            len(idx),
            len({tiles[i] for i in idx} - {None}),
            goal_changes[b],
            len({goals[i] for i in idx} - {""}),
            _fmt(_med([sim[i] for i in idx])),
            _fmt(_share([sim[i] >= SIM_THEME for i in idx])),
            _fmt(_share([exact_dup[i] for i in idx])),
            kind_counts["stuck"][b],
            kind_counts["escalate"][b],
            stuck_why(stuck_by_bucket[b]),
            esc_turns([turns[i] for i in idx]),
            " ".join(f"{k}:{v}" for k, v in ids.most_common(3)) or "-",
        ])
    print(table(["start", "turns", "tiles", "goal_changes", "goals", "med_sim", "rep>=0.6",
                 "exact_dup", "stuck", "escalate", "stuck_why", "esc_turns", "top_ids"], rows))
    hours = (max(e["t"] for e in turns) - min(e["t"] for e in turns)) / 3600 if turns else 0
    print(f"turns per hour {rate(len(turns), hours)}, "
          f"stuck per hour {rate(sum(kind_counts['stuck'].values()), hours)}, "
          f"escalated turns per hour {rate(sum(1 for e in turns if e.get('escalated')), hours)}")

    print("\nmoved vs same tile (turn i against turn i-10)")
    moved, same = [], []
    for i in range(10, len(turns)):
        a, b = tiles[i], tiles[i - 10]
        if a is not None and b is not None:
            (moved if a != b else same).append(sim[i])
    for name, xs in (("moved", moved), ("same", same)):
        print(f"{name:6} n={len(xs)} med_sim={_fmt(_med(xs))} rep>=0.6={_fmt(_share([x >= SIM_THEME for x in xs]))}")

    print("\nnotebook ops")
    ops, problems_no_entry = collections.Counter(), 0
    cites = 0
    for e in turns:
        for op in e.get("notebook_ops") or []:
            parts = op.split()
            ops[parts[0].rstrip(":") if parts else ""] += 1
        problems_no_entry += sum(1 for p in e.get("problems") or [] if p.startswith("vote: no entry"))
        cites += bool(IDS.search(e.get("thought") or ""))
    n = len(turns)
    print("ops", dict(ops.most_common()))
    print(f"adds per turn {ops['add'] / n:.2f}" if n else "adds per turn -")
    print(f"turns citing an id {cites / n:.2f}" if n else "turns citing an id -")
    print(f"vote: no entry problems {problems_no_entry} ({problems_no_entry / n:.2f} per turn)"
          if n else f"vote: no entry problems {problems_no_entry}")

    print("\ngoal runs of 50 or more turns")
    runs, start = [], 0
    for i in range(1, n + 1):
        if i == n or goals[i] != goals[start]:
            if i - start >= 50:
                runs.append(f"{sa._local(turns[start]['t'], '%H:%M')} {i - start} {goals[start][:80]}")
            start = i
    print("\n".join(runs) or "none")

    print("\ntile revisits from progress samples in the window")
    seen_count = collections.Counter()
    per_hour = collections.defaultdict(lambda: {"samples": 0, "new": 0, "prior": []})
    maps = set()
    for t, tile in samples:
        if not args.since <= t <= args.until:
            continue
        prior = seen_count[tile]
        seen_count[tile] += 1
        rec = per_hour[sa._local(t, "%H")]
        rec["samples"] += 1
        rec["new"] += prior == 0
        rec["prior"].append(prior)
        maps.add(tile[0])
    print(table(["hour", "samples", "new_tiles", "med_prior_seen"], [
        [h, r["samples"], r["new"], _fmt(_med(r["prior"]), 1)] for h, r in sorted(per_hour.items())
    ]))
    print(f"distinct tiles {len(seen_count)} maps {sorted(maps)}")

    if args.theme:
        pats = [(spec.partition("=")[0], re.compile(spec.partition("=")[2])) for spec in args.theme]
        print("\ntheme share of thoughts per bucket")
        rows = []
        for b in range(nb):
            idx = by_bucket[b]
            rows.append([sa._local(args.since + b * args.bucket, "%H:%M"), len(idx)] + [
                _fmt(_share([rx.search(thoughts[i].lower()) is not None for i in idx]))
                for _, rx in pats
            ])
        print(table(["start", "turns"] + [name for name, _ in pats], rows))


def cmd_topics(args):
    data = json.loads(args.notebook.read_text())
    entries = sorted(data.get("entries", []), key=lambda e: e.get("created") or 0)
    print(f"entries {len(entries)} chars {sum(len(e['text']) for e in entries)} "
          f"votes {sum(e.get('votes', 0) for e in entries)}")

    if args.family:
        needle = args.family.lower()
        fam = {i for i, e in enumerate(entries) if needle in e["text"].lower()}
        feats = [
            {"word": set(words(e["text"])), "content": content_words(e["text"]),
             "grams": char3(e["text"])}
            for e in entries
        ]

        def containment(a, b):
            return len(a & b) / min(len(a), len(b)) if a and b else 0.0

        measures = {
            "word_jac": lambda a, b: jaccard(a["word"], b["word"]),
            "content_jac": lambda a, b: jaccard(a["content"], b["content"]),
            "char3_cos": lambda a, b: cosine(a["grams"], b["grams"]),
            "containment": lambda a, b: containment(a["content"], b["content"]),
        }
        print(f"\nfamily {args.family!r}: {len(fam)} entries")
        vals = {m: ([], []) for m in measures}  # (in, other)
        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                group = 0 if (i in fam and j in fam) else 1
                for m, fn in measures.items():
                    vals[m][group].append(fn(feats[i], feats[j]))
        for m, (inv, otv) in vals.items():
            if not inv:
                print(f"{m}: no in pairs")
                continue
            if not otv:
                print(f"{m}: no other pairs")
                continue
            omax = max(otv)
            share = sum(1 for v in inv if v > omax) / len(inv)
            print(f"{m:12} in n={len(inv)} min={min(inv):.2f} med={statistics.median(inv):.2f} | "
                  f"other n={len(otv)} max={omax:.2f} med={statistics.median(otv):.2f} | "
                  f"in>other_max={share:.2f}")

    print("\nadd-time simulation")
    for thr in (0.35, 0.40, 0.45, 0.50, 0.55):
        for scope in ("same-kind", "any-kind"):
            kept, rej = simulate_adds(entries, thr, scope == "same-kind")
            print(f"threshold {thr:.2f} scope {scope:9} kept {len(kept)} rejected {len(rej)}")

    print(f"\nclusters at threshold {args.threshold:.2f} (same-kind)")
    _, rej = simulate_adds(entries, args.threshold, True)
    for e, closest, c in rej:
        print(f"{e['id']} -> {closest['id']} (cos {c:.2f}): {e['text'][:70]}")


def walk_metrics(positions, keys, half):
    tile_keys, key_tiles = collections.defaultdict(set), collections.defaultdict(set)
    seen, new2, n2 = set(), 0, 0
    for i, (pos, k) in enumerate(zip(positions, keys)):
        tile_keys[pos].add(k)
        key_tiles[k].add(pos)
        new = k not in seen
        seen.add(k)
        if i >= half:
            n2 += 1
            new2 += new
    return {
        "distinct": len(key_tiles),
        "kpt": statistics.mean(len(s) for s in tile_keys.values()),
        "tpk": statistics.mean(len(s) for s in key_tiles.values()),
        "collide": sum(1 for s in key_tiles.values() if len(s) > 1) / len(key_tiles),
        "new2": new2 / n2 if n2 else 0.0,
    }


def still_run(emu, blob, frames):
    emu.restore(blob)
    raw = {n: [] for n in SCHEMES}
    for i in range(frames):
        emu.step(frozenset())
        if i % 10 == 0:
            keys = screen_keys(emu.frame())
            for n in SCHEMES:
                raw[n].append(keys[n])
    return {n: len(set(canonical(n, raw[n]))) for n in SCHEMES}, sa._pos(emu)


def cmd_keys(args):
    from pimlo.buttons import Press, apply_press

    blob = args.snapshot.read_bytes()
    with sa.emulator(args) as emu:
        emu.restore(blob)
        shape = emu.frame().shape
        if shape != (144, 160, 3):
            raise SystemExit(f"expected a 144x160x3 frame, got {shape}")
        rng = random.Random(args.seed)
        positions, raw = [], {n: [] for n in SCHEMES}
        recent = collections.deque(maxlen=200)
        for _ in range(args.steps):
            button = rng.choices(BUTTONS, weights=WEIGHTS)[0]
            apply_press(emu, Press(frozenset([button]), 8, 0))
            for _ in range(30):
                emu.step(frozenset())
            frame = emu.frame()
            positions.append(sa._pos(emu))
            keys = screen_keys(frame)
            for n in SCHEMES:
                raw[n].append(keys[n])
            recent.append(frame)
        end_blob = emu.snapshot()

        keys = {n: canonical(n, raw[n]) for n in SCHEMES}
        print(f"walk steps {args.steps} seed {args.seed} distinct tiles {len(set(positions))} "
              f"maps {sorted({p[0] for p in positions})}")
        half = args.steps // 2
        rows, store = [], []
        for n in SCHEMES:
            m = walk_metrics(positions, keys[n], half)
            t0 = time.perf_counter()
            for f in recent:
                SCHEMES[n](f)
            us = (time.perf_counter() - t0) / len(recent) * 1e6 if recent else 0.0
            rows.append([n, BYTES[n], m["distinct"], _fmt(m["kpt"]), _fmt(m["tpk"]),
                         _fmt(m["collide"]), _fmt(m["new2"]), f"{us:.1f}"])
            store.append([n, BYTES[n], m["distinct"], m["distinct"] * (BYTES[n] + 16)])
        print(table(["scheme", "bytes", "distinct_keys", "keys_per_tile", "tiles_per_key",
                     "collide", "new_2nd_half", "us_per_frame"], rows))
        print("\nstorage for the walk")
        print(table(["scheme", "bytes_per_key", "distinct_keys", "total_bytes"], store))

        for label, b in (("from the snapshot", blob), ("from the end of the walk", end_blob)):
            counts, pos = still_run(emu, b, args.still)
            print(f"\nstill {args.still} frames {label}, position {pos}")
            print(table(["scheme", "distinct_keys"], [[n, counts[n]] for n in SCHEMES]))


def selftest():
    assert content_words("I am at the house door") == {"house", "door"}
    assert jaccard({1}, {1}) == 1.0 and jaccard(set(), set()) == 1.0
    assert abs(cosine(char3("abcd"), char3("abcd")) - 1.0) < 1e-9
    assert cosine(char3(""), char3("abc")) == 0.0

    sim = similarity_series(["go to the door", "go to the door now", "zebra"], 20)
    assert sim[0] == 0 and sim[1] > 0.6 and sim[2] == 0, sim

    entries = [
        {"id": "l1", "kind": "lesson", "text": "Press A at the robot near the cabinet door"},
        {"id": "l2", "kind": "lesson", "text": "Press A at the robot near the cabinet doors"},
        {"id": "l3", "kind": "lesson", "text": "zebra crossing sign is blue"},
    ]
    kept, rejected = simulate_adds(entries, 0.5, True)
    assert [e["id"] for e in kept] == ["l1", "l3"], kept
    assert [(e["id"], c["id"]) for e, c, _ in rejected] == [("l2", "l1")], rejected
    other_kind = [dict(entries[0], id="x", kind="belief"), dict(entries[1], id="y")]
    assert len(simulate_adds(other_kind, 0.5, True)[0]) == 2
    assert len(simulate_adds(other_kind, 0.5, False)[0]) == 1

    assert fuzzy_keys([0, 1, 0xFF, 0xFE]) == [0, 0, 0xFF, 0xFF]

    zeros = np.zeros((144, 160, 3), np.uint8)
    row = np.tile(np.linspace(0, 255, 160).astype(np.uint8), (144, 1))
    grad = np.stack([row, row, row], axis=2)
    kz, kg = screen_keys(zeros), screen_keys(grad)
    assert set(kz) == set(SCHEMES) == set(kg)
    assert all(kz[n] is not None and kg[n] is not None for n in SCHEMES)
    assert all(kz[n] != kg[n] for n in SCHEMES), (kz, kg)
    assert kz["dhash64"] == 0

    assert stuck_why([]) == "-"
    stuck = [{"reason": "goal"}, {"reason": "goal"}, {"reason": "unchanged"}, {}]
    assert stuck_why(stuck) == "goal:2 ?:1 unchanged:1", stuck_why(stuck)
    assert esc_turns([]) == "-"
    assert esc_turns([{"escalated": True}, {"escalated": False}, {}, {"escalated": True}]) == "0.50"
    assert rate(3, 0) == "-" and rate(3, 2) == "1.5"


def build_parser():
    def add_common(p, sub=False):
        # Subcommand defaults are suppressed so a value given before the command is not overwritten.
        p.add_argument(
            "--rom",
            type=Path,
            help=f"ROM file (default {sa.DEFAULT_ROM})",
            default=argparse.SUPPRESS if sub else sa.DEFAULT_ROM,
        )
        p.add_argument(
            "--integration",
            type=Path,
            help="game integration dir (default %(default)s)",
            default=argparse.SUPPRESS if sub else sa.DEFAULT_INTEGRATION,
        )

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    add_common(parser)
    parser.add_argument("--selftest", action="store_true", help="run checks (no emulator)")
    sub = parser.add_subparsers(dest="cmd")

    s = sub.add_parser("thoughts", help="turn thoughts per time bucket")
    s.add_argument("events", type=Path)
    s.add_argument("progress", type=Path)
    s.add_argument("--since", type=float, required=True, help="unix time, inclusive")
    s.add_argument("--until", type=float, default=float("inf"), help="unix time, inclusive")
    s.add_argument("--k", type=int, default=20, help="look back this many turns for similarity")
    s.add_argument("--bucket", type=float, default=1800.0, help="bucket size in seconds")
    s.add_argument("--theme", action="append", default=[], metavar="NAME=REGEX",
                   help="repeatable; share of thoughts matching REGEX per bucket")

    s = sub.add_parser("topics", help="notebook near-duplicates and add-time simulation")
    s.add_argument("notebook", type=Path)
    s.add_argument("--family", help="case-insensitive substring that marks a family of entries")
    s.add_argument("--threshold", type=float, default=0.45)

    s = sub.add_parser("keys", help="score screen-key schemes on a walk")
    add_common(s, sub=True)
    s.add_argument("snapshot", type=Path)
    s.add_argument("--steps", type=int, default=3000)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--still", type=int, default=600, help="idle frames for the standing test")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.selftest:
        selftest()
        print("selftest ok")
        return 0
    commands = {"thoughts": cmd_thoughts, "topics": cmd_topics, "keys": cmd_keys}
    if args.cmd is None:
        parser.print_help()
        return 2
    commands[args.cmd](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
