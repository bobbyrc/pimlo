# Frontier smoke: gpt-6-luna and claude-haiku-5.5 through OpenRouter (2026-11-11)

## Result

This is the first real remote call since PR #66 added remote models. This replayed 20 archived turns
through pimlo's own `PlannerClient`, with the live schema, the 1024-token reply cap and reasoning
off: 15 turns against `openai/gpt-6-luna` and 5 against `anthropic/claude-haiku-5.5`. It also sent 4
luna turns pinned to OpenAI's own endpoint.

Total spend was $0.0123. OpenRouter's counter for the key says $0.01231. The bench's own tally of
the 24 rows is $0.01121, and the 3 one-off diagnostic calls (not in the data files) make up the
remaining $0.0011.

- **claude-haiku-5.5 works.** 5 of 5 replies were valid. Thinking was off (0 reasoning tokens).
  The cost was $0.00079 per turn, and the median latency was 2.6 s. It is ready for a longer trial
  as the escalation model.
- **gpt-6-luna as profiled is not usable yet.** 8 of 15 replies were unusable: 7 failed pimlo's JSON parse and 1 hit the 1024-token cap.
  OpenRouter routed every call to Amazon Bedrock. Bedrock accepted the response schema but did not enforce it: the 7 parse failures were a valid JSON reply followed by extra text ("Extra data"). Two one-off diagnostic calls showed what that text was: one reply leaked a second copy of itself after an `assistant to=emulator.action` marker, and the record whose replay hit the cap repeated its reply. In all 8 failures the first JSON object on its own was valid. The profile's
  `provider: {require_parameters: true}` did not prevent this.
- **Pinned to OpenAI, every call was refused.** With `provider.order ["openai"]` and no fallbacks,
  all 4 calls returned HTTP 400 before generating and cost $0 (OpenRouter's counter equals the bench rows plus the diagnostic calls, so they were not billed). OpenAI's strict
  structured outputs require every key in `properties` to be listed in `required`. pimlo's schema leaves its optional keys out of `required`; OpenAI named `hold` in a press first. pimlo showed only OpenRouter's generic "Provider returned error"; a diagnostic call read the real message from the error body's `error.metadata.raw`. The optional keys are `expect`, `notebook`, `read` and `reply` at the top level, `hold`, `repeat` and `wait` in a press, and `evidence` in notebook ops.
- **Valid luna replies were fast.** The median latency was 1.1 s, the median time to first token
  0.7 s, and the cost about $0.0005 per turn.

## Per model

Warm-up turn 0 is left out of the latency columns, as the bench's summary does. Costs and token
counts cover all calls.

| | gpt-6-luna (profile, Bedrock) | claude-haiku-5.5 (profile) |
|---|---|---|
| Calls | 15 | 5 |
| Valid replies | 7 of 15 | 5 of 5 |
| Failures | 7 extra data after the JSON, 1 hit the 1024-token cap | none |
| First JSON object valid in failures | 8 of 8 | - |
| Latency median / p90 | 1.09 s / 1.77 s (valid turns only; failed parses record no latency) | 2.60 s / 3.54 s |
| Time to first token median / p90 | 0.72 s / 1.30 s | 1.72 s / 2.58 s |
| Prompt tokens median (min-max) | 3,571 (3,477-3,693) | 6,715 (6,649-6,880) |
| Completion tokens median (min-max) | 132 (60-1,024) | 232 (162-258) |
| Cached prompt tokens | 0 median; 3,505 and 3,569 on the first two calls only | 0 on every call |
| Reasoning tokens | 0 on every call | 0 on every call |
| Provider-reported cost per turn, median (max) | $0.00051 ($0.00056) | $0.00079 ($0.00082) |
| Cost reported by OpenRouter | every call | every call |
| Providers OpenRouter chose | Amazon Bedrock | Azure, Google |
| Total spend | $0.00731 | $0.00390 |

- Haiku's reported cost equals the profile price ($0.10 in, $0.50 out per million tokens) to the
  cent.
- Luna's reported cost is about 20% above what the profile prices give from its token counts (about
  $0.00042 for 3,571 + 132 tokens). Every uncached luna row fits $0.125 per million input tokens
  exactly (e.g. row 4: ($0.000509075 - 95 × $0.50/M) / 3,693 = $0.125/M), with output at $0.50/M;
  the 2 cached rows match the profile. The profile says $0.10 input, so its fallback price would
  under-count luna by about 20% whenever OpenRouter sends no `usage.cost`.
- Haiku counted almost twice as many prompt tokens as luna for the same turns. The likely reason is
  a different tokenizer and image accounting; not checked.
- Haiku got no prompt caching. On OpenRouter, Anthropic models cache only with explicit
  `cache_control` markers, which pimlo does not send.
- Luna got caching on 2 calls only. Cause unknown.
- The pinned arm (4 calls, all HTTP 400, $0) stopped on the bench's error-streak limit.
- The one-off diagnostics that found the Bedrock trailing text and the OpenAI schema message made
  3 more calls ($0.0011 of the total). They are not in the data files.

## Projected cost per hour

Per-turn cost is the median over all calls. Failed turns are billed too. Day figures use the unrounded medians ($0.00051395 and $0.0007871 per turn).

