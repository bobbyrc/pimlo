"""Replay archived bot turns against a model (LM Studio, or a remote profile in pimlo's model_profiles) and record timing, cost and reply validity.

Each archived turn (its system text, user text and gridded screenshot) is sent through pimlo's own
PlannerClient with the live turn's schema, token cap and reasoning setting, one call at a time in
archive order, so the request matches a live turn. Per turn it logs latency, time to first token,
token counts, finish reason, whether the reply has exactly the schema's keys, and any error. The
first turn of each run is warm-up and is left out of the summary. Analysis-only tooling: it writes
only the --out JSONL file and sends only the HTTP calls to the model server.

A remote model (a profile with `provider`) is called at the profile's base_url with its key, read by
PlannerClient from the environment or ~/.config/pimlo/secrets.env and never printed; --url is then
ignored. Each row records the provider-reported cost (`cost_usd`; `cost_reported` is None when the
provider sent no usage.cost and the profile price was used), cached prompt tokens, reasoning tokens
and reasoning characters. The run stops before the next turn once its spend reaches --max-usd or
after --max-errors failed turns in a row. --provider-order pins OpenRouter to those providers for this
run only (the request's provider object gains order and allow_fallbacks false); a failed row records
first_object_ok, whether the reply's first JSON object alone was valid.
Cost is known only for calls whose usage arrives; a call that times out or breaks mid-stream counts $0 here
although the provider may bill it, so the provider's own usage counter is the authority.

    uv run python docs/measurements/model_scout_bench.py HISTORY_DIR --segment STEM --model MODEL_ID --out OUT.jsonl
        [--n 20] [--skip 0] [--stride 1] [--url http://100.64.0.1:1234] [--timeout 180]
        [--buttons B,SELECT,START,UP,DOWN,LEFT,RIGHT,A] [--max-usd 0.25] [--max-errors 3]
        [--provider-order SLUGS]
    uv run python docs/measurements/model_scout_bench.py --self-test
    uv run python docs/measurements/model_scout_bench.py --summary OUT.jsonl

STEM is the archive segment's file name as pimlo's replay reads it, e.g. turns-20261111-02.jsonl.
The .gz suffix may be given or left off.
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
from pimlo.model_profiles import strict_schema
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


def first_object_ok(content: str, sch: dict | None):
    """Whether the reply's first JSON object alone has exactly the schema's keys; None when unknown (no schema)."""
    if sch is None:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(content.lstrip())
    except ValueError:
        return False
    return isinstance(obj, dict) and not key_problems(obj, sch)


def usable(rec):
    frame = rec.get("frame")
    system = rec.get("system")
    return (rec.get("error") is None and isinstance(frame, dict) and "png" in frame
            and isinstance(system, dict) and "text" in system and isinstance(rec.get("user"), str))


def segment_stem(name: str) -> str:
    """The stem pimlo's replay matches: the on-disk name without its .gz suffix."""
    return name.removesuffix(".gz")


class TeeClient(PlannerClient):
    """PlannerClient that also keeps, per call, the raw stream's last usage dict, its provider name and the
    characters of any reasoning delta (OpenRouter sends `reasoning`, LM Studio `reasoning_content`)."""

    last_usage: dict = {}
    last_provider: str | None = None
    last_reasoning_chars: int = 0
    last_content: str = ""
    provider_order: list[str] | None = None

    def _post(self, url, payload, headers, deadline, on_line=None):
        self.last_usage, self.last_provider, self.last_reasoning_chars = {}, None, 0
        self.last_content = ""
        if self.provider_order:
            body = json.loads(payload)
            prov = body.get("provider") if isinstance(body.get("provider"), dict) else {}
            body["provider"] = prov | {"order": list(self.provider_order), "allow_fallbacks": False}
            payload = json.dumps(body).encode()
        if on_line is None:
            return super()._post(url, payload, headers, deadline, None)

        def tee(line):
            try:
                s = line.strip()
                if s.startswith(b"data:") and s[5:].strip() != b"[DONE]":
                    try:
                        chunk = json.loads(s[5:].strip())
                    except ValueError:
                        chunk = None
                    if isinstance(chunk, dict):
                        if isinstance(chunk.get("usage"), dict):
                            self.last_usage = {**self.last_usage, **chunk["usage"]}
                        if isinstance(chunk.get("provider"), str) and self.last_provider is None:
                            self.last_provider = chunk["provider"]
                        for item in chunk.get("choices") or []:
                            delta = item.get("delta") if isinstance(item, dict) else None
                            if isinstance(delta, dict):
                                if isinstance(delta.get("content"), str):
                                    self.last_content += delta["content"]
                                for k in ("reasoning", "reasoning_content"):
                                    if isinstance(delta.get(k), str):
                                        self.last_reasoning_chars += len(delta[k])
            except Exception:
                pass  # a malformed chunk is pimlo's parser's to report
            on_line(line)  # pimlo's own parser still sees every line and raises as before

        return super()._post(url, payload, headers, deadline, tee)


