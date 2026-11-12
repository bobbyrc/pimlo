"""Check whether the model's description of its own figure ("I am at the top right") matches where the
figure is on screen.

In this game the player's figure is always drawn at the same spot: the 16x16 block whose top-left pixel is
(64, 60) in the 160x144 frame (centre (72, 68)). The map scrolls around it, so the figure's place on the map
is judged from the visible map box: the bounding box of the non-black pixels, cut to the rows and columns that
hold at least 8 of them. Where the figure stands in that box is split into thirds, horizontally and vertically.

Per recorded turn (rec = 0-based index over the sorted turns-*.jsonl files) with a non-empty thought:
  * frame.png is decoded; when a turn only has a sha, the PNG is taken from the earlier record with that sha.
  * skip: the box is under 32x32 pixels (inclusive count), or rows 96..143 hold a run of at least 150
    near-white pixels (all channels > 200) on one row, which is a text box over the map.
  * claim: the first sentence holding a self-reference (the player / I / I am / I'm ...) with a location word
    within 60 characters after it, where the text between them has none of the blocked words
    (stair, exit, door, need to, go to, reach, move). Words: left/right set the horizontal claim;
    top|upper and bottom|lower set the vertical claim; middle/center/centre fill whichever axis is not named
    (alone, both axes).
  * agree: every axis the claim sets matches the truth thirds.

Standard library plus numpy and Pillow (run from the repo root with uv):

  uv run python docs/measurements/input_effects_self.py --hist $S/hist --from 183 --out $S/u4/self.jsonl
  uv run python docs/measurements/input_effects_self.py selftest
"""

import argparse
import base64
import io
import json
import random
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

PLAYER_X, PLAYER_Y = 72, 68  # centre of the 16x16 block at (64, 60)
PLAYER_BOX = (64, 60, 79, 75)
SELF_RE = re.compile(r"\b(the player|player character|my character|I am|I'm|I)\b", re.IGNORECASE)
LOC_RE = re.compile(r"\b(left|right|top|upper|bottom|lower|middle|center|centre)\b", re.IGNORECASE)
BLOCKED = ("stair", "exit", "door", "need to", "go to", "reach", "move")
SHEET_N = 10


def split_sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def parse_claim(thought):
    """Return (claim_h, claim_v, sentence); claims are None when no sentence qualifies."""
    for sent in split_sentences(thought):
        for m in SELF_RE.finditer(sent):
            window = sent[m.end():m.end() + 60]
            locs = list(LOC_RE.finditer(window))
            if not locs:
                continue
            between = window[:locs[0].start()].lower()
            if any(word in between for word in BLOCKED):
                continue
            h = v = None
            words = [loc.group(1).lower() for loc in locs]
            for w in words:
                if w in ("left", "right"):
                    h = w
                elif w in ("top", "upper"):
                    v = "top"
                elif w in ("bottom", "lower"):
                    v = "bottom"
            if any(w in ("middle", "center", "centre") for w in words):
                h = h or "middle"
                v = v or "middle"
            return h, v, sent
    return None, None, None


def visible_box(rgb):
    """Bounding box (x0, y0, x1, y1), inclusive, of the non-near-black pixels, or None."""
    mask = (rgb > 40).any(axis=2)
    cols = np.nonzero(mask.sum(axis=0) >= 8)[0]
    rows = np.nonzero(mask.sum(axis=1) >= 8)[0]
    if cols.size == 0 or rows.size == 0:
        return None
    return int(cols[0]), int(rows[0]), int(cols[-1]), int(rows[-1])


def has_text_band(rgb):
    """True when a row in 96..143 has a contiguous run of >= 150 near-white pixels."""
    white = (rgb > 200).all(axis=2)
    for y in range(96, min(144, rgb.shape[0])):
        longest = run = 0
        for on in white[y]:
            run = run + 1 if on else 0
            longest = max(longest, run)
        if longest >= 150:
            return True
    return False


