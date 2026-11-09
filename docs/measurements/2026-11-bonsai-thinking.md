# Bonsai 2 27B thinking control on LM Studio (2026-11-08)

Prompt: `ram_naming.build_prompt` on the first 3 steps of `~/.local/share/pimlo/experiments/recording.json`
(raw addresses, no labels), experiment SYSTEM text and SCHEMA; 7969 prompt tokens as measured.
Server: aspen LM Studio, `ternary-bonsai-2-27b`. Per-call cap 600 s. The server was also serving
other requests, so latencies are indicative.

Server log (`~/.lmstudio/server-logs/2026-11/2026-11-08.1.log`) for every call with a non-"none" level:
`Reasoning setting 'medium' is not supported by model 'prism-ml/Ternary-Bonsai-2-27B-gguf/Ternary-Bonsai-2-27B-Q2_0.gguf'. Supported settings: 'on', 'off'. Falling back to reasoning setting 'on'.`
(same for `'low'`). So effort levels are ignored; the model setting is on/off only.

| Variant | Calls | Latency | Completion tokens | JSON ok |
|---|---|---|---|---|
| a. current (`reasoning_effort: medium`, thinking sampling) | 1 | >600 s, stopped | n/a (cut off; 7.7k+ reasoning tokens seen server-side) | no |
| b. `reasoning_effort: low` | not run | n/a | n/a | server log shows it falls back to on |
| c. `chat_template_kwargs.enable_thinking=false` | 1 | >600 s, stopped | n/a | no: log shows request carried it and thinking stayed on |
| d. `max_tokens` 4096, current settings | 1 | ~600 s | 4096 (all reasoning) | no: empty content |
| d. `max_tokens` 8192 | not run | n/a | n/a | would truncate the same way (thinking alone used 7.7k+) |
| e. `reasoning_effort: "off"` | 3 | HTTP 400 | n/a | no |
| f. `reasoning_effort: "none"`, thinking sampling | 3 | 83 s, 53 s, 34 s | 779, 675, 438 | 3/3 |
| g. `reasoning_effort: "none"`, instruct sampling (T 0.7, top_p 0.8, top_k 20, min_p 0, presence 1.5) | 3 | 52 s, 58 s, 71 s | 707, 782, 764 | 3/3 |

Answer sense (f, g): plausible, schema-valid hypotheses (horizontal position / direction state,
input-related bytes), but loosely worded, some hallucinated ("inventory") and some malformed
address strings ("0xC3A0-0x5E4"). Not scored against truth here.

## Recommendation
Send `reasoning_effort: "none"` (the only value LM Studio maps to reasoning off) together with
PrismML's instruct sampling. Latency falls from 10+ minutes to about a minute, dominated by prompt
prefill. Do not rely on `enable_thinking`, `low`/`medium`, or a small `max_tokens`.
`PlannerClient.complete_json(..., reasoning="off")` does this; default `"on"` keeps old behaviour.
