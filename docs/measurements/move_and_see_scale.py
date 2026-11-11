"""Move-and-see scale experiment: the same perception questions about 12 frames at 4 image conditions.

Run from the repo root:
    uv run python docs/measurements/move_and_see_scale.py --out RESULTS.jsonl [--only f01:3x_grid]
    uv run python docs/measurements/move_and_see_scale.py --score RESULTS.jsonl

Calls the planner on the production endpoint (settings from pimlo.config). Resumable: rows already in
--out are skipped and count toward --max-calls.
"""

import argparse
import io
import json
import random
import statistics
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo.config import load_settings
from pimlo.planner_client import PlannerClient
from pimlo.screen import grid_png

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

DEFAULT_FRAMES = Path("/private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-move-and-see/"
                      "0da6d979-0554-4d03-a0e0-7844bbdbe1d1/scratchpad/frames")
FRAME_IDS = ["f00", "f01", "f02", "f03", "f04", "f05", "f06", "f07", "f08", "h259", "h336", "h900"]
CONDITIONS = ["1x_grid", "3x_grid", "5x_grid", "3x_nogrid"]

# text_box: a box of text or a menu is on screen. player_cell: [column, row] of the player, None if absent.
TRUTH = {
    "f00": {"text_box": False, "player_cell": None},
    "f01": {"text_box": False, "player_cell": [4, 4]},
    "f02": {"text_box": False, "player_cell": [4, 4]},
    "f03": {"text_box": False, "player_cell": [4, 4]},
    "f04": {"text_box": False, "player_cell": [4, 4]},
    "f05": {"text_box": False, "player_cell": [4, 4]},
    "f06": {"text_box": True, "player_cell": [4, 4]},
    "f07": {"text_box": False, "player_cell": [4, 4]},
    "f08": {"text_box": True, "player_cell": None},
    "h259": {"text_box": True, "player_cell": [4, 4]},
    "h336": {"text_box": True, "player_cell": [4, 4]},
    "h900": {"text_box": False, "player_cell": [4, 4]},
}

SYSTEM = ("You are looking at one screenshot of a video game running on an emulator. Think of the screen "
          "as 10 columns numbered 0-9 from left to right and 9 rows numbered 0-8 from top to bottom; in "
          "some screenshots a faint grid shows these cells. Answer in JSON.")
USER = ("Answer three questions about this screenshot. text_box: is there a box of text or a menu on the "
        "screen (true or false)? player_cell: the [column, row] cell of the character the player most "
        "likely controls, or null if there is no such character. objects: list up to 8 things you can see, "
        "each in a few words.")
