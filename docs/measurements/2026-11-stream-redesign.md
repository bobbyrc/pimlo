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

## Round 3: research (owner: look at other AI game streams first)

Surveyed 2026-11-10 from articles, developer write-ups and published screenshots. No stream was
recorded; images are linked, not copied.

### Streams × elements

| Stream | Reasoning | Actions / tools | Memory / notes | Goals | Map | Progress | Counters | Persona / chat | Layout |
|---|---|---|---|---|---|---|---|---|---|
| Claude Plays Pokémon (Anthropic, 2025–) | raw scrolling thinking text, left | tool calls inline ("Using tool: navigator"), last presses as round icons, top | not shown | not shown | no | team cards along the bottom | action count | none | text ~40%, game ~35%, team strip |
| Gemini Plays Pokémon (independent, Joel Zhang) | "Log" panel, prose + syntax-highlighted tool-call blocks | tool-call block with params; pathfinding path drawn | notepad diffs (later) | primary / secondary / tertiary panel | fog-of-war map that fills in, live position | stats row: hours, money, badge icons, dex, balls | actions, tokens, "GG: T-6" next-critique and "Summary: T-124" countdowns | "GEM SAYS" avatar speech bubble talking to chat | dashboard, game ~35% |
| GPT Plays Pokémon (independent, Clad3815; o3, GPT-5) | numbered reasoning blocks, left | key presses as keycaps, "Executing" | memory tab | numbered objectives + "Others" | area minimap with coordinates | badge track along the top with "8h 41min ago" per badge | runtime, steps, token bar (input / cached / output / reasoning), next-criticism and next-summary countdowns | avatar speech bubble, one casual line | dashboard, game ~36% |
| Twitch Plays Pokémon (2014) | none (crowd) | scrolling input log, name + button | none | none | none | none | anarchy / democracy meter | the crowd itself; lore and memes | game + input log |
| Neuro-sama (AI VTuber) | spoken, not shown | — | — | — | — | — | — | avatar, voice, chat replies are the show | avatar over game |
| AI Village (AI Digest) | agent messages | each agent's computer screen | persistent memory | a goal per season | — | public timeline of goals | — | group chat between agents | multi-view + log site |

### References

