"""A/B harness: how long does pimlo take to get out of a saved stuck spot?

Starts the bot from a saved stuck state (a snapshot plus a notebook) and times how long it takes
to leave the spot, so two code versions (arms) can be compared from the same start.

Commands:
  trial     one run, using whichever pimlo is importable (run it from the arm's own checkout):
            uv run --directory ARM_CHECKOUT python docs/measurements/stuck_ab.py trial \
                --out TRIAL_DIR --snapshot SNAP --notebook NB --minutes 20 --port 18787
  run       all trials, alternating arms; skips trials that already have a result.json:
            uv run python docs/measurements/stuck_ab.py run --arm main=/path/main-wt \
                --arm fix=/path/fix-wt --trials 4 --snapshot SNAP --notebook NB --minutes 20 \
                --out OUT_DIR
  summary   Markdown tables from the finished trials in OUT_DIR:
            uv run python docs/measurements/stuck_ab.py summary OUT_DIR
  --selftest  asserts on the pure functions only.

Definitions (position is read from game RAM once a second):
  left_strip  first sample on another map, or on map 0 with x <= 15.
  escaped     first sample on map 12. The trial then stops early.
  time_cap    the --minutes limit ran out first. interrupted: Ctrl-C.

Why it lives under docs/: it reads game RAM addresses from the game integration's data.json, and
product code must never do that (AGENTS.md owner rule 1).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

TURN_EVENT = "turn"  # events.jsonl kind of one bot turn
# Kinds written before the look -> turn rename; parse_events maps them, writers never do.
OLD_KINDS = {"look_start": "turn_start", "look": "turn", "look_failed": "turn_failed",
             "look_discarded": "turn_discarded", "look_png_failed": "turn_png_failed"}
RUN_ID = "first-run-20261109-070832"  # live run on apple, read by the latency guard
APPLE_EVENTS = f".local/share/pimlo/runs/{RUN_ID}/events.jsonl"
GUARD_FACTOR = 2.0  # fail when recent latency > GUARD_FACTOR * baseline
GUARD_WINDOW = 20  # recent turns used for the guard median
PORT = 18787
ROM = "~/.local/share/pimlo/roms/pokemon_red.gb"
DATA_JSON = "src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy/data.json"
ADDRESS_NAMES = ("current_map", "player_x", "player_y")
STRIP_MAP, STRIP_X, ESCAPE_MAP = 0, 15, 12
SNAPSHOT_RE = re.compile(r"snapshot-\d+\.state")
RESULT_KEYS = (
    "left_strip_s",
    "turns_to_left_strip",
    "escaped_s",
    "turns_to_escape",
    "turns_total",
    "turns_escalated",
    "stuck_trips",
)


def is_left(m: int, x: int) -> bool:
    return m != STRIP_MAP or x <= STRIP_X


def is_escaped(m: int) -> bool:
    return m == ESCAPE_MAP


def detect_events(samples):
    """samples: (wall_t, map, x, y). Returns (left_strip_t, escaped_t), None where not reached."""
    left = escaped = None
    for t, m, x, _y in samples:
        if left is None and is_left(m, x):
            left = t
        if escaped is None and is_escaped(m):
            escaped = t
    return left, escaped


def parse_events(text: str) -> list[dict]:
    """Parse events.jsonl text, skipping lines that are not JSON objects (a torn last line)."""
    out = []
    for line in text.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            if isinstance(e.get("kind"), str):
                e["kind"] = OLD_KINDS.get(e["kind"], e["kind"])
            out.append(e)
    return out


def has_resume(text: str) -> bool:
    """True once the bot has written its resume event (snapshot restored, loop running)."""
    return any(e.get("kind") == "resume" for e in parse_events(text))


def parse_expect(s: str) -> list[int]:
    """'MAP,X,Y' -> [map, x, y] for --expect-start."""
    try:
        vals = [int(v) for v in s.split(",")]
    except ValueError:
        vals = []
    if len(vals) != 3:
        raise argparse.ArgumentTypeError(f"--expect-start wants MAP,X,Y, got {s!r}")
    return vals


def turn_stats(events, left_t, escape_t) -> dict:
    turns = [e for e in events if e.get("kind") == TURN_EVENT]

    def upto(t):
        return None if t is None else sum(1 for e in turns if e["t"] <= t)

    return {
        "turns_to_left_strip": upto(left_t),
        "turns_to_escape": upto(escape_t),
        "turns_total": len(turns),
        "turns_escalated": sum(1 for e in turns if e.get("escalated") is True),
        "stuck_trips": sum(1 for e in events if e.get("kind") == "stuck"),
    }


def parse_latencies(text: str) -> list[tuple[float, float]]:
    """(t, latency_s) of every turn event with a numeric latency, in file order."""
    out = []
    for e in parse_events(text):
        lat = e.get("latency_s")
        if (
            e.get("kind") == TURN_EVENT
            and isinstance(e.get("t"), (int, float))
            and isinstance(lat, (int, float))
            and not isinstance(lat, bool)
        ):
            out.append((float(e["t"]), float(lat)))
    return out


def median_or_none(xs):
    return statistics.median(xs) if xs else None


def baseline_and_recent(points, run_start: float):
    """Baseline: median latency in the hour before run_start. Recent: median of the last 20."""
    base = [lat for t, lat in points if run_start - 3600 <= t < run_start]
    return median_or_none(base), median_or_none(
        [lat for _, lat in points[-GUARD_WINDOW:]]
    )


def latency_guard(baseline, recent) -> bool:
    """False only when recent latency is over GUARD_FACTOR times baseline. Missing data passes."""
    if baseline is None or recent is None:
        return True
    return recent <= GUARD_FACTOR * baseline


def arm_summary(rows) -> dict:
    esc = [r for r in rows if r["escaped_s"] is not None]
    return {
        "trials": len(rows),
        "escapes": len(esc),
        "left_strip": sum(r["left_strip_s"] is not None for r in rows),
        "median_escaped_s": median_or_none([r["escaped_s"] for r in esc]),
        "median_turns_to_escape": median_or_none([r["turns_to_escape"] for r in esc]),
    }


def fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.1f}"
    return str(v)


def read_events(path: Path) -> list[dict]:
    return parse_events(path.read_text()) if path.exists() else []


def reset_trial_dir(path: Path) -> None:
    """Clear a dir left by a killed attempt so the new trial starts clean.

    A finished trial (result.json present) is never overwritten.
    """
    if not path.exists():
        return
    if (path / "result.json").exists():
        raise SystemExit(f"trial already finished: {path}")
    shutil.rmtree(path)
    path.mkdir(parents=True)


def trial(a) -> None:
    out = Path(a.out).resolve()
    snap = Path(a.snapshot).expanduser().resolve()
    nb = Path(a.notebook).expanduser().resolve()
    if not SNAPSHOT_RE.fullmatch(snap.name):
        raise SystemExit(f"snapshot must be named snapshot-<digits>.state: {snap.name}")
    reset_trial_dir(out)
    run_dir = out / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(snap, run_dir / snap.name)  # no operator.jsonl is ever copied
    shutil.copy2(nb, run_dir / "notebook.json")
    git_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    (out / "meta.json").write_text(
        json.dumps(
            {
                "snapshot": snap.name,
                "notebook_sha1": hashlib.sha1(nb.read_bytes()).hexdigest(),
                "git_sha": git_sha,
                "started": time.time(),
                "minutes": a.minutes,
            },
            indent=2,
        )
    )

    data_dir = out / "data"
    data_dir.mkdir(exist_ok=True)
    os.environ["PIMLO_DATA_DIR"] = str(data_dir)
    os.environ.setdefault("PIMLO_ROM_PATH", str(Path(ROM).expanduser()))
    info = json.loads((Path.cwd() / DATA_JSON).read_text())["info"]
    addr = {n: info[n]["address"] for n in ADDRESS_NAMES}

    samples: list[tuple[float, int, int, int]] = []  # (wall_t, map, x, y)
    state: dict = {"left": None, "escaped": None}
    stop = threading.Event()
    threads: list[threading.Thread] = []

    def on_ready(svc, server) -> None:
        pos = (out / "positions.csv").open("w")
        pos.write("wall_t,game_s,map,x,y\n")

        def sample_loop() -> None:
            try:
                # on_ready runs before bot.run() restores the snapshot; sampling earlier reads
                # the emulator's start-up state, so wait for the bot's resume event first
                events_path = run_dir / "events.jsonl"
                while not stop.is_set() and not (
                    events_path.exists()
                    and has_resume(events_path.read_text(errors="replace"))
                ):
                    stop.wait(0.5)
                stop.wait(2.0)  # let the restored state render at least one frame
                while not stop.is_set():
                    try:
                        obs = svc.bot.loop.latest()
                    except Exception:  # noqa: BLE001 - a transient read error must not kill the sampler
                        stop.wait(1.0)
                        continue
                    mem = obs.memory
                    if mem is not None and all(addr[n] in mem for n in ADDRESS_NAMES):
                        m, x, y = (mem[addr[n]] for n in ADDRESS_NAMES)
                        t = time.time()
                        samples.append((t, m, x, y))
                        pos.write(
                            f"{t:.3f},{round(obs.frame_no / 60, 1)},{m},{x},{y}\n"
                        )
                        pos.flush()
                        if state["left"] is None and is_left(m, x):
                            state["left"] = t
                        if state["escaped"] is None and is_escaped(m):
                            state["escaped"] = t
                            svc.bot._stop.set()  # end the trial early
                    stop.wait(1.0)
            finally:
                pos.close()

        thread = threading.Thread(target=sample_loop, daemon=True)
        threads.append(thread)
        thread.start()

    interrupted = False
    from pimlo import service  # imported here, after the PIMLO_* env vars above are set
    try:
        service.main(
            [
                "--no-stream",
                "--no-laya",
                "--run-dir",
                str(run_dir),
                "--port",
                str(a.port),
                "--minutes",
                str(a.minutes),
            ],
            ready=on_ready,
        )
    except KeyboardInterrupt:
        interrupted = True
    finally:
        stop.set()
        for th in threads:
            th.join(timeout=5)

    esc_t = state["escaped"]
    left_t = state["left"]
    first = samples[0] if samples else None
    last = samples[-1] if samples else None
    result = {
        "git_sha": git_sha,
        "snapshot": snap.name,
        "start_pos": list(first[1:]) if first else None,
        "end_pos": list(last[1:]) if last else None,
        "left_strip_s": None if left_t is None else round(left_t - first[0], 1),
        "escaped_s": None if esc_t is None else round(esc_t - first[0], 1),
        **turn_stats(read_events(run_dir / "events.jsonl"), left_t, esc_t),
        "end": "escaped"
        if esc_t is not None
        else "interrupted"
        if interrupted
        else "time_cap",
    }
    if a.expect_start is not None:
        result["start_ok"] = first is not None and list(first[1:]) == a.expect_start
    (out / "result.json").write_text(json.dumps(result, indent=2))


def fetch_points():
    """Latency points from apple's live run, or None (with a warning) if ssh fails."""
    try:
        r = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "apple", "tail", "-n", "4000", APPLE_EVENTS],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"warning: latency guard could not reach apple ({e}); continuing")
        return None
    if r.returncode != 0:
        print(
            f"warning: ssh apple exited {r.returncode} ({r.stderr.strip()[-200:]}); continuing"
        )
        return None
    return parse_latencies(r.stdout)


