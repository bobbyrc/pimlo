# GPT-6.1 Terra profile: strict schema, optional enums, routing (2026-11-12)

## Result

Follow-up to the "Findings outside the gate" in `2026-11-framework-authoring.md`. 14 paid calls to
`openai/gpt-6.1-terra` through pimlo's own `PlannerClient` with the profile as it is on this branch. Total
spend **$0.0957**.

- **Reasoning off: working.** 10 of 10 replies were valid (exactly the schema's keys, finish reason `stop`, no
  text after the JSON). Median latency 3.9 s (p90 5.1 s), time to first token 1.6 s, 158 completion tokens,
  $0.0035 per turn. From the second call on, 2,828 of about 4,885 prompt tokens were read from the cache. Spend
  $0.0388.
- **Reasoning on: 2 of 4 valid.** The other 2 ran to the 4,096-token reply limit (47 s and 111 s) with only 30
  and 32 reasoning tokens, so the runaway was in the reply text. One of them streamed 55,350 characters in 4,096
  tokens, which fits the long runs of whitespace the framework-authoring experiment saw (3 of 6 there). Neither
  had a complete first JSON object. In the product such a turn ends with finish reason `length`; presses already
  streamed still run. Token caps were not changed. Spend $0.0569.
- **Every call was served by OpenAI** without any provider pin.
- By the stream's rule (9 or more of 10 valid with reasoning off), the profile is working, so it has no
  `not_working` flag.

## What changed

- `openai__gpt-6.1-terra.json` sets `"strict_schema": true`. Without it OpenAI refuses pimlo's schema with
  HTTP 400 ("'required' is required to be supplied"), so every Terra turn failed.
- `slow_brain._strict`: an optional property with an `enum` now also gets `null` in that enum, not only in its
  `type`. Before, a strict reply could not leave an optional enum field empty. pimlo's own reply schemas
  (`schema`, `reflect_schema`, the compact form) have no optional enum field (every `op` and every `buttons`
  enum is required), so **no product request changes**: all 40 schema variants built below are byte-identical
  before and after. Only Terra's request changes, because its profile now asks for the strict form.

## Routing

Not pinned, from the evidence. OpenRouter lists these endpoints for Terra
(`https://openrouter.ai/api/v1/models/openai/gpt-6.1-terra/endpoints`, read 2026-11-12): OpenAI (standard,
flex, fast), Azure (three regions) and Amazon Bedrock. Bedrock does not list `response_format`, so the
profile's `provider.require_parameters` already keeps it out. Luna is pinned to OpenAI because Bedrock accepted
its schema without enforcing it (`2026-11-frontier-smoke.md`). Terra's 14 calls all went to OpenAI unpinned.
Azure was not seen and is untested: if a turn served there ignores the schema, pin to OpenAI as Luna does.

## Method

- Records: the first 10 (reasoning off) and first 4 (reasoning on) usable records of segment
  `turns-20261112-18.jsonl.gz` of the finished run `qwen3-8-flash-next-20261112-120814` (Game Boy, 160×144),
  replayed in order with `model_scout_bench.py`, which builds the live turn's schema from the profile
  (`strict_schema`) and sends it through `PlannerClient`.
- Reasoning on is the product's thinking-on request: `reasoning="on"` and the reply limit
  `slow_brain.THINKING_MAX_TOKENS` (4,096).
- `model_scout_bench.py` on main fails before sending anything: its `TeeClient._post` override predates the
  `redact` argument that `PlannerClient._post` gained in 2bfda4e (`TypeError: TeeClient._post() takes from 5
  to 6 positional arguments but 7 were given`). Its first run stopped after 3 such errors, $0, no request sent.
  The wrapper below forwards `redact` (it keeps the key out of error text) and adds `--thinking`; the bench
  itself is unchanged here.
- Ran on apple as a separate process from a temp copy of this branch's `src/`, with its own `uv run
  --no-project` environment. The key was read by pimlo's loader from apple's secrets file. The live service,
  its checkout, settings and models were not touched; aspen was not used. The history volume was only read.
- Data (per-turn metrics, no prompt or reply text): `2026-11-terra-profile/terra_off.jsonl`, `terra_on.jsonl`.

## Rerun

    # from hyperion's worktree: a temp copy on apple
    D=$(ssh apple 'mktemp -d "${TMPDIR:-/tmp}/terra-profile.XXXXXX"')
    rsync -a --exclude __pycache__ src docs/measurements/model_scout_bench.py apple:"$D"/
    # write the wrapper below to apple:"$D"/terra_bench.py, then on apple, in $D:
    H=/Volumes/Data/pimlo/history/qwen3-8-flash-next-20261112-120814
    R="uv run --no-project --python 3.12 --with numpy --with pillow python terra_bench.py"
    PYTHONPATH=src $R $H --segment turns-20261112-18.jsonl --model openai/gpt-6.1-terra \
      --out terra_off.jsonl --n 10 --max-usd 0.40 --max-errors 3 --timeout 120
    PYTHONPATH=src $R --thinking $H --segment turns-20261112-18.jsonl --model openai/gpt-6.1-terra \
      --out terra_on.jsonl --n 4 --max-usd 0.30 --max-errors 3 --timeout 180

`terra_bench.py`:

    import sys
    import model_scout_bench as m
    from pimlo.slow_brain import THINKING_MAX_TOKENS

    _base, _tee = m.PlannerClient._post, m.TeeClient._post


    def _base_post(self, url, payload, headers, deadline, on_line=None, redact=None):
        return _base(self, url, payload, headers, deadline, on_line, self._redact if redact is None else redact)


    def _tee_post(self, url, payload, headers, deadline, on_line=None, redact=()):
        self._redact = redact  # TeeClient's super()._post call drops it; _base_post puts it back
        return _tee(self, url, payload, headers, deadline, on_line)


    m.PlannerClient._post, m.TeeClient._post = _base_post, _tee_post
    if "--thinking" in sys.argv:
        sys.argv.remove("--thinking")
        m.MAX_REPLY_TOKENS = THINKING_MAX_TOKENS
        _complete = m.TeeClient.complete_json

        def _on(self, *a, **k):
            k["reasoning"] = "on"
            return _complete(self, *a, **k)
        m.TeeClient.complete_json = _on
    sys.exit(m.main())

Schemas before and after (run at 29d2c9f and on this branch, then `cmp` the two outputs):

    uv run python - <<'EOF' > schemas.jsonl
    import json
    from pimlo.slow_brain import schema, reflect_schema
    for b in [("B","SELECT","START","UP","DOWN","LEFT","RIGHT","A"),
              ("A","B","C","START","UP","DOWN","LEFT","RIGHT","X","Y","Z","MODE")]:
        for strict in (False, True):
            for compact in (False, True):
                for reply in (False, True):
                    for mp in (12, 3):
                        print(json.dumps(schema(b, strict=strict, reply=reply, compact=compact, max_presses=mp)))
                print(json.dumps(reflect_schema(b, strict=strict, compact=compact)))
    EOF
