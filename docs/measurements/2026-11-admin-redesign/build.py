"""Builds the admin redesign mockups (static HTML) from shared fragments.

Rerun: uv run python docs/measurements/2026-11-admin-redesign/build.py
Render: see README.md in this folder.
"""
import pathlib
import re

HERE = pathlib.Path(__file__).parent
ROOT = HERE.parents[2]
INDEX = (ROOT / "src/pimlo/admin_static/index.html").read_text()
SPRITE = re.search(r'<svg class="sprite".*?</svg>', INDEX, re.S).group(0)
EXTRA = """
  <symbol id="i-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></symbol>
  <symbol id="i-right" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="m9 6 6 6-6 6"/></symbol>
  <symbol id="i-flask" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 3h6M10 3v6L4.5 18.5A1.7 1.7 0 0 0 6 21h12a1.7 1.7 0 0 0 1.5-2.5L14 9V3"/><path d="M7.5 15h9"/></symbol>
  <symbol id="i-book" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 21V5"/></symbol>
  <symbol id="i-tv" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="13" rx="2"/><path d="M8 21h8"/></symbol>
  <symbol id="i-menu" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h16"/></symbol>
  <symbol id="i-stuck" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M8 12h8"/></symbol>
  <symbol id="i-up" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7"/></symbol>
</svg>"""
SPRITE = SPRITE.replace("</svg>", EXTRA, 1) if SPRITE.count("</svg>") == 1 else SPRITE[: SPRITE.rfind("</svg>")] + EXTRA


def ic(name, size=None):
    s = f' width="{size}" height="{size}"' if size else ""
    return f'<svg{s} aria-hidden="true"><use href="#i-{name}"/></svg>'


SPIN = '<svg width="12" height="12" class="spin" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" aria-hidden="true"><path d="M21 12a9 9 0 1 1-9-9"/></svg>'


def page(title, body, extra_css="", note=""):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="../../../src/pimlo/admin_static/app.css">
<link rel="stylesheet" href="mock.css">
<style>{extra_css}</style></head>
<body>{SPRITE}
{body}
</body></html>"""


# ---------------------------------------------------------------- shared fragments
def topbar(phone_compact=True):
    return f"""
<header class="topbar">
  <div class="brand"><div class="mark">p</div><span class="only-desk">pimlo</span></div>
  <button class="runchip" title="Switch or manage runs"><span class="name">pure ornith 2h bench</span><span class="game only-desk">PokemonRed-GameBoy</span><span class="chev">{ic('chev')}</span></button>
  <div class="status">
    <span class="pill live keep"><span class="dot"></span>Playing<span class="sub only-desk">&nbsp;· turn 1,857</span></span>
    <span class="pill think only-desk">{SPIN}<span class="mtag slow" style="height:18px">35B</span>thinking · 4 s</span>
    <span class="pill only-desk">{ic('cast')}On air</span>
    <span class="pill off only-desk">service up 1 h 56 m</span>
  </div>
  <div class="spacer"></div>
  <div class="actions">
    <button class="btn" id="btn-pause">{ic('pause')}<span class="lbl">Pause</span></button>
    <button class="btn only-desk">{ic('eye')}Take a turn now</button>
    <span class="sep only-desk"></span>
    <button class="icon-btn" aria-label="Stream and emulator actions">{ic('more')}</button>
  </div>
</header>"""


def feed(cls=""):
    return f"""
<section class="card {cls}" id="feed">
  <div class="card-h">
    <h2>Live</h2><span class="meta mono">4.0 fps</span>
    <div class="spacer"></div>
    <div class="seg"><button class="on">Game</button><button>On-air preview</button></div>
  </div>
  <div class="stage"><img class="frame" src="frame.png" alt="">
    <div class="ov tl"><span class="ovpill"><span class="dot"></span>LIVE</span></div></div>
  <div class="feedbar">
    <button class="icon-btn" title="Unmute (M) · sound starts muted, remembered on this browser">{ic('mute')}</button>
    <div class="vol"><input type="range" value="60" style="--v:60%"><span class="muted mono vol-label">muted</span></div>
  </div>