def run(a) -> int:
    arms = []
    for spec in a.arm:
        name, _, path = spec.partition("=")
        if not name or not path:
            raise SystemExit(f"--arm wants NAME=PATH, got {spec!r}")
        arms.append((name, Path(path).resolve()))
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    snap = Path(a.snapshot).expanduser().resolve()
    nb = Path(a.notebook).expanduser().resolve()
    expect = (
        ["--expect-start", ",".join(map(str, a.expect_start))] if a.expect_start else []
    )
    run_start = time.time()
    baseline = baseline_and_recent(fetch_points() or [], run_start)[0]
    print(f"baseline latency (median, hour before start): {fmt(baseline)} s")
    script = Path(__file__).resolve()
    for i in range(1, a.trials + 1):
        for name, path in arms:
            d = out / f"{name}-{i}"
            if (d / "result.json").exists():
                print(f"skip {d.name} (already has result.json)")
                continue
            recent = baseline_and_recent(fetch_points() or [], run_start)[1]
            ok = latency_guard(baseline, recent)
            print(
                f"guard: baseline={fmt(baseline)} s recent={fmt(recent)} s -> "
                f"{'ok' if ok else 'FAIL'}"
            )
            if not ok:
                print(f"stopping: recent latency is over {GUARD_FACTOR}x baseline")
                return 1
            subprocess.run(
                [
                    "uv",
                    "run",
                    "--directory",
                    str(path),
                    "python",
                    str(script),
                    "trial",
                    "--out",
                    str(d),
                    "--snapshot",
                    str(snap),
                    "--notebook",
                    str(nb),
                    "--minutes",
                    str(a.minutes),
                    "--port",
                    str(PORT),
                    *expect,
                ],
                check=False,
            )
            if not (d / "result.json").exists():
                print(f"stopping: {d.name} wrote no result.json")
                return 1
            r = json.loads((d / "result.json").read_text())
            print(
                f"{name} #{i} sha={r['git_sha'][:7]} end={r['end']} "
                f"left_strip_s={fmt(r['left_strip_s'])} escaped_s={fmt(r['escaped_s'])} "
                f"turns_to_escape={fmt(r['turns_to_escape'])} turns_total={r['turns_total']}"
            )
    return 0