def usage_details(usage: dict) -> dict:
    """Cached prompt tokens, reasoning tokens and the provider's own cost; None where the usage lacks them."""
    prompt = usage.get("prompt_tokens_details")
    completion = usage.get("completion_tokens_details")
    cost = usage.get("cost")
    return {"cached_tokens": prompt.get("cached_tokens") if isinstance(prompt, dict) else None,
            "reasoning_tokens": completion.get("reasoning_tokens") if isinstance(completion, dict) else None,
            "cost_reported": cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None}


def run_turn(client, i, rec, buttons, costs):
    """One replayed turn as a result row. A failed call is recorded, never raised."""
    row = {"i": i, "t_record": rec["t"], "model": client.model, "orig_model": rec.get("model"),
           "orig_latency_s": rec.get("latency_s"), "orig_completion_tokens": rec.get("completion_tokens")}
    client.last_usage, client.last_provider, client.last_reasoning_chars = {}, None, 0  # this turn's values only
    client.last_content = ""
    sch = None
    try:
        frame = np.asarray(Image.open(io.BytesIO(base64.b64decode(rec["frame"]["png"]))).convert("RGB"),
                           dtype=np.uint8)
        platform = Platform(buttons, FPS, frame.shape[1], frame.shape[0])
        sch = schema(platform.buttons, strict=strict_schema(client.model))
        res = client.complete_json(rec["system"]["text"], [rec["user"]], grid_png(frame, every=platform.grid_px),
                                   sch, max_tokens=MAX_REPLY_TOKENS, reasoning="off", on_partial=lambda s: None)
        problems = key_problems(res.data, sch)
        row |= {"latency_s": res.latency_s, "ttft_s": res.ttft_s, "prompt_tokens": res.prompt_tokens,
                "completion_tokens": res.completion_tokens, "tokens_per_s": res.tokens_per_s,
                "finish_reason": res.finish_reason, "trailing_text": res.trailing_text,
                "valid": not problems, "problems": problems, "error": None}
    except Exception as e:  # one failed turn must not stop the run
        row |= {"latency_s": getattr(e, "latency_s", None), "ttft_s": getattr(e, "ttft_s", None),
                "prompt_tokens": getattr(e, "prompt_tokens", None),
                "completion_tokens": getattr(e, "completion_tokens", None), "tokens_per_s": None,
                "finish_reason": "length" if isinstance(e, ReplyCutOff) else None, "trailing_text": None,
                "valid": False, "problems": [], "error": str(e) or type(e).__name__}
    if row["prompt_tokens"] is None:  # error rows keep the counts the provider did report
        row["prompt_tokens"] = client.last_usage.get("prompt_tokens")
    if row["completion_tokens"] is None:
        row["completion_tokens"] = client.last_usage.get("completion_tokens")
    row["decode_tok_s"] = decode_tok_s(row["completion_tokens"], row["latency_s"], row["ttft_s"])
    row["first_object_ok"] = None if row["error"] is None else first_object_ok(client.last_content, sch)
    row["content_chars"] = len(client.last_content)
    row["provider_order"] = client.provider_order
    row |= usage_details(client.last_usage)
    row |= {"provider": client.last_provider, "reasoning_chars": client.last_reasoning_chars,
            "cost_usd": sum(costs, 0.0)}
    row["wall_t"] = time.time()
    return row


