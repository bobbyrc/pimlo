"""Measure whether a forced button tap would get a weak model out of a screen trap
(see 2026-11-forced-exploration.md).

A "stay" is a run of consecutive turns whose screens match by fingerprint (screens.nearest, the
same keying the affordance memory uses). Subcommands:

    uv run python docs/measurements/forced_exploration.py stays RUN_DIR [RUN_DIR ...]
        per run: screens, dwell-conditioned exit rates, the longest stays
    uv run python docs/measurements/forced_exploration.py variants RUN_DIR ...
        offline proxy: forced-tap rules V1..V5 at K in 3, 4, 5, 6, 8 (totals over the runs)
    uv run python docs/measurements/forced_exploration.py taps RUN_DIR ... [--png DIR]
        restores each saved snapshot-*.state in the emulator and taps each button once
    uv run python docs/measurements/forced_exploration.py risk RUN_DIR ...
        simulates the final rule (K=4) and flags taps whose turn thought asks a question or
        names a choice

Each RUN_DIR holds events.jsonl, the history/ archive and (for taps) snapshot-*.state files.
The run name is the directory's name.
"""

import argparse
import base64
import bisect
import collections
import gzip
import io
import re
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo.affordances import pressed_buttons
from pimlo.emulator import RetroEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.replay import build_turns, iter_events, iter_records, link
from pimlo.screens import FUZZY_BITS, fingerprint, nearest

ALL = ["A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"]
ROM = Path.home() / ".local/share/pimlo/roms/pokemon_red.gb"
RISK_K = 4
QUESTION = re.compile(r"\?|yes/no|\byes\b|question|choice|choose|confirm|prompt|\bname\b|naming|option", re.I)
VARIANTS = (
    "V5 least pressed alone this stay",
    "V1 untried-ever(any press)",
    "V2 untried-ever(alone)",
    "V3 not pressed this stay",
    "V4 not pressed alone this stay",
)
IDLE = [frozenset()] * 30


def load(run):
    """One row per turn that has an archived frame."""
    d = Path(run)
    dirs = [d / "history"]
    turns = build_turns(iter_events(d, dirs))
    recs = link(turns, iter_records(dirs))
    rows = []
    for tu in turns:
        rec = recs.get(tu.n)
        if not rec or not rec.get("frame") or not rec["frame"].get("png"):
            continue
        fr = np.asarray(Image.open(io.BytesIO(base64.b64decode(rec["frame"]["png"]))).convert("RGB"))
        turn_end = tu.end is not None and tu.end["kind"] == "turn"
        rows.append(dict(
            n=tu.n, t=tu.t, fp=fingerprint(fr),
            labels=(tu.end.get("buttons") or []) if turn_end else [],
            goal=tu.end.get("goal") if tu.end else None,
            thought=(tu.end.get("thought") or "") if turn_end else "",
        ))
    return rows


def annotate(rows):
    """Adds each turn's screen key, dwell (turns in a row on that screen), the buttons not yet
    pressed on that screen, its first-ever presses, and whether the next turn left the screen."""
    store = {}
    pressed = collections.defaultdict(set)
    prev_key, dwell = None, 0
    for r in rows:
        k = nearest(store, r["fp"])
        if k is None:
            k = r["fp"]
            store[k] = True
        dwell = dwell + 1 if k == prev_key else 1
        r["key"], r["dwell"] = k, dwell
        r["untried"] = [b for b in ALL if b not in pressed[k]]
        r["pressed_now"] = pressed_buttons(r["labels"])
        r["first_tries"] = sorted(r["pressed_now"] & set(r["untried"]))
        pressed[k] |= r["pressed_now"]
        prev_key = k
    for i, r in enumerate(rows):
        r["left_next"] = i + 1 < len(rows) and rows[i + 1]["key"] != r["key"]
        j = i
        while j + 1 < len(rows) and rows[j + 1]["key"] == r["key"]:
            j += 1
        r["remaining"] = j - i
    return rows


def stays_of(rows):
    out, cur = [], []
    for r in rows:
        if cur and r["key"] != cur[-1]["key"]:
            out.append(cur)
            cur = []
        cur.append(r)
    if cur:
        out.append(cur)
    return out


