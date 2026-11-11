"""Stream-overlay mockups: two directions x two states, as HTML at 1920x1080 (docs/measurements/2026-11-stream-redesign.md).

Inputs next to this file: tape.json (the last 150 turns of a live run) and game7.png (a live frame at 7x).
Usage: python3 docs/measurements/stream_mockups.py OUT_DIR, then screenshot each OUT_DIR/*.html at 1920x1080.
"""
import json, sys
from pathlib import Path

from PIL import Image

SRC = Path(__file__).resolve().parent / "2026-11-stream-redesign"
FONTS = Path(__file__).resolve().parents[2] / "src/pimlo/fonts"
HERE = Path(sys.argv[1]).resolve()
HERE.mkdir(parents=True, exist_ok=True)
TAPE = json.load(open(SRC / "tape.json"))
_g7 = Image.open(SRC / "game7.png").convert("RGB")
_g7.save(HERE / "game7.png")
_g7.resize((160, 144), Image.NEAREST).resize((960, 864), Image.NEAREST).save(HERE / "game6.png")

GOAL = "Determine movement controls and character interaction."
THOUGHT = ("I'm back in the overworld near the house after all that movement; the boy sprite (me) is centered "
           "with the house to my left and a column of T-pellets to my right, so I need to test whether moving "
           "DOWN toward the house door triggers entry.")
EXPECT = "Moving down into the house door either enters the house interior or shows a transition/dialogue."
OP1 = "That's not your rival, that character in the center of the screen is you"
RE1 = "Understood, I am the character in the center."
OP2 = "Try walking down through the gap below the house"

CSS = f"""
@font-face {{ font-family: Inter; font-weight: 400; src: url('file://{FONTS}/Inter-Regular.ttf'); }}
@font-face {{ font-family: Inter; font-weight: 600; src: url('file://{FONTS}/Inter-SemiBold.ttf'); }}
@font-face {{ font-family: Inter; font-weight: 700; src: url('file://{FONTS}/Inter-Bold.ttf'); }}
@font-face {{ font-family: Mono; font-weight: 500; src: url('file://{FONTS}/JetBrainsMono-Medium.ttf'); }}
@font-face {{ font-family: Mono; font-weight: 700; src: url('file://{FONTS}/JetBrainsMono-Bold.ttf'); }}
:root {{ --bg:#0b0c10; --surface:#13151c; --s3:#222633; --line:#262a37; --line2:#343949;
  --text:#e7e9f0; --text2:#b3b8c8; --muted:#7f869b;
  --violet:#c4a1ff; --vbg:#221e33; --vline:#4f4470;
  --teal:#5fd4c4; --tbg:#15272a; --tline:#2b5a57;
  --amber:#f5b84a; --abg:#2a2318; --aline:#6a5128; --red:#f87171; --seen:#59627a; --none:#2e3342; }}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ width:1920px; height:1080px; background:var(--bg); font-family:Inter; color:var(--text); position:relative; overflow:hidden; }}
.abs {{ position:absolute; }}
.lab {{ font:600 22px Inter; letter-spacing:2px; text-transform:uppercase; color:var(--muted); }}
.mono {{ font:500 22px Mono; color:var(--muted); }}
.rule {{ position:absolute; height:1px; background:var(--line); }}
.mark {{ width:48px; height:48px; border-radius:12px; background:linear-gradient(135deg,#c4a1ff,#5fd4c4);
  color:#14102a; font:700 26px Mono; display:flex; align-items:center; justify-content:center; }}
.pill {{ height:44px; border-radius:22px; padding:0 18px; display:flex; align-items:center; gap:10px;
  font:600 22px Inter; letter-spacing:2px; }}
.pill i {{ width:12px; height:12px; border-radius:6px; display:block; }}
.key {{ display:inline-flex; align-items:center; justify-content:center; height:40px; padding:0 14px; border-radius:8px;
  background:var(--s3); border:1px solid var(--line2); border-bottom-width:4px; font:700 22px Mono; color:var(--text); }}
.key.lit {{ background:var(--teal); border-color:#3fa89a; color:#0b1f1d; }}
.arrow {{ color:var(--muted); font:500 22px Mono; margin:0 10px; }}
.toast {{ position:absolute; border-radius:12px; background:var(--vbg); border:1px solid var(--vline); overflow:hidden;
  box-shadow: 0 0 0 6px var(--surface); }}
.who {{ font:600 22px Inter; letter-spacing:1.5px; }}
.bar {{ position:absolute; left:0; bottom:0; height:4px; background:var(--violet); }}
.sw {{ display:inline-block; width:12px; height:22px; border-radius:2px; vertical-align:-4px; margin-right:6px; }}
.clamp1 {{ white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
.clamp2 {{ display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }}
"""