| Use | gpt-6-luna | claude-haiku-5.5 |
|---|---|---|
| Every turn, 800-1,000 turns/h | $0.41-$0.51/h ($9.87-$12.33/day) | $0.63-$0.79/h ($15-$19/day) |
| Escalation only, about 20 turns/h | $0.010/h ($0.25/day) | $0.016/h ($0.38/day) |

- At every turn, the default $10 daily cap pauses a luna run after about 20-24 h, and a haiku run
  after about 13-16 h.
- The 800-1,000 turns/h rate is an assumption, not a measurement. Each turn also waits the 0.5 s
  settle and its presses, so haiku's 2.6 s median call (about 3.1 s per turn before presses, at most
  about 1,160 turns/h) may run near or below that rate; luna's 1.1 s call leaves more room. The real
  pace was not measured.
- Escalation-only use costs well under a dollar a day for either model.

## Not fixed here

This stream changed only `docs/measurements`. Each item below is a product change for the owner to
decide.

1. Luna on Bedrock: parse the first JSON object of a reply and report trailing text as a problem
   line (all 8 failures here had a valid first object), or avoid Bedrock for luna in the profile.
2. Luna on OpenAI: a schema OpenAI's strict mode accepts needs every property listed in `required`
   (optional fields as nullable).
3. `PlannerClient`'s HTTP error text drops `error.metadata.raw`, so a provider's real refusal shows
   as "Provider returned error".
4. Haiku: prompt caching would need `cache_control` markers.
5. Luna's profile price says $0.10 per million input tokens; OpenRouter billed $0.125 (see Per
   model).
6. `PlannerClient` puts a stream error chunk's `error` object into the exception text without the
   key redaction the HTTP error path applies. No provider here echoed a key; noted for completeness.

## The "0 usable records" replay

- The earlier replay passed `--segment turns-20261111-02.jsonl.gz`, the file's name on disk.
  `pimlo.replay.iter_records` matches segment stems without `.gz` (`turns-20261111-02.jsonl`), so
  it read no records at all, and the script reported that as 0 usable.
- The archive is fine. That segment (`pure-ornith-2h-bench-20261110-201030`) holds 949 records,
  948 of them usable. Records store the system text and the frame PNG only the first time their sha
  appears in a segment. `iter_records` fills them in, so every record has a prompt and an image
  after reading.
- The bench now strips a `.gz` suffix. When a segment yields no records, it exits with code 2 and
  lists the segments in the folder.

## Method

- Turns: the first 15 (luna) and 5 (haiku) usable records of segment `turns-20261111-22.jsonl`
  (22:00-23:00 UTC on 2026-11-11) of the live Pokémon run `pokemon-ornith-gemma-fre-20261111-161647`
  (471 usable records). Each was replayed one at a time in archive order, so consecutive calls
  shared the system prompt, as in live play.
- Ran on apple as a separate process from a copy of the script, using the deployed checkout's
  environment without syncing it. The live service, its settings and models were not touched, and
  aspen was not used. `PlannerClient` read the key from `~/.config/pimlo/secrets.env`; it was never
  printed.
- The bench stops before the next turn when its reported spend reaches `--max-usd`, or after
  `--max-errors` failed turns in a row.
- A call that times out or breaks mid-stream counts $0 in the bench although it may be billed; none
  did here, and OpenRouter's counter matched the bench's tally.
- Bench changes (docs/measurements only): it accepts remote models through their profile. It
  records provider-reported cost, cached and reasoning tokens, reasoning characters, the provider
  OpenRouter chose, the reply length and, for failed rows, whether the first JSON object alone was
  valid. `--provider-order` pins OpenRouter providers for a run without changing the profile.
- Data: `docs/measurements/2026-11-frontier-smoke/frontier-smoke.jsonl` (luna and haiku rows) and
  `frontier-smoke-pinned.jsonl` (pinned luna rows). These hold per-turn metrics only, with no prompt
  or reply text.

## Rerun

```sh
# from hyperion's worktree
ssh apple 'mkdir -p ~/tmp/frontier-smoke'
scp docs/measurements/model_scout_bench.py apple:tmp/frontier-smoke/
# on apple
cd ~/code/pimlo
H=/Volumes/Data/pimlo/history/pokemon-ornith-gemma-fre-20261111-161647
B=~/tmp/frontier-smoke/model_scout_bench.py
uv run --no-sync python $B $H --segment turns-20261111-22.jsonl --model openai/gpt-6-luna \
  --out ~/tmp/frontier-smoke/frontier-smoke.jsonl --n 15 --max-usd 0.10 --max-errors 5 --timeout 120
uv run --no-sync python $B $H --segment turns-20261111-22.jsonl --model openai/gpt-6-luna --provider-order openai \
  --out ~/tmp/frontier-smoke/frontier-smoke-pinned.jsonl --n 10 --max-usd 0.05 --max-errors 4 --timeout 120
uv run --no-sync python $B $H --segment turns-20261111-22.jsonl --model anthropic/claude-haiku-5.5 \
  --out ~/tmp/frontier-smoke/frontier-smoke.jsonl --n 5 --max-usd 0.15 --max-errors 3 --timeout 120
# summaries from the committed data
uv run python docs/measurements/model_scout_bench.py --summary docs/measurements/2026-11-frontier-smoke/frontier-smoke.jsonl
```
