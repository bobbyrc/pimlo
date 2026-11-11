# Stream overlay redesign 2: problems and two directions (2026-11-10)

The owner asked for better visualizations on the stream and for operator messages to become toasts that
stay about 30 s. This is phase 1: the problems with the current overlay and two design directions as
mockups. No product code has changed yet.

Mockups (1920×1080, rendered headless from HTML with the vendored fonts, a live frame from apple and
the last 150 turns of the live run `pure-ornith-2h-bench-20261110-201030`):

| | normal | operator toast |
|---|---|---|
| A: Turn tape | `2026-11-stream-redesign/A-main.png` | `2026-11-stream-redesign/A-toast.png` |
| B: Big type + timeline band | `2026-11-stream-redesign/B-main.png` | `2026-11-stream-redesign/B-toast.png` |

Before: `2026-11-stream-redesign/before-live.jpg` (live, 22:00) and `before-chat.png` (operator chat today).
Phone-size comparison (today, A, B, each scaled to 640 px wide): `2026-11-stream-redesign/phone-compare.png`.

Rerun: `python3 docs/measurements/stream_mockups.py OUT`, then for each `OUT/*.html`:
`"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --hide-scrollbars
--allow-file-access-from-files --window-size=1920,1080 --screenshot=OUT/NAME.png file://OUT/NAME.html`.

## What is wrong today

1. **The struggle is invisible.** The panel shows one turn. In the live run's last 150 turns pimlo
   tripped the stuck flag 8 times and called the bigger model 3 times, yet the live frame's pill read
   PLAYING: it says Stuck only for 60 s after a trip. Over 2 h the run had 109 stuck trips
   and 40 escalations, and none of that is on screen.
2. **A goal has no age.** "Determine movement controls…" had been the goal for 178 turns; it looks the
   same as a goal set a turn ago.
3. **Operator chat takes over the mind section for 90 s** (`CHAT_SHOW_S`). Pimlo's thought, keys and
   expectation disappear while the exchange shows. The section header still says "Last turn" above the
   chat. A second message replaces the first at once, so two quick messages show only the last.
4. **Two headings fight.** "THINKING · ornith… · 5.2 s" sits above "LAST THOUGHT 4 s ago". A viewer
   reads "thinking" and sees an old thought; the 5.2 s next to the model is the previous turn's time,
   not the current one.
5. **Text is cut where it matters.** The thought stops at 4 lines, Expects at 2, and "Noted" prints raw
   notebook operations in monospace ("edit b20: C0D6 and C0D7 both increase…"), which means nothing to
   a viewer.
6. **The progress section breaks when the game supplies many facts.** Items are limited to two lines,
   so Turns, Presses, Trainers and Play clock were dropped silently in the live frame. "No milestones
   yet" leaves an empty band; a 44 px clock sits beside 22 px items.
7. **Phone width.** On a phone in landscape (about 640 px wide, a scale of 1/3) the panel's body text
   is 7–9 px tall; only the clock and the goal stay readable (`phone-compare.png`, top).
8. **Inconsistent labels.** Tracked capitals ("GOAL"), sentence-case row labels ("Pressed"), and mono
   meta text all act as labels.

## Direction A: Turn tape (keeps the 7× game)

- Goal with its age: "held 178 turns · 12 min".
- **Last 60 turns tape** (about 4 minutes): one bar per turn. Tall teal = a screen never seen before;
  medium grey = a seen screen; a stub = nothing changed. Amber ▲ = stuck trip, violet ◆ = the bigger
  model took the turn. Height and colour both carry the outcome, so it reads without colour too. A
  legend sits under it; a summary ("4 new screens · 4 stuck") sits above.
- One "Thinking 3 s" heading with the model and the last turn's time on the same line.
- Stat tiles: play time, turns, screens found, stuck (all-time); then the latest milestone and the
  game's facts.
- **Toasts:** a stack anchored to the bottom of the panel, drawn over the stats. The newest is at the
  bottom with the full message and reply; older ones shrink to one line each; at most 2 show, then
  "+N". A violet bar along each toast's bottom shrinks over its 30 s. A fade above the stack keeps
  the cut thought from looking broken.

## Direction B: Big type + timeline band (game at 6×)

- Game at 6× (960×864, 14% smaller each way). That pays for a wider panel (808 px of text, from 640)
  and a full-width band along the bottom.
- Larger type: goal 38 px, thought 32 px with no cut at normal lengths, Expects in full. At phone width
  the thought stays readable (`phone-compare.png`, bottom).
