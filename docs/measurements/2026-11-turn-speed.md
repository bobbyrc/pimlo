# Turn speed: where a turn's time goes, and multiple presses per turn (2026-11-09)

Phase 1 of the turn-speed stream: measure and propose, no product changes. Data: the live run
`first-run-20261109-070832` on apple (read-only copy), LM Studio's server logs on aspen (read-only),
and 12 direct calls to aspen with the bot's real prompt.

## Answer

**A slow-brain turn takes about 6.4 s, and 92% of it is the 9B reading and writing text.** The 0.16 s
figure is a different job: the 2B model, a prompt of about 150 tokens and a one-token answer (one
button). The slow brain is the 9B (0.44 s even on that tiny job), it reads about 5,500 prompt tokens
per turn and writes about 160 tokens of JSON. That is about 35 times the input and 100+ times the output.

- **Prefill (reading the prompt): 3.5 s.** Of 5,511 prompt tokens, LM Studio reuses only the first
  1,648 (the system prompt) from the previous turn; the rest (median 3,885) is processed again at
  1,096 tokens/s. The image is 212 of those tokens.
- **Decode (writing the answer): 2.4 s.** 161 tokens at 68 tokens/s. "thought" is 36% of the
  characters, notebook ops 28%, "expect" 21%, presses 9%, and pretty-printing whitespace 10%.
- **Acting: 0.56 s.** Presses (usually 1) plus the 30-frame settle from PR #16.
- **Everything else: under 0.1 s.** Building the prompt and the PNG, the HTTP hop, parsing.

**Multiple inputs are already allowed** (up to 12 presses per turn, buttons pressed together,
saved routines) **but the model sends 1 or 2.** Since 17:14, 54% of 9B turns had 1 press, 41% had 2,
and none had more than 3. The brief teaches one-press-at-a-time testing in three places and never says
what a turn costs; the share of turns with 3+ presses fell when that wording landed.

## Turn breakdown (9B, live, 17:14-18:59, 918 turns, after PR #16)

| step | median | p10 / p90 | source |
|---|---|---|---|
| prompt build, PNG encode, thread hand-off | 0.04 s | | events: `turn` time - `turn_start` time - `latency_s` |
| prefill: 5,511 tokens, 1,648 reused, 3,885 processed (medians of each) | 3.53 s | 2.80 / 3.90 s | LM Studio log `prompt eval time` |
| decode: 161 tokens at 68.1 tok/s | 2.36 s | 1.45 / 4.68 s | LM Studio log `eval time` |
| total model call as the bot saw it (`latency_s`) | 5.84 s | 4.62 / 8.23 s | events |
| parse, notebook apply | < 0.01 s | | code |
| presses + 30-frame settle (`turn` to next `turn_start`) | 0.56 s | 0.12 / 0.70 s | events |
| **cycle** | **about 6.4 s** | | |

Over the whole 12-hour run (3,230 logged 9B requests) the answers were longer (228 tokens median), so
decode took 60% of model time and prefill 40%. The prefix reused was 1,581 or 1,648 tokens on
almost every request.

The 27B (escalations): 17.8 s median over the run's 80 escalated turns (events). LM Studio's logs, which start at 12:56, hold 10 of them: prefill 336 tok/s, decode 25.5 tok/s, 1,581 tokens reused. The one
escalation after 17:14 reused nothing and processed all 5,123 tokens (14.9 s prefill): possibly because the 27B runs so rarely that its cached prefix had been evicted (not checked).

## Why only the system prompt is reused

The Bonsai 2 models are Qwen3.5-family hybrids: some layers carry a running state rather than a
per-token cache, so llama.cpp (LM Studio's engine here) cannot cut the cache back to an arbitrary
token. It can only restart from saved checkpoints. The probes below are consistent with a checkpoint
at each message boundary plus one near the end of each prompt. The bot sends one system message (the
brief) and one user message (everything else, notebook first, image last), so any change anywhere in
the user message, even its last line, sends LM Studio back to the end of the system prompt.

A Go analogy: it is like a streaming hash. You can resume from a saved intermediate state, but you
cannot "un-hash" back to byte 3,000 of the input if you only saved the state at byte 1,600.

## Probes (12 calls, 18:59-19:04)

Each call sends the bot's real last prompt (`last_prompt.json`, the live turn's text) and screen
(`turn.png`, 480x432) with the bot's schema and sampling. One more call, made first, is left out of the table: like the "base" row, it repeated the live prompt and was fully reused. Seconds measured during the probes are
contended (the live bot was calling the same model at the same time), so the table uses LM Studio's
token counts; at 1,096 tok/s, 1,000 reprocessed tokens cost about 0.9 s.