def tape_svg(turns, w, h, pitch, barw, mode, marker_h=16):
    """mode 'outcome': height = what happened; mode 'latency': height = time thought, colour = what happened."""
    out = []
    n = len(turns)
    base = h - (0 if mode == "outcome" else marker_h + 4)
    top = marker_h + 6 if mode == "outcome" else 0
    for i, t in enumerate(turns):
        x = w - (n - i) * pitch + (pitch - barw)
        col = "var(--teal)" if t["new"] else ("var(--seen)" if t["chg"] else "var(--none)")
        if mode == "outcome":
            full = base - top
            bh = full if t["new"] else (round(full * 0.55) if t["chg"] else 8)
        else:
            bh = 16 + round((base - 18) * min(t["lat"], 12) / 12)
        out.append(f'<rect x="{x}" y="{base - bh}" width="{barw}" height="{bh}" rx="2" fill="{col}"/>')
        cx = x + barw / 2
        my = 0 if mode == "outcome" else h - marker_h
        if t["stuck"]:
            out.append(f'<path d="M{cx - 7} {my + 14} L{cx} {my} L{cx + 7} {my + 14} Z" fill="var(--amber)"/>')
        elif t["esc"]:
            out.append(f'<path d="M{cx} {my} L{cx + 7} {my + 7} L{cx} {my + 14} L{cx - 7} {my + 7} Z" fill="var(--violet)"/>')
    return f'<svg width="{w}" height="{h}" style="display:block;overflow:visible">{"".join(out)}</svg>'


def legend(items):
    return "".join(f'<span style="margin-right:16px">{sw}{txt}</span>' for sw, txt in items)


SW_NEW = '<span class="sw" style="background:var(--teal)"></span>'
SW_SEEN = '<span class="sw" style="background:var(--seen);height:14px;vertical-align:-1px"></span>'
SW_NONE = '<span class="sw" style="background:var(--none);height:8px;vertical-align:0"></span>'
TRI = '<svg width="16" height="14" style="margin-right:8px;vertical-align:-1px"><path d="M1 14 L8 0 L15 14 Z" fill="#f5b84a"/></svg>'
DIA = '<svg width="16" height="16" style="margin-right:8px;vertical-align:-2px"><path d="M8 0 L16 8 L8 16 L0 8 Z" fill="#c4a1ff"/></svg>'


def header(x0, x1, y, tag_y, tag_size=22):
    return f"""
<div class="abs mark" style="left:{x0}px;top:{y}px">p</div>
<div class="abs" style="left:{x0 + 64}px;top:{y - 6}px;font:700 44px Inter">pimlo</div>
<div class="abs pill" style="right:{1920 - x1}px;top:{y + 2}px;background:var(--tbg);border:1px solid var(--tline);color:var(--teal)"><i style="background:var(--teal)"></i>PLAYING</div>
<div class="abs" style="left:{x0}px;top:{tag_y}px;font:400 {tag_size}px Inter;color:var(--text2)">An AI teaching itself to play. No hints, no rewinds.</div>"""


def toast(x, bottom, w, op, ago, reply, reply_ago, left_frac, compact=False, extra=""):
    body = f"""
<div style="padding:16px 20px 18px">
  <div><span class="who" style="color:var(--violet)">OPERATOR</span><span class="mono" style="margin-left:12px">{ago}</span>{extra}</div>
  <div style="font:400 28px/38px Inter;margin-top:6px;color:var(--text)">{op}</div>
  <div style="height:1px;background:var(--vline);margin:14px 0 12px"></div>
  <div><span class="who" style="color:var(--teal)">PIMLO</span><span class="mono" style="margin-left:12px">{reply_ago}</span></div>
  <div style="font:400 26px/36px Inter;margin-top:4px;color:{'var(--text)' if reply else 'var(--muted)'}">{reply or 'Reading it…'}</div>
</div>"""
    return f"""<div class="toast" style="left:{x}px;bottom:{1080 - bottom}px;width:{w}px">{body}
<div class="bar" style="width:{left_frac * 100:.0f}%"></div></div>"""


