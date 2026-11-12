# Frontier fixes: strict schema, trailing text, provider errors, prompt caching (2026-11-12)

## Result

Follow-up to `2026-11-frontier-smoke.md`. 12 paid calls through pimlo's own `PlannerClient` (8 luna, 4 haiku;
2 haiku calls were refused before generating and cost $0). Total spend $0.0029.

- **claude-haiku-5.5 now caches its system prompt.** With `system_cache_control` {type: ephemeral} in its
  profile, the second call read 5,361 of 6,807 prompt tokens from the cache and cost $0.00027 (the smoke's
  uncached median was $0.00079). The first call pays the cache write ($0.00088). Both replies were valid, no
  trailing text, served by Azure.
- **Anthropic refuses the strict-form schema**: HTTP 400 "The compiled grammar is too large, which would cause
  performance issues." (2 calls, $0). So the strict form is a per-profile switch, `strict_schema`, not a rule for
  every remote model. Haiku keeps the plain schema, which it followed 5 of 5 times in the smoke and 2 of 2 here.
- **gpt-6-luna is not working yet.** Routed to OpenAI only (`provider.order ["openai"]`, no fallbacks), the
  calls are accepted and served by OpenAI, but the schema is still not enforced:
  - strict-form schema without `json_schema.strict`: 0 of 4 replies had every key; all 4 had text after the
    first JSON object, whose missing keys were all optional (pimlo reads them as absent).
  - with `json_schema.strict: true` as well: 2 of 4 fully valid, 1 with text after the JSON (first object
    usable), 1 not JSON at all ("Expecting value: line 1 column 1"). The reply text was not kept, so what that
    reply started with is unknown.
  - Counted the way pimlo now parses (first object used, trailing text reported), 7 of 8 luna replies were
    usable; on Bedrock in the smoke, 8 of 8 failed replies also had a valid first object.
- **Luna on OpenAI caches almost the whole prompt**: 2,774 then 3,695-3,759 of about 3,750 prompt tokens cached
  from the second call on, about $0.0001 per turn with strict mode. On Bedrock only 2 of 15 calls cached.
- **The provider's own reason now shows.** The first haiku error above came through as
  `planner returned HTTP 400: Provider returned error (Anthropic: {"type":"error","error":{...,"message":"The compiled grammar is too large, ..."}})`;
  before, pimlo showed only "Provider returned error".

## What changed

- `slow_brain.schema(buttons, strict=False, reply=False)`. The strict form (`_strict`) lists every property of
  every object in `required`, the required ones first in their order and then the rest (the order a local grammar
  writes them), makes the optional ones nullable (`type: [X, "null"]`), and turns the fast question's open
  `options` map into one nullable field per button. It is used only for a profile with `"strict_schema": true`;
  every other model, local ones included, gets exactly the schema it got before (except `op` now also says
  `type: string`, which does not change a grammar). The parser drops null-valued keys at any depth
  (`_drop_nulls`), so null reads as absent.
- `PlannerClient` sends `json_schema.strict: true` for a `strict_schema` profile.
- Lenient parse: `_plan_result` reads the first JSON object with `raw_decode`; text after it sets
  `PlanResult.trailing_text`, and the turn gets the problem line "your reply had text after the JSON; it was
  ignored". Nothing else is salvaged: a reply that does not start with a complete JSON object still fails.
- Errors: `_error_detail` appends OpenRouter's `error.metadata.raw` and `provider_name` to the message, for HTTP
  errors and for stream error chunks (the stream path had no key redaction before). The key is redacted before
  anything is cut; whitespace collapsed; at most 600 characters.
- Profiles: luna's input price is $0.125/M (OpenRouter's listed cache-write price: every uncached smoke call was
  billed at it); luna routes to OpenAI only and sets `strict_schema`; haiku sets `system_cache_control`, which
  `PlannerClient` puts on the system prompt as a single text part carrying that `cache_control`.
- LM Studio was not called: local models get an unchanged schema, so there was nothing new for it to accept.

## Method

- Same records as the smoke: the first 4 (luna) and 2 (haiku) usable records of segment
  `turns-20261111-22.jsonl` of run `pokemon-ornith-gemma-fre-20261111-161647`, replayed in order.
- Ran on apple as a separate process from a copy of this branch's `src/` (`PYTHONPATH`), with the deployed
  checkout's environment. The live service, its settings and models were not touched; aspen was not used.
- Data (per-turn metrics, no prompt or reply text): `2026-11-frontier-fixes/luna.jsonl` (strict-form schema,
  no strict flag), `luna2.jsonl` (with the strict flag), `haiku.jsonl` (the two refused calls, when every remote
  model got the strict form), `haiku2.jsonl` (plain schema with the cache marker).

## Rerun

```sh
# from hyperion's worktree
ssh apple 'mkdir -p ~/tmp/frontier-fixes'
rsync -a --delete src/ apple:tmp/frontier-fixes/src/
scp docs/measurements/model_scout_bench.py apple:tmp/frontier-fixes/
# on apple
cd ~/code/pimlo
H=/Volumes/Data/pimlo/history/pokemon-ornith-gemma-fre-20261111-161647
B=~/tmp/frontier-fixes/model_scout_bench.py
PYTHONPATH=$HOME/tmp/frontier-fixes/src uv run --no-sync python $B $H --segment turns-20261111-22.jsonl \
  --model openai/gpt-6-luna --out ~/tmp/frontier-fixes/luna2.jsonl --n 4 --max-usd 0.05 --max-errors 2 --timeout 120
PYTHONPATH=$HOME/tmp/frontier-fixes/src uv run --no-sync python $B $H --segment turns-20261111-22.jsonl \
  --model anthropic/claude-haiku-5.5 --out ~/tmp/frontier-fixes/haiku2.jsonl --n 2 --max-usd 0.05 --max-errors 2 --timeout 120
```