1. GPT Plays Pokémon (o3) full layout: https://i.gzn.jp/img/2025/05/28/openai-o3-pokemon/01.png
   (article: https://gigazine.net/gsc_news/en/20250528-openai-o3-pokemon)
2. Claude Plays Pokémon layout: https://i.gzn.jp/img/2025/02/26/anthropic-claude-play-pokemon/01.png
   (article: https://gigazine.net/gsc_news/en/20250226-anthropic-claude-play-pokemon)
3. Gemini Plays Pokémon, old vs new UI: https://i.imgur.com/2TK9hKy.png, and the developer's history
   of each overlay change: https://blog.jcz.dev/the-making-of-gemini-plays-pokemon
4. o3 viewer feedback thread: https://community.openai.com/t/livestream-o3-plays-pokemon/1270979
5. Watching Claude get stuck, and why people keep watching:
   https://www.greaterwrong.com/posts/HyD3khBjnBhvsp8Gb/so-how-well-is-claude-playing-pokemon,
   https://www.engadget.com/ai/claude-isnt-a-great-pokemon-player-and-thats-okay-151522448.html
6. Twitch Plays Pokémon mechanics and overlay: https://en.wikipedia.org/wiki/Twitch_Plays_Pok%C3%A9mon

### What viewers and press said

- Rooting for a struggling agent is the hook: "you just want to root for the little guy" (Reddit,
  quoted by TechRadar); "irrepressible good humor is charming", "it feels so close sometimes"
  (LessWrong). Being stuck for a day in one cave was news, not a failure of the show.
- Pace is the top complaint: "Veeery slow" (DEV), "this actually hurts to watch" (OpenAI forum).
- After viewer feedback the o3 team changed the UI "to make steps and progress clearer". Viewers asked
  for cumulative token use and for a narrator that sums up every few minutes.
- Gemini's community kept its own progress logs and coined memes ("Kalm Panik"), and the developer
  added persona, goals and map panels one at a time in response.
- A broken counter costs trust: Gemini's step counter missed the first 48 h and was never fixed,
  and comparison posts still mention it.

### Patterns that work

- **A progress track always on screen** with the time each step was reached (GPT's badge track,
  Gemini's stats row). It answers "how far along is it?" at a glance.
- **One short line in the agent's voice** next to, or instead of, the raw reasoning (Gemini's and
  GPT's avatar speech bubbles). The raw text is there for the dedicated; the bubble is for everyone.
- **Goals as a short list**, current plus the ones before it.
- **A map that fills in** as the agent explores: visible discovery.
- **Actions as chips** (keycaps, tool-call blocks), separate from prose.
- **A few big counters** (time, steps).

### Patterns to avoid

- A wall of raw scrolling reasoning as the main panel (early Claude): unreadable at a glance, worse on
  a phone.
- A game picture squeezed to about a third of the screen by dashboard panels.
- Counters that are wrong or reset silently.
- Game-specific panels (team, badges, items) baked into the overlay: they work for one game only.
  pimlo shows the game plug-in's facts as plain label/value pairs instead.
- Cost and token meters as headline numbers: they fit hosted models; pimlo runs local models.

### Gaps pimlo can fill

- **It learns with no game knowledge.** Every stream above feeds the model RAM-derived facts, maps or
  navigators. pimlo can show what it has worked out by itself, and what it has had to unlearn:
  notebook entries with votes, and entries voted out. Nobody shows belief revision.
- **Help from the owner is out in the open.** Developer interventions elsewhere were debated after the
  fact; pimlo's operator toast shows every message and pimlo's reply as it happens.
- **Honest struggle as a first-class number.** Stuck trips and bigger-model calls on screen, not just
  in chat memes.
- **A game-agnostic journey** built from its own screen memory instead of a game map.
- **Small local models.** Which model is thinking, and when it calls the bigger one.

## Round 3 mockups

Both keep B's frame (6× game, big type, 30 s lower-third toast, one at a time with "+N waiting").
Same live data as round 2; the thought, keys and expectation are a real turn from the run.

| | normal | operator toast |
|---|---|---|
| R1: Field notes | `2026-11-stream-redesign/R1-main.png` | `R1-toast.png` |
| R2: Scoreboard | `2026-11-stream-redesign/R2-main.png` | `R2-toast.png` |

Phone comparison (today, R1, R2 at 640 px): `2026-11-stream-redesign/phone-compare-3.png`.

- **R1 "Field notes".** Panel: name, tagline and status; a row of five run counters (play time, turns,
  screens found, stuck, bigger-model calls); pimlo's thought as a **speech bubble** from its mark, with
  the model and seconds thinking; the keys pressed as chips with what it expects; **Goals**, the
  current goal with its age and the two before it with their turn counts; **What it figured out**, the
  two newest notebook entries with votes and the latest one voted out, struck through. Under the game:
  the **Journey** strip. The toast covers the journey strip.
- **R2 "Scoreboard".** A full-width band at the bottom: **Milestones** as a track of the game
  plug-in's milestones (0 of 56 so far, "none yet after 2 h 12 min"), the five counters and the game's
  own facts as label/value pairs. Panel: goals (current and previous), the speech bubble, keys, the
  journey strip and the latest note on one line. The toast covers the scoreboard, full width.

Recommendation: **R1.** It takes the patterns that work (big counters, a speech bubble, a short goal
list, a filling-in journey) and spends the rest on what only pimlo has: what it figured out by itself
and what it had to unlearn. R2's milestone track is the strongest borrowed idea, but for now it reads
"0 of 56" for hours. It earns its place once milestones start landing, and it can join R1's band then.

Round 2 and 3 mockups were built from the round-1 helpers with the run's notebook, progress.json,
goal topics from `turn` events and first-seen screens from the history archive.

## Phase 2: implementation (R1 "Field notes", chosen by the owner)

Implemented in `src/pimlo/overlay.py` and `src/pimlo/journey.py`; `streamer.py` passes the bus frame to
`EventFollower.poll`. Plan with the exact geometry: `docs/superpowers/plans/2026-11-10-stream-redesign-2.md`.

Side by side, mockup left, a local streamer run on a copy of the live run dir right (real events, notebook,
progress and screens; a real game frame on the frame bus; operator messages injected; file output, never Twitch):
`2026-11-stream-redesign/phase2-main-side-by-side.png`, `phase2-toast-side-by-side.png`. Full frames:
`phase2-after-main.png`, `phase2-after-toast.png`. Phone (today, mockup, implementation at 640 px):
`phase2-phone-compare.png`. The copied run was paused, so the pill says PAUSED and the bubble shows the last
thought; the toast run showed "reading it…" with "+1 waiting", then pimlo's reply (timer reset), then the second
message after the first ended, then the journey strip again.

Differences from the mockup: PIL wraps at spaces only ("T-pellets" moves whole to the next line where the browser
broke after "T-"); the toast's countdown bar shrinks over its 30 s; the run name and the game's own fact items
(location, badges, …) are no longer drawn: R1 has no place for them.

### Frame cost (hyperion, M1 Max; apple is an M4, faster per core)

`uv run python docs/measurements/stream_frame_bench.py RUN_DIR --seconds 60` on a copy of
`pure-ornith-2h-bench-20261110-201030` (after: with 53 journey thumbnails). 30 fps budget: 33.3 ms per frame.

| | before (main) | after |
|---|---|---|
| render_layer, warm (once a second while a turn is in flight) | 44.5 ms | 36.0 ms |
| render_layer, a new turn (new thought and expectation to wrap) | — | 50.9 ms |
| render_layer, cold (first render after start) | 62 ms | 101 ms |
| compose + animate + tobytes, per frame (mean / p99) | 1.35 / 1.73 ms | 1.07 / 1.25 ms |
| per-frame average at 30 fps (compose + render / 30) | 2.84 ms | 2.27 ms |
| end to end, 60 s file run (streamer's avg_frame_ms; frames) | 5.6 ms; 1800/1800 | 6.0 ms; 1800/1800 |
| "fell behind" lines | 0 | 0 |

Margin: the average frame uses about 18% of the budget (6.0 of 33.3 ms end to end). A render frame takes
37–51 ms, over one frame's budget, as before (44–62 ms); the loop catches up on the next frames (no sleep
after an overrun), and ffmpeg stamps frames by count, so the stream stays smooth and A/V stays locked. Keeping
a journey thumbnail costs up to 8.7 ms, once per new screen. The text layout is memoised (`_wrap_cached`,
`_fit_cached`, `_fit_long_cached`): without it a render took 89 ms.
