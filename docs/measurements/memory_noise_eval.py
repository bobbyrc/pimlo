"""Measure the memory-diff list before and after the idle-noise rule in pimlo.memory.NoiseFilter.

Replays the RAM of two recorded bot runs (Phantasy Star II on Genesis, Pokemon Red on Game Boy),
saved per turn by memory_noise_sim.py (run once per game). For each turn i >= 1 it applies the
noise rules the bot uses for the turn prompt: rate noise (a byte that changed in more than half of
the recent consecutive turn-snapshot pairs) and idle noise (a byte that changed in at least idle_min
of the recent turn-start to just-before-first-press pairs, when nothing was pressed). It reports,
per variant (BEFORE = rate rule only; AFTER = plus idle rule with idle_min 3; rate 0.25 = rate rule
with threshold 0.25 and no idle rule; sensitivity rows for idle_min 1, 2, 4, 5), how many changed
bytes survive the filter, how often the list overflows the 80-line cap, how many lines the prompt
lists, how many turns show any byte, and how often watched addresses are shown. Before the numbers,
15 turns per game are checked against the real NoiseFilter class, and the real filter calls are
timed on those turns.

Data producer, once per game: memory_noise_sim.py (writes <sim>/ps2/ram.npz and <sim>/gb/ram.npz).

Rerun:
  uv run python docs/measurements/memory_noise_eval.py --sim <SIM> --out <DIR>
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from pimlo.memory import ByteChange, NoiseFilter, format_changes

WINDOW = 20  # turn snapshots (and idle pairs) looked at per turn
CAP = 80  # format_changes cap used by the prompt
RATE = 0.5  # rate rule threshold
CHECK_TURNS = 15  # turns per game compared against the real NoiseFilter

# (label, idle_min, rate threshold); idle_min None = rate rule only.
VARIANTS: list[tuple[str, int | None, float]] = [
    ("BEFORE", None, RATE),
    ("AFTER (idle_min 3)", 3, RATE),
    ("rate 0.25", None, 0.25),
    ("idle_min 1", 1, RATE),
    ("idle_min 2", 2, RATE),
    ("idle_min 4", 4, RATE),
    ("idle_min 5", 5, RATE),
]
BEFORE, AFTER = "BEFORE", "AFTER (idle_min 3)"

GAMES: dict[str, dict] = {
    "ps2": {
        "title": "Phantasy Star II (Genesis)",
        "digits": 6,
        "groups": {
            "bot-quoted": [(h, None) for h in [
                "FFD090", "FFD091", "FFD092", "FFFDF2", "FFD038",
                "FFD098", "FFD0C1", "FFE80E", "FFD03E", "FFD080",
            ]],
        },
    },
    "gb": {
        "title": "Pokemon Red (Game Boy)",
        "digits": 4,
        "groups": {
            "integration": [
                ("D361", "player_y"), ("D362", "player_x"), ("D363", "player_block_y"),
                ("D364", "player_block_x"), ("D35E", "current_map"), ("CC24", "menu_cursor_y"),
                ("CC25", "menu_cursor_x"), ("CC26", "menu_selected"),
            ],
            "bot-quoted": [(h, None) for h in ["C0D6", "C0D7", "C114", "C301", "C00B"]],
        },
        "menu": ["CC24", "CC25", "CC26"],  # summed into the "menu cursor shown" column
    },
}


def turn_masks(
    ch: np.ndarray, idle: np.ndarray, i: int, rate: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For turn i: (changed, rate_noise, idle_count) over all addresses, using the window rules.

    ch[k] is the diff S[k] -> S[k+1]; idle[j] is the change between S[j] and P[j].
    """
    lo = max(0, i - WINDOW)
    pairs = i - 1 - lo  # consecutive pairs among rows lo..i-1
    if pairs > 0:
        rate_noise = ch[lo : i - 1].sum(axis=0) / pairs > rate
    else:
        rate_noise = np.zeros(ch.shape[1], dtype=bool)
    idle_count = idle[lo:i].sum(axis=0)
    return ch[i - 1], rate_noise, idle_count


def noise_for(rate_noise: np.ndarray, idle_count: np.ndarray, idle_min: int | None) -> np.ndarray:
    return rate_noise if idle_min is None else rate_noise | (idle_count >= idle_min)