def stack_a(items):
    """Toast stack anchored to the panel bottom; newest at the bottom; older ones compact."""
    cards = []
    for op, ago, reply, frac, compact in items:
        clamp = "clamp1" if compact else "clamp2"
        cards.append(f"""<div style="position:relative;border-radius:12px;background:var(--vbg);border:1px solid var(--vline);overflow:hidden;padding:14px 20px 18px;{'opacity:.92' if compact else ''}">
  <div><span class="who" style="color:var(--violet)">OPERATOR</span><span class="mono" style="margin-left:12px">{ago}</span></div>
  <div class="{clamp}" style="font:400 28px/38px Inter;margin-top:4px">{op}</div>
  <div class="clamp1" style="margin-top:8px;font:400 24px/32px Inter;color:{'var(--text2)' if reply else 'var(--muted)'}"><span class="who" style="color:var(--teal);margin-right:12px">PIMLO</span>{reply or 'reading it…'}</div>
  <div class="bar" style="width:{frac * 100:.0f}%"></div></div>""")
    return f"""<div class="abs" style="left:1208px;bottom:44px;width:672px;display:flex;flex-direction:column;gap:12px;
  box-shadow:0 0 0 10px var(--surface);border-radius:12px;background:var(--surface)">
  <div style="position:absolute;left:-10px;right:-10px;top:-46px;height:36px;background:linear-gradient(to bottom, rgba(19,21,28,0), var(--surface))"></div>
  {''.join(cards)}</div>"""


def lower_third(op, ago, reply, frac, waiting=0):
    return f"""<div class="abs" style="left:24px;top:924px;width:1872px;height:128px;border-radius:12px;background:var(--vbg);border:1px solid var(--vline);overflow:hidden">
  <div class="abs" style="left:32px;top:20px;width:1500px">
    <div class="clamp1"><span class="who" style="color:var(--violet)">OPERATOR</span><span class="mono" style="margin:0 20px 0 12px">{ago}</span><span style="font:400 30px Inter;color:var(--text)">{op}</span></div>
    <div class="clamp1" style="margin-top:14px"><span class="who" style="color:var(--teal)">PIMLO</span><span style="margin-left:20px;font:400 28px Inter;color:{'var(--text2)' if reply else 'var(--muted)'}">{reply or 'reading it…'}</span></div>
  </div>
  {f'<div class="abs mono" style="right:32px;top:24px;color:var(--violet);border:1px solid var(--vline);border-radius:8px;padding:4px 12px">+{waiting} waiting</div>' if waiting else ''}
  <div class="bar" style="width:{frac * 100:.0f}%"></div></div>"""


# ------------------------------------------------------------------------------------------------
# Direction A: "Turn tape" - 7x game kept, right panel rebuilt with a 60-turn tape and stat tiles
# ------------------------------------------------------------------------------------------------

def direction_a(state):
    X0, X1 = 1224, 1864
    tape = TAPE[-60:]
    new = sum(t["new"] for t in tape); stuck = sum(t["stuck"] for t in tape); esc = sum(t["esc"] for t in tape)
    keys = '<span class="key">DOWN</span>'
    tiles = [("Play time", "1:55:01"), ("Turns", "1,831"), ("Screens", "214"), ("Stuck", "109")]
    tiles_html = "".join(
        f'<div class="abs" style="left:{X0 + (0, 200, 346, 492)[i]}px;top:842px;width:148px">'
        f'<div class="lab" style="font-size:20px;letter-spacing:1.5px">{lab}</div>'
        f'<div style="font:700 34px Mono;margin-top:8px;color:{"var(--amber)" if lab == "Stuck" else "var(--text)"}">{val}</div></div>'
        for i, (lab, val) in enumerate(tiles))
    toasts = ""
    if state == "toast":
        toasts = stack_a([(OP1, "24 s ago", RE1, 0.37, True), (OP2, "just now", None, 1.0, False)])
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<div class="abs" style="left:24px;top:28px;width:1136px;height:1024px;border-radius:12px;background:var(--surface);border:1px solid var(--line)"></div>
<img class="abs" src="game7.png" style="left:32px;top:36px;width:1120px;height:1008px;image-rendering:pixelated">
<div class="abs" style="left:1192px;top:28px;width:704px;height:1024px;border-radius:12px;background:var(--surface);border:1px solid var(--line)"></div>
{header(X0, X1, 60, 124)}
<div class="rule" style="left:{X0}px;width:640px;top:164px"></div>