</section>"""


def chat(cls=""):
    return f"""
<section class="card chat {cls}" id="chat">
  <div class="card-h"><h2>Steer pimlo</h2><span class="badge amber">1 queued</span><div class="spacer"></div><span class="meta">{ic('cast',13)} Shown on stream</span></div>
  <div class="msgs">
    <div class="day">Today</div>
    <div class="m op"><div class="b">That's not your rival, that character in the center of the screen is you</div><div class="who">20:16 <span class="st delivered">{ic('check2')}Delivered</span></div></div>
    <div class="m pi"><div class="who"><b>pimlo</b> 20:16</div><div class="b">Understood, I am the character in the center.</div></div>
    <div class="m op pending"><div class="b">Try walking down out of the house before testing the counters.</div><div class="who">22:07 <span class="st queued">{ic('clock')}Queued · goes with the next turn</span></div></div>
  </div>
  <div class="composer">
    <div class="box"><textarea rows="1" placeholder="Message pimlo…"></textarea><button class="send">{ic('send')}</button></div>
    <div class="hint"><span><span class="kbd">Enter</span> send · <span class="kbd">Shift</span>+<span class="kbd">Enter</span> new line</span><span class="mono">0 / 1000</span></div>
  </div>
</section>"""


TRAIL = [
    ("22:07:23", "slow", "35B", ["RIGHT"], "The boy moved right into a pellet (score C00B went 104→105) and C0D7 went 3→4, so C0D7 appears to count pellets eaten", "4.4"),
    ("22:07:18", "slow", "35B", ["wait 30"], "The boy is now right up against the pellet column, so moving RIGHT again won't eat more pellets; I'll wait to observe", "5.3"),
    ("22:07:13", "slow", "35B", ["RIGHT"], "I'm back in the arena near the house, and memory shows I moved left (C301 x went 80→72) with score C00B increasing", "5.2"),
    ("22:07:07", "slow", "35B", ["LEFT"], "Nothing changed and C0DF dropped from 211 to 179 (ghost position tracking), so the ghost is still moving on its own", "2.6"),
    ("mark", "stuck", "Stuck · 20 presses without a new screen or a named-byte change"),
    ("22:07:01", "esc", "26B", ["DOWN", "×4"], "Same screen for a long stretch. Pressing DOWN four times to leave the house instead of testing the pellets", "9.1"),
    ("mark", "esc", "Escalated to gemma-4-26b · stuck twice in a row"),
    ("22:06:57", "slow", "35B", ["RIGHT"], "The boy is right next to the pellet column but hasn't eaten yet (screen unchanged, C0D6 still 5)", "2.5"),
    ("22:06:54", "slow", "35B", ["RIGHT"], "Pressing RIGHT to step into the column", "3.1"),
]


def trail(rows=TRAIL):
    out = []
    for r in rows:
        if r[0] == "mark":
            icon = "stuck" if r[1] == "stuck" else "up"
            out.append(f'<li class="mark {r[1]}">{ic(icon)}<span>{r[2]}</span></li>')
            continue
        tm, role, tag, keys, th, lat = r
        k = "".join(f'<span class="x">{x}</span>' if x.startswith("×") or x.startswith("wait") else f'<span class="kbd">{x}</span>' for x in keys)
        out.append(f'<li><span class="tm">{tm}</span><span class="mtag {role}">{tag}</span><span class="keys">{k}</span><span class="th">{th}</span><span class="lat">{lat} s</span></li>')
    return '<ol class="trail">' + "".join(out) + "</ol>"


def turns(cls="", trail_rows=TRAIL):
    return f"""
