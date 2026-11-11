"""Diagnose where and why the pimlo bot gets stuck, from one run's evidence.

Inputs, all from one run directory (~/.local/share/pimlo/runs/<id>/):
  events.jsonl       the bot's event log, one JSON object per line
  notebook.json      the bot's saved notebook (beliefs, lessons, routines)
  snapshot-*.state   emulator save states; used to read the player's map and x/y
                     and to test what button presses do to them

Commands:
  timeline EVENTS                      lifecycle and operator lines, then an hourly table
  loop EVENTS --since T [--until T]    what the bot pressed and said in a time window
  notebook NOTEBOOK_JSON               size, votes, and near-duplicate entries
  positions SNAPSHOT_DIR [...]         player map/x/y for every snapshot
  controls SNAPSHOT                    what fixed press sequences do to the position
  reach SNAPSHOT                       tiles reachable by single steps, map, and exits
  frames SNAPSHOT OUT_DIR --path P     grid screenshots along a press path, e.g. UP,LEFT
  --selftest                           checks of the event statistics (no emulator)

--rom and --integration may go before or after the command.

This lives under docs/ on purpose: it reads game data (RAM names from the game
integration), which product code under src/pimlo must never import.
"""

import argparse
import collections
import contextlib
import datetime as dt
import itertools
import json
import re
import statistics
import sys
import tempfile
from pathlib import Path

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

REPO = Path(__file__).resolve().parents[2]
DEFAULT_ROM = Path.home() / ".local/share/pimlo/roms/pokemon_red.gb"
DEFAULT_INTEGRATION = (
    REPO / "src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy"
)
GAME = "PokemonRed-GameBoy"
LIFECYCLE = ("start", "resume", "run_switch", "command", "operator", "fatal")
KEYWORDS = (
    "robot",
    "cluster",
    "rapid",
    "pikachu",
    "cabinet",
    "exit",
    "leave",
    "gap",
    "north",
    "grass",
)
# Kinds written before the look -> turn rename; readers map them, writers never do.
OLD_KINDS = {"look_start": "turn_start", "look": "turn", "look_failed": "turn_failed",
             "look_discarded": "turn_discarded", "look_png_failed": "turn_png_failed"}
TIMELINE_COLS = [
    "turn",
    "stuck",
    "escalate",
    "esc_turn",
    "sc_True",
    "sc_False",
    "presses",
    "diag",
    "w_robot",
    "w_cluster",
    "w_rapid",
    "w_exit",
    "w_gap",
    "w_grass",
    "notebook_drop",
    "handback",
]
DIRECTIONS = ("UP", "DOWN", "LEFT", "RIGHT")


def _local(t, fmt):
    return dt.datetime.fromtimestamp(t, dt.UTC).astimezone().strftime(fmt)  # local time


def load_events(path):
    events = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    for e in events:
        if isinstance(e.get("kind"), str):
            e["kind"] = OLD_KINDS.get(e["kind"], e["kind"])
    return events


def _is_diagonal(press):
    parts = set(press.split("+"))
    return bool(parts & {"UP", "DOWN"}) and bool(parts & {"LEFT", "RIGHT"})


def hourly(events):
    """Per local hour: event-kind counts plus turn-level counters (keywords, presses, diagonals)."""
    buckets = collections.defaultdict(collections.Counter)
    for e in events:
        c = buckets[_local(e["t"], "%H")]
        c[e["kind"]] += 1
        if e["kind"] == "turn_start" and "screen_changed" in e:
            c["sc_" + str(e["screen_changed"])] += 1
        if e["kind"] == "turn":
            buttons = e.get("buttons", [])
            c["presses"] += len(buttons)
            c["diag"] += sum(1 for b in buttons if _is_diagonal(b))
            text = " ".join([e.get("thought") or "", e.get("goal") or ""]).lower()
            for w in KEYWORDS:
                if w in text:
                    c["w_" + w] += 1
            if e.get("escalated"):
                c["esc_turn"] += 1
    return buckets


