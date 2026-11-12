# Thought and keys versus the game picture on stream (2026-11-12)

The owner, 2026-11-12: "It could just be my own human perception, but the thoughts from pimlo and the button
inputs still don't seem to line up with what we're seeing on screen." (third report, after 2026-11-09's "1 or 2
actions behind"; see [2026-11-thought-lag.md](2026-11-thought-lag.md) and [2026-11-av-sync.md](2026-11-av-sync.md).)

**It is not perception.** On the live run `qwen3-8-flash-next-20261112-120814` (Pokémon Red, slow model
`bt0/qwen3.8-flash-next`) presses run in the picture for about 27% of stream time, and during only a seventh
of that (4% of all time) does the side panel show those presses. For the other 23% the game runs the *next*
turn's presses under the previous turn's thought and keys, with a "THINKING n s" label. The remaining ~70%
of the time no press runs and the panel shows a turn whose presses have all finished. About half of all turns
(49% exact, 53% live) have their keys appear only after every one of those presses has run.

## Summary

Shares are of composed stream frames (30 per second). "Exact" comes from a local replay that played the live
window's own 73 replies, with their recorded timing, through the real bot, emulator and streamer and logged
every frame. "Live" is reconstructed from apple's logs for the same nine minutes (76 turns) and checked against
260 real `stream.jpg` frames. The two agree within 2 points.

| What the viewer sees | Exact (replay, 73 turns) | Live estimate (76 turns) |
|---|---|---|
| **match**: the panel's keys are the ones running in the picture | **3.9%** | 3.6% |
| **behind**: the next turn's presses run under the previous thought and keys (always under "THINKING") | **23.5%** | 24.3% |
| **done, thinking**: nothing running; "THINKING n s" over a thought whose presses are finished | **63.8%** | 62.4% |
| **done, idle**: nothing running; that thought with no label | 7.6% | 9.6% |
| none yet (start of the window) | 1.2% | – |
| Panel one turn behind the latest presses the picture has shown | 29% of the time (level the rest, never 2) | 30% |
| Keys appear after the turn's first press, p10 / p50 / p90 | 1.4 / **2.0** / 2.8 s | 1.4 / 1.9 / 2.7 s |
| Turns whose keys appear after **all** their presses ran (compared by game frame) | **49%** (36 of 73) | 53% |
| Turns that started presses before the reply finished ("early presses") | 100% | 100% (from the reply-streaming estimate) |
| A turn's presses still running when the next thought appears | 0% | 0% |
| "THINKING" label on screen | 88% of the time | – |
| Turns whose thought never appears without "THINKING" (the next turn had already started) | 20 of 73 | – |
| Screenshot age when its thought appears, p10 / p50 / p90 | 4.9 / **6.3** / 7.8 s | 5.0 / 6.2 / 7.8 s |
| Overlay poll delay (turn event → panel), p10 / p50 / p90 | 0.14 / 0.33 / 0.55 s | (0.25 assumed) |
| Presses per turn, p10 / p50 / p90 (seconds of presses) | 8 / 10 / 12 (1.6 / 2.0 / 2.4 s) | – |

Causes ranked by share of stream time where the panel does not describe the presses running in the picture:

1. **The old thought stays up while the model thinks (64%).** The game sits still on the result of the last
   presses, while the panel keeps the thought that chose them, written about the screen *before* they ran,
   under a THINKING label. The wait is inherent: the model needs ~6 s per screenshot. The labelling is a
   presentation choice: THINKING sits over a finished, older thought.
2. **Early presses run before their thought and keys are published (23.5%).** This is a bug in event handling.
   The bot starts a turn's presses as soon as the streamed reply contains the presses array. The thought
   comes first in the reply, so it is complete by then too. But the overlay learns about the turn only from
   the `turn` event when the reply ends, a median 2.0 s after the first press. Meanwhile the picture shows
   UP, UP, UP… and the panel shows the previous turn's keys.
3. **Thought without a label, nothing running (7.6%):** from the reply's end to the next screenshot (the 0.5 s
   settle, or longer while the last presses finish).
4. **Poll delay (0.1–0.55 s per turn, inside 2 and 3):** the streamer re-reads events every 0.5 s.

