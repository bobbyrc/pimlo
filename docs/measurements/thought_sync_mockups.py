"""Mockups for the thought/keys presentation (2026-11-thought-sync, list b). Not product code.

Renders through the real overlay (render_layer + compose) from a copied live run, replacing only the
thought bubble and key row (_draw_bubble, _draw_actions) per direction, so R1's frame stays pixel-identical.

usage: uv run python docs/measurements/thought_sync_mockups.py RUN_COPY HISTORY_JSONL OUT_DIR
"""
import base64, io, json, math, shutil, statistics, sys, tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from pimlo import overlay as ov
from pimlo.overlay import (EventFollower, compose, font, render_layer, _spaced, _wrap_cached, _fit_cached, _mark,
                           _rgb, X0, X1, TEXT, TEXT2, MUTED, LINE, LINE_STRONG, SURFACE, SURFACE3, VIOLET,
                           VIOLET_BG, VIOLET_LINE, TEAL, TEAL_LINE, TEAL_KEY_LINE, ON_TEAL, RUN_COLOR)

RUN, HIST, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
EVENTS = [json.loads(l) for l in open(RUN / "events.jsonl")]
RECORDS = [json.loads(l) for l in open(HIST)]
PNG = {r["frame"]["sha"]: r["frame"]["png"] for r in RECORDS if r.get("frame") and "png" in r["frame"]}

# The two real turns shown (live run qwen3-8-flash-next-20261112-120814, thinking on):
# turn P (previous): 12 presses A, DOWN x6, LEFT x5; turn N (next): 15.4 s of thinking, then UP x6.
P_START, P_EARLY = 1794509657.836149, 1794509667.9667149
N_START = 1794509671.6874392
PRESS_S = 16 / 59.7275  # every press of these turns is hold 8 + wait 8 frames
T_THINK = N_START + 13.0               # 13 s into turn N's thinking
T_PRESS = P_EARLY + PRESS_S * 3.5      # turn P's 4th press (its 3rd DOWN) is running


def frame_at(t):
    """The turn screenshot archived for the turn whose prompt time is nearest t (search back for its png)."""
    r = min(RECORDS, key=lambda r: abs(r["t"] - t))
    return np.array(Image.open(io.BytesIO(base64.b64decode(PNG[r["frame"]["sha"]]))).convert("RGB"))


def turns_before(t):
    """Finished decisions before t: (turn_early or turn) events, newest last, with their turn_start."""
    out, start = [], None
    for e in EVENTS:
        if e["t"] > t:
            break
        if e["kind"] == "turn_start":
            start = e["t"]
        elif e["kind"] == "turn_early":
            out.append({"start": start, "t": e["t"], "thought": e["thought"], "buttons": e["buttons"]})
        elif e["kind"] == "turn" and not (out and out[-1]["start"] == start):
            out.append({"start": start, "t": e["t"], "thought": e["thought"], "buttons": e["buttons"]})
    return out


def latency_range(t):
    lat = [e["latency_s"] for e in EVENTS if e["kind"] == "turn" and t - 1800 < e["t"] <= t and e.get("latency_s")]
    q = statistics.quantiles(lat, n=10)
    return round(statistics.median(lat)), round(q[8])


def state_at(t):
    tmp = Path(tempfile.mkdtemp())
    for name in ("notebook.json", "progress.json", "run.json", "screens.json"):
        if (RUN / name).exists():
            shutil.copy(RUN / name, tmp / name)
    if (RUN / "journey").exists():
        shutil.copytree(RUN / "journey", tmp / "journey")
    with open(tmp / "events.jsonl", "w") as f:
        for e in EVENTS:
            if e["t"] <= t:
                f.write(json.dumps(e) + "\n")
    return EventFollower(tmp).poll(now=t)  # tmp stays: the journey holds absolute paths into it


def runs(buttons):
    """Consecutive equal presses as (label, count, first index)."""
    out = []
    for i, b in enumerate(buttons):
        if out and out[-1][0] == b:
            out[-1][1] += 1
        else:
            out.append([b, 1, i])
    return out