def loop_stats(events, since, until=float("inf")):
    """Statistics over the turns and related events with since <= t <= until."""
    win = [e for e in events if since <= e["t"] <= until]
    turns = [e for e in win if e["kind"] == "turn"]
    s = {
        "turns": len(turns),
        "kinds": collections.Counter(e["kind"] for e in win),
        "buttons": collections.Counter(),
        "directions": collections.Counter(),
        "sequences": collections.Counter(),
        "empty_turns": 0,
        "thoughts": collections.Counter(),
        "goals": collections.Counter(),
        "ops": collections.Counter(),
        "vote_plus": collections.Counter(),
        "vote_minus": collections.Counter(),
        "problems": collections.Counter(),
        "escalate_reasons": collections.Counter(),
        "screen_changed": (0, 0),
        "escalated": [e for e in turns if e.get("escalated")],
    }
    for e in turns:
        buttons = e.get("buttons", [])
        s["buttons"].update(buttons)
        s["sequences"][tuple(buttons)] += 1
        s["empty_turns"] += not buttons
        for b in buttons:
            s["directions"].update(p for p in b.split("+") if p in DIRECTIONS)
        s["thoughts"][e.get("thought", "")] += 1
        s["goals"][e.get("goal")] += 1
        for op in e.get("notebook_ops", []):
            s["ops"][op.split(":")[0].split(" ")[0]] += 1
            m = re.match(r"vote (\w+) ([+-]\d)", op)
            if m:
                (s["vote_plus"] if m.group(2).startswith("+") else s["vote_minus"])[
                    m.group(1)
                ] += 1
        for p in e.get("problems", []):
            s["problems"][re.sub(r"\d+", "N", p)[:90]] += 1
    for e in win:
        if e["kind"] == "escalate":
            s["escalate_reasons"][e.get("reason", "stuck")] += 1
    seen = [
        e["screen_changed"]
        for e in win
        if e["kind"] == "turn_start" and "screen_changed" in e
    ]
    s["screen_changed"] = (sum(1 for v in seen if v), len(seen))
    return s


def _snapshot_time(path):
    return int(path.stem.split("-")[1])


def _pos(emu):
    """(map, x, y) read by RAM name; RAM is read-only."""
    return emu.ram("current_map"), emu.ram("player_x"), emu.ram("player_y")


@contextlib.contextmanager
def emulator(args):
    from pimlo.emulator import RetroEmulator

    with tempfile.TemporaryDirectory() as work:
        emu = RetroEmulator(GAME, args.integration, args.rom, Path(work))
        try:
            yield emu
        finally:
            emu.close()


def cmd_timeline(args):
    events = load_events(args.events)
    for e in events:
        if e["kind"] in LIFECYCLE:
            detail = (
                e.get("text", "")[:80]
                if e["kind"] == "operator"
                else {k: v for k, v in e.items() if k not in ("t", "kind")}
            )
            print(_local(e["t"], "%H:%M"), e["kind"], detail)
    buckets = hourly(events)
    print("hr " + " ".join(f"{c[:8]:>8}" for c in TIMELINE_COLS))
    for h in sorted(buckets):
        print(h + " " + " ".join(f"{buckets[h][c]:>8}" for c in TIMELINE_COLS))


def cmd_loop(args):
    s = loop_stats(load_events(args.events), args.since, args.until)
    print("turns", s["turns"])
    print("event kinds", s["kinds"].most_common())
    print("top buttons", s["buttons"].most_common(15))
    print("directions", s["directions"].most_common())
    print("top whole-turn sequences")
    for seq, n in s["sequences"].most_common(12):
        print(" ", n, seq)
    print("empty-press turns", s["empty_turns"])
    repeated = sum(n for n in s["thoughts"].values() if n > 1)
    print(
        f"distinct thoughts {len(s['thoughts'])} of {s['turns']}; repeated verbatim: {repeated}"
    )
    for text, n in s["thoughts"].most_common(5):
        print("  ", n, text[:150])
    print("goals", s["goals"].most_common(8))
    print("ops", dict(s["ops"]))
    print("vote+ by id", s["vote_plus"].most_common(12))
    print("vote- by id", s["vote_minus"].most_common(12))
    print("problems", s["problems"].most_common(10))
    print("escalate reasons", dict(s["escalate_reasons"]))
    yes, total = s["screen_changed"]
    print(f"screen_changed yes {yes} / {total} turns with the field (turn_start events)")
    print("escalated turns", len(s["escalated"]))
    for e in s["escalated"][:40]:
        print(
            " ",
            _local(e["t"], "%H:%M:%S"),
            (e.get("model") or "")[:20],
            e.get("buttons"),
            "|",
            (e.get("thought") or "")[:140],
        )