The stream's own delay adds nothing *between* panel and picture: both are drawn into one frame before encoding,
so encoder and Twitch latency delay them together. Twitch latency itself was not measured (no channel name in the
repository). Audio: apple's `streamer.log` shows `audio_dropped=0` at every 10-minute stats line of the run
(12:08–12:38). Dropped chunks were the cause of the 6.4 s offset on 2026-11-09, so none of that has recurred.
The offset itself was not re-measured.

## One mismatch, frame by frame

![Six composed frames of turn 62](2026-11-thought-sync-strip.jpg)

These are real composed frames from a replay's FLV: turn 62 of the live window, 8 presses, model reply 5.8 s;
times are from its screenshot. (a) Thinking; the panel shows turn 61 (`RIGHT x8`). (b, c) +4.1 s and +4.6 s:
turn 62's UP presses are running and the player walks up, but the panel still shows turn 61's thought and
`RIGHT x8` under "THINKING 4 s". (d) +5.6 s: all eight presses ran by +5.45 s; the panel is unchanged.
(e) Turn 62's thought and UP keys appear at +6.7 s, 1.2 s after the last of them ran, already under
"THINKING 0 s" because turn 63 started the moment the reply ended. The frame shown is +7.4 s, after the text
animation. (f) +10.4 s: turn 63's presses are running under turn 62's thought and keys. The same cycle repeats
every turn.

The strip comes from the first replay, whose replies ran ~0.4 s long (see Method). The order of events is the
same in the corrected replay, whose game picture had drifted indoors while the replayed thoughts still describe
the live screens outdoors.

Two smaller things show in the strip. The TURNS counter reads 61 while turn 62's thought is up: it comes from
`progress.json`, which is re-read every 2 s. And "THINKING 0 s" is shown one second into a turn, because the
label is re-rendered at most once a second.

## Per-turn timeline (exact, excerpt)

Times are seconds from turn 58's screenshot; frames are emulator frame numbers. The full table (73 turns) is
`frames.csv` from step 4 below; the live table (76 turns) is from step 2.

| Turn | Screenshot s (frame) | Reply ends s | Presses | First press s (frame) | Last press ends s (frame) | Panel shows it from s (picture frame) | until s | Keys late s | After all presses |
|---|---|---|---|---|---|---|---|---|---|
| 58 | 0.00 (23678) | 5.74 | 10 | 3.98 (23916) | 5.99 (24036) | 6.09 (24038) | 14.40 | 2.1 | yes |
| 59 | 6.51 (24066) | 13.94 | 12 | 10.95 (24332) | 13.36 (24476) | 14.48 (24540) | 21.56 | 3.5 | yes |
| 60 | 13.94 (24510) | 21.47 | 12 | 18.31 (24772) | 20.72 (24916) | 21.72 (24972) | 26.27 | 3.4 | yes |
| 61 | 21.49 (24961) | 26.23 | 1 repeat | 23.79 (25099) | 25.39 (25195) | 26.39 (25250) | 32.47 | 2.6 | yes |
| 62 | 26.24 (25245) | 32.09 | 8 | 29.91 (25464) | 31.51 (25560) | 32.56 (25619) | 39.84 | 2.7 | yes |
| 63 | 32.09 (25595) | 39.43 | 8 | 35.83 (25818) | 37.43 (25914) | 39.92 (26059) | 45.60 | 4.1 | yes |
| 64 | 39.43 (26033) | 45.52 | 8 | 43.14 (26255) | 44.75 (26351) | 45.69 (26403) | 53.37 | 2.5 | yes |
| 65 | 45.52 (26397) | 53.10 | 9 | 50.23 (26678) | 52.03 (26786) | 53.46 (26867) | 60.20 | 3.2 | yes |

For turns 59–64 the next screenshot came within 0.02 s of the reply's end: the presses and their 0.5 s settle
had all run while the reply was still streaming.

## Answers to the questions

- **Share of on-screen time the panel describes presses that are not the ones executing:** about 95%. That is
  23.5% contradicting presses that are running, plus ~71% where nothing runs and the panel shows a turn whose
  presses have finished. Of the time presses actually run (27%), the panel shows them for 14%.
- **Turns behind or ahead:** never ahead. One turn behind the latest presses the picture has shown, 29% of
  the time; never two.
- **Does a turn with many presses or repeats keep executing while the next thought is shown?** No: 0 of 73
  turns. The next screenshot waits for the presses plus the 0.5 s settle, so the next thought cannot come
  earlier. The reverse happens: a whole sequence of 8–12 presses (about 2 s) runs under the previous turn's
  thought. Repeats were rare in this window (1 of 677 presses).
