# Compact reply schema on bt0 (2026-11-12)

## Why

The bt0 llama-swap server's grammar engine allows at most 8 `anyOf` alternatives and refused pimlo's reply
schema on every call (`anyOf alternatives would run 12 parallel matches (limit 8)`,
[2026-11-llama-swap.md](2026-11-llama-swap.md)). The notebook operations are an `anyOf` of 10 per-op objects
(`slow_brain._notebook_op`), and the routine op nests the 3-way press `anyOf`.

## The change

- `"compact_schema": true` in a profile or a provider sends the notebook operations as **one** object: an `op`
  enum of the 10 ops plus every op's fields, all optional. The keys are ordered (`slow_brain._COMPACT_ORDER`:
  id, ids, kind, name, address, presses, question, options, text, evidence, delta) so that each op's own fields
  come in its writing order. That is what broke the old flat op object (it put "name" before "text", and 85 of
  98 constrained edits were refused, [2026-11-move-and-see.md](2026-11-move-and-see.md)). The largest `anyOf`
  left is the 3-way press item.
- A provider's `compact_schema` (or `strict_schema`) is the default for all its models; a profile's own value wins.
  `providers/bt0.json` sets `compact_schema: true`.
- The parser is unchanged: it reads each op's fields by name, so a compact reply is the same JSON as a default one.
  Tests check that both variants accept the same replies and that the default schema is byte-identical to before.
- Trade-off: in the compact form only "op" is required, so the grammar no longer enforces each op's own required fields or keeps out another op's fields. A reply like {"op": "vote", "id": "p1"} is accepted by the server and refused by the notebook with a feedback line, as any malformed op is; a field from another op is ignored.
- Every other model keeps today's schema. The compact form stays opt-in because the per-op `anyOf` is what made
  gemma write edits correctly.

## What was run

`docs/measurements/llama_swap_check.py` from a scratch copy on apple (never the live service), through
`PlannerClient`, with archived turns of run `pokemon-ornith-gemma-fre-20261111-161647` (Game Boy, grid every
16 px), thinking off, `max_tokens` 1024, streamed. 5 requests in total (budget 6).

```
rsync -a --delete --exclude .venv --exclude .git --exclude '__pycache__' --exclude '.superpowers' \
    /Users/you/orca/workspaces/pimlo/schema-modes/ apple:tmp/pimlo-bt0-check/
ssh apple 'cd ~/tmp/pimlo-bt0-check && uv run python docs/measurements/llama_swap_check.py --model bt0/qwen3.8-flash-next --turns 1'
ssh apple 'cd ~/tmp/pimlo-bt0-check && uv run python docs/measurements/llama_swap_check.py --model bt0/qwen3.8-flash-next --turns 2'
ssh apple 'cd ~/tmp/pimlo-bt0-check && uv run python docs/measurements/llama_swap_check.py --model bt0/gpt-oss-120b --turns 1'
```

The fifth request (gpt-oss, the same latest prompt without an image) was a one-off inline call of the same
`PlannerClient.complete_json` with `image_png=None`.

## Results

| # | Model | Image | Loaded before | Latency s | TTFT s | Prompt tok | Completion tok | Reasoning chars | Valid |
|---|---|---|---|---|---|---|---|---|---|
| 1 | qwen3.8-flash-next | yes | loaded | 4.88 | 2.87 | 4161 | 149 | 0 | yes |
| 2 | qwen3.8-flash-next | yes (same prompt) | loaded | 2.40 | 0.42 | 4161 | 149 | 0 | yes |
| 3 | qwen3.8-flash-next | no (same prompt) | loaded | 3.13 | 1.45 | 3949 | 124 | 0 | yes |
| 4 | gpt-oss-120b | yes | unloaded | — | — | — | — | — | HTTP 500 `image input is not supported - hint: ... provide the mmproj` |
| 5 | gpt-oss-120b | no | loaded | 10.29 | 7.89 | 3852 | 124 | 297 | yes |

- **Schema:** the server accepted the compact schema on every call; 4 of 4 replies that reached a model were
  valid with no problems.
- **Vision:** qwen3.8-flash-next accepts the screenshot: the image adds 212 prompt tokens (4161 against 3949).
  gpt-oss-120b has no vision on this server (no `mmproj`), so it cannot play pimlo; its profile is
  `not_working`.
- **Cold load:** not measured. qwen was already loaded. gpt-oss was unloaded before request 4, and the server
  loaded it while handling that request even though it then refused the image, so request 5 found it loaded;
  the refused request's time was not recorded.
- **Reasoning:** qwen writes none with thinking off (`enable_thinking: false`). gpt-oss at `reasoning_effort: low`
  wrote 297 characters of reasoning before its reply.
- **Outcome:** `bt0/qwen3.8-flash-next` is no longer `not_working`. `bt0/gpt-oss-120b` is `not_working` (no images).

## Model picker

The local LM Studio group is named from config (`PIMLO_LMSTUDIO_LABEL`, "aspen" in `deploy/apple/com.bcraig.pimlo.agent.plist`; the planner URL's host when unset). Prices read "$0.10/$0.50 per M", options show only the model name, and the selected model's note (price, loaded, not working yet) is on its own line under each select. Screenshots with the real catalog and stubbed API replies (the "open" ones show the slow select as a list):

- [models-1440.png](2026-11-schema-modes/models-1440.png), [models-open-1440.png](2026-11-schema-modes/models-open-1440.png)
- [models-390.png](2026-11-schema-modes/models-390.png), [models-open-390.png](2026-11-schema-modes/models-open-390.png)