<section class="card {cls}" id="turns">
  <div class="card-h"><h2>Turns</h2><span class="meta">1,857</span><div class="spacer"></div>
    <span class="pill think">{SPIN}Next turn · <span class="mtag slow" style="height:18px">35B</span> 4 s</span></div>
  <div class="latest">
    <div class="ft" style="margin:0 0 8px"><span class="label" style="font-size:11px">Latest</span><span class="mtag slow">ornith-1.5-35b-a3b</span><span class="mono">4.4 s</span><span>10 s ago</span></div>
    <p class="thought">“The boy moved right into a pellet (score C00B went 104→105) and C0D7 went 3→4, so C0D7 appears to count pellets eaten — likely the pellets counter. I'll keep moving RIGHT to confirm.”</p>
    <dl class="kv">
      <dt>Pressed</dt><dd class="presses"><span class="kbd">RIGHT</span></dd>
      <dt>Expects</dt><dd>The boy eats another pellet and C0D7 goes 4→5.</dd>
      <dt>Goal</dt><dd>Figure out what C0D6/C0D7 counters mean and how they relate to game progress</dd>
      <dt>Notebook</dt><dd class="mono">edit b20: C00B is a score counter that increases by 1 when I eat a pellet</dd>
    </dl>
  </div>
  {trail(trail_rows)}
  <div class="trail-foot"><span>Newest first · 40 escalated · 110 stuck so far</span><a class="link" href="#">All events {ic('right',11)}</a></div>
</section>"""


def turns_split():
    """Direction A: the latest turn sits beside the frame; the trail gets the full width below."""
    whole = turns()
    head, rest = whole.split('  <div class="latest">', 1)
    latest, tail = rest.split("  </div>\n  <ol", 1)
    latest_card = head + '  <div class="latest" style="border-bottom:0">' + latest + "  </div>\n</section>"
    trail_card = f"""
<section class="card" id="trail">
  <div class="card-h"><h2>Recent turns</h2><span class="meta">what pimlo pressed, and where it got stuck</span></div>
  <ol""" + tail
    latest_card = latest_card.replace('<h2>Turns</h2><span class="meta">1,857</span>', '<h2>Latest turn</h2><span class="meta">#1,857 · 10 s ago</span>')
    latest_card = latest_card.replace('<span class="label" style="font-size:11px">Latest</span>', '').replace('<span>10 s ago</span>', '<span>first token 1.0 s</span>')
    return latest_card.replace('id="turns"', 'id="turn"'), trail_card


def models(cls=""):
    return f"""
<section class="card {cls}" id="models">
  <div class="card-h"><h2>Models</h2><span class="meta">LM Studio · 7 available</span><div class="spacer"></div><button class="icon-btn" title="Refresh model list">{ic('refresh')}</button></div>
  <div class="card-b">
    <div class="mrole"><div class="rl"><span class="mtag slow">SLOW</span><b>Every turn</b></div>
      <select><option>ornith-1.5-35b-a3b</option></select></div>
    <div class="mrole"><div class="rl"><span class="mtag esc">ESCALATION</span><b>Stuck twice, or an operator message</b></div>
      <select><option>google/gemma-4-26b-a4b-qat</option></select></div>
    <div class="card-actions" style="padding:0 0 12px"><span class="dirty-note">No unsaved change</span><button class="btn ghost sm" disabled>Revert</button><button class="btn primary sm" disabled>Apply from next call</button></div>
    <div class="server">
      <div class="hd"><span>Loaded on aspen</span><span>2 instances</span></div>
      <div class="row"><span class="id">ornith-1.5-35b-a3b</span><span><span class="ctx">ctx 8,192</span> <span class="badge teal">slow</span></span></div>
      <div class="row"><span class="id">google/gemma-4-26b-a4b-qat</span><span><span class="ctx">ctx 16,384</span> <span class="badge amber">escalation</span></span></div>
      <div class="last">Last change: unloaded ternary-bonsai-2-9b · 1 h ago<br>pimlo unloads only the models it loaded itself.</div>
    </div>
  </div>