def summary(a) -> int:
    rows = []
    for p in sorted(Path(a.out_dir).glob("*/result.json")):
        arm, _, idx = p.parent.name.rpartition("-")
        rows.append({**json.loads(p.read_text()), "arm": arm, "trial": idx})
    if not rows:
        print("no finished trials")
        return 1
    print(
        "| arm | trial | sha | end | left_strip_s | turns_to_left_strip | escaped_s | "
        "turns_to_escape | turns_total | turns_escalated | stuck_trips | start_ok |"
    )
    print("|" + "---|" * 12)
    for r in rows:
        start_ok = fmt(r["start_ok"]) if "start_ok" in r else ""
        cells = [r["arm"], r["trial"], r["git_sha"][:7], r["end"]] + [
            fmt(r[k]) for k in RESULT_KEYS
        ] + [start_ok]
        print("| " + " | ".join(cells) + " |")
    print()
    print(
        "| arm | trials | escapes | left strip | median escaped_s | median turns_to_escape |"
    )
    print("|---|---|---|---|---|---|")
    for arm in dict.fromkeys(r["arm"] for r in rows):
        s = arm_summary([r for r in rows if r["arm"] == arm])
        print(
            f"| {arm} | {s['trials']} | {s['escapes']} | {s['left_strip']} | "
            f"{fmt(s['median_escaped_s'])} | {fmt(s['median_turns_to_escape'])} |"
        )
    return 0