def cmd_notebook(args):
    from pimlo.notebook import Notebook, _similar

    nb = Notebook.load(args.notebook, GB)
    entries = list(nb.entries.values())
    votes = sum(e.votes for e in entries)
    print(f"render chars {len(nb.render())}")
    print(f"entries {len(entries)} total votes {votes}")
    family = [e for e in entries if "RIGHT+UP" in e.text or "robot" in e.text.lower()]
    print(
        f"family (RIGHT+UP or robot): {len(family)} entries, {sum(e.votes for e in family)} votes"
    )
    pattern = [e for e in entries if "RIGHT+UP" in e.text]
    print(f"pattern (RIGHT+UP): {len(pattern)} entries")
    pairs = [
        (_similar(a.text, b.text), a, b) for a, b in itertools.combinations(pattern, 2)
    ]
    if not pairs:
        print("pattern pairs: none (fewer than two pattern entries)")
        return
    best = max(pairs, key=lambda p: p[0])
    print(f"max pairwise similarity {best[0]:.2f} {best[1].id} {best[2].id}")
    print(
        f"median pairwise similarity {round(statistics.median(p[0] for p in pairs), 2)}"
    )


def cmd_positions(args):
    with emulator(args) as emu:
        for d in args.dirs:
            for p in sorted(d.glob("snapshot-*.state"), key=_snapshot_time):
                emu.restore(p.read_bytes())
                t = _snapshot_time(p)
                m, x, y = _pos(emu)
                print(d.name, t, _local(t, "%H:%M:%S"), "map", m, "x", x, "y", y)


def cmd_controls(args):
    from pimlo.buttons import Press, apply_press

    def P(buttons, hold=8, wait=0):
        return Press(frozenset(buttons.split("+")), hold, wait)

    tests = {
        "rapid pattern x1": [P("RIGHT+UP", 4), P("DOWN+LEFT", 8)],
        "rapid pattern x6": [P("RIGHT+UP", 4), P("DOWN+LEFT", 8)] * 6,
        "RIGHT,DOWN x6": [P("RIGHT"), P("DOWN")] * 6,
        "RIGHT,UP x6": [P("RIGHT"), P("UP")] * 6,
        "A x6": [P("A")] * 6,
        "LEFT x1 (hold8)": [P("LEFT")],
        "LEFT x1 hold4": [P("LEFT", 4)],
        "LEFT x8 hold8": [P("LEFT")] * 8,
        "LEFT x8 hold16": [P("LEFT", 16)] * 8,
        "LEFT hold16 x8 then UP hold16 x6": [P("LEFT", 16)] * 8 + [P("UP", 16)] * 6,
        "RIGHT+UP x6 hold16": [P("RIGHT+UP", 16)] * 6,
        "DOWN+LEFT x6 hold16": [P("DOWN+LEFT", 16)] * 6,
    }
    with emulator(args) as emu:
        blob = args.snapshot.read_bytes()
        for name, presses in tests.items():
            emu.restore(blob)
            start = _pos(emu)
            for p in presses:
                apply_press(emu, p)
            for _ in range(30):
                emu.step(frozenset())
            print(f"{name:36} {start} -> {_pos(emu)}")