</section>"""


GROUPS = [
    ("Shown to pimlo each turn", "Lines added to the turn prompt.", [
        ("Memory changes", "The memory bytes that changed since the last turn.", True, True, False, False),
        ("Button effects", "What each press did on this screen before, and the buttons not tried there yet.", True, True, False, False),
        ("Stale goal line", "After 3 stuck trips under one goal: how long it has held and how often it was stuck.", True, True, True, False),
        ("Movement summary", "How far the view scrolled, in grid cells, over the last 10 turns and since the goal was set.", False, False, True, False),
    ]),
    ("Controls and brief", "How presses work and what the brief says.", [
        ("Repeat presses", "A press may repeat up to 16 times; it stops when the screen stops changing.", True, True, False, False),
        ("Button names are labels", "The brief says button names are only labels, so each button should be tested.", False, False, True, False),
    ]),
    ("Notebook rules", "How pimlo's notebook keeps and drops entries.", [
        ("Recently removed entries", "Under the notebook: the last 5 entries that left it, how and when.", True, False, False, False),
        ("Halving keeps 2 votes", "A stuck halving never lowers an entry below the 2 votes it started with.", False, False, False, False),
    ]),
    ("Game facts", "Plain facts the game integration reads from memory. All off by default: the aim is to need none.", [
        ("Location", "Area id and position.", True, False, False, False),
        ("Which figure is pimlo", "Grid cell of the figure pimlo controls, and which way it faces.", False, False, False, False),
        ("Entities", "The entities the game lists, with their stats.", False, False, False, False),
        ("Counters", "Counters the game keeps, such as a flag or an amount.", False, False, False, False),
        ("Time in this area", "Turns in this area and the positions stood on over the last 200 turns.", False, False, False, False),
        ("Use the game's names", "Names instead of neutral ids such as “area 38”, in the facts above.", False, False, False, True),
    ]),
]


def xrow(name, helper, on, default, review, child):
    tags = ""
    if on != default:
        tags += '<span class="tag diff">changed</span>'
    if review:
        tags += '<span class="tag review">awaiting review</span>'
    cls = "xrow" + (" child" if child else "")
    return f'<div class="{cls}"><div class="nm">{name}{tags}</div><div class="hp">{helper}</div><span class="sw sw-{"on" if on else "off"}"></span></div>'


def xgroup(title, desc, rows, collapse_on_phone=False):
    n_on = sum(1 for r in rows if r[2])
    body = "".join(xrow(*r) for r in rows)
    cnt = f'<span class="cnt"><b>{n_on}</b> / {len(rows)} on</span>'
    on_names = ", ".join(r[0] for r in rows if r[2]) or "none"
    if collapse_on_phone:
        return f"""<div class="xgroup">
  <div class="only-desk" style="display:block"><h3>{title}{cnt}</h3><p class="gdesc">{desc}</p>{body}</div>
  <div class="xcollapsed only-phone">{ic('right')}<b>{title}</b><span class="on-list">{on_names}</span>{cnt}</div>
</div>"""
    return f'<div class="xgroup"><h3>{title}{cnt}</h3><p class="gdesc">{desc}</p>{body}</div>'


def experiment(cls="", cols=1, collapse_phone=()):
    groups = "".join(xgroup(t, d, r, i in collapse_phone) for i, (t, d, r) in enumerate(GROUPS))
    return f"""
<section class="card {cls}" id="experiment">
  <div class="card-h"><h2>Experiment</h2><span class="meta">aids for this run</span><div class="spacer"></div>
    <span class="xsum"><span class="badge violet">7 of 14 on</span><span class="badge">2 changed from default</span></span></div>
  <div class="card-b">
    <div class="xgroups" style="grid-template-columns:repeat({cols},minmax(0,1fr))">{groups}</div>
    <div class="xfoot" style="margin-top:12px">{ic('clock')}Each switch applies from the next turn. Flips are logged, never shown on stream.</div>
  </div>