def chips(img, x, y, buttons, active=None, style="live", size=22, h=40):
    """Key chips grouped into runs ("DOWN x6"). style live: done runs dim, the active run lit with pips for its
    presses, later runs outlined; style done: every run dim with a check. Returns the x after the last chip."""
    d = ImageDraw.Draw(img)
    f = font("mono-bold", size)
    for label, n, first in runs(buttons):
        text = label if n == 1 else f"{label} ×{n}"
        last = first + n - 1
        w = math.ceil(d.textlength(text, font=f)) + 28
        if style == "done" or (active is not None and last < active):
            d.rounded_rectangle((x, y, x + w, y + h), 8, fill="#1a1d27", outline=LINE_STRONG)
            d.text((x + w / 2, y + h / 2), text, font=f, fill=MUTED, anchor="mm")
        elif active is not None and first <= active <= last:
            d.rounded_rectangle((x - 3, y - 3, x + w + 3, y + h + 3), 10, outline=RUN_COLOR, width=2)
            d.rounded_rectangle((x, y, x + w, y + h), 8, fill=TEAL_KEY_LINE)
            d.rounded_rectangle((x + 1, y + 1, x + w - 1, y + h - 4), 7, fill=TEAL)
            d.text((x + w / 2, y + h / 2 - 2), text, font=f, fill=ON_TEAL, anchor="mm")
            if n > 1:  # one pip per press of the run: done, now, to come
                pw = 10
                px = x + w / 2 - (n * pw + (n - 1) * 4) / 2
                for k in range(n):
                    fill = TEAL if first + k < active else RUN_COLOR if first + k == active else LINE_STRONG
                    d.rounded_rectangle((px, y + h + 8, px + pw, y + h + 12), 2, fill=fill)
                    px += pw + 4
        else:
            d.rounded_rectangle((x, y, x + w, y + h), 8, fill=SURFACE, outline=TEAL_LINE, width=2)
            d.text((x + w / 2, y + h / 2), text, font=f, fill=TEAL, anchor="mm")
        x += w + 8
    return x


def thumb(img, frame, x, y, h):
    th = Image.fromarray(frame).resize((round(frame.shape[1] * h / frame.shape[0]), h), Image.NEAREST)
    img.paste(th, (x, y))
    ImageDraw.Draw(img).rectangle((x - 1, y - 1, x + th.width, y + th.height), outline=LINE_STRONG)
    return th.width


def ago(s):
    return f"{int(s)} s ago"


# ---------------------------------------------------------------- Direction A: "Now / Last move" ----------
def draw_a(img, s, now, ctx):
    d = ImageDraw.Draw(img)
    # NOW card
    if ctx["phase"] == "thinking":
        d.rounded_rectangle((X0, 224, X1 - 1, 412), 16, fill=VIOLET_BG, outline=VIOLET_LINE, width=2)
        d.ellipse((1080, 252, 1098, 270), fill=VIOLET)
        _spaced(d, (1112, 262), "THINKING NOW", font("semibold", 22), VIOLET, 2)
        d.text((1840, 262), f"{int(now - ctx['since'])} s", font=font("mono-bold", 40), fill=VIOLET, anchor="rm")
        d.text((1080, 312), "Looking at the screen on the left to choose the next move.", font=font("regular", 27),
               fill=TEXT, anchor="lm")
        lo, hi = ctx["usual"]
        d.text((1080, 352), f"Replies usually take {lo}–{hi} s · the game waits meanwhile", font=font("regular", 22),
               fill=TEXT2, anchor="lm")
        frac = min(1.0, (now - ctx["since"]) / hi)
        d.rounded_rectangle((1080, 386, 1840, 392), 3, fill=LINE_STRONG)
        d.rounded_rectangle((1080, 386, 1080 + 760 * frac, 392), 3, fill=VIOLET)
    else:
        cur = ctx["cur"]
        d.rounded_rectangle((X0, 224, X1 - 1, 412), 16, fill=SURFACE3, outline=TEAL_LINE, width=2)
        d.ellipse((1080, 252, 1098, 270), fill=TEAL)
        _spaced(d, (1112, 262), "DOING NOW", font("semibold", 22), TEAL, 2)
        d.text((1840, 262), f"press {ctx['active'] + 1} of {len(cur['buttons'])}", font=font("mono", 24), fill=TEXT2,
               anchor="rm")
        for i, line in enumerate(_wrap_cached(cur["thought"], font("regular", 26), 770, 2)):
            d.text((1080, 298 + 32 * i), line, font=font("regular", 26), fill=TEXT, anchor="lm")
        chips(img, 1080, 354, cur["buttons"], active=ctx["active"], size=20, h=34)
    # LAST MOVE card
    last = ctx["last"]
    d.rounded_rectangle((X0, 422, X1 - 1, 540), 16, fill=SURFACE, outline=LINE)
    w = thumb(img, ctx["last_frame"], 1072, 432, 98)
    x = 1072 + w + 20
    _spaced(d, (x, 450), "LAST MOVE", font("semibold", 18), MUTED, 2)
    d.text((1840, 450), f"decided {ago(now - last['t'])}", font=font("mono", 20), fill=MUTED, anchor="rm")
    d.text((x, 481), _fit_cached(last["thought"], font("regular", 22), 1840 - x), font=font("regular", 22),
           fill=TEXT2, anchor="lm")
    chips(img, x, 502, last["buttons"], style="done", size=16, h=28)


