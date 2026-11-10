# Thought lag on stream (2026-11-09)

The owner, watching the stream after PR #16 (deployed 17:58): "pimlo's thoughts on stream are 1 or 2
actions behind. As in I saw it do a thing, do two more turns, and then on the next turn reference the
thing from 3 turns ago."

Three possible causes were separated:
- **(A) display lag:** the stream shows a thought later than the bot produced it;
- **(B) perception lag:** turn N's screenshot does not yet show what turn N-1's presses did;
- **(C) reasoning lag:** the screenshot is current, but the thought comes from the recent-turns
  history or the notebook instead of the screen.

## Summary

- **Mostly (C).** The model gets the current screen, but its thought restates its own recent
  thoughts and its notebook goal. In a 12-minute live sample (120 turns, 19:59–20:11), 106 thoughts
  said pimlo was in a dialogue, and 90 of those turns' screenshots had no text box. Since PR A
  (19:54), 39% of thoughts are near-copies of one of the previous six thoughts, and 59% say "still
  stuck" or "still in". The owner's exact pattern was caught at 20:01:13 (instance 1 below).
- **(A) has no pipeline lag, but there is an inherent one-turn offset.** The overlay shows the newest
  thought within its 0.5 s poll. But thought N is about the screen *before* turn N's presses, and
  those presses run within ~0.2 s of the thought appearing. For the ~5 s it stays up, the picture
  shows the screen *after* them. Every thought therefore reads one action behind the picture.
- **(B) is correct for 99.2% of turns.** Turn N's screenshot is taken after turn N-1's presses plus
  the 0.5 s settle. The exception is a turn started by the stuck flag: it starts as soon as the flag
  trips, without waiting for the previous turn's presses, so its screenshot predates them. That was
  9 of 1,120 turn starts since 17:58.
- The owner's "1–2 actions behind, then refers to 3 turns ago" is the inherent one-turn display
  offset plus the model echoing 2–5-turn-old history.

## Method

All data was copied read-only from apple, run `first-run-20261109-070832`. Nothing was restarted
or changed there.

```sh
# 1. live sample: every turn's turn.png + last_prompt.json (the model's exact input) and stream.jpg
#    (the composited stream frame, written every 2 s); copies events.jsonl at the end
docs/measurements/thought_lag_sample.sh <out dir> 720          # run 19:59-20:11

# 2. what started each turn, and whether the previous turn's presses had run first
python3 docs/measurements/thought_lag_triggers.py <out dir>/events.jsonl 1794265080   # since 17:58

# 3. near-copies of a recent thought (word Jaccard >= 0.6 with one of the previous 6), per window
python3 docs/measurements/thought_lag_copying.py <out dir>/events.jsonl 1794265080 1794272057
#    hourly windows 07:00-17:58: pass the hourly epochs first, e.g.
python3 docs/measurements/thought_lag_copying.py <out dir>/events.jsonl $(python3 -c "import datetime;print(' '.join(str(datetime.datetime(2026,11,9,h).timestamp()) for h in range(7,18)))") 1794265080 1794272057

# 4. display: OCR the side panel of every stream.jpg, match it to the newest turn events (needs tesseract)
uv run python docs/measurements/thought_lag_display.py <out dir>

# 5. pair each turn's screenshot with its thought (pairs.txt) and draw numbered contact sheets
uv run python docs/measurements/thought_lag_pairs.py <out dir>

# 6. thoughts that claim a dialogue while the screenshot has no text box
uv run python docs/measurements/thought_lag_stale.py <out dir>

# 7. thought length, one-sentence share and latency per window (the PR A comparison)
python3 docs/measurements/thought_lag_before_after.py <out dir>/events.jsonl 1794265080 1794272057
```