def cmd_reach(args):
    from pimlo.buttons import Press, apply_press

    names = {"U": "UP", "D": "DOWN", "L": "LEFT", "R": "RIGHT"}
    with emulator(args) as emu:
        emu.restore(args.snapshot.read_bytes())
        start = _pos(emu)
        states = {start: emu.snapshot()}
        prev = {start: None}
        queue = collections.deque([start])
        exits = []
        while queue:
            s = queue.popleft()
            for d in "UDLR":
                emu.restore(states[s])
                n = s
                for _ in range(2):  # a tap may only turn the player; a second tap steps
                    apply_press(emu, Press(frozenset([names[d]]), 2, 30))
                    n = _pos(emu)
                    if n != s:
                        break
                if n[0] == s[0] and abs(n[1] - s[1]) + abs(n[2] - s[2]) != 1:
                    continue
                if n == s or n in prev:
                    continue
                prev[n] = (s, d)
                if n[0] != start[0]:
                    exits.append(n)
                    continue
                states[n] = emu.snapshot()
                queue.append(n)
    ys = [p[2] for p in prev if p[0] == start[0]]
    for y in range(min(ys) - 1, max(ys) + 2):
        print(
            f"{y:3} "
            + "".join(
                "S"
                if (start[0], x, y) == start
                else ("." if (start[0], x, y) in prev else "#")
                for x in range(21)
            )
        )
    print("    " + "".join(str(x % 10) for x in range(21)))
    print("exits", exits)
    for e in exits:
        path, c = [], e
        while prev[c]:
            c, d = prev[c]
            path.append(d)
        print(e, "path", "".join(reversed(path)), len(path))


def cmd_frames(args):
    from pimlo.buttons import Press, apply_press
    from pimlo.screen import grid_png

    seq = [b for b in args.path.split(",") if b]
    args.out_dir.mkdir(parents=True, exist_ok=True)
    with emulator(args) as emu:
        emu.restore(args.snapshot.read_bytes())
        for i, b in enumerate([""] + seq):
            if b:
                for _ in range(2):  # a tap may only turn the player; a second tap steps
                    before = _pos(emu)
                    apply_press(emu, Press(frozenset([b]), 2, 30))
                    if _pos(emu) != before:
                        break
            for _ in range(5):
                emu.step(frozenset())
            _, x, y = _pos(emu)
            p = args.out_dir / f"step{i}_x{x}_y{y}.png"
            p.write_bytes(grid_png(emu.frame(), every=GB.grid_px))
            print(p.name)