| variant | change from the previous call | prompt tokens | reprocessed | reused |
|---|---|---|---|---|
| base | none (same prompt the live bot just sent) | 6,309 | 4 | 6,305 |
| tailchange | one line near the end ("Screen changed ... no") | 6,309 | 4,660 | 1,649 |
| nbchange | first notebook line | 6,311 | 4,662 | 1,649 |
| noimage | image removed | 6,097 | 4,448 | 1,649 |
| noimage | same again | 6,097 | 4 | 6,093 |
| small_image | image at 160x144 instead of 480x432 | 6,119 | 538 | 5,581 |
| small_image | same again | 6,119 | 4 | 6,115 |
| sys_operator | operator conversation moved into the system message | 6,309 | 6,309 | 0 |
| sys_operator_tail | same, last line changed | 6,309 | 4,115 | 2,194 |
| split3 | three messages: system / operator + notebook / rest + image | 6,313 | 4,664 | 1,649 |
| split3_tail | same, last line changed | 6,313 | 2,630 | 3,683 |

- An identical prompt is reused completely (0.3 s prefill).
- A change anywhere in the user message reprocesses everything after the system prompt.
- With a message boundary after the stable part (`split3_tail`), only the part after it is
  reprocessed: 2,630 tokens instead of 4,660, about 1.9 s at the uncontended rate (the measured seconds of these two calls were distorted by the live bot's concurrent calls).
- The image costs 212 tokens at 480x432 and 22 at 160x144 (about 0.2 s difference).
- Caution: both `split3` replies came back with no presses. Two calls cannot tell chance from an
  effect of the layout, so the layout needs a behaviour check before it ships.
- While these calls ran, live 9B turns took 8-16 s instead of about 6 s (they share the GPU), and
  recovered afterwards. The brief says to stop and ask if live latency doubles, so probing stopped at 12 calls.

## Presses per turn

| window | 0 | 1 | 2 | 3 | 4 | 5+ |
|---|---|---|---|---|---|---|
| whole run, 9B (9,833 turns) | 476 | 3,355 | 5,363 | 462 | 164 | 13 |
| since 17:14, 9B (918 turns) | 40 | 493 | 380 | 5 | 0 | 0 |

Hourly mean presses per turn was 1.55-2.01 before noon and 1.23-1.51 after. Commit `bb0918b`
(11:37, "turn prompt teaches evidence") added "try the same buttons slowly, one press per turn" and
"send a single press in a turn".

Why so few:
1. **The brief teaches small steps and never prices a turn.** "Change one thing at a time", "one
   press per turn" and "send a single press in a turn" are about testing; the only line for longer
   sequences is "Send up to 12 presses per turn". The model is never told that a turn costs about
   6 s of thinking while a tap takes about 0.13 s.
2. **It copies itself.** The recent-turns section shows 1-2 presses per turn, and a small model
   tends to repeat the pattern it sees.
3. **Sampling may penalise repeats (hypothesis, not tested).** The bot sends `presence_penalty: 1.5`
   (PrismML's recommended value with thinking off). llama.cpp applies it to tokens seen recently,
   so writing the same button again (RIGHT, RIGHT, RIGHT) is penalised. Testing it needs about
   10 more calls (penalty 0 against 1.5 on the same prompt).

## Proposed fixes, ranked by seconds saved per 9B turn

| # | fix | saves per turn | risk | files |
|---|---|---|---|---|
| 1 | Cache-friendly layout: send the prompt as consecutive messages ordered by how often they change: system brief / operator conversation / notebook / everything else + image | about 1.2 s (operator part always reused: about 0.55 s; notebook reused on the 51% of turns with no notebook ops: about 0.65 s on average) | medium: behaviour check needed (the 2 no-press probe replies); `last_prompt.json` and the admin view keep showing the joined text | `slow_brain.py`, `planner_client.py`, tests |
| 2 | Terser answer: "thought" one sentence, "expect" one short sentence, JSON on one line | about 0.8 s (about 55 fewer output tokens) | low-medium: with thinking off, "thought" is the model's only reasoning; "expect" is its evidence, so it is shortened, not removed | `brief.py`, prompt test |
| 3 | Stream the answer and start the presses as soon as the "presses" array is complete; "expect" and notebook ops keep decoding while the presses run | about 0.5 s now (the presses and settle hide under the rest of the decode); more with longer press lists | medium: streaming client inside the never-raise boundary; an answer that fails to parse after its presses ran must still be logged | `planner_client.py`, `slow_brain.py`, `bot.py`, tests |
| 4 | Memory-diff list capped at 30 lines instead of 80 | about 0.35 s | medium: an allowed aid that the memory-tools stream is studying | `slow_brain.py`, test |
| 5 | Multiple presses (question 2): tell the model what a turn costs and when several presses are safe, without forcing it (wording below) | no seconds per turn; fewer turns per step of progress when it walks or reads text | low code risk; more wrong presses when it is wrong, and mistakes stand | `brief.py`, prompt test |
| 6 | A/B `presence_penalty` 0 against 1.5 | unknown; may raise presses per turn | needs about 10 calls (live turns slow down while they run) | `docs/measurements/` only |
| 7 | Owner-approved model trials on aspen: qwen3.6-35b-a3b (3B active, 0.33 s against the 9B's 0.44 s on the fast-vision task), or speculative decoding with a small Bonsai as draft | unknown until measured; decode is about 40% of the call | needs loading models on aspen; rule 7 keeps the 9B as default | `docs/measurements/` only |

The fixes overlap, so the total is less than the sum: 1-4 together should take the cycle from about
6.4 s to about 4 s.

Suggested wording for fix 5 (CONTROLS section, game-agnostic):

> Thinking is slow and pressing is fast: each turn costs you several seconds, while a tap takes
> about a tenth of a second. Once you know what a press does, send in one turn all the presses you
> are sure of, for example several steps in a direction you have already tested, or several presses
> to go through text. Keep to one press per turn while you are still testing what a press does.

### Not recommended

- **Planning the next turn while presses run** (taking the next screenshot before the presses
  finish). The most it can save is the 0.56 s acting window, and the model would see a screen from
  before its own presses, which is what PR #16's settle fixed. Fix 3 gets the same overlap without a
  stale screen.
- **A smaller image.** 160x144 saves 190 tokens (about 0.2 s) but the grid lines become one pixel
  wide and small details shrink by 3x.
- **LM Studio settings.** Four parallel slots neither help nor hurt a single client; the 32k context
  is not a cost. Nothing to change was found. Any second client (as in these probes) slows the bot.

## How to rerun

```sh
DIR=$(mktemp -d)
R=$(ssh apple cat .local/share/pimlo/runs/current)
scp apple:.local/share/pimlo/runs/$R/{events.jsonl,last_prompt.json,turn.png} $DIR/

# turn latency, acting gap, presses per turn (second argument: only events after this epoch time)
uv run --with numpy python docs/measurements/turn_speed_events.py $DIR/events.jsonl
uv run --with numpy python docs/measurements/turn_speed_events.py $DIR/events.jsonl 1794262463.27

# prefill / decode split from LM Studio's logs (log files for the day being measured)
ssh aspen 'cd ~/.lmstudio/server-logs/2026-11 && grep -hE "print_timing|get_availabl|release:|launch_slot_|\]\[ternary" 2026-11-09.7.log 2026-11-09.8.log 2026-11-09.9.log | grep -v "Prompt processing progress"' > $DIR/lms_timing.log
python3 docs/measurements/turn_speed_lms_log.py $DIR/lms_timing.log

# the same for the 17:14-18:59 window used in the breakdown table (from the first 17:14 line to the end)
N=$(grep -n "^\[2026-11-09 17:14" $DIR/lms_timing.log | head -1 | cut -d: -f1)
sed -n "${N},\$p" $DIR/lms_timing.log > $DIR/lms_window.log
python3 docs/measurements/turn_speed_lms_log.py $DIR/lms_window.log

# presses per turn by hour (9B)
python3 docs/measurements/turn_speed_hourly.py $DIR/events.jsonl

# where output tokens go
ssh aspen 'grep -v data:image ~/.lmstudio/server-logs/2026-11/2026-11-09.9.log' > $DIR/lms9.log
python3 docs/measurements/turn_speed_outputs.py $DIR/lms9.log

# probes (each line is one call to aspen; keep it to a handful, they slow the live bot)
for v in base tailchange nbchange noimage noimage small_image small_image sys_operator sys_operator_tail split3 split3_tail; do
  uv run python docs/measurements/turn_speed_probe.py $DIR/last_prompt.json $DIR/turn.png $v | tee -a $DIR/probe_results.jsonl
done
ssh aspen 'cd ~/.lmstudio/server-logs/2026-11 && grep -v data:image $(ls -t | head -1)' > $DIR/lms_latest.log
python3 docs/measurements/turn_speed_probe_match.py $DIR/lms_latest.log $DIR/probe_results.jsonl
```

## Phase 2 results (2026-11-09)

### PR A live (merged as #17, deployed 19:53:59)

| 9B turns | 150 before deploy | 157 after deploy |
|---|---|---|
| median latency | 6.60 s | 5.06 s |
| p90 latency | 8.54 s | 8.53 s |
| median output tokens | 212 | 110 |
| mean presses per turn | 1.37 | 1.17 |
| no-press turns | 10 (7%) | 35 (22%) |
| most presses in a turn | 3 | 3 |

147 of the 157 post-deploy turns ran while the A/B below added load on aspen, so the latency after
deploy is if anything pessimistic. Output tokens halved as intended. No-press turns rose from 7% to
22%: in those read, the thought describes pressing but "presses" is empty, and a few answers held an
empty press object ("bad press {}"). The bot was also stuck in one dialogue for most of the window,
so the game situation differs from before; the two causes are not yet separated.

### PR B A/B (20 calls, 19:54-20:09, 40 s apart)

The same 10 consecutive live prompts (captured at about 19:35 with `turn_speed_capture.sh`), the PR A
system prompt in both arms. Arm B ran first, then arm A.

| | A: one message, no streaming | B: split messages + streaming |
|---|---|---|
| replies ok / parse failures | 10 / 0 | 10 / 0 |
| mean presses per reply | 1.30 | 1.60 |
| no-press replies | 1 | 1 |
| presses per reply (count) | 0: 1, 1: 5, 2: 4 | 0: 1, 1: 2, 2: 7 |
| median latency (contended) | 8.7 s | 6.9 s |
| median time until presses start | - | 6.3 s |
| median server prefill / decode | 3.71 s / 2.14 s | 3.70 s / 2.89 s |
| median prompt tokens reused | 1,690 | 1,706 |

- **Streaming works.** Presses started a median 0.6 s before the reply finished (per call: latency
  minus time until presses start), which covers the 0.56 s presses-plus-settle window.
- **Caching did not show in this A/B.** Every B call landed in an empty slot and was restored from
  LM Studio's prompt cache, apparently from the live bot's latest prompt. That prompt is one message,
  so its only checkpoint is after the system prompt. Phase 1's back-to-back probe showed the gain
  (3,683 against 1,649 tokens reused) when the previous split prompt was still in the same slot.
  Whether it shows live, where the bot is the only client and sends the split layout every turn, can
  only be checked after deploy: LM Studio's log gives reused tokens per request
  (`turn_speed_lms_log.py`).
- The live-latency guard (baseline 6.6 s over 481 turns in the last hour) never tripped.
- Aspen calls in phase 2: 20 of the 20 approved, all in this A/B.

```sh
DIR=$(mktemp -d); mkdir -p $DIR/capture
docs/measurements/turn_speed_capture.sh $DIR/capture 12   # copies 12 consecutive live prompts off apple, read-only
uv run python docs/measurements/turn_speed_ab.py $DIR/capture $DIR/ab --per-arm 10 --gap-s 40
```