- **Do early presses make the keys appear after they've already happened?** Yes. In every turn the presses
  started before the reply ended. Keys appear a median 2.0 s after the first press, and in 49% of turns after
  the last one (of 67 turns with 8+ presses, 45%; the 6 shorter turns, all).
- **Does "THINKING" show an old thought next to new game action?** Yes: for 23.5% of stream time (the whole
  "behind" stretch). THINKING is on screen 88% of the time overall.
- **Stream delay:** no dropped audio; encoder and Twitch delay apply to panel and picture together.

## Compared with 2026-11-09

| | 2026-11-09 (thought-lag, av-sync) | 2026-11-12 | Verdict |
|---|---|---|---|
| A/V offset | +6.4 s from dropped audio; fixed (`-shortest` removed) | 0 dropped chunks | fixed, holds |
| Next screenshot taken before the press shows | fixed with the 0.5 s settle | 0 turns whose presses run into the next thought | fixed, holds |
| Overlay poll | 0.5 s | median delay 0.33 s | unchanged, minor |
| Presses vs thought | presses started when the thought appeared: one ~0.2 s press, then the thought stayed up ~5.7 s over its result | presses start a median 2.0 s **before** thought and keys appear, and last ~2 s per turn | **regressed** with early presses: the one moment that used to match now runs under the previous thought |
| "Thinking" over a finished thought | noted; fix F5a proposed (THINKING only while a turn runs, label the thought's age) | THINKING up 88% of the time, over a thought whose presses are done | **never fixed** |
| Model latency | p50 5.0 s | p50 5.8 s; a thought appears 6.3 s after its screenshot | inherent; longer now |

What is inherent: the model always reasons about a screenshot that is about 6 s old by the time its thought
can be shown, and the game waits while it thinks. If the thought were shown at press start rather than at the
reply's end, it would be about 4.1 s old (the median from screenshot to first press in the replay).

## Fix list

**(a) Bugs in timing or event handling**

| Fix | Expected effect (projected from the timeline above, not yet measured) | Files |
|---|---|---|
| A1. Log an event when early presses start, carrying the thought and buttons already parsed (the thought precedes the presses in the reply), and switch the panel on it | The 23.5% "behind" becomes "match"; keys appear one poll after the first press, not a median 2.0 s; no turn shows its keys after they ran | `bot.py` (`_start_early_presses`), `slow_brain.py` (`_PressWatcher` hands over the thought), `overlay.py` `EventFollower` and tests, the events table in AGENTS.md |
| A2. Poll events more often than every 0.5 s (one `stat` per poll) | Removes the 0.1–0.55 s delay | `streamer.py` `POLL_EVERY_S`, test |
| A3. TURNS counter from the turn events, not the 2 s `progress.json` re-read | The counter agrees with the thought shown | `overlay.py` |
| A4. Re-render the THINKING seconds on every poll | The label no longer reads "0 s" one second in | `streamer.py` render throttle |

**(b) Presentation choices (owner-approved mockups needed before any change)**

- When to switch the bubble: at press start (needs A1) or at the reply's end; and what the bubble holds while
  the model thinks (the old thought labelled as the last decision, or a thinking state without it).
- Highlight the press being executed right now in the key chips (the overlay would need per-press timing).
- Label the thought's age or the screen it is about (e.g. "about the screen 6 s ago", or a small thumbnail of
  that screenshot).
- Separate "thinking now" from "last decision", so THINKING never sits over a finished thought.

## Method and commands

**Live, read-only.** Nothing on apple was changed. One read-only ssh loop copied `stream.jpg` each time it
changed (every 2 s, 12:38:28–12:47:28); `events.jsonl`, the history archive and the snapshots were copied
afterwards.

**Live estimate.** The game loop's press log lives only in memory, so live press times are estimated. Presses
are taken to start when the streamed reply contains the presses array, assuming an even token rate after the
first token; that comes from each reply's character position, time to first token and latency. The estimate
was checked two ways:
- Against the next turn's start. When the reply ends first, that start is the last press end + 30 frames. In
  66 such turns the estimate is a median 0.14 s early, p10 0.41 s early. The other 10 turns' next screenshot
  came the instant the reply ended, and all are consistent with that.
