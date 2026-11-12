"""Mockups: what replaces the JOURNEY strip under the game picture (2026-11-12). Not product code.

Renders through the real overlay (render_layer + compose, with the thinking bubble) from a copied live run and
replaces only the band's journey drawing (_draw_journey), so the rest of the frame is what the stream shows.
Prints the strip's own statistics (how often it changes) for the write-up.

usage: uv run python docs/measurements/journey_mockups.py RUN_COPY HISTORY_JSONL OUT_DIR
"""
import base64, io, json, shutil, sys, tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from pimlo import overlay as ov
from pimlo.journey import load_thumb
from pimlo.overlay import (EventFollower, compose, font, render_layer, _label, _fit_cached, _rgb, _runs, AMBER,
                           AMBER_BG, LINE, LINE_STRONG, MUTED, SURFACE, SURFACE3, TEAL, TEAL_BG, TEXT, TEXT2)

RUN, HIST, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
EVENTS = [json.loads(l) for l in open(RUN / "events.jsonl")]
RECORDS = [json.loads(l) for l in open(HIST)]
PNG = {r["frame"]["sha"]: r["frame"]["png"] for r in RECORDS if r.get("frame") and "png" in r["frame"]}
STARTS = [e for e in EVENTS if e["kind"] == "turn_start"]
# the moment: 9 s into the thinking of the newest archived turn (the most common state on stream)
START = max(r["t"] for r in RECORDS)
START = min((e["t"] for e in STARTS), key=lambda t: abs(t - START))
T = START + 9.0


def frame_at(t):
    r = min(RECORDS, key=lambda r: abs(r["t"] - t))
    return np.array(Image.open(io.BytesIO(base64.b64decode(PNG[r["frame"]["sha"]]))).convert("RGB"))


def state_at(t):
    tmp = Path(tempfile.mkdtemp())
    for name in ("notebook.json", "progress.json", "run.json", "screens.json"):
        if (RUN / name).exists():
            shutil.copy(RUN / name, tmp / name)
    if (RUN / "journey").exists():
        shutil.copytree(RUN / "journey", tmp / "journey")
    f = EventFollower(tmp)
    path = tmp / "events.jsonl"
    path.touch()
    recent = {e["t"] for e in STARTS if t - 120 < e["t"] <= t}
    with open(path, "a") as out:  # poll once after each recent turn_start, so its screen is kept
        for e in EVENTS:
            if e["t"] > t:
                break
            out.write(json.dumps(e) + "\n")
            if e["t"] in recent:
                out.flush()
                f.poll(now=e["t"] + 0.2, frame=frame_at(e["t"]))
    return f.poll(now=t, frame=frame_at(START))


def moves_before(t, n=3):
    """The last n finished moves: (decided t, buttons, press outcomes, screen_new, screen_changed), newest last.
    A move's outcome is in the next turn_start (press_outcomes: per press, did the screen change)."""
    moves, cur = [], None
    for e in EVENTS:
        if e["t"] > t:
            break
        if e["kind"] in ("turn_early", "turn") and cur is None:
            cur = {"t": e["t"], "buttons": e.get("buttons") or []}
        elif e["kind"] == "turn_start":
            if cur is not None:
                cur.update(outcomes=e.get("press_outcomes") or [], new=bool(e.get("screen_new")),
                           changed=bool(e.get("screen_changed")))
                moves.append(cur)
            cur = None
    return moves[-n:]


def strip_stats(t):
    idx = json.loads((RUN / "journey" / "index.json").read_text())["items"]
    kept = [i["t"] for i in idx]
    hour = [x for x in kept if t - 3600 < x <= t]
    starts = [e for e in STARTS if t - 3600 < e["t"] <= t]
    return {"kept_total": len(kept), "kept_last_hour": len(hour),
            "turns_last_hour": len(starts), "new_screens_last_hour": sum(bool(e.get("screen_new")) for e in starts),
            "oldest_shown_age_min": round((t - kept[0]) / 60) if kept else None}


# ------------------------------------------------------------------------------- D1: move tape --------------
def keys_text(buttons):
    return " ".join(b if n == 1 else f"{b}×{n}" for b, n, _ in _runs(buttons))


def badge(d, x_right, y, text, fg, bg):
    f = font("semibold", 20)
    w = d.textlength(text, font=f) + 20
    d.rounded_rectangle((x_right - w, y - 15, x_right, y + 15), 8, fill=bg)
    d.text((x_right - w / 2, y), text, font=f, fill=fg, anchor="mm")


