"""Build judge cases: sampled bot turns with the screen before and after, for an LLM judge.

Run from the repo root:
  uv run python docs/measurements/2026-11-learning-loop/judge_build.py \
      --hist-root $SCR/hist --seed 1 --out $SCR/out/judge_cases.jsonl
"""

import argparse
import base64
import gzip
import io
import json
import math
import os
import random
from pathlib import Path

import numpy as np
from PIL import Image

# (run, model exact string, cases per quartile)
SAMPLES = [
    ("qwen3-8-flash-next-20261112-120814", "bt0/qwen3.8-flash-next", 25),
    ("qwen3-8-flash-next-press-20261112-163457", "bt0/qwen3.8-flash-next", 10),
    ("pokemon-ornith-gemma-fre-20261111-161647",
     "qwen3.8-27b-turbo-fable-cold-fusion-735-882-heretic-uncensored-neo-coder-max-mtp", 20),
    ("pokemon-ornith-gemma-fre-20261111-161647", "anthropic/claude-haiku-5.5", 20),
    ("ps2-press-outcomes-2h-be-20261111-041725", "ornith-1.5-35b-a3b", 20),
    ("pure-ornith-2h-bench-20261110-201030", "ornith-1.5-35b-a3b", 20),
]

OPERATOR_PHRASE = "New message from your operator"
DROP_SECTIONS = ("Memory bytes that changed", "Your last actions:", "Bytes you asked to read:")
TEXT_CAP = 12000
MIN_SIDE = 480


def iter_records(run_dir):
    """Yield the run's turn records in the frozen order: files sorted by name, lines in order."""
    names = sorted(
        f for f in os.listdir(run_dir)
        if f.startswith("turns-") and (f.endswith(".jsonl") or f.endswith(".jsonl.gz"))
    )
    for name in names:
        path = os.path.join(run_dir, name)
        opener = (lambda p: gzip.open(p, "rt", encoding="utf-8")) if name.endswith(".gz") else (
            lambda p: open(p, encoding="utf-8"))
        try:
            with opener(path) as fh:
                try:
                    for line in fh:
                        try:
                            yield json.loads(line)
                        except ValueError:
                            continue
                except EOFError:  # truncated gzip: keep what was read
                    pass
        except EOFError:
            pass


def resolve_png(frame, seen):
    """Base64 PNG of a frame: its own, or the one an earlier record of the run stored under its sha."""
    sha = frame.get("sha")
    if frame.get("png"):
        if sha is not None:
            seen.setdefault(sha, frame["png"])
        return frame["png"]
    return seen.get(sha) if sha is not None else None


def light(rec, seen):
    """The fields eligibility needs, without the images. `seen` maps sha -> base64 PNG for the run so far."""
    answer = rec.get("answer")
    frame = rec.get("frame") or {}
    return {
        "model": rec.get("model"),
        "ok": rec.get("error") is None,
        "presses": isinstance(answer, dict) and "presses" in answer,
        "operator": OPERATOR_PHRASE in (rec.get("user") or ""),
        "png": bool(resolve_png(frame, seen)),
    }


def scaled_png_b64(png, width):
    k = math.ceil(MIN_SIDE / width)
    img = Image.open(io.BytesIO(base64.b64decode(png))).convert("RGB")
    img = img.resize((img.width * k, img.height * k), Image.NEAREST)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def press_label(p):
    if "routine" in p:
        label = "routine:" + str(p["routine"])
    elif p.get("buttons"):
        label = "+".join(p["buttons"])
    else:
        label = "WAIT"
    rep = p.get("repeat")
    if isinstance(rep, int) and not isinstance(rep, bool) and rep > 1:
        label += f" x{rep}"
    return label


def case_text(user, answer):
    sections = (user or "").split("\n\n")
    kept = [s for s in sections if not s.split("\n", 1)[0].startswith(DROP_SECTIONS)]
    shown = "\n\n".join(kept)[:TEXT_CAP]
    agent = {
        "thought": answer.get("thought"),
        "presses": [press_label(p) for p in answer.get("presses") or []],
        "expect": answer.get("expect"),
        "notebook": answer.get("notebook", []),
    }
    return ("THE TEXT THE AGENT WAS SHOWN:\n" + shown
            + "\n\nTHE AGENT'S ANSWER:\n" + json.dumps(agent, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hist-root", required=True, type=Path)
    ap.add_argument("--seed", default="1")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()

    # Pass 1: light index per run, then choose the sample.
    runs = []
    for run, _, _ in SAMPLES:
        if run not in runs:
            runs.append(run)
    chosen = []  # (run, model, i, q)
    for run in runs:
        run_dir = args.hist_root / run
        if not run_dir.is_dir():
            raise SystemExit(f"missing run folder: {run_dir}")
        seen = {}
        index = [light(rec, seen) for rec in iter_records(str(run_dir))]
        for r_name, model, per in SAMPLES:
            if r_name != run:
                continue
            eligible = [
                i for i in range(len(index) - 1)
                if index[i]["ok"] and index[i]["presses"] and not index[i]["operator"]
                and index[i]["png"] and index[i]["model"] == model
                and index[i + 1]["png"]
            ]
            quartiles = [q.tolist() for q in np.array_split(np.array(eligible, dtype=int), 4)]
            picked = []
            for qn, members in enumerate(quartiles, start=1):
                rng = random.Random(f"{args.seed}:{run}:{model}:{qn}")
                for i in rng.sample(members, min(per, len(members))):
                    picked.append((i, qn))
            print(f"{run} | {model}: eligible {len(eligible)}, sampled {len(picked)}")
            chosen.extend((run, model, i, qn) for i, qn in picked)
        del index

    # Pass 2: keep only the sampled records and the record after each.
    args.out.parent.mkdir(parents=True, exist_ok=True)
    wanted_by_run = {}
    for run, _, i, _ in chosen:
        wanted_by_run.setdefault(run, set()).update((i, i + 1))
    kept_by_run = {}
    for run, wanted in wanted_by_run.items():
        kept = {}
        seen = {}
        for idx, rec in enumerate(iter_records(str(args.hist_root / run))):
            png = resolve_png(rec.get("frame") or {}, seen)
            if idx in wanted:
                kept[idx] = (rec, png)
            if idx >= max(wanted):
                break
        kept_by_run[run] = kept

    with open(args.out, "w", encoding="utf-8") as out:
        for run, model, i, qn in chosen:
            before, before_png = kept_by_run[run][i]
            after, after_png = kept_by_run[run][i + 1]
            answer = before["answer"]
            case = {
                "id": f"{run}#{i}",
                "run": run,
                "i": i,
                "q": qn,
                "model": model,
                "t": before.get("t"),
                "before_png": scaled_png_b64(before_png, before["frame"]["w"]),
                "after_png": scaled_png_b64(after_png, after["frame"]["w"]),
                "text": case_text(before.get("user"), answer),
            }
            out.write(json.dumps(case, ensure_ascii=False) + "\n")
    print(f"wrote {len(chosen)} cases to {args.out} ({os.path.getsize(args.out)} bytes)")


if __name__ == "__main__":
    main()