Epoch cut points: 1794265080 = 17:58 (PR #16 deploy); 1794272057 = 19:54:17 (restart with PR A).
Instance numbers (#n) below are the turn numbers in `pairs.txt`.

## (A) Display

**Code path.** The bot appends a `turn` event. The streamer polls `EventFollower` every 0.5 s
(`POLL_EVERY_S`), and the overlay draws the new thought. Its text wipes in over 1.5 s (`REVEAL_S`).
Twitch's delay applies to the whole composited frame, game and overlay together, so it adds no lag
between them.

**Measured.** 357 stream frames from 19:59 to 20:11 were checked; 356 matched a turn's thought.
- 324 showed the newest finished turn.
- 20 showed an older thought but were taken within 0.5 s of a new `turn` event, which is the
  poll interval.
- 12 matched an older thought among near-identical consecutive thoughts, which OCR cannot tell
  apart. For example, at 20:09:21 six consecutive thoughts begin "I am still (stuck) in dialogue;
  I need to move far left until separated by at least 4 tiles…".

**The one-turn offset.** Since 19:54 the median timeline is:
1. Turn N's event; thought N appears on stream within 0.5 s.
2. Turn N's presses run (median one press, ~0.2 s).
3. A 0.5 s settle.
4. Turn N+1 thinks for 5.0 s (median latency), then emits its event.

Thought N is on screen for ~5.7 s. For only the first ~0.2 s does the game picture match what the
thought describes; for the rest it shows the result of thought N's presses. The panel header reads
"Thinking" over this finished thought. Only escalated turns and failed turns label it "Previous thought".

## (B) Perception

**Code path.** `Bot._want_turn` starts a turn for five reasons:
- the press queue has been empty for `SETTLE_FRAMES` (30 frames, 0.5 s);
- the stuck flag;
- the 30 s timer;
- fast-loop hand-back;
- `turn_now` (an operator message, or the admin button).

Only the first waits for the presses to finish. The others start as soon as they fire. When one
fires while the previous turn's presses are still queued, the screenshot shows the screen before
them.
`bot.py` is unchanged since PR #16, whose trace (`av_sync_turn_trace.py`) verified the settle path.

**Measured, 1,120 turn starts 17:58–20:11** (`thought_lag_triggers.py`):

| Started by | Turns |
|---|---|
| queue empty + settle | 1,034 |
| previous turn sent no presses (nothing to wait for) | 77 |
| stuck flag, without waiting for the previous presses | 9 (0.8%; 3 of the 161 turn starts since 19:54) |
| timer, operator, hand-back | 0 (no operator messages since 10:12; the fast loop was never active; no turn took ≥ 30 s) |

The stuck flag trips when a press runs, so these turns started 0.003–0.018 s (7 cases) or
0.14 s (2 cases) after the previous turn's presses were queued, before or partway through them.

**Sample screens.** In the 120-turn sample, every turn whose previous presses moved the player
shows the move: #4 after RIGHT then DOWN, #5 after LEFT LEFT, #15 after UP.

**Not measured:** game animations longer than 30 frames, such as slow text printing.

## (C) Reasoning

**What the prompt carries besides the screen** (`last_prompt.json` of each sampled turn):
- The last six turns, each with its thought (up to 160 chars), presses, expectation and
  "screen changed after".
- The notebook goal. "Exit current dialogue by cycling through MENU OPTIONS until EXIT is visible,
  then select it." was set at 19:55. The prompt at 20:01:13 said it had "stayed the same for the
  last 44" turns, and it was unchanged through the whole sample, which had a text box on screen in
  only 16 of 120 turns.
- Lessons and beliefs written during that dialogue, such as "Movement alone does not break dialog;
  need significant horizontal separation…".
- The operator chat history, including pimlo's old replies that describe old screens ("Right now I
  see an outdoor town scene…", from 09:29).
- The operator instruction from 10:12, "You are not out of town yet", marked "keep following it
  until they say otherwise".

**How much the thought echoes that history** (`thought_lag_copying.py`):

| Window | Turns | Near-copy of one of the previous 6 thoughts | Says "still stuck/in" |
|---|---|---|---|
| 07:00–17:58, range of hourly windows | 4,907 | 17–41% | 0–4% |
| 17:58–19:54 | 958 | 38% | 7% |
| 19:54–20:11 (PR A) | 160 | 39% | 59% |

`thought_lag_stale.py` on the sample: 106 of 120 thoughts say pimlo is in a dialogue, while 16 of
120 screenshots have a text box. 90 thoughts claim a dialogue on a screen with no text box. The
check counts a mostly light bottom ~28% of the screen (rows 302–422 of 432) as a text box, so a
light floor there counts as one; this errs toward fewer stale claims.

### Instances

| # | Time | Screen the model got | Thought | Where it came from | Class |
|---|---|---|---|---|---|
| 1 | 20:01:13 (#19) | room, player beside a plant at the left wall, no text box | "moving UP changed direction but did not exit it" | UP was pressed 4 and 5 turns earlier (#14, #15); the three turns between pressed LEFT LEFT, A SELECT, LEFT LEFT. Both UP turns are in the recent-turns section of this prompt. | C, the owner's pattern |
| 2 | 20:00:25 (#12) | same room, unchanged since #8 | "moving LEFT increased horizontal separation (~5 tiles) but pressing A did not exit dialog" | A was pressed 2 turns earlier (#10). The LEFT LEFT in between hit the wall, and its history line says "screen changed after: no". | C |
| 3 | 20:08:43–20:09:27 (#95–#104) | ten identical screens, player pressed against the left wall | 9 of 10 thoughts are variants of "I am still stuck in dialogue; I need to move far left until separated by at least 4 tiles horizontally from Cramm…" (5 word for word) | Copied from the previous thought each turn, although every history line says "screen changed after: no" | C |
| 4 | 19:59–20:11 (#0–#119) | no text box in 104 of 120 screens | 90 thoughts claim a dialogue on a screen with no text box | The notebook goal and lessons from the 19:5x dialogue | C |
| 5 | 18:59:31, 19:18:18, 19:39:57, 19:41:42, 19:47:51, 19:49:35, 19:55:19, 20:03:24, 20:09:10 | screenshot taken before the previous turn's presses ran | (not sampled) | The stuck flag started the turn without the settle | B |

No instance of (A) was found beyond the inherent one-turn offset and the 0.5 s poll.

## Before and after PR A (one-sentence thought)

| | 17:58–19:54 | 19:54–20:11 |
|---|---|---|
| Finished turns | 958 | 160 |
| Median thought length | 224 chars | 156.5 chars |
| p90 thought length | 360 | 267 |
| One sentence | 21% | 82% |
| Near-copy of a recent thought | 38% | 39% |
| Says "still stuck/in" | 7% | 59% |
| Median model latency | 6.3 s | 5.0 s |

Shorter thoughts did not reduce copying. With only one sentence, the sentence is more often the
"still stuck" carry-over. Caveat: the whole post-PR-A window was one stuck stretch in the same
room, so this is confounded with game state.

## Inherent versus bug

- **Inherent:** the one-turn offset on stream, since a turn-based player always describes the
  screen it decided on, and ~5 s of thinking with a still picture.
- **Bug (small):** turns started by the stuck flag skip the settle, 0.8% of turns. The timer,
  hand-back and operator paths have the same gap but did not fire in this window.
- **Prompt design (ours to fix):** the model echoes its history. It is a 9B weakness, amplified by
  feeding the model six of its own thoughts, a stale goal and old screen descriptions from the chat.

## Proposed fixes

| Fix | Effect | Cost | Files |
|---|---|---|---|
| F1. Drop the previous thoughts from the recent-turns lines; keep pressed, expected, screen changed and notebook | Removes the text the model copies. Expect fewer near-copies and fewer dialogue claims on screens without one. Risk: less continuity, though "expected" and the notebook still carry intent. | small | `slow_brain.py` (`_turn_line`), `prompts.py` (`turn_line` spec and default), tests. apple has no prompt overrides, so nothing to migrate. |
| F2. Anchor the thought on the screen: "thought" becomes one short sentence on what this screen shows now, then what you will do; the recent-turns heading says those were earlier screens and the image is the screen now | The thought starts from the image, not the history | text only | `prompts.py` defaults (`turn_closing`, `turn_recent`) and tests; the owner can also try it today through the admin prompt editor, with no deploy |
| F3. Leave out pimlo's chat replies older than the latest operator message | Removes hours-old "Right now I see…" screen descriptions from every prompt | small | `slow_brain.py` (`build_prompt`), tests |
| F4. Every turn trigger (stuck, timer, `turn_now`, hand-back) waits for the settle unless the fast loop is active | Closes the 0.8% stale-screenshot case. An operator turn waits at most press length + 0.5 s. | ~3 lines + test | `bot.py` (`_want_turn`), `tests/test_bot.py` |
| F5. Make the offset legible on stream: (a) show "Thinking" only while a turn is in flight, and label the shown thought as the last decision with its age; or (b) also show a small thumbnail of the screen the thought was about | Viewers see which screen a thought refers to | (a) small; (b) moderate, since the overlay must keep `turn.png` from `turn_start` until the `turn` event | `overlay.py`, `tests/test_overlay.py` |

Recommended order: F1 and F2, which address the main cause; then F4, a tiny bug fix; then F5a.
F3 is optional. F1, F3 and F4 touch files that turn-speed holds until its PR B merges. F2 can go
first through `prompts.py` or the admin editor. To measure a fix, rerun steps 1, 3 and 6 for
12 minutes and compare the near-copy rate and the stale dialogue claims.

## After the fixes (PR #20, deployed 2026-11-09 21:30:10, service restarted 21:30:28)

PR #20 shipped F1, F2, F4 and F5a; F3 was dropped by the owner.
- F1: the recent-turn lines no longer carry the old thoughts.
- F2: the recent-turns heading says those were earlier screens, and the closing line asks for the
  thought to be about this screen.
- F4: unless the notebook holds a fast question, every turn waits for the settle.
- F5a: the header says "Thinking" only while a turn is in flight, and the thought is captioned
  "Last thought", followed by its age while a turn is in flight.

The same 12-minute read-only sample was taken from 21:30:54 to 21:42:54, giving 194 paired turns.
The commands are the same as above, with the new cut point 1794277810 (the deploy; no events fall between it and the restart):

```sh
docs/measurements/thought_lag_sample.sh <after dir> 720
python3 docs/measurements/thought_lag_copying.py <after dir>/events.jsonl 1794265080 1794272057 1794277810
python3 docs/measurements/thought_lag_before_after.py <after dir>/events.jsonl 1794265080 1794272057 1794277810
uv run python docs/measurements/thought_lag_pairs.py <after dir>
uv run python docs/measurements/thought_lag_stale.py <after dir>
```

| | Before: 19:54–21:30 (events) | Before: 19:54–20:11 (first sample; screens 19:59–20:11) | After: 21:30–21:43 |
|---|---|---|---|
| Finished turns | 1,254 | 160 | 200 |
| Near-copy of one of the previous 6 thoughts | 42% | 39% | **2%** |
| Says "still stuck/in" | 24% | 59% | **0%** |
| Thought claims a dialogue with no text box on screen | — | 90 of 120 (75%) | **45 of 194 (23%)** |
| Thoughts that claim a dialogue / screens with a text box | — | 106 / 16 of 120 | 58 / 16 of 194 |
| Median thought length | 158 chars | 156.5 chars | 147.5 chars |
| Turns that sent no presses | 21% | 23% | 14% |
| Median model latency | 4.0 s | 5.0 s | 3.3 s |

- **Copying is gone.** Near-copies fell from about 40% to 2%. The model no longer sees its old
  thoughts, so it cannot repeat them.
- **The dialogue mismatch fell from 75% to 23%,** but this number depends on the game situation.
  Both samples were taken while pimlo was stuck in the same building, and in the after-sample a
  menu was often open. Some of the remaining mismatches are vision misreads, not lag. For example,
  at 21:37:31 (#104) the thought describes "a gray wall with four windows" while a menu covers half
  the screen. The copy rate is the cleaner measure.
- **No-press turns did not rise** (21–23% before, 14% after). Whether the thought names a press in
  those turns was not measured.
- **The stream shows the new labels.** A stream frame at 21:37:35 shows "THINKING" over
  "LAST THOUGHT 1 s ago".

**Checking F4 (settle).** turn-speed PR B (#18) starts a turn's presses while the reply is still
streaming, so a `turn` event no longer marks when its presses were queued. A short gap between a
`turn` event and the next `turn_start` no longer means the settle was skipped, and the "stuck, no
settle" label of `thought_lag_triggers.py` is only meaningful for runs before PR B. After the
deploy, 38 turn starts came within 0.1 s of a `turn` event that had presses, and 6 more within
0.4 s.

The code rules out a skipped settle. When the notebook holds no fast question, `Bot._want_turn`
returns `_settled(obs)` after the failure backoff check, and nothing else. apple's notebook held no
fast question, and the sample has no `fast` or `handback` events.

The screens agree:
- 31 of those 38 starts had "screen changed: yes" (82%). Among the other 134 turn starts that
  followed a turn with presses, 104 did (78%).
- Before F4, 5 of the 6 stuck-flag starts on 17:58–19:54 had "screen changed: no".
