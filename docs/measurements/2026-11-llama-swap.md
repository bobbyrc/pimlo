# bt0 llama-swap check: qwen3.8-flash-next (2026-11-12)

> Follow-up (2026-11-12): with the compact reply schema (compact_schema, set by providers/bt0.json) the server accepts pimlo's schema; qwen3.8-flash-next now works. See [2026-11-schema-modes.md](2026-11-schema-modes.md).

## What was run

- Model: `bt0/qwen3.8-flash-next`, served by the bt0 llama-swap provider (`providers/bt0.json`, basic auth).
- Script: `docs/measurements/llama_swap_check.py`, run from a scratch copy on apple, through `PlannerClient`.
- Inputs: the last 4 archived turns of run `pokemon-ornith-gemma-fre-20261111-161647`, each with its
  screenshot (grid every 16 px). Turn 5 repeats turn 4's prompt with no image.
- Reasoning off (`reasoning_off`: `chat_template_kwargs.enable_thinking: false`), `max_tokens` 1024,
  streamed, 180 s timeout.

Rerun (from the repo root on hyperion):

```
rsync -a --delete --exclude .venv --exclude .git --exclude '__pycache__' --exclude '.superpowers' \
    /Users/you/orca/workspaces/pimlo/llama-swap-provider/ apple:tmp/pimlo-bt0-check/
ssh apple 'cd ~/tmp/pimlo-bt0-check && uv run python docs/measurements/llama_swap_check.py'
```

## Result

Model status before turn 1: `loaded` (the server reported it already loaded). A cold load was not
measured, so the 180 s planner timeout is unverified for a cold load.

| Turn | Image | Outcome |
|---|---|---|
| 1 | yes | error: `json_schema not supported: anyOf alternatives would run 12 parallel matches (limit 8)` |
| 2 | yes | same error |
| 3 | yes | same error |
| 4 | yes | same error |
| 5 | no | same error |

The server's engine refused the reply schema on every call, before any tokens were generated. So:

- Latency, time to first token, token counts, finish reason and reasoning length: not available (no reply).
- Schema validity: 0 of 5.
- Vision: not measured. The request never reached the model, so there is no prompt-token difference
  and no description of the screen.
- Thinking output: not measured.

The cause is the reply schema, not the image or the credentials. pimlo's reply schema lists the notebook operations as an `anyOf` with one alternative per operation (10 of them, `slow_brain._NOTEBOOK_OP`, so the constrained grammar fixes each operation's key order; see AGENTS.md, Response schema keys), and the presses as a smaller `anyOf` of 3; this server's grammar engine allows at most 8 alternatives and counted 12. The schema is shared by every model and lives in `slow_brain.py`, which this change does not touch. Options for a follow-up: a per-profile switch that sends a looser schema (for example the notebook operations as one object) to engines with such a limit, or asking the server's owner to raise the limit. Until then the profile is marked `not_working`.
