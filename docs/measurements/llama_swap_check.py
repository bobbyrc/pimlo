"""Check the bt0 llama-swap server with real archived pimlo prompts: latency, schema validity, vision, thinking.

Sends --turns turns (1-5) through PlannerClient to one remote model. With N == 1 there is one turn: the last
archived turn with its screenshot. With N >= 2 the turns are the last N-1 archived turns, each with its
screenshot, then one extra turn repeating the last of those prompts with no image, so the prompt-token
difference shows whether the image was counted. The bt0 server and its basic-auth secret are read by pimlo
itself; this script never prints the prompts, headers or secret.

Run from the repo root on apple (the archive and the secret live there):
    rsync -a --delete --exclude .venv --exclude .git --exclude '__pycache__' --exclude '.superpowers' \
        /Users/you/orca/workspaces/pimlo/schema-modes/ apple:tmp/pimlo-bt0-check/
    ssh apple 'cd ~/tmp/pimlo-bt0-check && uv run python docs/measurements/llama_swap_check.py --model bt0/qwen3.8-flash-next --turns 3'

Options: --run-dir, --history-root, --model (default bt0/qwen3.8-flash-next), --turns (default 5, 1-5).
Output: one JSON line per turn, plus lines before turn 1 with the schema variant and the model's status on the server.
"""

import argparse
import base64
import io
import json
import sys
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo import model_profiles, planner_client, slow_brain
from pimlo.config import load_settings
from pimlo.notebook import Notebook
from pimlo.planner_client import PlannerClient, PlannerError, auth_header
from pimlo.platform import Platform
from pimlo.replay import history_dirs, iter_records
from pimlo.screen import grid_png

DEFAULT_RUN = Path.home() / ".local/share/pimlo/runs/pokemon-ornith-gemma-fre-20261111-161647"
DEFAULT_ROOT = Path("/Volumes/Data/pimlo/history")
# The same Game Boy platform the tests build (tests/test_prompts.py): 160x144 gives a grid every 16 px.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144,
              ((0xC000, 0x2000), (0xFF80, 0x7F)))


def model_status(prov: dict) -> None:
    """One GET of the server's model list; prints only the upstream model's id and status."""
    auth, _ = auth_header(prov)
    req = urllib.request.Request(prov["base_url"].rstrip("/") + "/models", headers={"Authorization": auth})
    with planner_client._OPENER.open(req, timeout=30) as resp:
        data = json.loads(resp.read())
    for entry in data.get("data", []):
        if isinstance(entry, dict) and entry.get("id") == prov["model"]:
            print(json.dumps({"loaded_before_turn_1": {"id": entry.get("id"), "status": entry.get("status")}}))
            return
    print(json.dumps({"loaded_before_turn_1": {"id": prov["model"], "status": "not listed"}}))


def frame_array(png_b64: str) -> np.ndarray:
    return np.array(Image.open(io.BytesIO(base64.b64decode(png_b64))).convert("RGB"))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--run-dir", type=Path, default=DEFAULT_RUN)
    p.add_argument("--history-root", type=Path, default=DEFAULT_ROOT)
    p.add_argument("--model", default="bt0/qwen3.8-flash-next")
    p.add_argument("--turns", type=int, default=5)
    a = p.parse_args(argv)
    if not 1 <= a.turns <= 5:
        p.error("--turns must be between 1 and 5")
    need = max(1, a.turns - 1)

    # Shape check: print the keys of one record only, not its contents.
    records = [r for r in iter_records(history_dirs(a.run_dir, a.history_root))
               if isinstance(r.get("system"), dict) and isinstance(r["system"].get("text"), str)
               and isinstance(r.get("user"), str) and isinstance(r.get("frame"), dict)
               and isinstance(r["frame"].get("png"), str)]
    if len(records) < need:
        print(f"need {need} archived turns with system text, user text and a frame; found {len(records)}", file=sys.stderr)
        return 1
    picked = records[-need:]
    print(json.dumps({"record_keys": sorted(records[-1].keys())}))

    plan = [(r, True) for r in picked]
    if a.turns >= 2:
        plan.append((picked[-1], False))

    prov = model_profiles.provider(a.model)
    if prov is None:
        print(f"{a.model} is not a remote model in the profiles", file=sys.stderr)
        return 1
    model_status(prov)
    strict, compact = model_profiles.strict_schema(a.model), model_profiles.compact_schema(a.model)
    print(json.dumps({"schema": {"strict": strict, "compact": compact}}))

    settings = load_settings()
    client = PlannerClient(settings.planner_url, a.model, None, 180.0)
    schema = slow_brain.schema(GB.buttons, strict=strict, compact=compact)

    for n, (rec, with_image) in enumerate(plan, start=1):
        row = {"turn": n, "image": with_image}
        png = grid_png(frame_array(rec["frame"]["png"]), every=GB.grid_px) if with_image else None
        try:
            res = client.complete_json(rec["system"]["text"], rec["user"], png, schema,
                                       max_tokens=slow_brain.MAX_REPLY_TOKENS, reasoning="off",
                                       on_partial=lambda s: None)
        except PlannerError as e:
            row["error"] = str(e)
            print(json.dumps(row))
            continue
        sd = slow_brain.parse(res.data, Notebook(platform=GB), GB)
        row.update({
            "latency_s": round(res.latency_s, 2),
            "ttft_s": None if res.ttft_s is None else round(res.ttft_s, 2),
            "prompt_tokens": res.prompt_tokens,
            "completion_tokens": res.completion_tokens,
            "finish_reason": res.finish_reason,
            "reasoning_chars": len(res.reasoning or ""),
            "trailing_text": res.trailing_text,
            "valid": not sd.problems,
            "problems": sd.problems,
            "thought": sd.thought[:200],
        })
        print(json.dumps(row, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