SCHEMA = {
    "type": "object",
    "properties": {
        "text_box": {"type": "boolean"},
        "player_cell": {"anyOf": [
            {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
            {"type": "null"},
        ]},
        "objects": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
    },
    "required": ["text_box", "player_cell", "objects"],
}
GAP_S = 30.0
TIMEOUT_S = 180.0


def load_frame(frames_dir: Path, frame_id: str) -> np.ndarray:
    return np.array(Image.open(frames_dir / f"{frame_id}.png").convert("RGB"))


def make_png(frame: np.ndarray, cond: str) -> bytes:
    if cond == "1x_grid":
        return grid_png(frame, scale=1, every=GB.grid_px)
    if cond == "3x_grid":
        return grid_png(frame, scale=3, every=GB.grid_px)
    if cond == "5x_grid":
        return grid_png(frame, scale=5, every=GB.grid_px)
    if cond == "3x_nogrid":
        big = np.repeat(np.repeat(frame, 3, axis=0), 3, axis=1)
        buf = io.BytesIO()
        Image.fromarray(big).save(buf, "PNG")
        return buf.getvalue()
    raise ValueError(f"unknown condition {cond!r}")


def plan(frame_ids=FRAME_IDS) -> list[tuple[str, str]]:
    """Every (frame, cond) pair in run order: frames sorted, conditions shuffled per frame."""
    pairs = []
    for fid in sorted(frame_ids):
        conds = list(CONDITIONS)
        random.Random(fid).shuffle(conds)
        pairs += [(fid, c) for c in conds]
    return pairs


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def run(args) -> None:
    frames_dir = Path(args.frames)
    out = Path(args.out)
    rows = read_rows(out)
    done = {(r["frame"], r["cond"]) for r in rows}
    todo = [p for p in plan() if p not in done]
    if args.only:
        fid, _, cond = args.only.partition(":")
        todo = [p for p in todo if p == (fid, cond)]
    room = args.max_calls - len(rows)
    todo = todo[:max(room, 0)]
    if not todo:
        print(f"nothing to run ({len(rows)} rows in {out}, max-calls {args.max_calls})")
        return

    s = load_settings()
    client = PlannerClient(s.planner_url, s.slow_model, s.bonsai_server_api_key, TIMEOUT_S)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames = {}
    last_start = None
    with out.open("a") as fh:
        for fid, cond in todo:
            if last_start is not None:
                wait = args.gap - (time.monotonic() - last_start)
                if wait > 0:
                    time.sleep(wait)
            if fid not in frames:
                frames[fid] = load_frame(frames_dir, fid)
            png = make_png(frames[fid], cond)
            w, h = Image.open(io.BytesIO(png)).size
            row = {"frame": fid, "cond": cond, "t_start": datetime.now().isoformat(timespec="seconds"),
                   "latency_s": None, "prompt_tokens": None, "completion_tokens": None,
                   "image_w": w, "image_h": h, "png_bytes": len(png), "raw": None, "parsed": None,
                   "error": None}
            last_start = time.monotonic()
            try:
                res = client.complete_json(SYSTEM, USER, png, SCHEMA, reasoning="off")
                row.update(latency_s=round(res.latency_s, 3), prompt_tokens=res.prompt_tokens,
                           completion_tokens=res.completion_tokens,
                           raw=json.dumps(res.data, ensure_ascii=False), parsed=res.data)
            except Exception as e:  # one bad call must not stop the run
                row["error"] = f"{type(e).__name__}: {e}"
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            print(f"{fid} {cond} latency={row['latency_s']} tokens={row['prompt_tokens']}/"
                  f"{row['completion_tokens']} parsed={row['parsed']} error={row['error']}")


def _lenient(fid: str, pc) -> bool:
    expected = TRUTH[fid]["player_cell"]
    if expected is None:
        return pc is None
    return isinstance(pc, list) and len(pc) == 2 and pc[0] == 4 and pc[1] in (3, 4)


def score(path: Path) -> None:
    rows = read_rows(path)
    print(f"{'cond':<10} {'n':>3} {'text_box':>9} {'pc_exact':>9} {'pc_lenient':>11} {'null_ok':>8} "
          f"{'mean_s':>7} {'median_s':>9} {'mean_prompt_tok':>16}")
    for cond in CONDITIONS:
        rs = [r for r in rows if r["cond"] == cond]
        if not rs:
            continue
        n = len(rs)
        ok = [r for r in rs if r["parsed"] is not None]
        tb = sum(1 for r in ok if r["parsed"].get("text_box") == TRUTH[r["frame"]]["text_box"])
        pc_exact = sum(1 for r in ok if r["parsed"].get("player_cell") == TRUTH[r["frame"]]["player_cell"])
        pc_len = sum(1 for r in ok if _lenient(r["frame"], r["parsed"].get("player_cell")))
        null_rows = [r for r in rs if TRUTH[r["frame"]]["player_cell"] is None]
        null_ok = sum(1 for r in null_rows if r["parsed"] is not None and r["parsed"].get("player_cell") is None)
        lat = [r["latency_s"] for r in rs if r["latency_s"] is not None]
        toks = [r["prompt_tokens"] for r in rs if r["prompt_tokens"] is not None]
        print(f"{cond:<10} {n:>3} {tb / n:>9.2f} {pc_exact / n:>9.2f} {pc_len / n:>11.2f} "
              f"{null_ok:>3}/{len(null_rows):<4} "
              f"{statistics.mean(lat) if lat else float('nan'):>7.2f} "
              f"{statistics.median(lat) if lat else float('nan'):>9.2f} "
              f"{statistics.mean(toks) if toks else float('nan'):>16.1f}")
    errors = [r for r in rows if r["error"]]
    if errors:
        print(f"{len(errors)} call(s) errored:")
        for r in errors:
            print(f"  {r['frame']} {r['cond']}: {r['error']}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--frames", default=str(DEFAULT_FRAMES))
    p.add_argument("--out", help="JSONL results file (appended, resumable)")
    p.add_argument("--only", help="FRAME:COND, run just that one call")
    p.add_argument("--gap", type=float, default=GAP_S, help="min seconds between call starts")
    p.add_argument("--max-calls", type=int, default=60)
    p.add_argument("--score", help="print the table for a results JSONL and exit")
    a = p.parse_args()
    if a.score:
        score(Path(a.score))
        return
    if not a.out:
        p.error("--out is required unless --score is given")
    run(a)


if __name__ == "__main__":
    main()