</section>"""


def progress(cls="", chart=True):
    stats = [("Play time", "1:56:47", "emulated 1:56:47"), ("Turns", "1,857", "40 escalated"), ("Presses", "2,942", "0 fast"),
             ("Steps", "1,123", "in-game moves"), ("Stuck", "110", "1 turn failure"), ("Sessions", "1", "service starts")]
    s = "".join(f'<div class="stat"><div class="label">{a}</div><div class="v">{b}</div><div class="s">{c}</div></div>' for a, b, c in stats)
    return f"""
<section class="card {cls}" id="progress">
  <div class="card-h"><h2>Progress</h2><span class="meta">updated 9 s ago</span><div class="spacer"></div><span class="badge violet">0 / 56 milestones</span></div>
  <div class="card-b">
    <div class="stats">{s}</div>
    <div class="pgrid">
      <div class="pcol"><h3>Now</h3><dl class="kv">
        <dt>Location</dt><dd>Pallet Town (18, 11)</dd><dt>Badges</dt><dd>0/8</dd><dt>Party</dt><dd>none</dd>
        <dt>Pokédex</dt><dd>0 owned · 0 seen</dd><dt>Money</dt><dd>₽3000</dd><dt>Trainers</dt><dd>0 beaten</dd></dl>
        {'<div class="pnote">' + ic('eye',14) + 'Milestones-by-turn chart appears after the first milestone.</div>' if not chart else ''}
      </div>
      <div class="pcol"><h3>Milestones <span class="link" style="font-weight:500">Show all 56</span></h3>
        <div class="mgroup">Next in the game</div>
        <ul class="ms"><li class="todo"><span class="ic"></span><span class="nm">Chose a first Pokémon <span class="badge">story</span></span><span class="when"></span></li>
        <li class="todo"><span class="ic"></span><span class="nm">Fought the rival in Oak's lab <span class="badge">story</span></span><span class="when"></span></li>
        <li class="todo"><span class="ic"></span><span class="nm">Route 1 <span class="badge">area</span></span><span class="when"></span></li></ul>
        <div class="mgroup">Areas visited · 3</div>
        <div class="areas"><span class="area">Reds House 2F</span><span class="area">Reds House 1F</span><span class="area">Pallet Town</span></div>
      </div>
    </div>
    <div class="pnote">{ic('eye',14)}Operator view only. pimlo never sees this panel or its data.</div>
  </div>
</section>"""


def notebook_pane():
    def e(text, v, idx, st):
        return f'<div class="entry">{text}<div class="ft"><span class="votes">▲ {v}</span>{idx} · {st}</div></div>'
    return f"""
<div class="goal"><span class="label">Goal</span><span class="t">Figure out what C0D6/C0D7 counters mean and how they relate to game progress</span><span class="spacer"></span><span class="capacity">4,812 / 6,000 chars <span class="meter"><i style="width:80%"></i></span></span></div>
<div class="nbgrid">
  <div class="nbcol"><h3>Lessons <span class="badge">1</span></h3>{e("The character moves in four directions (UP, DOWN, LEFT, RIGHT), but movement might be blocked by pellets or obstacles.", 1, "l5", "confirmed 3 min ago")}</div>
  <div class="nbcol"><h3>Beliefs <span class="badge">10</span></h3>{e("C0D6 and C0D7 both increase by 1 when I move/eat pellets in the arena — they are score/pellet counters tracking progress.", 2, "b20", "confirmed 10 s ago")}{e("This arena has four life-indicator pills bottom-left (currently full at 4) — likely a lives counter.", 2, "b19", "new")}<button class="link">Show 8 more</button></div>
  <div class="nbcol"><h3>Places <span class="badge">5</span></h3>{e("Overworld map: outdoor area with a house (top-center, has door on bottom-center facade).", 1, "p6", "confirmed 1 min ago")}{e("Living room: large TV/screen (left wall), chair + small stool/table near top-left.", 1, "p5", "new")}<button class="link">Show 3 more</button></div>
