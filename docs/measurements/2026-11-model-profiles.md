# Model profiles: per-model request settings as data (2026-11-10)

Owner directive (2026-11-10): nothing model-specific in product code; pimlo should run on any model.
Purity audit items 4.1 and 4.8 (`docs/measurements/2026-11-purity-audit.md`).

## What changed

- `planner_client.py` sent PrismML's Bonsai sampling values (off: temperature 0.7, top_p 0.8, top_k 20,
  min_p 0, presence_penalty 1.5; on: temperature 1.0, top_p 0.95, top_k 20, min_p 0) to every model,
  the escalation model and `ornith-1.5-35b-a3b` included. They now live in
  `src/pimlo/model_profiles/ternary-bonsai-2-9b.json` (and `-27b.json`, which also got them before).
- A model without a profile gets no sampling fields: LM Studio's defaults for that model apply. This is a
  behaviour change for the escalation model and ornith, which lose presence_penalty 1.5 and the rest.
- The thinking switch stays in code because it is LM Studio's interface, the same for every model:
  `reasoning_effort` "none" for off ("off" is HTTP 400), "medium" for on. A profile may override it for a
  model that ignores it.
- Profiles are looked up by the exact model id on every call, so the admin hot-swap picks up the new
  model's profile on its next turn. A broken profile file fails the turn with "model profile: <file>: ...";
  `tests/test_model_profiles.py` loads every shipped profile.
- `tests/test_no_model_names.py` fails when product code names a model id or family. `config.py` (default
  ids, owner rule 7), `model_profiles/` and `experiments/` are exempt; the remaining names sit in files other
  streams own and are listed in its `KNOWN` table, one entry per file and name; it fails on a stale entry, but
  a further use of a listed name in the same file is not caught.

## Adding a profile

One JSON file in `src/pimlo/model_profiles/`, named after the model id with "/" replaced by "__":

    {"model": "<exact id>", "notes": "<where the values come from>",
     "reasoning_off": {"temperature": 0.7}, "reasoning_on": {}}

Each mode's fields are merged into the request body. `model`, `messages`, `response_format`,
`max_tokens`, `stream` and `stream_options` are refused.

## Does "none" really turn thinking off?

LM Studio reports thinking in two places: `message.reasoning_content` (streamed as
`delta.reasoning_content`) and `usage.completion_tokens_details.reasoning_tokens`. `PlanResult.reasoning`
already carries the first. Neither reaches the turn result; that needs `slow_brain.py`, which another
stream owns, so it is left for later.

One request per loaded model on aspen (2026-11-10), thinking off:

| Model | reasoning_content | reasoning_tokens |
|---|---|---|
| ternary-bonsai-2-9b | empty | 0 |
| ornith-1.5-35b-a3b | empty | 0 |
| google/gemma-4-26b-a4b-qat | not checked (not loaded; loading it would have been a heavy job on aspen) | |

Rerun (key from `~/.config/pimlo/secrets.env`; repeat per model):

    set -a; . ~/.config/pimlo/secrets.env; set +a
    curl -s -H "Authorization: Bearer $BONSAI_SERVER_API_KEY" -H 'Content-Type: application/json' \
      http://100.64.0.1:1234/v1/chat/completions -d '{"model": "ternary-bonsai-2-9b",
      "messages": [{"role": "user", "content": "What is 17*23? Reply in JSON."}],
      "reasoning_effort": "none", "max_tokens": 300, "response_format": {"type": "json_schema",
      "json_schema": {"name": "a", "schema": {"type": "object",
      "properties": {"answer": {"type": "integer"}}, "required": ["answer"]}}}}' \
      | python3 -c 'import json,sys; d=json.load(sys.stdin); m=d["choices"][0]["message"]; print(repr(m.get("reasoning_content")), d["usage"].get("completion_tokens_details"))'

## Other model-dependent behaviour (reported, not changed)

- Routing, kept: operator turns and stuck escalations go to the escalation model (audit 4.3, 4.4).
- Laya fast layer, kept: an in-process library with its own constraints (audit 4.13, 4.14).
- Tuned on one model, applied to all: the 1024-token reply cap (4.5, Gemma runaways), reply key aliases
  (4.6, Gemma's misspellings), the closed reply schema (4.7), the read-example sentence (4.9), old thoughts
  left out (4.10), one-line JSON (4.11), notebook thinking-aloud refusals (4.12), image scale 3x (4.15).
- `config.py`: `bonsai_server_api_key` names a model family for the LM Studio key; `planner_timeout_s`
  180 s was sized on the 9B and Gemma.
- `slow_brain.py` always asks for thinking off; with thinking on, the 1024-token cap would cut replies.
- `admin_static/app.js` shortens model ids for display from a pattern like "35b"; an id without a size
  falls back to its last path segment.