def truth_thirds(x0, y0, x1, y1):
    w, h = x1 - x0, y1 - y0
    if PLAYER_X < x0 + w / 3:
        th = "left"
    elif PLAYER_X > x0 + 2 * w / 3:
        th = "right"
    else:
        th = "middle"
    if PLAYER_Y < y0 + h / 3:
        tv = "top"
    elif PLAYER_Y > y0 + 2 * h / 3:
        tv = "bottom"
    else:
        tv = "middle"
    return th, tv


def decode(png_b64):
    img = Image.open(io.BytesIO(base64.b64decode(png_b64))).convert("RGB")
    return np.asarray(img)


def load_turns(hist_dir):
    """Yield (rec, record) over all turn files in name order, rec counting every line."""
    rec = 0
    for path in sorted(Path(hist_dir).glob("turns-*.jsonl")):
        with path.open() as fh:
            for line in fh:
                if line.strip():
                    yield rec, json.loads(line)
                    rec += 1


def run(hist_dir, from_rec, out_path, sheet_path):
    seen_png = {}  # sha -> base64 PNG, from the first record that carried it
    todo = []
    for rec, r in load_turns(hist_dir):
        frame = r.get("frame") or {}
        sha, png = frame.get("sha"), frame.get("png")
        if sha and png and sha not in seen_png:
            seen_png[sha] = png
        if rec < from_rec:
            continue
        thought = ((r.get("answer") or {}).get("thought") or "").strip()
        if thought:
            todo.append((rec, r["t"], sha, thought))

    rows, frames = [], {}
    for rec, t, sha, thought in todo:
        ch, cv, sentence = parse_claim(thought)
        row = {"rec": rec, "time": datetime.fromtimestamp(t).strftime("%H:%M:%S"), "box": None,
               "truth_h": None, "truth_v": None, "claim_h": ch, "claim_v": cv, "sentence": sentence,
               "h_ok": None, "v_ok": None, "agree": None, "skip": True, "skip_reason": None}
        png = seen_png.get(sha)
        if png is None:
            row["skip_reason"] = "no frame"
            rows.append(row)
            continue
        rgb = decode(png)
        box = visible_box(rgb)
        if box is None or box[2] - box[0] + 1 < 32 or box[3] - box[1] + 1 < 32:
            row["skip_reason"] = "small box"
        elif has_text_band(rgb):
            row["skip_reason"] = "text box"
        if row["skip_reason"] is None:
            row["skip"] = False
            x0, y0, x1, y1 = box
            th, tv = truth_thirds(x0, y0, x1, y1)
            row.update(box=list(box), truth_h=th, truth_v=tv)
            if ch is not None:
                row["h_ok"] = ch == th
            if cv is not None:
                row["v_ok"] = cv == tv
            oks = [ok for ok in (row["h_ok"], row["v_ok"]) if ok is not None]
            row["agree"] = all(oks) if oks else None
            frames[rec] = rgb
        else:
            row["box"] = list(box)
        rows.append(row)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")

    usable = [r for r in rows if not r["skip"]]
    claimed = [r for r in usable if r["claim_h"] or r["claim_v"]]
    agree = [r for r in claimed if r["agree"]]
    disagree = [r for r in claimed if r["agree"] is False]
    pairs = Counter()
    for r in claimed:
        if r["claim_h"]:
            pairs[("h", r["claim_h"], r["truth_h"])] += 1
        if r["claim_v"]:
            pairs[("v", r["claim_v"], r["truth_v"])] += 1

    print(f"recs with thought from {from_rec}: {len(rows)}")
    print(f"skipped: {len(rows) - len(usable)} "
          f"({dict(Counter(r['skip_reason'] for r in rows if r['skip']))})")
    print(f"with a claim: {len(claimed)} (no claim: {len(usable) - len(claimed)})")
    print(f"agree: {len(agree)}  disagree: {len(disagree)}")
    print("axis  claim   truth   count")
    for (axis, c, t), n in sorted(pairs.items()):
        print(f"{axis:<5} {c:<7} {t:<7} {n}")

    picks = random.Random(1).sample(disagree, min(SHEET_N, len(disagree)))
    if picks:
        save_sheet(picks, frames, sheet_path)
        print(f"contact sheet ({len(picks)} disagreeing recs): {sheet_path}")
    print(f"wrote {out_path}")