- By OCR of the panel in 260 real stream frames. 251 of 259 read frames matched the predicted turn. 25 of
  those are ambiguous, because consecutive thoughts were near-identical (12 of 77 thoughts copy the previous
  one) and the tie goes to the predicted turn; unambiguously, 226 of 234 matched. Of the 8 mismatches, 4 are
  the window's first frames, and the others checked fall within 0.5 s of a turn event (the poll delay, which
  the estimate fixes at 0.25 s).

**Exact replay.** `thought_sync_replay.py` restores the live snapshot taken at 12:38:51, inside the sampled
window, and plays the 73 recorded replies from there. Each reply is streamed to its recorded time to first token
and length, through the real `SlowBrain` (so early presses fire as they do live), `Bot`, `GameLoop`, emulator
and `pimlo.streamer`, which writes a local FLV and never connects to Twitch. `thought_sync_streamer_wrap.py`
logs every emulator frame, press, frame-bus write and composed frame. The FLV's frame count equals the composed
rows (15,291). Each reply ends within a median 0.04 s of its recorded latency. Presses start within 11 ms (p90)
of the moment the streamed text contains them. After a few turns the replayed presses act on a different screen
than live did; that changes repeat lengths but not hold, wait or reply timing.

Two earlier replays stretched every reply by a median 0.46–0.61 s: relative sleeps added up while the reply
streamed. A defect review caught this, along with a "keys after all presses" metric that compared two clocks.
Both are fixed and the numbers above come from the corrected run. The strip is from the first run (see above).

```sh
SP=<scratch dir>; RUN=qwen3-8-flash-next-20261112-120814
# 1. live: stream.jpg every 2 s for 540 s, then events, history, snapshots (read-only on apple)
python3 docs/measurements/thought_sync_sample.py $SP/live2 540 $RUN
# 2. live estimate + OCR check of the panel in every stream.jpg (needs tesseract)
uv run python docs/measurements/thought_sync_live.py --events $SP/live2/events.jsonl \
  --history $SP/live2/history/turns-20261112-17.jsonl --jpg-dir $SP/live2 \
  --from 1794505108 --to 1794505648 --csv $SP/live2/turns_table.csv --json $SP/live2/summary.json
# 3. exact replay of the same window from the snapshot inside it (about 9 minutes, real time)
uv run python docs/measurements/thought_sync_replay.py --history $SP/live2/history/turns-20261112-17.jsonl \
  --snapshot $SP/live2/run/snapshot-1794505131.state --notebook $SP/live2/run/notebook.json \
  --from 1794505131 --count 200 --out $SP/replay3 --flv $SP/replay3.flv
# 4. exact timeline and shares (add --strip OUT.jpg --strip-turn J for a strip)
uv run python docs/measurements/thought_sync_frames.py $SP/replay3 --flv $SP/replay3.flv \
  --csv $SP/replay3/frames.csv --json $SP/replay3/frames.json
# self-checks
uv run python docs/measurements/thought_sync_live.py --selfcheck
uv run python docs/measurements/thought_sync_frames.py --selfcheck
```

The THINKING-label rows were computed from `composed.jsonl`: rows with `thinking_since` set, and, per turn,
rows that show its thought with no THINKING label.

## Fix results (A1–A4, 2026-11-12)

The bugs from list (a) were fixed on `bobbyrc/thought-sync-fixes`:
- **A1:** the bot logs `turn_early` (thought, buttons) when a turn's early presses start, and the overlay shows
  them at once. The later `turn` event is unchanged; when its thought is the same, the text does not wipe in a
  second time.
- **A2:** the streamer polls events every 0.1 s.
- **A3:** TURNS adds the turn events since `progress.json` was written.
- **A4:** the THINKING seconds re-render whenever they change.

Layout and wording are unchanged. The exact replay was rerun on the fixed code: same live window, snapshot and
73 replies (step 3 above with `--out $SP/replay4`, then step 4).

| | Before (replay3) | After (replay4) |
|---|---|---|
| **match**: the panel's keys are the ones running in the picture | 3.9% | **27.6%** |
| **behind**: next turn's presses under the previous thought and keys | 23.5% | **0.7%** |
| done, thinking (nothing running, THINKING over the last thought) | 63.8% | 65.1% |
| done, idle | 7.6% | 5.7% |
| Panel one turn behind the latest presses shown | 29% of the time | 0.7% |
| Keys appear after the turn's first press, p10 / p50 / p90 | 1.4 / 2.0 / 2.8 s | **0.06 / 0.10 / 0.16 s** |
| Turns whose keys appear after all their presses ran | 49% | **0%** |
| Screenshot age when its thought appears, p50 | 6.3 s | **4.2 s** |
| Panel shows the turn relative to its `turn` event, p50 | 0.33 s after | 1.6 s before |
| THINKING label on screen | 88% | 89% |