<div class="abs lab" style="left:{X0}px;top:184px">Goal</div>
<div class="abs mono" style="right:{1920 - X1}px;top:184px">held <span style="color:var(--text2)">178 turns</span> · 12 min</div>
<div class="abs" style="left:{X0}px;top:214px;width:640px;font:600 30px/38px Inter">{GOAL}</div>
<div class="rule" style="left:{X0}px;width:640px;top:304px"></div>

<div class="abs lab" style="left:{X0}px;top:324px">Last 60 turns</div>
<div class="abs mono" style="right:{1920 - X1}px;top:324px"><span style="color:var(--teal)">{new} new screens</span> · <span style="color:var(--amber)">{stuck} stuck</span></div>
<div class="abs" style="left:{X0}px;top:362px">{tape_svg(tape, 640, 66, 640 / 60, 7, "outcome")}</div>
<div class="abs" style="left:{X0}px;top:438px;font:400 22px Inter;color:var(--text2);white-space:nowrap">{legend([(SW_NEW, "new screen"), (SW_SEEN, "seen"), (SW_NONE, "no change"), (TRI, "stuck"), (DIA, "bigger model")])}</div>
<div class="rule" style="left:{X0}px;width:640px;top:484px"></div>

<div class="abs lab" style="left:{X0}px;top:504px">Thinking <span class="mono" style="color:var(--violet);letter-spacing:0;margin-left:8px;text-transform:none">3 s</span></div>
<div class="abs mono" style="right:{1920 - X1}px;top:504px">ornith-1.5-35b-a3b · last <span style="color:var(--text2)">3.7 s</span></div>
<div class="abs" style="left:{X0}px;top:546px;width:640px;font:400 28px/38px Inter;color:var(--text2)"><span style="color:var(--teal)">“</span>{THOUGHT[:183]}…</div>
<div class="abs" style="left:{X0}px;top:716px;font:400 24px Inter;color:var(--muted)">Pressed</div>
<div class="abs" style="left:1352px;top:706px">{keys}</div>
<div class="abs" style="left:{X0}px;top:766px;font:400 24px Inter;color:var(--muted)">Expects</div>
<div class="abs" style="left:1352px;top:766px;width:512px;font:400 24px/32px Inter;color:var(--text2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{EXPECT}</div>
<div class="rule" style="left:{X0}px;width:640px;top:822px"></div>

{tiles_html}
<div class="abs" style="left:{X0}px;top:930px;font:400 24px Inter;color:var(--muted)">
  <svg width="22" height="22" style="vertical-align:-3px;margin-right:10px"><path d="M4 21 V2 M4 3 H17 L14 7.5 L17 12 H4" stroke="#7f869b" stroke-width="2.4" fill="none"/></svg>No milestones yet</div>
