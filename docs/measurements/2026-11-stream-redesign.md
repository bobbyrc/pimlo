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