The rest is the presentation question in list (b): ~65% of the time the game is idle while the model thinks,
and the panel holds the last decision under a THINKING label.

**Frame budget.** CPU time of the streamer's poll-and-render path, replaying each run's events through the real
`EventFollower` and `render_layer` (`thought_sync_render_cost.py`):

| | Polls/s | Renders/s | Poll | Render | Poll + render CPU per stream frame |
|---|---|---|---|---|---|
| Before (0.5 s poll, THINKING re-render after ≥ 1 s) | 2 | 1.18 | 0.12 ms | 23.7 ms | 0.94 ms |
| After (0.1 s poll, re-render when the second changes) | 10 | 2.13 | 0.06 ms | 22.5 ms | 1.61 ms |

A frame that renders costs ~23 ms plus ~5–6 ms of compose, inside the 33 ms budget, as before; it just happens
about twice a second instead of once. Wall-clock frame times on hyperion were dominated by other work during the
rerun (load average 30–78). One "fell behind 2.1 s" during the full replay coincided with a concurrent test run;
a 25-turn rerun under higher load held 30.01 fps with none.

```sh
uv run python docs/measurements/thought_sync_render_cost.py $SP/replay3 0.5 old
uv run python docs/measurements/thought_sync_render_cost.py $SP/replay4 0.1 new
```

## Presentation mockups (list b, for the owner to pick)

**Problem.** With A1 the keys line up with the presses, but for most of the stream the game is idle while the
model thinks. That share has grown since `thinking` was turned on: replies now take a median 6 s and a p90 of
14 s (it was ~65% of the time before). All that time the panel shows a tiny "THINKING n s" above the *previous*
decision's thought and keys. Those describe presses that already ran, written about a screen two moves ago, so
a viewer reads them as what pimlo is thinking now.

The mockups are rendered through the real overlay code (`render_layer` + `compose`) with the live run's events,
notebook, progress, journey and screenshots. Only the thought bubble and key row are replaced, so the rest of
R1 is pixel-identical. Two real consecutive turns are shown. Turn P runs 12 presses (A, DOWN ×6, LEFT ×5), shown
at its 4th press. The next turn thinks for 15.4 s before UP ×6, shown 13 s in. Files are in
`2026-11-thought-sync-mockups/`, plus `phone-compare.png` (each frame at 640 px wide).

| | Thinking (13 s in) | Pressing (press 4 of 12) |
|---|---|---|
| Today (R1 + A1) | `today-thinking.png` | `today-pressing.png` |
| **A: Now / Last move** | `A-thinking.png` | `A-pressing.png` |
| **B: One honest bubble** | `B-thinking.png` | `B-pressing.png` |

- **A, Now / Last move.** Two fixed cards.
  - **NOW** is either THINKING (violet, a big timer, "Replies usually take 6–14 s · the game waits meanwhile",
    a bar against the usual time) or DOING NOW (the new thought and its keys as runs such as "DOWN ×6", the
    running press lit with one pip per press, "press 4 of 12").
  - **LAST MOVE** sits below: the screenshot the previous decision was based on, "decided 16 s ago", one line of
    its thought, and its keys greyed.
  - While thinking, the game picture gets a violet edge and a tag on it: "pimlo is looking at this screen · 13 s".
  - Strongest on a phone. Costs: the new thought gets 2 lines (R1: 4), the tag covers about 2 game pixels at
    the bottom edge, and the violet edge would have to yield to the amber STUCK edge.
- **B, One honest bubble.** R1's bubble, honest about its state.
  - While thinking, it turns violet and holds only "THINKING 13 s · usually 6–14 s · Choosing the next move for
    the screen on the left …". The old decision shrinks to one dated line, "Last move · decided 16 s ago", with
    a small screenshot; the key row reads "pressed … ✓ done".
  - On a decision it returns to R1's 4-line thought, headed "DECIDED · about this screen, 11 s ago" with that
    screenshot as a thumbnail, and the key row reads "pressing" with the running press lit.
  - The smallest change from R1, and the thought keeps its size. The thinking state is less prominent on a phone.

