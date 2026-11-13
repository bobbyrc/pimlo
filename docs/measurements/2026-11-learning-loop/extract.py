"""Flatten one run's history archive (turns-*.jsonl[.gz]) into one JSON line per turn.

Usage: uv run python docs/measurements/2026-11-learning-loop/extract.py --hist <run_dir> --out <file.jsonl>

Record order is frozen (other scripts rely on it): files sorted by name, lines in order, bad lines skipped.
"""

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import re

import numpy as np
from PIL import Image

from pimlo.screens import fingerprint

NB_LINE = re.compile(r"^([blp])(\d+) \[(-?\d+)\] (.*)$")
NB_KIND = {"b": "belief", "l": "lesson", "p": "place"}
NB_ENTRY_LINE = re.compile(r"^[blp]\d+ \[")


def iter_records(hist_dir):
    names = sorted(
        n for n in os.listdir(hist_dir)
        if n.startswith("turns-") and (n.endswith(".jsonl") or n.endswith(".jsonl.gz"))
    )
    for name in names:
        path = os.path.join(hist_dir, name)
        opener = gzip.open if name.endswith(".gz") else open
        try:
            with opener(path, "rb") as fh:
                for line in fh:
                    try:
                        rec = json.loads(line)
                    except ValueError:  # partial or corrupt line
                        continue
                    if isinstance(rec, dict):
                        yield rec
        except EOFError:  # gzip cut off mid-stream (archive still being written)
            continue


def notebook_block(user):
    """Text of the notebook block (from 'Your notebook:' to the first blank line), or None."""
    marker = "Your notebook:\n"
    i = user.find(marker)
    if i < 0:
        return None
    lines = []
    for line in user[i + len(marker):].split("\n"):
        if line == "":
            break
        lines.append(line)
    return lines


def split_evidence(rest):
    if not rest.endswith(")"):
        return rest, ""
    depth = 0
    for j in range(len(rest) - 1, -1, -1):
        c = rest[j]
        if c == ")":
            depth += 1
        elif c == "(":
            depth -= 1
            if depth == 0:
                return rest[:j].rstrip(" "), rest[j + 1:-1]
    return rest, ""


def parse_notebook(user):
    lines = notebook_block(user)
    if lines is None:
        return None
    nb = {"goal": "", "entries": [], "routines": [], "named": [], "fast": False}
    section = None
    for line in lines:
        if line in ("Beliefs:", "Lessons:", "Places:", "Routines:"):
            section = line[:-1]
            continue
        if line.startswith("Goal: "):
            goal = line[len("Goal: "):]
            nb["goal"] = "" if goal == "(none)" else goal
        elif line.startswith("Named values: "):
            nb["named"] = [part.split("=", 1)[0] for part in line[len("Named values: "):].split(", ")]
        elif line.startswith("Fast question: "):
            nb["fast"] = True
        elif section == "Routines":
            if ": " in line:
                nb["routines"].append(line.split(": ", 1)[0])
            else:
                nb["routines"].append(line)
        elif section in ("Beliefs", "Lessons", "Places"):
            m = NB_LINE.match(line)
            if m:
                text, evidence = split_evidence(m.group(4))
                nb["entries"].append({
                    "id": m.group(1) + m.group(2),
                    "kind": NB_KIND[m.group(1)],
                    "votes": int(m.group(3)),
                    "text": text,
                    "evidence": evidence,
                })
    return nb


def section_lines(user, heading):
    """Lines after the line equal to `heading` (or starting with it), up to the next blank line."""
    lines = user.split("\n")
    for k, line in enumerate(lines):
        if line == heading or (heading.endswith(" ") and line.startswith(heading)):
            out = []
            for nxt in lines[k + 1:]:
                if nxt == "":
                    break
                out.append(nxt)
            return out
    return []


def press_label(p):
    if not isinstance(p, dict):
        return "?"
    if "routine" in p:
        label = "routine:" + str(p["routine"])
    elif isinstance(p.get("buttons"), list) and p["buttons"]:
        label = "+".join(str(b) for b in p["buttons"])
    else:
        label = "WAIT"
    rep = p.get("repeat")
    if isinstance(rep, int) and not isinstance(rep, bool) and rep > 1:
        label += f" x{rep}"
    return label