def game_tag_a(out, now, ctx):
    """Direction A, thinking: the game picture is what pimlo is looking at; say so on its edge."""
    if ctx["phase"] != "thinking":
        return out
    img = Image.fromarray(out)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((24, 28, 999, 907), 12, outline=VIOLET, width=3)
    text = f"pimlo is looking at this screen · {int(now - ctx['since'])} s"
    f = font("semibold", 22)
    w = d.textlength(text, font=f) + 56
    x0 = 512 - w / 2
    d.rounded_rectangle((x0, 887, x0 + w, 925), 19, fill=VIOLET_BG, outline=VIOLET, width=2)
    d.ellipse((x0 + 18, 900, x0 + 30, 912), fill=VIOLET)
    d.text((x0 + 40, 906), text, font=f, fill=VIOLET, anchor="lm")
    return np.array(img)


# ---------------------------------------------------------------- Direction B: "One honest bubble" --------
def draw_b(img, s, now, ctx):
    d = ImageDraw.Draw(img)
    img.paste(_mark(), (X0, 236), _mark())
    last = ctx["last"]
    if ctx["phase"] == "thinking":
        d.rounded_rectangle((1122, 228, X1 - 1, 465), 16, fill=VIOLET_BG, outline=VIOLET_LINE, width=2)
        d.polygon([(1122, 250), (1110, 262), (1122, 274)], fill=VIOLET_LINE)
        end = _spaced(d, (1144, 258), "THINKING", font("semibold", 22), VIOLET, 2)
        d.text((end + 10, 258), f"{int(now - ctx['since'])} s", font=font("mono-bold", 26), fill=VIOLET, anchor="lm")
        lo, hi = ctx["usual"]
        d.text((1841, 258), f"usually {lo}–{hi} s", font=font("mono", 22), fill=MUTED, anchor="rm")
        d.text((1144, 312), "Choosing the next move for", font=font("regular", 30), fill=TEXT, anchor="lm")
        d.text((1144, 352), "the screen on the left …", font=font("regular", 30), fill=TEXT, anchor="lm")
        d.line((1144, 390, 1841, 390), fill=VIOLET_LINE)
        w = thumb(img, ctx["last_frame"], 1144, 400, 54)
        x = 1144 + w + 14
        d.text((x, 414), f"Last move · decided {ago(now - last['t'])}", font=font("semibold", 20), fill=MUTED,
               anchor="lm")
        d.text((x, 442), _fit_cached(last["thought"], font("regular", 22), 1841 - x), font=font("regular", 22),
               fill=MUTED, anchor="lm")
        d.text((1122, 505), "pressed", font=font("regular", 24), fill=MUTED, anchor="lm")
        x = chips(img, 1122 + 100, 487, last["buttons"], style="done", size=20, h=36)
        d.text((x + 6, 505), "✓ done", font=font("regular", 22), fill=MUTED, anchor="lm")
    else:
        cur = ctx["cur"]
        d.rounded_rectangle((1122, 228, X1 - 1, 465), 16, fill=SURFACE3, outline=LINE_STRONG)
        d.polygon([(1122, 250), (1110, 262), (1122, 274)], fill=LINE_STRONG)
        _spaced(d, (1144, 258), "DECIDED", font("semibold", 20), TEAL, 2)
        d.text((1730, 258), f"about this screen, {ago(now - ctx['cur_start'])}", font=font("mono", 20),
               fill=MUTED, anchor="rm")
        w = thumb(img, ctx["cur_frame"], 1750, 244, 82)
        for i, line in enumerate(_wrap_cached(cur["thought"], font("regular", 30), 1734 - 1144, 4)):
            d.text((1144, 304 + 40 * i), line, font=font("regular", 30), fill=TEXT, anchor="lm")
        d.text((1122, 505), "pressing", font=font("regular", 24), fill=MUTED, anchor="lm")
        chips(img, 1122 + 110, 485, cur["buttons"], active=ctx["active"], size=20, h=36)