**What either needs beyond today's events** (all generic run data, no game knowledge):
- (1) The running press: `turn_early` would also carry each press's length in frames (hold + wait, and the
  limit for a repeat), so the overlay can time the presses from the event's time. That is a small change in
  `bot.py`, which the input-effects stream will be editing.
- (2) The screenshot a decision was based on: the overlay keeps the bus frame at each `turn_start`, as the
  journey already does for new screens.
- (3) "Usually 6–14 s": the median and p90 of recent `turn` latencies.

Rerun (needs a copy of the run dir and one history segment; `docs/measurements/thought_sync_mockups.py` names the
two turns):
```sh
uv run python docs/measurements/thought_sync_mockups.py <run copy> <history turns-*.jsonl> <out dir>
```

## Implementation (owner pick: B plus A's game-picture tag, 2026-11-12)

Built as mocked in `overlay.py` and `streamer.py`:
- **While a turn thinks:** B's violet bubble, plus A's tag "pimlo is looking at this screen · n s" on the game
  picture's lower edge and a violet edge round the picture. Amber STUCK and teal milestone edges keep priority.
- **Once it decides:** the 4-line thought, headed "DECIDED · about this screen, n s ago" with that screen.
- **Keys:** shown as runs ("DOWN ×6"). The running press is lit from `turn_early.frames`, a field the
  input-effects stream adds; without it no press is lit.
- **R1 bug fixed:** a long current goal no longer runs into its "now · N turns" tag.
- **Source data:** the screen is the first bus frame after each `turn_start`, and "usually a–b s" is the median
  and p90 of the last 50 turn latencies.
- **When the streamer re-renders:** whenever the THINKING second, the decision's age or the running press
  changes.

**Against the mockups.** The images come from a local streamer run on a copy of the live run: real streamer,
local FLV, never Twitch.
- How the run was fed: a feeder replays the mockups' window of live events in real time, adds `frames` to each
  `turn_early` from the archived replies, and writes each turn's screenshot to the frame bus. The picture is
  each turn's screen; presses are not animated.
- Mockup and implementation side by side: `2026-11-thought-sync-mockups/side-by-side-thinking.png` and
  `side-by-side-pressing.png`. Phone comparison (today, mockup, implementation at 640 px):
  `phone-compare-impl.png`.
- Differences:
  - "usually 12–23 s": the implementation uses the last 50 turns, the mockup the last 30 minutes.
  - The live window was stuck, so the edge is amber there. The violet edge shows when not stuck (covered by a
    test).
  - The pressing frame was caught 0.9 s after the decision arrived, mid text-reveal (1.5 s), as R1 always did.
  - Harness artifacts, not the overlay: TURNS reads high because event times are shifted to now, so every
    replayed turn counts as newer than `progress.json`; the play clock is grey because that file is old.

```sh
uv run python docs/measurements/thought_sync_bubble_run.py <run copy> <history turns-*.jsonl> \
  docs/measurements/2026-11-thought-sync-mockups <out dir>
```

**Frame budget (before = main at 745ed22, after = this change).** These are CPU times (`process_time`). The
machine was heavily loaded (load average 56–68), so wall-clock frame times were not usable. Both runs replay
the same 10 minutes of the live run (33 turns), with `frames` added, through the real `EventFollower`,
`render_layer`, `compose` and `animate`, each version re-rendering by its own rule:

| | Before | After |
|---|---|---|
| Panel renders per second | 1.24 | 2.17 |
| CPU per render | 32.1 ms | 31.2 ms |
| Compose + animate per frame | 1.11 ms | 1.60 ms (with the game tag) |
| Average CPU per stream frame | 2.45 ms | 3.87 ms |
| A frame that renders | 33.2 ms | 32.8 ms |

The average stays far inside the 33.3 ms budget. A frame that renders the panel sat at the budget before this
change too: a render took 32 ms on the loaded machine, against 23 ms in the earlier, quieter measurement. The
change makes renders about twice as frequent (the decision's age now ticks every second), not more expensive.
The streamer absorbs a single late frame with its catch-up, which is how R1 already ran. If apple's M4 ever
logs "fell behind", the next step is to render the panel off the frame loop.

```sh
PYTHONPATH=<checkout of the before commit>/src .venv/bin/python docs/measurements/thought_sync_render_cost.py <run copy> 0.1 <history>
uv run python docs/measurements/thought_sync_render_cost.py <run copy> 0.1 <history>
```