def selftest() -> None:
    # left strip / escape detection
    samples = [
        (0, 0, 20, 5),
        (1, 0, 12, 5),
        (2, 0, 10, 5),
        (3, 1, 0, 0),
        (4, 12, 3, 3),
        (5, 12, 3, 4),
    ]
    assert detect_events(samples) == (1, 4), detect_events(samples)
    assert detect_events([(0, 0, 20, 5), (2, 3, 0, 0)]) == (2, None)
    assert detect_events([(0, 0, 20, 5)]) == (None, None)
    assert detect_events([]) == (None, None)

    # turn counting
    events = [
        {"t": 1, "kind": "turn", "escalated": True},
        {"t": 2, "kind": "stuck"},
        {"t": 3, "kind": "turn", "escalated": False},
        {"t": 5, "kind": "turn", "escalated": True},
    ]
    s = turn_stats(events, 2.5, 5)
    assert s == {
        "turns_to_left_strip": 1,
        "turns_to_escape": 3,
        "turns_total": 3,
        "turns_escalated": 2,
        "stuck_trips": 1,
    }, s
    s = turn_stats(events, 2.5, None)
    assert s["turns_to_escape"] is None and s["turns_to_left_strip"] == 1
    assert turn_stats([], None, None)["turns_total"] == 0

    # latency parsing and guard
    text = (
        '{"t": 100, "kind": "turn", "latency_s": 2.0}\nnot json\n[1]\n'
        '{"t": 200, "kind": "turn", "latency_s": true}\n{"t": 300, "kind": "turn", "latency_s": 4}\n'
    )
    assert parse_latencies(text) == [(100.0, 2.0), (300.0, 4.0)], parse_latencies(text)
    assert latency_guard(10, 19) is True
    assert latency_guard(10, 21) is False
    assert latency_guard(None, 99) is True and latency_guard(10, None) is True
    pts = [(999.0, 100.0), (4000.0, 9.0), (4500.0, 1.0)]
    base, recent = baseline_and_recent(pts, 4600.0)
    # 999 is outside the hour before 4600, so only 9 and 1 count toward the baseline
    assert base == 5.0 and recent == 9.0, (base, recent)

    # summary medians
    rows = [
        {"escaped_s": 10.0, "left_strip_s": 2.0, "turns_to_escape": 4},
        {"escaped_s": None, "left_strip_s": None, "turns_to_escape": None},
        {"escaped_s": 30.0, "left_strip_s": 5.0, "turns_to_escape": 8},
    ]
    assert arm_summary(rows) == {
        "trials": 3,
        "escapes": 2,
        "left_strip": 2,
        "median_escaped_s": 20.0,
        "median_turns_to_escape": 6.0,
    }
    assert arm_summary([]) == {
        "trials": 0,
        "escapes": 0,
        "left_strip": 0,
        "median_escaped_s": None,
        "median_turns_to_escape": None,
    }

    # resume detection (sampler waits for it before reading positions)
    assert has_resume('{"t": 1, "kind": "start"}\n{"t": 2, "kind": "resume"}\n')
    assert not has_resume('{"t": 1, "kind": "start"}\nnot json\n')
    assert not has_resume('{"t": 2, "kind": "resu')  # torn last line
    assert not has_resume("")

    # a run written before the rename: old kind names read the same as new ones
    new = [{"t": 1, "kind": "turn", "escalated": True}, {"t": 2, "kind": "turn_failed"},
           {"t": 3, "kind": "turn_start"}, {"t": 4, "kind": "turn", "escalated": False}]
    old = [{"t": 1, "kind": "look", "escalated": True}, {"t": 2, "kind": "look_failed"},
           {"t": 3, "kind": "look_start"}, {"t": 4, "kind": "turn", "escalated": False}]
    old_text = "\n".join(json.dumps(e) for e in old)
    assert parse_events(old_text) == new, parse_events(old_text)
    assert turn_stats(parse_events(old_text), 2.5, 4) == turn_stats(new, 2.5, 4)
    assert turn_stats(parse_events(old_text), 2.5, 4)["turns_total"] == 2

    # --expect-start parsing
    assert parse_expect("0,16,3") == [0, 16, 3]

    # stale trial dir: removed when unfinished, refused when finished
    with tempfile.TemporaryDirectory() as tmp:
        stale = Path(tmp) / "trial"
        (stale / "run").mkdir(parents=True)
        (stale / "run" / "snapshot-1.state").write_bytes(b"old")
        (stale / "events.jsonl").write_text("old\n")
        reset_trial_dir(stale)
        assert stale.is_dir() and list(stale.iterdir()) == [], list(stale.iterdir())
        (stale / "result.json").write_text("{}")
        try:
            reset_trial_dir(stale)
        except SystemExit:
            pass
        else:
            raise AssertionError("reset_trial_dir accepted a finished trial")
        assert (stale / "result.json").exists()
    try:
        parse_expect("0,16")
    except argparse.ArgumentTypeError:
        pass
    else:
        raise AssertionError("parse_expect accepted two values")
    print("selftest ok")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--selftest", action="store_true", help="run the pure-function asserts"
    )
    sub = p.add_subparsers(dest="cmd")

    t = sub.add_parser("trial", help="one trial with the pimlo that is importable here")
    t.add_argument("--out", required=True, help="trial directory (created)")
    t.add_argument("--snapshot", required=True, help="snapshot-<digits>.state file")
    t.add_argument("--notebook", required=True, help="notebook.json to start from")
    t.add_argument("--minutes", type=float, required=True)
    t.add_argument("--port", type=int, default=PORT)
    t.add_argument(
        "--expect-start",
        type=parse_expect,
        default=None,
        help="MAP,X,Y the first sample should have; result.json gets start_ok",
    )

    r = sub.add_parser("run", help="alternate arms for N trials")
    r.add_argument(
        "--arm", action="append", required=True, help="NAME=CHECKOUT (repeat)"
    )
    r.add_argument("--trials", type=int, required=True)
    r.add_argument("--snapshot", required=True)
    r.add_argument("--notebook", required=True)
    r.add_argument("--minutes", type=float, required=True)
    r.add_argument("--out", required=True, help="output directory (created)")
    r.add_argument(
        "--expect-start",
        type=parse_expect,
        default=None,
        help="MAP,X,Y passed to every trial as --expect-start",
    )

    s = sub.add_parser("summary", help="Markdown tables from finished trials")
    s.add_argument("out_dir")

    a = p.parse_args(argv)
    if a.selftest:
        selftest()
        return 0
    if a.cmd == "trial":
        trial(a)
        return 0
    if a.cmd == "run":
        return run(a)
    if a.cmd == "summary":
        return summary(a)
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