def render(t, frame, bubble=None, post=None, ctx=None):
    s = state_at(t)
    saved = ov._draw_bubble, ov._draw_actions
    try:
        if bubble is not None:
            ov._draw_bubble = lambda img, st, now, layer: bubble(img, st, now, ctx)
            ov._draw_actions = lambda img, st: None
        layer = render_layer(s, t)
    finally:
        ov._draw_bubble, ov._draw_actions = saved
    out = compose(layer.img, frame)
    return post(out, t, ctx) if post else out


def main():
    hist = turns_before(T_THINK)
    p = next(x for x in hist if x["start"] == P_START)
    before_p = [x for x in turns_before(T_PRESS) if x["start"] != P_START][-1]
    usual = latency_range(T_THINK)
    think = {"phase": "thinking", "since": N_START, "last": p, "last_frame": frame_at(P_START), "usual": usual}
    press = {"phase": "pressing", "cur": p, "cur_start": P_START, "cur_frame": frame_at(P_START),
             "active": int((T_PRESS - P_EARLY) / PRESS_S), "last": before_p,
             "last_frame": frame_at(before_p["start"]), "usual": usual}
    shots = {
        "today-thinking": render(T_THINK, frame_at(N_START)),
        "today-pressing": render(T_PRESS, frame_at(P_START)),
        "A-thinking": render(T_THINK, frame_at(N_START), draw_a, game_tag_a, think),
        "A-pressing": render(T_PRESS, frame_at(P_START), draw_a, game_tag_a, press),
        "B-thinking": render(T_THINK, frame_at(N_START), draw_b, None, think),
        "B-pressing": render(T_PRESS, frame_at(P_START), draw_b, None, press),
    }
    for name, arr in shots.items():
        Image.fromarray(arr).save(OUT / f"{name}.png")
    # phone: each 1920x1080 frame at 640 px wide, as a viewer on a phone in landscape sees it
    cells = [("today", "today-thinking"), ("A: Now / Last move", "A-thinking"), ("B: One honest bubble", "B-thinking")]
    sheet = Image.new("RGB", (640 * 2 + 24, (360 + 40) * 3 + 8), _rgb(SURFACE))
    d = ImageDraw.Draw(sheet)
    for col, phase in enumerate(("thinking", "pressing")):
        for row, (label, key) in enumerate(cells):
            key = key.replace("thinking", phase)
            im = Image.fromarray(shots[key]).resize((640, 360), Image.LANCZOS)
            x, y = 8 + col * 648, row * 400 + 8
            d.text((x, y + 16), f"{label} · {phase}", font=font("semibold", 20), fill=_rgb(TEXT), anchor="lm")
            sheet.paste(im, (x, y + 36))
    sheet.save(OUT / "phone-compare.png")
    print("wrote", sorted(p.name for p in OUT.glob("*.png")), "active press", press["active"] + 1, "usual", usual)


if __name__ == "__main__":
    main()