def check_against_class(
    addrs: np.ndarray, S: np.ndarray, P: np.ndarray, ch: np.ndarray, turns: list[int]
) -> list[float]:
    """Assert the numpy masks equal what the real NoiseFilter class keeps, on the given turns.

    Returns the time in milliseconds of the real filter calls (NoiseFilter(), observe, observe_idle)
    for each turn; dict building happens before the timer starts.
    """
    al = addrs.tolist()
    idle = P != S
    ms: list[float] = []
    for i in turns:
        lo = max(0, i - WINDOW)
        snaps = [dict(zip(al, S[k].tolist())) for k in range(lo, i)]
        idles = [
            (dict(zip(al, S[j].tolist())), dict(zip(al, P[j].tolist()))) for j in range(lo, i)
        ]
        changed, rate_noise, idle_count = turn_masks(ch, idle, i, RATE)
        changed_addrs = addrs[changed].tolist()

        plain = NoiseFilter()
        plain.observe(snaps)
        real_before = {a for a in changed_addrs if not plain.is_noise(a)}
        mine_before = set(addrs[changed & ~rate_noise].tolist())
        assert real_before == mine_before, f"BEFORE mismatch at turn {i}: {len(real_before ^ mine_before)} addresses"

        t0 = time.perf_counter()
        after = NoiseFilter()
        after.observe(snaps)
        after.observe_idle(idles)
        ms.append((time.perf_counter() - t0) * 1000)
        real_after = {a for a in changed_addrs if not after.is_noise(a)}
        mine_after = set(addrs[changed & ~noise_for(rate_noise, idle_count, 3)].tolist())
        assert real_after == mine_after, f"AFTER mismatch at turn {i}: {len(real_after ^ mine_after)} addresses"
    return ms


def check_turns(T: int) -> list[int]:
    return sorted(set(np.linspace(1, T - 1, min(CHECK_TURNS, T - 1)).round().astype(int).tolist()))


def analyze(addrs: np.ndarray, S: np.ndarray, P: np.ndarray, digits: int, groups: dict, menu: list[str]) -> dict:
    T, N = S.shape
    ch = S[1:] != S[:-1]  # ch[k]: diff S[k] -> S[k+1]; row k-1 is turn k's diff
    idle = P != S
    pos = {a: k for k, a in enumerate(addrs.tolist())}
    menu_addrs = {int(h, 16) for h in menu}

    watch: list[dict] = []
    for group, items in groups.items():
        for hexaddr, name in items:
            a = int(hexaddr, 16)
            watch.append({"group": group, "addr": a, "name": name or group, "in_dump": a in pos})

    results = {
        label: {"n": [], "listed": [], "shown": {w["addr"]: 0 for w in watch}}
        for label, _, _ in VARIANTS
    }
    for i in range(1, T):
        for label, m, rate in VARIANTS:
            changed, rate_noise, idle_count = turn_masks(ch, idle, i, rate)
            res = results[label]
            idx = np.flatnonzero(changed & ~noise_for(rate_noise, idle_count, m))
            res["n"].append(int(idx.size))
            if idx.size == 0:
                res["listed"].append(None)
                continue
            changes = [
                ByteChange(a, o, n)
                for a, o, n in zip(addrs[idx].tolist(), S[i - 1][idx].tolist(), S[i][idx].tolist())
            ]
            lines = [ln for ln in format_changes(changes, cap=CAP, digits=digits).splitlines() if ln.startswith("0x")]
            res["listed"].append(len(lines))
            shown_keys = {ln.split(":", 1)[0] for ln in lines}
            for w in watch:
                if w["in_dump"] and f"0x{w['addr']:0{digits}X}" in shown_keys:
                    res["shown"][w["addr"]] += 1

    for w in watch:
        if w["in_dump"]:
            k = pos[w["addr"]]
            w["changed"] = int(ch[:, k].sum())
            w["idle_changes"] = int(idle[:, k].sum())
        else:
            w["changed"] = w["idle_changes"] = 0
        for label, _, _ in VARIANTS:
            w[f"shown {label}"] = results[label]["shown"][w["addr"]]

    summary = {}
    for label, _, _ in VARIANTS:
        res = results[label]
        n = np.array(res["n"])
        sec = n > 0
        listed = np.array([x for x in res["listed"] if x is not None])
        vis = {}
        for group in groups:
            rows = [w for w in watch if w["group"] == group and w["in_dump"]]
            shown = sum(res["shown"][w["addr"]] for w in rows)
            changed = sum(w["changed"] for w in rows)
            vis[group] = {"shown": shown, "changed": changed, "pct": 100 * shown / changed if changed else None}
        mrows = [w for w in watch if w["addr"] in menu_addrs and w["in_dump"]]
        mshown = sum(res["shown"][w["addr"]] for w in mrows)
        mchanged = sum(w["changed"] for w in mrows)
        summary[label] = {
            "turns": int(n.size),
            "with_section": int(sec.sum()),
            "over_cap_pct": 100 * float((n > CAP).mean()),
            "median_n": float(np.median(n[sec])) if sec.any() else None,
            "p90_n": float(np.percentile(n, 90)),
            "median_listed": float(np.median(listed)) if listed.size else None,
            "visibility": vis,
            "menu_cursor": {
                "shown": mshown, "changed": mchanged,
                "pct": 100 * mshown / mchanged if mchanged else None,
            } if menu else None,
        }
    return {"turns": T - 1, "addresses": N, "variants": summary, "watch": watch}