def stop_reason(rows, max_usd, max_errors):
    """Why to stop before the next turn, or None. rows are this invocation's rows, oldest first."""
    spent = sum(r.get("cost_usd") or 0.0 for r in rows)
    if spent >= max_usd:
        return f"spend ${spent:.4f} reached --max-usd {max_usd}"
    streak = 0
    for r in reversed(rows):
        if r.get("error") is None:
            break
        streak += 1
    if streak >= max_errors:
        return f"{streak} failed turns in a row"
    return None


def fmt(x):
    return "-" if x is None else f"{x:.2f}"


def model_summary(rs):
    def col(k):
        return [r.get(k) for r in rs]

    return {"n": len(rs), "errors": sum(r["error"] is not None for r in rs),
            "valid": sum(bool(r["valid"]) for r in rs),
            "first_object_ok": sum(r.get("first_object_ok") is True for r in rs),
            "provider_orders": sorted({",".join(r["provider_order"]) for r in rs if r.get("provider_order")}),
            "latency_s_median": median(col("latency_s")), "latency_s_p90": p90(col("latency_s")),
            "ttft_s_median": median(col("ttft_s")), "ttft_s_p90": p90(col("ttft_s")),
            "completion_tokens_median": median(col("completion_tokens")),
            "decode_tok_s_median": median(col("decode_tok_s")),
            "max_reasoning_chars": max((r.get("reasoning_chars") or 0 for r in rs), default=0),
            "finish_length": sum(r.get("finish_reason") == "length" for r in rs),
            "prompt_tokens_median": median(col("prompt_tokens")),
            "cached_tokens_median": median(col("cached_tokens")),
            "reasoning_tokens_max": max((x for x in col("reasoning_tokens") if x is not None), default=None),
            "cost_usd_median": median(col("cost_usd")), "cost_usd_p90": p90(col("cost_usd")),
            "cost_missing": sum(r.get("error") is None and r.get("cost_reported") is None for r in rs),
            "providers": sorted({r.get("provider") for r in rs} - {None})}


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
            total = sum(r.get("cost_usd") or 0.0 for r in rows if r["model"] == m)
            count = sum(r["model"] == m for r in rows)
            print(f"{m} total cost ${total:.5f} over {count} calls (warm-up included)")


def select(kept, skip, stride, n):
    """Every stride-th kept record from skip, at most n. Stride > 1 spaces turns apart (e.g. escalation
    turns) so the server's prompt cache cannot reuse the previous turn's prompt."""
    return kept[skip::stride][:n]