def analyse(name, rows):
    """trap_stats.py: screen counts, first-press exits, K table, longest dwells."""
    print(f"\n=== {name}: {len(rows)} turns with frames, {len({r['key'] for r in rows})} screens")
    ft = [r for r in rows if r["first_tries"]]
    rep = [r for r in rows if not r["first_tries"] and r["dwell"] >= 2]
    print(f"turns with a first-ever press of some button on this screen: {len(ft)}, left screen next turn: {sum(r['left_next'] for r in ft)} ({100*sum(r['left_next'] for r in ft)/max(1,len(ft)):.0f}%)")
    print(f"turns (dwell>=2) with only already-tried buttons: {len(rep)}, left next: {sum(r['left_next'] for r in rep)} ({100*sum(r['left_next'] for r in rep)/max(1,len(rep)):.0f}%)")
    for b in ALL:
        x = [r for r in ft if b in r["first_tries"]]
        if x:
            print(f"   first {b:6s}: {len(x):3d} tries, left next {sum(r['left_next'] for r in x)}")
    for K in (2, 3, 4, 5, 6, 8, 10, 15):
        trips = [r for r in rows if r["dwell"] >= K and (r["dwell"] - K) % K == 0 and r["untried"]]
        comply = sum(1 for r in trips if r["first_tries"])
        affected = sum(1 for r in rows if r["dwell"] >= K and r["untried"])
        long_rem = sum(r["remaining"] for r in trips)
        print(f"K={K:2d}: trips {len(trips):3d} | bot itself pressed an untried button that turn {comply:3d} | turns in condition {affected:4d} ({100*affected/len(rows):.0f}%) | mean turns still left on screen after trip {long_rem/max(1,len(trips)):.1f}")
    eps = [r for i, r in enumerate(rows) if (i + 1 == len(rows) or rows[i + 1]["key"] != r["key"])]
    eps.sort(key=lambda r: -r["dwell"])
    print("longest dwells (turn n at end, dwell, untried at end, goal):")
    for r in eps[:6]:
        print(f"   n={r['n']} dwell={r['dwell']} untried={r['untried']} goal={r['goal']!r}"[:200])


def exit_table(rows):
    """trap2.py: exits after a first-ever press vs repeats, and "untested alone" trips."""
    alone = collections.defaultdict(set)
    for r in rows:
        r["untested"] = [b for b in ALL if b not in alone[r["key"]]]
        if len(r["pressed_now"]) == 1:
            alone[r["key"]] |= r["pressed_now"]
    pct = lambda xs: f"{sum(r['left_next'] for r in xs)}/{len(xs)}"
    print("dwell-conditioned exits (left the screen on the next turn):")
    for K in (3, 4, 5, 6, 8, 10):
        ft = [r for r in rows if r["first_tries"] and r["dwell"] >= K]
        rep = [r for r in rows if not r["first_tries"] and r["dwell"] >= K]
        fa = [r for r in rows if r["dwell"] >= K and len(r["pressed_now"]) == 1 and next(iter(r["pressed_now"])) in r["untested"]]
        trips_u = [r for r in rows if r["dwell"] >= K and (r["dwell"] - K) % K == 0 and r["untried"]]
        trips_t = [r for r in rows if r["dwell"] >= K and (r["dwell"] - K) % K == 0 and r["untested"]]
        print(f"K={K:2d} dwell>=K: first-ever press left screen {pct(ft):>7} | first press ALONE left {pct(fa):>6} | repeats only left {pct(rep):>8} | trips untried {len(trips_u):3d} vs untested-alone {len(trips_t):3d}")
    for b in ALL:
        x = [r for r in rows if r["dwell"] >= 4 and b in r["first_tries"]]
        if x:
            print(f"   dwell>=4 first {b:6s} {sum(r['left_next'] for r in x)}/{len(x)}")


def episodes(rows, K=4):
    """episodes.py: the five longest stays, what was pressed in them and how they ended."""
    ends = [i for i, r in enumerate(rows) if i + 1 == len(rows) or rows[i + 1]["key"] != r["key"]]
    ends.sort(key=lambda i: -rows[i]["dwell"])
    print(f"longest stays (K={K}):")
    for e in ends[:5]:
        s = e - rows[e]["dwell"] + 1
        ep = rows[s:e + 1]
        pc = collections.Counter(b for r in ep for b in r["pressed_now"])
        goal = ep[K - 1]["goal"] if len(ep) >= K else ""
        print(f" episode n={rows[s]['n']}..{rows[e]['n']} ({len(ep)} turns) goal={goal!r:.60} presses-in-episode={dict(pc)}")
        if len(ep) >= K:
            r = ep[K - 1]
            alone = collections.defaultdict(set)
            for rr in rows[:s + K - 1]:
                if len(rr["pressed_now"]) == 1:
                    alone[rr["key"]] |= rr["pressed_now"]
            untested = [b for b in ALL if b not in alone[r["key"]]]
            print(f"   at dwell {K}: untried={r['untried']} untested-alone={untested}")
        print(f"   ended by: {rows[e]['labels']} -> next screen")


