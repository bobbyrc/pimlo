"""Contact sheet and turn table for a genesis_smoke.py data dir.

Usage:
    uv run python docs/measurements/genesis_contact_sheet.py DATA OUT_PNG [--cols 4]

DATA is a pimlo data dir (runs/current, runs/<id>/events.jsonl, history/<id>/turns-*.jsonl[.gz]).
Writes one tile per model call (the screen the model saw, with a caption) to OUT_PNG and
prints a markdown table of the turns to stdout. Imports nothing from pimlo.
"""

import argparse
import base64
import gzip
import io
import json
import statistics
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

CAPTION_H = 36
GAP = 4
BG = (40, 40, 40)
WHITE = (255, 255, 255)


def read_jsonl(path: Path) -> list[dict]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def clean(text: str) -> str:
    """Keep a value on one table cell: no pipes, no line breaks."""
    return " ".join(text.replace("|", "/").split())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("data", type=Path)
    ap.add_argument("out_png", type=Path)
    ap.add_argument("--cols", type=int, default=4)
    args = ap.parse_args()

    run_id = (args.data / "runs" / "current").read_text().strip()
    events = read_jsonl(args.data / "runs" / run_id / "events.jsonl")

    # History: all segments of the run, oldest first, one record per model call.
    hist_dir = args.data / "history" / run_id
    records: list[dict] = []
    for seg in sorted(hist_dir.glob("turns-*.jsonl*")):
        if seg.name.endswith((".jsonl", ".jsonl.gz")):
            records.extend(read_jsonl(seg))
    records.sort(key=lambda r: r["t"])

    # png is sent only the first time a sha appears, so collect it across all records.
    pngs: dict[str, bytes] = {}
    for rec in records:
        frame = rec["frame"]
        if frame.get("png"):
            pngs.setdefault(frame["sha"], base64.b64decode(frame["png"]))

    # Turn N's screen info comes from the Nth turn_start; its buttons or failure from the
    # first turn / turn_failed event after it.
    starts = [i for i, e in enumerate(events) if e["kind"] == "turn_start"]
    turn_info: list[dict] = []  # per turn: {"new", "seen", "label", "failed", "stopped", "error"}
    for n, i in enumerate(starts, start=1):
        start = events[i]
        following = [e for e in events[i + 1 :] if e["kind"] in ("turn", "turn_failed")]
        stopped = not following and n == len(starts)  # the run was stopped during the last turn
        if not following and not stopped:
            raise SystemExit(f"turn {n} has no turn or turn_failed event after its turn_start")
        outcome = following[0] if following else None
        failed = outcome is not None and outcome["kind"] == "turn_failed"
        if stopped:
            label = "stopped"
        elif failed:
            label = "FAILED"
        else:
            label = " ".join(outcome["buttons"])
        turn_info.append(
            {
                "new": bool(start["screen_new"]),
                "seen": int(start["screen_seen"]),
                "label": label,
                "failed": failed,
                "stopped": stopped,
                "error": outcome.get("error") if failed else None,
            }
        )

    n_turns = min(len(records), len(turn_info))
    if len(records) != len(turn_info):
        print(
            f"warning: {len(records)} history records but {len(turn_info)} turn_start events; "
            f"showing the first {n_turns}"
        )

    # Tiles.
    frames = []
    for rec in records[:n_turns]:
        sha = rec["frame"]["sha"]
        if sha not in pngs:
            raise SystemExit(f"no png for sha {sha} (turn at t={rec['t']})")
        frames.append(Image.open(io.BytesIO(pngs[sha])).convert("RGB"))
    tile_w = max(im.width for im in frames)
    tile_h = max(im.height for im in frames) + CAPTION_H
    cols = max(1, args.cols)
    rows = -(-n_turns // cols)
    sheet = Image.new(
        "RGB",
        (cols * tile_w + (cols - 1) * GAP, rows * tile_h + (rows - 1) * GAP),
        BG,
    )
    font = ImageFont.load_default(size=14)
    for n, im in enumerate(frames, start=1):
        info = turn_info[n - 1]
        x = ((n - 1) % cols) * (tile_w + GAP)
        y = ((n - 1) // cols) * (tile_h + GAP)
        sheet.paste(im, (x, y))
        draw = ImageDraw.Draw(sheet)
        strip_top = y + im.height
        draw.rectangle([x, strip_top, x + tile_w - 1, y + tile_h - 1], fill=(0, 0, 0))
        screen = "new screen" if info["new"] else f"seen {info['seen']}x"
        draw.text((x + 6, strip_top + 3), f"T{n}  {screen}", fill=WHITE, font=font)
        draw.text((x + 6, strip_top + 19), f"pressed: {info['label']}", fill=WHITE, font=font)
    sheet.save(args.out_png, optimize=True)

    # Table and summary.
    print("| Turn | Screen | Pressed | Latency s | Prompt tokens | Thought |")
    print("|---|---|---|---|---|---|")
    prompt_tokens: list[int] = []
    n_failed = 0
    n_stopped = 0
    n_new = 0
    for n, rec in enumerate(records[:n_turns], start=1):
        info = turn_info[n - 1]
        screen = "new" if info["new"] else f"seen {info['seen']}x"
        n_new += info["new"]
        if info["stopped"]:
            n_stopped += 1
            pressed = "stopped"
        elif info["failed"]:
            n_failed += 1
            pressed = f"failed: {clean(str(info['error'] or ''))[:60]}"
        else:
            pressed = info["label"]
        latency = rec.get("latency_s")
        latency_cell = f"{latency:.1f}" if isinstance(latency, (int, float)) else "-"
        pt = rec.get("prompt_tokens")
        if isinstance(pt, int) and not isinstance(pt, bool):
            prompt_tokens.append(pt)
            pt_cell = str(pt)
        else:
            pt_cell = "-"
        answer = rec.get("answer")
        if isinstance(answer, dict) and answer.get("thought"):
            thought = clean(str(answer["thought"])[:120])
        else:
            thought = "-"
        print(f"| {n} | {screen} | {clean(pressed)} | {latency_cell} | {pt_cell} | {thought} |")

    if prompt_tokens:
        pt_summary = (
            f"{min(prompt_tokens)}/{statistics.median(prompt_tokens):g}/{max(prompt_tokens)}"
        )
    else:
        pt_summary = "-/-/-"
    stopped_note = f", stopped: {n_stopped}" if n_stopped else ""
    print(
        f"turns: {n_turns}, ok: {n_turns - n_failed - n_stopped}, failed: {n_failed}{stopped_note}, "
        f"new screens: {n_new}, prompt tokens min/median/max: {pt_summary}"
    )
    print(f"wrote {args.out_png} ({sheet.width}x{sheet.height})")


if __name__ == "__main__":
    main()