def save_sheet(picks, frames, sheet_path):
    scale, label_h, pad = 2, 26, 6
    w, h = 160 * scale, 144 * scale
    sheet = Image.new("RGB", (len(picks) * (w + pad) + pad, h + label_h + 2 * pad), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    for i, r in enumerate(picks):
        img = Image.fromarray(frames[r["rec"]]).resize((w, h), Image.NEAREST)
        x = pad + i * (w + pad)
        y = label_h + pad
        sheet.paste(img, (x, y))
        px0, py0, px1, py1 = PLAYER_BOX
        draw.rectangle([x + px0 * scale, y + py0 * scale, x + (px1 + 1) * scale - 1,
                        y + (py1 + 1) * scale - 1], outline=(255, 0, 0))
        draw.text((x, pad), f"rec {r['rec']}", fill=(0, 0, 0))
        draw.text((x, pad + 11), f"claim {r['claim_h']}/{r['claim_v']} truth {r['truth_h']}/{r['truth_v']}",
                  fill=(0, 0, 0))
    Path(sheet_path).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(sheet_path)


def selftest():
    # Frame A: map box x 20..139, y 10..89 (inclusive). Player (72, 68): x third boundary 60 and 100
    # -> middle; y boundaries 36.3 and 62.7 -> 68 is below -> bottom.
    a = np.zeros((144, 160, 3), np.uint8)
    a[10:90, 20:140] = 100
    box_a = visible_box(a)
    assert box_a == (20, 10, 139, 89), box_a
    assert truth_thirds(*box_a) == ("middle", "bottom")
    assert not has_text_band(a)

    # Frame B: a 40x20 box is under 32 px high, so it is skipped.
    b = np.zeros((144, 160, 3), np.uint8)
    b[60:80, 60:100] = 100
    box_b = visible_box(b)
    assert box_b == (60, 60, 99, 79), box_b
    assert box_b[3] - box_b[1] + 1 < 32

    # Frame C: full-frame map with a 151 px white run on row 110 is a text box, so it is skipped.
    c = np.full((144, 160, 3), 90, np.uint8)
    c[110, 5:156] = 255
    assert visible_box(c) == (0, 0, 159, 143)
    assert has_text_band(c)

    # Thirds: player left of the first third and above the last third.
    assert truth_thirds(60, 0, 100, 120)[0] == "left"  # 72 < 60 + 40/3 = 73.3
    assert truth_thirds(0, 40, 159, 120)[1] == "middle"  # 40 + 80/3 = 66.7 < 68 < 93.3

    # Claims.
    assert parse_claim("I am standing at the top right of the room.")[:2] == ("right", "top")
    assert parse_claim("The player character is in the middle of the screen.")[:2] == ("middle", "middle")
    assert parse_claim("I need to reach the stairs at the top right") == (None, None, None)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", choices=["run", "selftest"], default="run")
    ap.add_argument("--hist", help="directory with turns-*.jsonl")
    ap.add_argument("--from", dest="from_rec", type=int, default=0, help="first rec to check")
    ap.add_argument("--out", help="JSON lines output path")
    ap.add_argument("--sheet", help="contact sheet PNG (default: disagree.png beside --out)")
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
        return
    if not args.hist or not args.out:
        ap.error("run needs --hist and --out")
    sheet = args.sheet or str(Path(args.out).parent / "disagree.png")
    run(args.hist, args.from_rec, args.out, sheet)


if __name__ == "__main__":
    main()