def pick(cands, counts):
    return min(cands, key=lambda b: (counts[b], ALL.index(b))) if cands else None


def variants(runs):
    """variants2.py: each rule taps one button at dwell K, 2K, ...; totals over all runs."""
    for K in (3, 4, 5, 6, 8):
        print(f"\n##### K={K}")
        for variant in VARIANTS:
            tot = dict(stays=0, taps=0, clean=0, hit=0, saved=0, none=0)
            for rows in runs:
                ever_any, ever_alone = collections.defaultdict(set), collections.defaultdict(set)
                for st in stays_of(rows):
                    k = st[0]["key"]
                    stay_any, stay_alone = set(), set()
                    cnt, acnt = collections.Counter(), collections.Counter()
                    forced = {}  # dwell -> button
                    for r in st:
                        d = r["dwell"]
                        if d >= K and (d - K) % K == 0:
                            if variant.startswith("V1"):
                                c = [b for b in ALL if b not in ever_any[k]]
                            elif variant.startswith("V2"):
                                c = [b for b in ALL if b not in ever_alone[k]]
                            elif variant.startswith("V3"):
                                c = [b for b in ALL if b not in stay_any]
                            elif variant.startswith("V4"):
                                c = [b for b in ALL if b not in stay_alone]
                            else:
                                c = ALL
                            b = pick(c, acnt if variant.startswith("V5") else cnt)
                            if b is None:
                                tot["none"] += 1
                            else:
                                forced[d] = b
                                for s in (ever_any[k], ever_alone[k], stay_any, stay_alone):
                                    s.add(b)
                                acnt[b] += 1
                        p = r["pressed_now"]
                        ever_any[k] |= p
                        stay_any |= p
                        cnt.update(p)
                        if len(p) == 1:
                            ever_alone[k] |= p
                            stay_alone |= p
                            acnt.update(p)
                    if len(st) < K:
                        continue
                    tot["stays"] += 1
                    tot["taps"] += len(forced)
                    last = st[-1]["pressed_now"]
                    if len(last) == 1 and st[-1] is not rows[-1]:
                        tot["clean"] += 1
                        (x,) = last
                        ds = [d for d, b in forced.items() if b == x and d < len(st)]
                        if ds:
                            tot["hit"] += 1
                            tot["saved"] += len(st) - min(ds)
            print(f"{variant:32s} stays>=K {tot['stays']:3d} taps {tot['taps']:4d} (no candidate {tot['none']:3d}) | clean-exit stays {tot['clean']:3d}, harness tapped the exit button earlier in {tot['hit']:3d} | turns saved (proxy) {tot['saved']}")


def risk_taps(rows):
    """The final rule at K=4, 8, 12, ...: tap the button not yet pressed alone this stay that was
    pressed least this stay (ties in ALL order); the tap counts as a press alone and as one press.
    Returns (row, button) per tap."""
    taps = []
    for st in stays_of(rows):
        stay_alone, cnt = set(), collections.Counter()
        for r in st:
            d = r["dwell"]
            if d >= RISK_K and d % RISK_K == 0:
                cands = [b for b in ALL if b not in stay_alone]
                if cands:
                    b = min(cands, key=lambda x: (cnt[x], ALL.index(x)))
                    taps.append((r, b))
                    stay_alone.add(b)
                    cnt[b] += 1
            p = r["pressed_now"]
            cnt.update(p)
            if len(p) == 1:
                stay_alone |= p
    return taps