</div>
<div class="nbgrid"><div class="nbcol"><h3>Routines <span class="badge">0 / 8</span></h3><span class="muted">None yet</span></div><div class="nbcol"><h3>Named bytes <span class="badge">0 / 24</span></h3><span class="muted">None yet</span></div><div class="nbcol"><h3>Fast question</h3><span class="muted">None</span></div></div>"""


def bench(tabs, cls="full"):
    t = "".join(f'<button class="tab{" on" if i == 0 else ""}">{x}</button>' for i, x in enumerate(tabs))
    return f'<section class="card {cls}" id="bench"><div class="tabs">{t}</div><div class="pane on">{notebook_pane()}</div></section>'


# ---------------------------------------------------------------- Direction A: one page, regrouped
A_CSS = """
.stage{padding:0}
.stage img.frame{width:100%;max-width:560px;aspect-ratio:160/144;image-rendering:pixelated;display:block}
main.a{grid-template-columns:minmax(0,1fr) 400px;max-width:1440px}
main.a .left{display:grid;gap:20px;min-width:0;align-content:start}
main.a .rail{position:sticky;top:84px;align-self:start;height:calc(100vh - 108px);display:flex}
main.a .rail .chat{flex:1;min-height:0}
main.a .setup{display:grid;grid-template-columns:380px minmax(0,1fr);gap:20px;align-items:start}
main.a .watch{display:grid;grid-template-columns:minmax(0,560px) minmax(0,1fr);gap:20px;align-items:start}
@media (max-width:760px){
  main.a{display:flex;flex-direction:column;align-items:stretch}
  main.a .left{display:contents}
  main.a .rail{position:static;height:auto;order:2}
  main.a .watch,main.a .setup{display:contents}
  #feed{order:1} #turn{order:3} #trail{order:3} .sl-setup{order:4} #models{order:5} #experiment{order:6} #progress{order:7} #bench{order:8}
  .sl-watch{display:none}
  .trail li{grid-template-columns:60px 34px auto minmax(0,1fr);gap:8px}
  .trail li .lat{display:none}
  .topbar .runchip{flex:1 1 auto}
  .xgroups{grid-template-columns:minmax(0,1fr) !important}
}
"""


def direction_a():
    body = topbar() + f"""
<main id="main" class="a">
  <div class="left">
    <div class="section-label sl-watch"><h2>Watch</h2><span>what pimlo sees and does</span></div>
    <div class="watch">{feed()}{turns_split()[0]}</div>
    {turns_split()[1]}
    <div class="section-label sl-setup"><h2>Run setup</h2><span>models and experiment aids for <b style="color:var(--text-2)">pure ornith 2h bench</b></span></div>
    <div class="setup">{models()}{experiment(cols=2, collapse_phone=(1, 2, 3))}</div>
    {progress(chart=False)}
    {bench(['Notebook <span class="badge">16</span>', 'Events', 'Runs &amp; games', 'Prompts &amp; context'], cls="")}
  </div>
  <aside class="rail">{chat()}</aside>