<div class="abs" style="left:{X0}px;top:972px;width:640px;font:400 22px/30px Inter;color:var(--muted)">
Location <b style="font-weight:600;color:var(--text)">Pallet Town (18, 10)</b> · Badges <b style="font-weight:600;color:var(--text)">0/8</b> · Party <b style="font-weight:600;color:var(--text)">none</b><br>
Pokédex <b style="font-weight:600;color:var(--text)">0 owned · 0 seen</b> · Money <b style="font-weight:600;color:var(--text)">₽3000</b></div>
{toasts}
</body></html>"""


# ------------------------------------------------------------------------------------------------
# Direction B: "Big type + timeline band" - 6x game, wider panel with larger type, full-width
# 150-turn band where bar height = thinking time and colour = what the turn did
# ------------------------------------------------------------------------------------------------

def direction_b(state):
    X0, X1 = 1056, 1864
    W = X1 - X0
    tape = TAPE[-150:]
    new = sum(t["new"] for t in tape); stuck = sum(t["stuck"] for t in tape); esc = sum(t["esc"] for t in tape)
    toasts = ""
    if state == "toast":
        toasts = lower_third(OP2, "just now", None, 1.0, waiting=1)
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<div class="abs" style="left:24px;top:28px;width:976px;height:880px;border-radius:12px;background:var(--surface);border:1px solid var(--line)"></div>
<img class="abs" src="game6.png" style="left:32px;top:36px;width:960px;height:864px;image-rendering:pixelated">
<div class="abs" style="left:1024px;top:28px;width:872px;height:880px;border-radius:12px;background:var(--surface);border:1px solid var(--line)"></div>
{header(X0, X1, 60, 126, 24)}
<div class="rule" style="left:{X0}px;width:{W}px;top:170px"></div>

<div class="abs lab" style="left:{X0}px;top:192px">Goal</div>
<div class="abs mono" style="right:{1920 - X1}px;top:192px;font-size:24px">held <span style="color:var(--text2)">178 turns</span> · 12 min</div>
<div class="abs" style="left:{X0}px;top:224px;width:{W}px;font:600 38px/46px Inter">{GOAL}</div>
<div class="rule" style="left:{X0}px;width:{W}px;top:334px"></div>

<div class="abs" style="left:{X0}px;top:352px;display:flex;align-items:center;gap:14px">
  <span class="lab" style="color:var(--violet)">Thinking</span><span class="mono" style="color:var(--violet);font-size:24px">3 s</span></div>
<div class="abs" style="right:{1920 - X1}px;top:348px;height:36px;padding:0 14px;border-radius:8px;border:1px solid var(--line2);display:flex;align-items:center;font:500 22px Mono;color:var(--text2)">ornith-1.5-35b-a3b<span style="color:var(--muted);margin-left:12px">usually 3.7 s</span></div>
<div class="abs" style="left:{X0}px;top:396px;width:{W}px;height:4px;border-radius:2px;background:var(--s3)"><div style="width:22%;height:4px;margin-left:30%;background:var(--violet);border-radius:2px"></div></div>
<div class="abs" style="left:{X0}px;top:424px;width:{W}px;font:400 32px/44px Inter;color:var(--text)"><span style="color:var(--teal)">“</span>{THOUGHT}<span style="color:var(--teal)">”</span></div>
<div class="abs" style="left:{X0}px;top:660px;font:400 26px Inter;color:var(--muted)">Pressed</div>
<div class="abs" style="left:1200px;top:650px"><span class="key" style="height:44px;font-size:24px">DOWN</span></div>
<div class="abs" style="left:{X0}px;top:716px;font:400 26px Inter;color:var(--muted)">Expects</div>
<div class="abs" style="left:1200px;top:716px;width:664px;font:400 26px/34px Inter;color:var(--text2)">{EXPECT}</div>
<div class="rule" style="left:{X0}px;width:{W}px;top:800px"></div>
<div class="abs" style="left:{X0}px;top:820px;font:400 24px Inter;color:var(--muted)">
  <svg width="22" height="22" style="vertical-align:-3px;margin-right:10px"><path d="M4 21 V2 M4 3 H17 L14 7.5 L17 12 H4" stroke="#7f869b" stroke-width="2.4" fill="none"/></svg>No milestones yet</div>
<div class="abs" style="left:{X0}px;top:858px;width:{W}px;font:400 24px Inter;color:var(--muted);white-space:nowrap">
Location <b style="font-weight:600;color:var(--text)">Pallet Town (18, 10)</b> · Badges <b style="font-weight:600;color:var(--text)">0/8</b> · Money <b style="font-weight:600;color:var(--text)">₽3000</b></div>

<div class="abs" style="left:24px;top:924px;width:1872px;height:128px;border-radius:12px;background:var(--surface);border:1px solid var(--line)"></div>
<div class="abs lab" style="left:56px;top:942px">Last 150 turns</div>
<div class="abs" style="left:300px;top:940px;font:400 22px Inter;color:var(--text2);white-space:nowrap">taller = thought longer &nbsp;·&nbsp; {legend([(SW_NEW, "new screen"), (SW_SEEN.replace("height:14px;vertical-align:-1px", ""), "seen"), (SW_NONE.replace("height:8px;vertical-align:0", ""), "no change"), (TRI, f"stuck {stuck}"), (DIA, f"bigger model {esc}")])}</div>
<div class="abs" style="left:56px;top:964px">{tape_svg(tape, 1440, 80, 1440 / 150, 6, "latency")}</div>
<div class="abs" style="left:1530px;top:942px;width:1px;height:94px;background:var(--line)"></div>
<div class="abs lab" style="right:56px;top:942px">Play time</div>
<div class="abs" style="right:56px;top:968px;font:700 44px Mono">1:55:01</div>
<div class="abs mono" style="right:56px;top:1018px;white-space:nowrap">1,831 turns · 214 screens</div>
{toasts}
</body></html>"""


for name, fn in (("A", direction_a), ("B", direction_b)):
    for state in ("main", "toast"):
        (HERE / f"{name}-{state}.html").write_text(fn(state))
print("ok")