def fmt(x: float | None) -> str:
    return "n/a" if x is None else f"{x:g}"


def markdown(game: str, cfg: dict, r: dict) -> str:
    groups = list(cfg["groups"])
    has_menu = "menu" in cfg
    head = "| variant | turns | with_section | over_cap % | median_n | p90_n | median_listed | " + " | ".join(
        f"visibility {g}" for g in groups
    ) + (" | menu cursor shown |" if has_menu else " |")
    out = [f"### {cfg['title']} ({game}): {r['turns']} turns, {r['addresses']} addresses", "", head,
           "|" + "---|" * (7 + len(groups) + (1 if has_menu else 0))]
    for label, _, _ in VARIANTS:
        s = r["variants"][label]
        vis = []
        for g in groups:
            v = s["visibility"][g]
            vis.append(
                "n/a (0 changed)" if v["pct"] is None else f"{v['shown']}/{v['changed']} = {v['pct']:.1f}%"
            )
        if has_menu:
            mc = s["menu_cursor"]
            vis.append(
                "n/a (0 changed)" if mc["pct"] is None
                else f"{mc['shown']}/{mc['changed']} = {mc['pct']:.1f}%"
            )
        out.append(
            f"| {label} | {s['turns']} | {s['with_section']} | {s['over_cap_pct']:.1f} | "
            f"{fmt(s['median_n'])} | {fmt(s['p90_n'])} | {fmt(s['median_listed'])} | "
            + " | ".join(vis) + " |"
        )
    out += ["", f"Watch, {game} (digits {cfg['digits']}):", "",
            "| addr | name | changed | shown BEFORE | shown AFTER | idle_changes |", "|---|---|---|---|---|---|"]
    for w in r["watch"]:
        addr = f"0x{w['addr']:0{cfg['digits']}X}"
        if not w["in_dump"]:
            out.append(f"| {addr} | {w['name']} | not in dump | | | |")
            continue
        out.append(
            f"| {addr} | {w['name']} | {w['changed']} | {w[f'shown {BEFORE}']} | {w[f'shown {AFTER}']} | "
            f"{w['idle_changes']} |"
        )
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description="Evaluate the memory-diff noise filter on replayed RAM.")
    ap.add_argument("--sim", required=True, type=Path, help="directory holding ps2/ and gb/ with ram.npz")
    ap.add_argument("--out", required=True, type=Path, help="directory for eval.json")
    args = ap.parse_args()

    t0 = time.time()
    report: dict[str, dict] = {}
    sections: list[str] = []
    for game, cfg in GAMES.items():
        data = np.load(args.sim / game / "ram.npz")
        addrs, S, P = data["addrs"], data["S"], data["P"]
        ch = S[1:] != S[:-1]
        turns = check_turns(S.shape[0])
        ms = check_against_class(addrs, S, P, ch, turns)
        median_ms = float(np.median(ms))
        print(
            f"correctness: {game}: {len(turns)} turns match NoiseFilter (BEFORE and AFTER); "
            f"filter time median {median_ms:.2f} ms per turn (NoiseFilter() + observe + observe_idle)"
        )

        r = analyze(addrs, S, P, cfg["digits"], cfg["groups"], cfg.get("menu", []))
        r["check"] = {"turns": turns, "result": "match", "filter_ms": [round(x, 3) for x in ms],
                      "filter_ms_median": round(median_ms, 3)}
        report[game] = r
        sections.append(markdown(game, cfg, r))

    elapsed = time.time() - t0
    report["seconds"] = round(elapsed, 1)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "eval.json").write_text(json.dumps(report, indent=2))
    print()
    print("\n\n".join(sections))
    print(f"\nrun time: {elapsed:.1f} s; wrote {args.out / 'eval.json'}")


if __name__ == "__main__":
    main()