</main>"""
    return page("Admin redesign: direction A", body, A_CSS)


# ---------------------------------------------------------------- Direction B: workspaces
B_CSS = """
.subnav{top:60px}
.stage{padding:0}
.stage img.frame{width:100%;aspect-ratio:160/144;image-rendering:pixelated;display:block}
main.b{max-width:1440px}
main.b.live{grid-template-columns:440px minmax(0,1fr) 360px;height:calc(100vh - 106px);padding:20px 24px;gap:20px;align-items:stretch;overflow:hidden}
main.b.live .col{display:flex;flex-direction:column;gap:20px;min-height:0}
main.b.live #turns{flex:1;min-height:0;overflow:hidden}
main.b.live .chat{height:100%}
.mini-stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1px;background:var(--line);border-top:1px solid var(--line);border-radius:0 0 var(--r-card) var(--r-card);overflow:hidden}
.mini-stats .stat{background:var(--surface);padding:9px 14px}
.mini-stats .stat .v{font-size:16px}
main.b.exp{grid-template-columns:400px minmax(0,1fr);padding:20px 24px}
.page-h{grid-column:1/-1;display:flex;align-items:baseline;gap:12px;margin-bottom:-4px}
.page-h h1{margin:0;font-size:20px;font-weight:650;letter-spacing:-.01em}
.page-h span{color:var(--muted);font-size:13px}
@media (max-width:760px){
  .subnav{display:none}
  main.b.live,main.b.exp{display:flex;flex-direction:column;align-items:stretch;height:auto;overflow:visible;padding:12px 12px 84px;gap:12px}
  main.b.live .col{display:contents}
  main.b.live .chat{display:none}
  .trail li{grid-template-columns:60px 34px auto minmax(0,1fr);gap:8px}
  .trail li .lat{display:none}
  .topbar .runchip{flex:1 1 auto}
  .xgroups{grid-template-columns:minmax(0,1fr) !important}
}
"""


def subnav(active):
    items = [("Live", ""), ("Notebook", '<span class="badge">16</span>'), ("Experiment", '<span class="badge violet">7 / 14</span>'),
             ("Runs", ""), ("Prompts", ""), ("Events", "")]
    links = "".join(f'<a href="#" class="{"on" if n == active else ""}">{n}{b}</a>' for n, b in items)
    return f'<nav class="subnav">{links}<span class="spacer"></span><span class="hint">Steer pimlo stays open on Live</span></nav>'


def tabbar(active):
    items = [("Live", "tv", ""), ("Steer", "chat", '<span class="dotn">1</span>'), ("Notebook", "book", ""),
             ("Experiment", "flask", ""), ("More", "menu", "")]
    return '<nav class="tabbar">' + "".join(
        f'<a href="#" class="{"on" if n == active else ""}">{ic(i)}{d}<span>{n}</span></a>' for n, i, d in items) + "</nav>"


def direction_b_live():
    stats = [("Turns", "1,857", "40 escalated"), ("Stuck", "110", "1 failure"), ("Milestones", "0 / 56", "3 areas")]
    s = "".join(f'<div class="stat"><div class="label">{a}</div><div class="v">{b}</div><div class="s">{c}</div></div>' for a, b, c in stats)
    feed_card = feed().replace('<div class="feedbar">', '<div class="feedbar">', 1)
    # progress mini under the feed: stats strip; the full Progress lives at the bottom of Live (scroll) on phone
    body = topbar() + subnav("Live") + f"""
<main id="main" class="b live">
  <div class="col">{feed_card}
    <section class="card" id="pmini"><div class="card-h"><h2>Progress</h2><span class="meta">Pallet Town (18, 11) · 0/8 badges</span><div class="spacer"></div><a class="link" href="#">Details {ic('right',11)}</a></div><div class="mini-stats">{s}</div></section>
  </div>
  <div class="col">{turns()}</div>
  <div class="col">{chat()}</div>
</main>{tabbar("Live")}"""
    return page("Admin redesign: direction B, Live", body, B_CSS)


def direction_b_experiment():
    body = topbar() + subnav("Experiment") + f"""
<main id="main" class="b exp">
  <div class="page-h"><h1>Experiment</h1><span>Models and aids for <b style="color:var(--text-2)">pure ornith 2h bench</b>. Every change applies from the next turn.</span></div>
  <div style="display:grid;gap:20px;align-content:start">{models()}</div>
  {experiment(cols=2)}
</main>{tabbar("Experiment")}"""
    return page("Admin redesign: direction B, Experiment", body, B_CSS)


if __name__ == "__main__":
    (HERE / "a.html").write_text(direction_a())
    (HERE / "b-live.html").write_text(direction_b_live())
    (HERE / "b-experiment.html").write_text(direction_b_experiment())
    print("wrote a.html b-live.html b-experiment.html")
