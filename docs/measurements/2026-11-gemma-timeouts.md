# Gemma 4 26B planner timeouts (2026-11-10)

## Result

In night-bench ARM4 (`google/gemma-4-26b-a4b-qat` in both roles, one hour), 9 of 609 turns (1.5%) hit
the 180 s planner timeout, about 27 minutes lost. The cause is runaway output: each of the 9 replies
streamed a normal thought and presses, then kept generating until the bot cut the connection at
180 s. The fix caps the slow brain's reply at 1024 tokens (`slow_brain.MAX_REPLY_TOKENS`). A runaway
now ends after about 17 s with "reply hit the 1024-token limit", and the presses already streamed
still run.

Expected effect at ARM4's rate (9 runaways an hour): about 2.5 minutes lost per hour instead of 27
(9 × ~17 s). The rest of a runaway reply (notebook ops, expect) is still lost, as before.

## Evidence

- All 9 were ordinary turns, not escalated ones (in ARM4 gemma played every turn). Each turn event
  has the problem "your reply was cut off after its presses (planner call exceeded timeout_s)", and
  its archived answer holds only the thought and the presses.
- aspen's LM Studio log for the first one (request 06:45:58, cut 06:48:58): gemma finished prompt
  processing at 06:45:59, then logged nothing until "Client disconnected. Stopping generation..." at
  06:48:58. The 9B served other requests in between.
- Normal gemma replies in ARM4: 601 replies, completion tokens median 115, p99 248, max 292; latency
  median 2.8 s, max 7.3 s; about 63 tokens/s. 180 s at 63 tokens/s is about 11,000 tokens. The request
  sent max_tokens 16384 (the `PlannerClient` default), which takes about 260 s, so it never ended a
  runaway before the timeout.
- Completion tokens of every valid reply in the four night-bench arms (6,558 replies; the longest is
  720 tokens, so a 1024 cap cuts none of them):

| Arm | Model | Replies | Median | p99 | Max |
|---|---|---|---|---|---|
| CONTROL | ternary-bonsai-2-9b | 1811 | 102 | 361 | 510 |
| CONTROL | gemma-4-26b-a4b-qat | 54 | 135 | 226 | 226 |
| TREATMENT | ternary-bonsai-2-9b | 2024 | 105 | 381 | 720 |
| TREATMENT | gemma-4-26b-a4b-qat | 62 | 125.5 | 276 | 276 |
| ARM3 | ternary-bonsai-2-9b | 1948 | 111.5 | 319 | 404 |
| ARM3 | gemma-4-26b-a4b-qat | 58 | 140 | 493 | 493 |
| ARM4 | gemma-4-26b-a4b-qat | 601 | 115 | 248 | 292 |

- Ruled out:
  - prefill: prompts were 3.6k-4.0k tokens and gemma's prompt processing took about 1 s;
  - model swapping: both models stayed loaded, and the log shows 9B and gemma requests interleaved
    with no model loads;
  - the QAT build's speed: 2.8 s median per turn;
  - schema grammar: normal replies are fast under the same schema.
- Not reproduced: replaying 3 of the timed-out prompts (temperature 0.7) gave normal replies of
  88-122 tokens in 4.4-6.6 s. The runaway is random, about 1 in 68 calls, more than the 20-call
  budget can catch. Its text was never recorded: the bot kept only the thought and presses, and
  LM Studio does not log unfinished output. From this fix on, a cut-off turn's archived answer
  carries the last 1,000 streamed characters as `cut_off_tail`.
- aspen honours the cap: with max_tokens 20 the stream ends with finish_reason "length" after 1.0 s.
  It also enforces schema `maxLength` and `maxItems` (a string with maxLength 20 came back cut at 20
  characters). Those bounds are not used: they cut text mid-sentence, and where the runaway happens
  is not yet known.

## Edit ops without text

night-watch saw 38 notebook edit ops with no text from gemma. They came from the flat notebook-op
schema (see `2026-11-night-bench.md`, ARM3). On current main's per-op schema (commit 697eead),
11 replayed ARM4 prompts produced 4 edit ops, all with text, and the live 9B run had 0 "edit: text
must be a non-empty string" refusals.

## Load on aspen

13 calls in all, mostly 15-20 s apart. The live 9B's median turn latency was 3.56 s before the
probes and 3.32 s after.

## Rerun

The ARM4 run directory was a bench scratch dir
(`.../night-bench/.../scratchpad/bench-ARM4-data/runs/first-run-20261110-064423`); point `<run>` at
any run directory with a `history/` folder.

```
# Timed-out turns: their problems name the cut-off
grep -c 'cut off after its presses (planner call exceeded timeout_s)' <run>/events.jsonl

# Replay archived prompts (times from the turn records), capped at 3000 tokens
uv run python docs/measurements/gemma_timeouts_replay.py <run>/history <out dir> 3000 1794311158.6,1794311975.1,1794313761.8

# How aspen ends a capped stream, and whether the grammar enforces maxLength/maxItems
uv run python docs/measurements/gemma_cap_probe.py

# aspen's log around a timeout (read-only)
ssh aspen 'awk "/^\[2026-11-10 06:45:58/,/^\[2026-11-10 06:49:1/" ~/.lmstudio/server-logs/2026-11/2026-11-10.5.log | grep "^\[2026" | grep -v "data:image\|ternary"'
```