- **Last 150 turns band** (about 10 minutes): one bar per turn. **Bar height = how long pimlo thought**,
  colour = what the turn did (same three colours as A), stuck and bigger-model marks under the bars.
  Slow escalated turns stand out as tall bars. Play time and totals at the right end.
- **Toast = lower third:** the operator message and pimlo's reply replace the band for 30 s, with the
  shrinking bar. One exchange at a time; later messages queue ("+1 waiting") and each gets its own
  30 s. The thought and goal are never covered.

## Recommendation: B

The toast never hides what pimlo is thinking, the text survives a phone screen, and the 10-minute
band shows the struggle (long stretches of grey, stuck marks, slow turns) better than 60 turns. The
cost is a smaller game picture (6× instead of 7×), still the largest thing on screen.

## Shared notes for phase 2

- Every value comes from run data already on disk: `turn_start` (`screen_new`, `screen_changed`,
  `escalated`), `stuck`, `turn` (`latency_s`, `goal`), `progress.json` (`totals.stuck`, `turns`,
  `wall_s`), the count of entries in `screens.json` for "screens found". No game words in code.
- Toast time is one constant (`TOAST_S = 30`), counted from the toast's last update (the reply resets
  it). Toasts are drawn over fixed regions and never move other content.
- Compose budget: `render_layer` runs about once a second (49 ms on hyperion in PR #13); the tape adds
  at most 150 rectangles. The shrinking toast bar is a per-frame numpy slice in `animate`. Measured
  before and after at 30 fps on apple in phase 2.

## Round 2 (owner: keep B's frame, replace the turn graph with panels viewers find interesting)

The owner kept B's frame: the game at 6×, the bigger type, the goal with its age, and the lower-third
toast (30 s, one at a time, "+N waiting"). The 150-turn graph is dropped. Two mockups fill the space
with run data only (the notebook, `screens.json`-style first-seen screens, goal history), from the
live run at about turn 2,090:

| | normal | operator toast |
|---|---|---|
| C1: What it's learning | `2026-11-stream-redesign/C1-main.png` | `C1-toast.png` |
| C2: Story so far | `2026-11-stream-redesign/C2-main.png` | `C2-toast.png` |

Phone comparison (today, C1, C2 at 640 px): `2026-11-stream-redesign/phone-compare-2.png`.

- **C1 "What it's learning".** The right panel runs the full height. Under the thought: **What it
  believes**, the 3 newest notebook entries with their kind (belief, lesson, place), the text and
  votes as dots; the newest is highlighted, and the latest entry that left the notebook is shown
  struck through with how it left ("voted out"). Under the game: **Journey**, the number of screens
  found and 7 first-seen screens spread over the whole run, the newest with a teal edge. The toast
  replaces the journey strip.
- **C2 "Story so far".** A full-width band along the bottom: the last 4 goals with how many turns
  each held, the current one in teal, over a thin bar of all 19 goals in proportion. In the panel: a
  controller drawn from the platform's button list (directions as a cross, the rest as caps), lit for
  the turn's presses, and a **World found** strip of 7 first-seen screens. The toast replaces the
  story band, full width.

Recommendation: **C1.** The notebook is what is unique about pimlo: viewers watch it form beliefs
(often wrong: "the central dark blob is an enemy, NOT me") and vote them out, which is the learning
and the struggle together. The story band in C2 is the strongest runner-up; it can replace C1's
journey strip under the game if the owner prefers it.

Phase 2 notes for these panels:
- The journey and world strips need frames of first-seen screens. The bot records only fingerprints,
  so the streamer would keep a thumbnail when a `turn_start` says `screen_new` (it holds the frame),
  in memory and in a small folder in the run dir so a restart keeps them. That needs a small change
  to `streamer.py` (pass the frame to the layer renderer). Selection: drop near-blank screens (at
  most 4 fingerprint bits set, the rule `screens.nearest` uses), keep a screen at least 20 bits from
  every kept one, show 7 spread evenly with the newest last. The mockup's 244 first-seen screens gave
  53 such screens.
- Goal history (C2) comes from `turn` events; after a restart the follower re-reads only the current
  events file, so the story would start from that file unless the archived segments are read too.
- Every word shown is the bot's own text or a neutral label; no game words in product code.

Rerun: `docs/measurements/stream_mockups.py` builds round 1. Round 2 was built from the same helpers
with the notebook, first-seen screens (from the history archive's per-turn frames, fingerprinted with
`pimlo.screens`) and goal topics (`turn` events merged with the notebook's topic test).