def run(args):
    stem = segment_stem(args.segment)
    allrecs = list(iter_records([Path(args.history_dir)], {stem}))
    if not allrecs:
        names = ", ".join(sorted(p.name for p in Path(args.history_dir).iterdir() if p.name.startswith("turns-")))
        print(f"no records for segment {stem} in {args.history_dir}; segments there: {names}", file=sys.stderr)
        return 2
    recs = [r for r in allrecs if usable(r)]
    batch = select(recs, args.skip, args.stride, args.n)
    print(f"{len(recs)} usable records in {stem}; running {len(batch)} from skip {args.skip} "
          f"stride {args.stride}")
    costs = []
    client = TeeClient(args.url, args.model, load_settings().bonsai_server_api_key, args.timeout,
                       on_cost=lambda m, c: costs.append(c))
    client.provider_order = args.provider_order.split(",") if args.provider_order else None
    buttons = tuple(args.buttons.split(","))
    done = []
    with open(args.out, "a") as f:
        for i, rec in enumerate(batch):
            why = stop_reason(done, args.max_usd, args.max_errors)
            if why:
                print(f"stopping: {why}")
                break
            costs.clear()
            row = run_turn(client, i, rec, buttons, costs)
            f.write(json.dumps(row) + "\n")
            f.flush()
            done.append(row)
            err = f" error: {row['error']}" if row["error"] else ""
            print(f"turn {i}: latency {fmt(row['latency_s'])}s ttft {fmt(row['ttft_s'])}s "
                  f"completion {row['completion_tokens']} valid {row['valid']} cost ${row['cost_usd']:.5f} "
                  f"cached {row['cached_tokens']} reasoning {row['reasoning_tokens']}{err}")
    print(f"spent ${sum(r['cost_usd'] for r in done):.5f} over {len(done)} calls")
    show_summary(args.out, args.model)
    return 0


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
    assert segment_stem("turns-20261111-02.jsonl.gz") == "turns-20261111-02.jsonl"
    assert segment_stem("turns-20261111-02.jsonl") == "turns-20261111-02.jsonl"
    u = {"prompt_tokens_details": {"cached_tokens": 5}, "completion_tokens_details": {"reasoning_tokens": 0},
         "cost": 0.001}
    assert usage_details(u) == {"cached_tokens": 5, "reasoning_tokens": 0, "cost_reported": 0.001}
    assert usage_details({}) == {"cached_tokens": None, "reasoning_tokens": None, "cost_reported": None}
    assert usage_details({"cost": True})["cost_reported"] is None
    ok, bad = {"error": None, "cost_usd": 0.1}, {"error": "x", "cost_usd": 0.0}
    assert stop_reason([], 0.25, 3) is None
    assert stop_reason([ok, ok], 0.25, 3) is None
    assert stop_reason([ok, ok, ok], 0.25, 3).startswith("spend")
    assert stop_reason([ok, bad, bad], 1.0, 3) is None
    assert stop_reason([bad, bad, bad], 1.0, 3) == "3 failed turns in a row"
    # TeeClient reads the stream without network: the parent's _post is replaced for this check only.
    lines = [b'data: {"provider": "P", "choices": [{"delta": {"reasoning": "abc"}}]}\n',
             b'data: {"choices": [{"delta": {"content": "{\\"a\\""}}]}\n',
             b'data: {"choices": [], "usage": {"cost": 0.002}}\n',
             b'data: [DONE]\n']
    seen = []

    def fake_post(self, url, payload, headers, deadline, on_line=None):
        seen.append(payload)
        for line in lines:
            on_line(line)
        return b""

    real_post = PlannerClient._post
    PlannerClient._post = fake_post
    try:
        c = TeeClient("http://x", "m", None, 1.0)
        c._post("u", b"", {}, 0.0, lambda l: None)
        c.provider_order = ["openai"]
        c._post("u", json.dumps({"provider": {"require_parameters": True}}).encode(), {}, 0.0, lambda l: None)
    finally:
        PlannerClient._post = real_post
    assert c.last_provider == "P"
    assert c.last_reasoning_chars == 3
    assert c.last_usage == {"cost": 0.002}
    assert c.last_content == '{"a"'
    assert json.loads(seen[1])["provider"] == {"require_parameters": True, "order": ["openai"], "allow_fallbacks": False}
    # A malformed chunk still reaches pimlo's parser unchanged.
    lines2 = [b'data: {"choices": 5}\n']
    got = []

    def fake_post_bad(self, url, payload, headers, deadline, on_line=None):
        for line in lines2:
            on_line(line)
        return b""

    PlannerClient._post = fake_post_bad
    try:
        TeeClient("http://x", "m", None, 1.0)._post("u", b"", {}, 0.0, got.append)
    finally:
        PlannerClient._post = real_post
    assert got == lines2
    sch2 = {"required": ["a"], "properties": {"a": {}}}
    assert first_object_ok('{"a": 1} junk {"a": 1}', sch2) is True
    assert first_object_ok('{"b": 1}', sch2) is False
    assert first_object_ok('junk', sch2) is False
    assert first_object_ok('{"a": 1}', None) is None
    print("self-test ok")


def main(argv=None):
    p = argparse.ArgumentParser(description="Replay archived pimlo turns against a model.")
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
    p.add_argument("--max-usd", type=float, default=0.25,
                   help="stop before the next turn once this invocation's reported spend reaches this many dollars")
    p.add_argument("--max-errors", type=int, default=3, help="stop after this many consecutive failed turns")
    p.add_argument("--provider-order", default=None,
                   help="comma-separated OpenRouter provider slugs to pin (no fallbacks), e.g. openai; "
                        "measurement only, the profile is not changed")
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
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