def risk(runs):
    total = collections.Counter()
    total_flag = collections.Counter()
    for name, rows in runs.items():
        taps = risk_taps(rows)
        flagged = [(r, b) for r, b in taps if QUESTION.search(r["thought"])]
        by_btn = collections.Counter(b for _, b in flagged)
        ab = {x: sum(1 for _, b in taps if b == x) for x in ("A", "B")}
        ab_flag = {x: sum(1 for _, b in flagged if b == x) for x in ("A", "B")}
        print(f"\n=== {name}: taps {len(taps)}, flagged (question or choice) {len(flagged)}")
        print(f"   flagged by button: " + (", ".join(f"{b}={by_btn[b]}" for b in ALL if by_btn[b]) or "none"))
        print(f"   taps of A: {ab['A']} (flagged {ab_flag['A']}) | taps of B: {ab['B']} (flagged {ab_flag['B']})")
        for r, b in flagged[:20]:
            text = " ".join(r["thought"].split())[:160]
            print(f"   n={r['n']} tap={b} dwell={r['dwell']} thought={text}")
        total.update(b for _, b in taps)
        total_flag.update(b for _, b in flagged)
        total["_taps"] += len(taps)
        total["_flag"] += len(flagged)
    print(f"\n=== total over {len(runs)} runs: taps {total['_taps']}, flagged {total['_flag']}")
    print("   flagged by button: " + (", ".join(f"{b}={total_flag[b]}" for b in ALL if total_flag[b]) or "none"))
    print(f"   taps of A: {total['A']} (flagged {total_flag['A']}) | taps of B: {total['B']} (flagged {total_flag['B']})")


def blob(p):
    raw = p.read_bytes()
    try:
        return gzip.decompress(raw)
    except OSError:
        return raw


def frames(emu, b, seq):
    emu.restore(b)
    for f in seq:
        emu.step(f)
    return np.array(emu.frame(), copy=True)


def taps(run_dirs, png_dir):
    """tap_sim.py: from each saved state, settle 30 frames, then tap each button (hold 8, settle 30)
    and compare with the same frames without a press. Maps each state to the run's nearest turn."""
    if png_dir:
        png_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        emu = RetroEmulator("PokemonRed-GameBoy", INTEGRATION_DIR, ROM, Path(tmp))
        try:
            for run in run_dirs:
                name = Path(run).name
                rows = annotate(load(run))
                ts = [r["t"] for r in rows]
                snaps = sorted(Path(run).glob("snapshot-*.state"), key=lambda p: int(p.stem.split("-")[1]))
                for p in snaps:
                    t = int(p.stem.split("-")[1])
                    i = bisect.bisect_right(ts, t) - 1
                    r = rows[i] if i >= 0 else None
                    b = blob(p)
                    base = frames(emu, b, IDLE)
                    fp0 = fingerprint(base)
                    ctrl = frames(emu, b, IDLE + [frozenset()] * 38)
                    res = {}
                    for btn in ALL:
                        fr = frames(emu, b, IDLE + [frozenset([btn])] * 8 + [frozenset()] * 30)
                        d = (fingerprint(fr) ^ fingerprint(ctrl)).bit_count()
                        res[btn] = "OTHER" if d > FUZZY_BITS else ("changed" if (fr != ctrl).any() else "-")
                        if png_dir:
                            Image.fromarray(fr).save(png_dir / f"sim_{name}_{t}_{btn}.png")
                    if png_dir:
                        Image.fromarray(base).save(png_dir / f"sim_{name}_{t}_base.png")
                    match = r is not None and (r["fp"] ^ fp0).bit_count() <= FUZZY_BITS
                    al = collections.defaultdict(set)
                    for rr in rows[: i + 1]:
                        if len(rr["pressed_now"]) == 1:
                            al[rr["key"]] |= rr["pressed_now"]
                    untested = [x for x in ALL if r and x not in al[r["key"]]]
                    print(f"{name} {p.name}: turn n={r['n'] if r else None} dwell={r['dwell'] if r else None} same-screen-as-turn={match} goal={((r['goal'] or '')[:50]) if r else None!r}")
                    print(f"   untried={r['untried'] if r else None} untested-alone={untested}")
                    print("   tap -> " + ", ".join(f"{k}:{v}" for k, v in res.items()) + f"   (idle control changed vs base: {(ctrl != base).any()})")
        finally:
            emu.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("stays", "variants", "risk", "taps"):
        p = sub.add_parser(name)
        p.add_argument("run_dirs", nargs="+", type=Path)
        if name == "taps":
            p.add_argument("--png", type=Path, default=None, help="save the tapped frames into this directory")
    args = ap.parse_args()
    if args.cmd == "taps":
        taps(args.run_dirs, args.png)
        return
    runs = {Path(d).name: annotate(load(d)) for d in args.run_dirs}
    if args.cmd == "stays":
        for name, rows in runs.items():
            analyse(name, rows)
            exit_table(rows)
            episodes(rows)
    elif args.cmd == "variants":
        variants(list(runs.values()))
    else:
        risk(runs)


if __name__ == "__main__":
    main()