def draw_d1(img, s, now):
    d = ImageDraw.Draw(img)
    _label(d, 48, 957, "Screens")
    d.text((48, 1000), f"{s.screens_found:,}", font=font("mono-bold", 40), fill=TEXT, anchor="lm")
    d.text((48, 1034), "found", font=font("regular", 20), fill=MUTED, anchor="lm")
    moves = moves_before(now)
    x, w = 200, 254
    for k, m in enumerate(moves):
        newest = k == len(moves) - 1
        d.rounded_rectangle((x, 938, x + w, 1038), 10, fill=SURFACE3 if newest else SURFACE,
                            outline=LINE_STRONG if newest else LINE)
        d.text((x + 14, 958), f"{int(now - m['t'])} s ago", font=font("mono", 20), fill=MUTED, anchor="lm")
        if m["new"]:
            badge(d, x + w - 12, 958, "NEW SCREEN", TEAL, TEAL_BG)
        elif any(m["outcomes"]) or m["changed"]:
            badge(d, x + w - 12, 958, "CHANGED", TEXT2, "#262a37")
        else:
            badge(d, x + w - 12, 958, "NO CHANGE", AMBER, AMBER_BG)
        d.text((x + 14, 994), _fit_cached(keys_text(m["buttons"]), font("mono-bold", 28), w - 28),
               font=font("mono-bold", 28), fill=TEXT, anchor="lm")
        px = x + 14  # one mark per press: did the screen change over it?
        for ok in (m["outcomes"] or [])[:20]:
            d.rounded_rectangle((px, 1020, px + 9, 1029), 2, fill=TEAL if ok else LINE_STRONG)
            px += 12
        x += w + 10


# ------------------------------------------------------------------------------- D2: progress here ----------
def draw_d2(img, s, now):
    d = ImageDraw.Draw(img)
    _label(d, 48, 957, "Screens found")
    d.text((48, 1004), f"{s.screens_found:,}", font=font("mono-bold", 44), fill=TEXT, anchor="lm")
    bins = [0] * 12  # new screens per 5 minutes over the last hour, oldest left
    for e in STARTS:
        if now - 3600 < e["t"] <= now and e.get("screen_new"):
            bins[min(11, int((e["t"] - (now - 3600)) // 300))] += 1
    top = max(1, max(bins))
    for i, b in enumerate(bins):
        bx = 168 + i * 13
        h = round(46 * b / top)
        d.rounded_rectangle((bx, 1026 - max(2, h), bx + 9, 1026), 2, fill=TEAL if b else LINE_STRONG)
    d.text((168, 1040), "last hour", font=font("regular", 16), fill=MUTED, anchor="lm")
    d.line((345, 944, 345, 1032), fill=LINE)
    starts = [e for e in STARTS if e["t"] <= now]
    cur = starts[-1]
    _label(d, 368, 957, "This screen")
    big = "new screen" if cur.get("screen_new") else f"seen {cur.get('screen_seen', 0)}× before"
    d.text((368, 996), big, font=font("semibold", 30), fill=TEXT, anchor="lm")
    d.text((368, 1032), "last move changed it" if cur.get("screen_changed") else "last move changed nothing",
           font=font("regular", 22), fill=TEXT2 if cur.get("screen_changed") else AMBER, anchor="lm")
    d.line((660, 944, 660, 1032), fill=LINE)
    _label(d, 683, 957, "Last new screen")
    last_new = next((e["t"] for e in reversed(starts) if e.get("screen_new")), None)
    if last_new is not None:
        try:  # the screen of that turn (the overlay keeps each turn-start screen)
            shot = Image.fromarray(frame_at(last_new))
            shot.thumbnail((80, 72))
            img.paste(shot, (683, 970))
            d.rectangle((682, 969, 683 + shot.width, 970 + shot.height), outline=LINE_STRONG)
        except (KeyError, ValueError):
            pass
        mins = int((now - last_new) // 60)
        d.text((784, 996), f"{mins} min ago" if mins else "just now", font=font("semibold", 28), fill=TEXT,
               anchor="lm")
        d.text((784, 1030), f"{sum(bool(e.get('screen_new')) for e in starts if e['t'] > now - 3600)} in the last hour",
               font=font("regular", 20), fill=MUTED, anchor="lm")


def render(t, frame, journey=None):
    s = state_at(t)
    saved = ov._draw_journey
    try:
        if journey is not None:
            ov._draw_journey = lambda img, st: journey(img, st, t)
        layer = render_layer(s, t)
    finally:
        ov._draw_journey = saved
    out = compose(layer.img, frame)
    ov.animate(out, layer, t)
    return out


def main():
    frame = frame_at(START)
    shots = {"today": render(T, frame), "D1-move-tape": render(T, frame, draw_d1),
             "D2-progress-here": render(T, frame, draw_d2)}
    for name, arr in shots.items():
        Image.fromarray(arr).save(OUT / f"journey-{name}.png")
    sheet = Image.new("RGB", (640 + 16, (360 + 40) * 3 + 8), _rgb(SURFACE))
    d = ImageDraw.Draw(sheet)
    for row, name in enumerate(shots):
        im = Image.fromarray(shots[name]).resize((640, 360), Image.LANCZOS)
        y = row * 400 + 8
        d.text((8, y + 16), name, font=font("semibold", 20), fill=_rgb(TEXT), anchor="lm")
        sheet.paste(im, (8, y + 36))
    sheet.save(OUT / "journey-phone-compare.png")
    print(json.dumps({"moment": T, "strip": strip_stats(T), "moves": moves_before(T)}, default=str)[:1500])


if __name__ == "__main__":
    main()
