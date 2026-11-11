"""Replay archived bot turns against an LM Studio model and record timing and reply validity.

Each archived turn (its system text, user text and gridded screenshot) is sent through pimlo's own
PlannerClient with the live turn's schema, token cap and reasoning setting, one call at a time in
archive order, so the request matches a live turn. Per turn it logs latency, time to first token,
token counts, finish reason, whether the reply has exactly the schema's keys, and any error. The
first turn of each run is warm-up and is left out of the summary. Analysis-only tooling: it writes
only the --out JSONL file and sends only the HTTP calls to the model server.

    uv run python docs/measurements/model_scout_bench.py HISTORY_DIR --segment STEM --model MODEL_ID --out OUT.jsonl
        [--n 20] [--skip 0] [--stride 1] [--url http://100.64.0.1:1234] [--timeout 180]
        [--buttons B,SELECT,START,UP,DOWN,LEFT,RIGHT,A]
    uv run python docs/measurements/model_scout_bench.py --self-test
    uv run python docs/measurements/model_scout_bench.py --summary OUT.jsonl

STEM is the archive segment's file name as pimlo's replay reads it, e.g. turns-20261111-02.jsonl
(the .gz suffix is optional on disk; the stem keeps .jsonl).
"""

import argparse
import base64
import io
import json
import math
import statistics
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo.config import load_settings
from pimlo.planner_client import PlannerClient, ReplyCutOff
from pimlo.platform import Platform
from pimlo.replay import iter_records
from pimlo.screen import grid_png
from pimlo.slow_brain import MAX_REPLY_TOKENS, schema

FPS = 59.73
DEFAULT_BUTTONS = "B,SELECT,START,UP,DOWN,LEFT,RIGHT,A"


def p90(xs):
    """Nearest-rank 90th percentile, ignoring None; None when empty."""
    xs = sorted(x for x in xs if x is not None)
    return xs[math.ceil(0.9 * len(xs)) - 1] if xs else None


def median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def key_problems(data, sch):
    """Missing or extra reply keys as short strings; empty when the reply is valid."""
    missing = sorted(set(sch["required"]) - set(data))
    extra = sorted(set(data) - set(sch["properties"]))
    return [f"missing {k}" for k in missing] + [f"extra {k}" for k in extra]


def decode_tok_s(completion_tokens, latency_s, ttft_s):
    """Tokens per second after the first token; None when a value is missing or the time is zero."""
    if completion_tokens is None or latency_s is None or ttft_s is None:
        return None
    denom = latency_s - ttft_s
    return completion_tokens / denom if denom > 0 else None


def usable(rec):
    frame = rec.get("frame")
    system = rec.get("system")
    return (rec.get("error") is None and isinstance(frame, dict) and "png" in frame
            and isinstance(system, dict) and "text" in system and isinstance(rec.get("user"), str))


def run_turn(client, i, rec, buttons):
    """One replayed turn as a result row. A failed call is recorded, never raised."""
    row = {"i": i, "t_record": rec["t"], "model": client.model, "orig_model": rec.get("model"),
           "orig_latency_s": rec.get("latency_s"), "orig_completion_tokens": rec.get("completion_tokens")}
    try:
        frame = np.asarray(Image.open(io.BytesIO(base64.b64decode(rec["frame"]["png"]))).convert("RGB"),
                           dtype=np.uint8)
        platform = Platform(buttons, FPS, frame.shape[1], frame.shape[0])
        sch = schema(platform.buttons)
        res = client.complete_json(rec["system"]["text"], [rec["user"]], grid_png(frame, every=platform.grid_px),
                                   sch, max_tokens=MAX_REPLY_TOKENS, reasoning="off", on_partial=lambda s: None)
        problems = key_problems(res.data, sch)
        row |= {"latency_s": res.latency_s, "ttft_s": res.ttft_s, "prompt_tokens": res.prompt_tokens,
                "completion_tokens": res.completion_tokens, "tokens_per_s": res.tokens_per_s,
                "finish_reason": res.finish_reason, "reasoning_chars": len(res.reasoning or ""),
                "valid": not problems, "problems": problems, "error": None}
    except Exception as e:  # one failed turn must not stop the run
        row |= {"latency_s": getattr(e, "latency_s", None), "ttft_s": getattr(e, "ttft_s", None),
                "prompt_tokens": getattr(e, "prompt_tokens", None),
                "completion_tokens": getattr(e, "completion_tokens", None), "tokens_per_s": None,
                "finish_reason": "length" if isinstance(e, ReplyCutOff) else None, "reasoning_chars": 0,
                "valid": False, "problems": [], "error": str(e) or type(e).__name__}
    row["decode_tok_s"] = decode_tok_s(row["completion_tokens"], row["latency_s"], row["ttft_s"])
    row["wall_t"] = time.time()
    return row