def frame_info(frame, pngs, decoded):
    """(sha, frame_px, fp, w, h). The archive stores a png only the first time its sha appears,
    so a frame without one uses the png an earlier record of this run gave that sha."""
    if not isinstance(frame, dict):
        return None, None, None, None, None
    sha = frame.get("sha") if isinstance(frame.get("sha"), str) else None
    if frame.get("png") and sha is not None:
        pngs.setdefault(sha, frame["png"])
    if sha is not None and sha in decoded:
        return (sha, *decoded[sha])
    png = frame.get("png") or (pngs.get(sha) if sha is not None else None)
    if not png:
        return sha, None, None, None, None
    arr = np.asarray(Image.open(io.BytesIO(base64.b64decode(png))).convert("RGB"))
    px = hashlib.sha1(arr.tobytes()).hexdigest()[:16]
    fp = format(fingerprint(arr), "016x")
    result = (px, fp, frame.get("w"), frame.get("h"))
    if sha is not None:
        decoded[sha] = result
    return (sha, *result)


def build(rec, run, i, pngs, decoded):
    user = rec.get("user") if isinstance(rec.get("user"), str) else ""
    answer = rec.get("answer")
    is_dict = isinstance(answer, dict)
    frame_sha, px, fp, w, h = frame_info(rec.get("frame"), pngs, decoded)
    stuck = "You are flagged as stuck:" in user
    if "you sent the same press" in user:
        reason = "repeat"
    elif "no turn started on a screen you had not seen before" in user:
        reason = "unchanged"
    elif "your goal has been on one topic" in user:
        reason = "goal"
    elif stuck:
        reason = "generic"
    else:
        reason = None
    if "This screen is new:" in user:
        screen_new = True
    elif "This screen: you have seen it" in user:
        screen_new = False
    else:
        screen_new = None
    m = re.search(r"you have seen it (\d+) times before", user)
    affordance = next((ln for ln in user.split("\n") if ln.startswith("On this screen before")), None)
    nb = parse_notebook(user)
    recent = []
    for ln in section_lines(user, "Your recent turns"):
        if ln.startswith("- pressed: ") and " | expected: " in ln and " | screen changed after:" in ln:
            recent.append(ln.split(" | expected: ", 1)[1].split(" | screen changed after:", 1)[0])
    return {
        "run": run,
        "i": i,
        "t": rec.get("t"),
        "model": rec.get("model"),
        "escalated": rec.get("escalated"),
        "error": rec.get("error"),
        "finish_reason": rec.get("finish_reason"),
        "prompt_tokens": rec.get("prompt_tokens"),
        "completion_tokens": rec.get("completion_tokens"),
        "latency_s": rec.get("latency_s"),
        "review": is_dict and "presses" not in answer and "This is a review turn" in user,
        "operator": "New message from your operator" in user,
        "thought": answer.get("thought") if is_dict and isinstance(answer.get("thought"), str) else "",
        "expect": answer.get("expect") if is_dict and isinstance(answer.get("expect"), str) else "",
        "presses": [press_label(p) for p in answer.get("presses") or []]
        if is_dict and isinstance(answer.get("presses"), list) else [],
        "ops": answer.get("notebook") if is_dict and isinstance(answer.get("notebook"), list) else [],
        "nb": nb,
        "stuck": stuck,
        "stuck_reason": reason,
        "screen_new": screen_new,
        "screen_seen": int(m.group(1)) if m else None,
        "affordance": affordance,
        "problems": section_lines(user, "Problems with your last answer:"),
        "recent_expected": recent,
        "frame_sha": frame_sha,
        "frame_px": px,
        "fp": fp,
        "w": w,
        "h": h,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hist", required=True, help="history folder of one run")
    ap.add_argument("--out", required=True, help="output .jsonl file")
    args = ap.parse_args()
    run = os.path.basename(os.path.normpath(args.hist))
    out_dir = os.path.dirname(os.path.abspath(args.out))
    os.makedirs(out_dir, exist_ok=True)
    tmp = args.out + ".tmp"
    n = 0
    unresolved = 0
    pngs, decoded = {}, {}
    with open(tmp, "w", encoding="utf-8") as fh:
        for rec in iter_records(args.hist):
            out = build(rec, run, n, pngs, decoded)
            if out["frame_sha"] is not None and out["fp"] is None:
                unresolved += 1
            fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            n += 1
    os.replace(tmp, args.out)
    print(f"{run}: {n} records, {unresolved} frames with no earlier png -> {args.out}")


if __name__ == "__main__":
    main()