def selftest():
    base = dt.datetime(2026, 11, 9, 10, 30).timestamp()  # noqa: DTZ001 - local hours, as _local shows them
    ev = [
        {
            "t": base,
            "kind": "turn",
            "buttons": ["RIGHT+UP", "DOWN"],
            "thought": "robot here",
            "goal": "exit",
            "escalated": True,
            "model": "m",
        },
        {
            "t": base + 60,
            "kind": "turn",
            "buttons": ["LEFT"],
            "thought": "robot here",
            "goal": None,
            "notebook_ops": ["vote n1 +1", "vote n1 -1"],
            "problems": ["add: 3 bad"],
        },
        {"t": base + 120, "kind": "escalate", "reason": "operator"},
        {"t": base + 130, "kind": "escalate"},
        {"t": base + 140, "kind": "turn_start", "screen_changed": True},
        {"t": base + 150, "kind": "turn_start", "screen_changed": False},
        {"t": base + 160, "kind": "turn_start"},
        {"t": base + 3605, "kind": "turn", "buttons": ["A"], "thought": "x"},
    ]

    b = hourly(ev)
    assert b["10"]["turn"] == 2 and b["11"]["turn"] == 1, b
    assert b["10"]["presses"] == 3 and b["10"]["diag"] == 1, b["10"]
    assert b["10"]["w_robot"] == 2 and b["10"]["w_exit"] == 1, b["10"]
    assert b["10"]["esc_turn"] == 1 and b["10"]["escalate"] == 2, b["10"]
    assert b["10"]["sc_True"] == 1 and b["10"]["sc_False"] == 1, b["10"]

    s = loop_stats(ev, base, base + 200)
    assert s["turns"] == 2, s["turns"]
    assert s["buttons"] == {"RIGHT+UP": 1, "DOWN": 1, "LEFT": 1}, s["buttons"]
    assert s["directions"] == {"RIGHT": 1, "UP": 1, "DOWN": 1, "LEFT": 1}, s[
        "directions"
    ]
    assert s["escalate_reasons"] == {"operator": 1, "stuck": 1}, s["escalate_reasons"]
    assert s["screen_changed"] == (1, 2), s["screen_changed"]
    assert s["vote_plus"] == {"n1": 1} and s["vote_minus"] == {"n1": 1}, s
    assert s["problems"] == {"add: N bad": 1}, s["problems"]
    assert s["empty_turns"] == 0 and len(s["escalated"]) == 1, s

    later = loop_stats(ev, base + 3000)
    assert (
        later["turns"] == 1 and later["buttons"] == {"A": 1} and not later["directions"]
    ), later
    # A run written before the rename: the first half of the file uses the old kind names.
    reverse = {new: old for old, new in OLD_KINDS.items()}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "events.jsonl"
        lines = [
            json.dumps(dict(e, kind=reverse.get(e["kind"], e["kind"])) if i < len(ev) // 2 else e)
            for i, e in enumerate(ev)
        ]
        path.write_text("\n".join(lines) + "\n")
        mixed = load_events(path)
    assert mixed == ev, mixed
    assert hourly(mixed) == hourly(ev)
    assert loop_stats(mixed, base, base + 200) == loop_stats(ev, base, base + 200)



def build_parser():
    def add_common(p, sub=False):
        # Subcommand defaults are suppressed so a value given before the command is not overwritten.
        p.add_argument(
            "--rom",
            type=Path,
            help=f"ROM file (default {DEFAULT_ROM})",
            default=argparse.SUPPRESS if sub else DEFAULT_ROM,
        )
        p.add_argument(
            "--integration",
            type=Path,
            help="game integration dir (default %(default)s)",
            default=argparse.SUPPRESS if sub else DEFAULT_INTEGRATION,
        )

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    add_common(parser)
    parser.add_argument(
        "--selftest", action="store_true", help="run checks of the event statistics"
    )
    sub = parser.add_subparsers(dest="cmd")

    def cmd(name, help_text):
        s = sub.add_parser(name, help=help_text)
        add_common(s, sub=True)
        return s

    cmd("timeline", "lifecycle lines and hourly table").add_argument(
        "events", type=Path
    )
    s = cmd("loop", "statistics over a time window")
    s.add_argument("events", type=Path)
    s.add_argument("--since", type=float, required=True, help="unix time, inclusive")
    s.add_argument(
        "--until",
        type=float,
        default=float("inf"),
        help="unix time, inclusive (default: none)",
    )
    cmd("notebook", "notebook size, votes, and similarity").add_argument(
        "notebook", type=Path
    )
    cmd("positions", "player map/x/y per snapshot").add_argument(
        "dirs", type=Path, nargs="+"
    )
    cmd("controls", "effect of fixed press sequences").add_argument(
        "snapshot", type=Path
    )
    cmd("reach", "reachable tiles and exits").add_argument("snapshot", type=Path)
    s = cmd("frames", "grid screenshots along a press path")
    s.add_argument("snapshot", type=Path)
    s.add_argument("out_dir", type=Path, metavar="OUT_DIR")
    s.add_argument(
        "--path", default="", help="comma-separated buttons, e.g. UP,LEFT,LEFT"
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.selftest:
        selftest()
        print("selftest ok")
        return 0
    commands = {
        "timeline": cmd_timeline,
        "loop": cmd_loop,
        "notebook": cmd_notebook,
        "positions": cmd_positions,
        "controls": cmd_controls,
        "reach": cmd_reach,
        "frames": cmd_frames,
    }
    if args.cmd is None:
        parser.print_help()
        return 2
    commands[args.cmd](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