def fmt(x):
    return "-" if x is None else f"{x:.2f}"


def model_summary(rs):
    def col(k):
        return [r.get(k) for r in rs]

    return {"n": len(rs), "errors": sum(r["error"] is not None for r in rs),
            "valid": sum(bool(r["valid"]) for r in rs),
            "latency_s_median": median(col("latency_s")), "latency_s_p90": p90(col("latency_s")),
            "ttft_s_median": median(col("ttft_s")), "ttft_s_p90": p90(col("ttft_s")),
            "completion_tokens_median": median(col("completion_tokens")),
            "decode_tok_s_median": median(col("decode_tok_s")),
            "max_reasoning_chars": max((r.get("reasoning_chars") or 0 for r in rs), default=0),
            "finish_length": sum(r.get("finish_reason") == "length" for r in rs)}


def show_summary(path, model=None):
    """Summary per model over the rows of the file, excluding each run's warm-up turn (i == 0)."""
    rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    groups = {}
    for r in rows:
        if r.get("i") != 0:
            groups.setdefault(r["model"], []).append(r)
    if model is not None and model not in groups:
        print(f"no rows for {model} in {path}")
    for m, rs in groups.items():
        if model is None or m == model:
            print(m, json.dumps(model_summary(rs)))


def select(kept, skip, stride, n):
    """Every stride-th kept record from skip, at most n. Stride > 1 spaces turns apart (e.g. escalation
    turns) so the server's prompt cache cannot reuse the previous turn's prompt."""
    return kept[skip::stride][:n]


def run(args):
    recs = [r for r in iter_records([Path(args.history_dir)], {args.segment}) if usable(r)]
    batch = select(recs, args.skip, args.stride, args.n)
    print(f"{len(recs)} usable records in {args.segment}; running {len(batch)} from skip {args.skip} "
          f"stride {args.stride}")
    client = PlannerClient(args.url, args.model, load_settings().bonsai_server_api_key, args.timeout)
    buttons = tuple(args.buttons.split(","))
    with open(args.out, "a") as f:
        for i, rec in enumerate(batch):
            row = run_turn(client, i, rec, buttons)
            f.write(json.dumps(row) + "\n")
            f.flush()
            err = f" error: {row['error']}" if row["error"] else ""
            print(f"turn {i}: latency {fmt(row['latency_s'])}s ttft {fmt(row['ttft_s'])}s "
                  f"completion {row['completion_tokens']} valid {row['valid']}{err}")
    show_summary(args.out, args.model)


def self_test():
    assert p90(range(1, 11)) == 9
    assert p90([5]) == 5
    assert p90([None, 2, 1]) == 2
    assert p90([]) is None
    assert median([1, 2, 3, 4]) == 2.5
    assert median([None]) is None
    sch = {"required": ["a"], "properties": {"a": {}, "b": {}}}
    assert key_problems({"a": 1, "b": 2}, sch) == []
    assert key_problems({"b": 2}, sch) == ["missing a"]
    assert key_problems({"a": 1, "c": 3}, sch) == ["extra c"]
    assert decode_tok_s(None, 2.0, 1.0) is None
    assert decode_tok_s(10, None, 1.0) is None
    assert decode_tok_s(10, 2.0, None) is None
    assert decode_tok_s(10, 1.0, 1.0) is None
    assert decode_tok_s(10, 3.0, 1.0) == 5.0
    assert select(list(range(10)), 0, 3, 3) == [0, 3, 6]
    assert select(list(range(10)), 2, 1, 2) == [2, 3]
    print("self-test ok")


def main(argv=None):
    p = argparse.ArgumentParser(description="Replay archived pimlo turns against an LM Studio model.")
    p.add_argument("history_dir", nargs="?")
    p.add_argument("--segment")
    p.add_argument("--model")
    p.add_argument("--out")
    p.add_argument("--n", type=int, default=20)
    p.add_argument("--skip", type=int, default=0)
    p.add_argument("--stride", type=int, default=1,
                   help="replay every K-th kept turn (K > 1 spaces turns apart so the server's prompt "
                        "cache cannot reuse the previous turn's prompt, e.g. for escalation turns)")
    p.add_argument("--url", default="http://100.64.0.1:1234")
    p.add_argument("--timeout", type=float, default=180)
    p.add_argument("--buttons", default=DEFAULT_BUTTONS)
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--summary", metavar="FILE")
    a = p.parse_args(argv)
    if a.self_test:
        self_test()
        return 0
    if a.stride < 1:
        p.error("--stride must be at least 1")
    if a.summary:
        show_summary(a.summary)
        return 0
    missing = [flag for flag, v in (("HISTORY_DIR", a.history_dir), ("--segment", a.segment),
                                    ("--model", a.model), ("--out", a.out)) if v is None]
    if missing:
        p.error("required: " + ", ".join(missing))
    run(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
