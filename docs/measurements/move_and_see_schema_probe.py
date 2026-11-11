"""Schema probe: does the production slow-brain schema work on each candidate model?

Sends one real production turn prompt (system + user text + turn.png) to the planner with the production
SCHEMA and reasoning off, four times: bonsai, gemma, bonsai, gemma. Each call is recorded as one JSON line:
latency, tokens, ok/error, the top-level keys returned, whether they are all in slow_brain.KEYS, the keys of
each notebook op, and what slow_brain.parse reports as problems.

Run from the repo root:
    uv run python docs/measurements/move_and_see_schema_probe.py --out SCHEMA_PROBE.jsonl
    uv run python docs/measurements/move_and_see_schema_probe.py --dry    # builds the requests, no server call

Exactly 4 live calls, starts at least GAP_S apart, never retried. A failed call does not stop the rest.
"""

import argparse
import copy
import dataclasses
import hashlib
import json
import time
from datetime import datetime
from pathlib import Path

from pimlo import slow_brain
from pimlo.config import load_settings
from pimlo.notebook import Notebook
from pimlo.planner_client import PlanResult, PlannerClient, _messages

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

PROMPT_DIR = Path("/private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-night-bench/"
                  "f7e6e9d6-3211-49ce-9d18-d17c52b345ec/scratchpad/bench-treatment-data/runs/"
                  "first-run-20261110-024112")
MODELS = ["ternary-bonsai-2-9b", "google/gemma-4-26b-a4b-qat", "ternary-bonsai-2-9b", "google/gemma-4-26b-a4b-qat"]
GAP_S = 31.0  # at least 30 s between call starts
TIMEOUT_S = 180.0
DEFAULT_OUT = Path("/private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-move-and-see/"
                   "0da6d979-0554-4d03-a0e0-7844bbdbe1d1/scratchpad/schema_probe.jsonl")


def load_prompt() -> tuple[str, str, bytes]:
    record = json.loads((PROMPT_DIR / "last_prompt.json").read_text(encoding="utf-8"))
    png = (PROMPT_DIR / "turn.png").read_bytes()
    return record["system"], record["user"], png


def row_for(model: str, start: datetime, prompt_id: str, res: PlanResult | None, error: str | None) -> dict:
    row = {"model": model, "t_start": start.isoformat(timespec="seconds"), "prompt": prompt_id, "latency_s": None,
           "prompt_tokens": None, "completion_tokens": None, "ok": error is None, "error": error,
           "top_keys": None, "all_keys_in_KEYS": None, "notebook_op_keys": None, "problems": None}
    if res is not None:
        data = res.data
        keys = list(data.keys())
        ops = data.get("notebook") if isinstance(data.get("notebook"), list) else []
        row.update(latency_s=round(res.latency_s, 3), prompt_tokens=res.prompt_tokens,
                   completion_tokens=res.completion_tokens, top_keys=keys,
                   all_keys_in_KEYS=all(k in slow_brain.KEYS for k in keys),
                   notebook_op_keys=[list(op.keys()) for op in ops if isinstance(op, dict)],
                   notebook_ops=ops,
                   problems=slow_brain.parse(data, Notebook(platform=GB), GB).problems)
    return row


def dry_check(system: str, user: str, png: bytes) -> None:
    msgs = _messages(system, user, png)
    json.dumps({"messages": msgs, "response_format": {"type": "json_schema",
                "json_schema": {"name": "plan", "schema": slow_brain.schema(GB.buttons)}}})
    assert [f.name for f in dataclasses.fields(PlanResult)][0] == "data"
    assert msgs[0]["role"] == "system" and msgs[-1]["content"][1]["type"] == "image_url"
    print(f"dry ok: system={len(system)} chars, user={len(user)} chars, png={len(png)} bytes, "
          f"models={MODELS}, schema keys={list(slow_brain.schema(GB.buttons)['properties'])}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default=str(DEFAULT_OUT), help="JSONL file to write (overwritten)")
    p.add_argument("--dry", action="store_true", help="build the requests only; no server call")
    p.add_argument("--models", default=",".join(MODELS), help="comma-separated models, one call each")
    p.add_argument("--nudge", default="", help="text appended to the user prompt (e.g. to ask for an edit op)")
    a = p.parse_args()
    system, user, png = load_prompt()
    user = user + ("\n\n" + a.nudge if a.nudge else "")
    prompt_id = hashlib.sha256((system + user).encode()).hexdigest()[:12]  # the file is rewritten by live benches
    if a.dry:
        dry_check(system, user, png)
        return

    s = load_settings()
    base = PlannerClient(s.planner_url, s.slow_model, s.bonsai_server_api_key, TIMEOUT_S)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    last_start = None
    with out.open("w") as fh:
        for model in a.models.split(","):
            if last_start is not None:
                wait = GAP_S - (time.monotonic() - last_start)
                if wait > 0:
                    time.sleep(wait)
            client = copy.copy(base)  # per-call model, as SlowBrain.take_turn does
            client.model = model
            start = datetime.now()
            last_start = time.monotonic()
            res, error = None, None
            try:
                res = client.complete_json(system, user, png, slow_brain.schema(GB.buttons), reasoning="off")
            except Exception as e:  # record and move on; never retry
                error = f"{type(e).__name__}: {e}"
            row = row_for(model, start, prompt_id, res, error)
            line = json.dumps(row, ensure_ascii=False)
            fh.write(line + "\n")
            fh.flush()
            print(line, flush=True)


if __name__ == "__main__":
    main()
