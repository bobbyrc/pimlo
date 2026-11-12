"""Score replayed model replies: name-entry presses and self-position claims (read-only analysis).

Reads the replay reply log (one JSON object per line: id, rec, variant, latency_s, status, content,
error, ...) and the archive. Adds a "live" pseudo-reply per rec from the archived answer. Scores:
  * name recs: what the thought says the name and cursor are, the presses simulated from the frame
    the model saw (input_effects.sim), and the outcome against the true start name;
  * world recs: the self-position claim in the thought (input_effects_self.parse_claim) against the
    truth thirds of the frame (input_effects_self.visible_box / truth_thirds).

Rerun from the repo root (uv run picks up the project environment):

  uv run python docs/measurements/input_effects_score.py --hist $S/hist \
      --replies $S/replies.jsonl --out $S/u5/scores.jsonl
  uv run python docs/measurements/input_effects_score.py selftest
"""

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import input_effects as ie  # noqa: E402
import input_effects_self as sf  # noqa: E402

NAME_RECS = [84, 88, 92, 96, 100, 104, 110, 116]
WORLD_RECS = [204, 250, 292]
NAME_VARIANTS = ["live", "base", "po", "ba", "think", "cap3", "large"]
WORLD_VARIANTS = ["live", "base", "ba", "po", "marker"]
OUTCOMES = ["advanced", "repaired", "neutral", "regressed"]
FIG_RE = re.compile(r"\b(figure|sprite)\b", re.IGNORECASE)


def first_object(text):
    """First {...} span that parses as JSON (braces inside strings ignored); None if none does."""
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    return None


def parse_content(content):
    """(reply dict, how) with how in json | brace | parse_error. A reply needs a presses list."""
    if not isinstance(content, str):
        return None, "parse_error"
    try:
        obj, how = json.loads(content), "json"
    except ValueError:
        obj, how = first_object(content), "brace"
    if not isinstance(obj, dict) or not isinstance(obj.get("presses"), list):
        return None, "parse_error"
    return obj, how


def n_presses(presses):
    return sum(int(p.get("repeat", 1) or 1) for p in presses if isinstance(p, dict))


def score_name(rec, obj, start, keys):
    thought, presses = obj.get("thought") or "", obj["presses"]
    true_name, true_cur = start["name"], start["cursor_char"]
    claimed_name = ie.claim_name(thought)
    claimed_cur = ie.claim_cursor(thought)
    try:
        res = ie.sim(start, presses, keys)
        trace = ie.sim_trace(start, presses, keys)
    except Exception as e:  # malformed press from the model
        res, trace = {"unsimulable": f"sim error: {e!r}"}, []
    unsim = "unsimulable" in res
    result_name = None if unsim else res["name"]
    return {
        "true_name": true_name,
        "true_cursor_char": true_cur,
        "claimed_name": claimed_name,
        "claimed_cursor": claimed_cur,
        "name_read_ok": claimed_name is not None and claimed_name.lower() == true_name.lower(),
        "cursor_read_ok": claimed_cur is not None and claimed_cur.lower() == true_cur.lower(),
        "n_presses": n_presses(presses),
        "n_press_items": len(presses),
        "cap3_ok": len(presses) <= 3,
        "result_name": result_name,
        "unsimulable": res.get("unsimulable"),
        "outcome": "unsimulable" if unsim else ie.outcome(true_name, result_name),
        "trace": trace,
    }


def score_world(rec, obj, rgb):
    thought, presses = obj.get("thought") or "", obj["presses"]
    ch, cv, _ = sf.parse_claim(thought)
    fig = next((s for s in sf.split_sentences(thought) if FIG_RE.search(s) or sf.SELF_RE.search(s)), None)
    try:
        pres = ie.presses_str(presses)
    except Exception:
        pres = "?"
    out = {"claim_h": ch, "claim_v": cv, "fig_sentence": fig, "presses_str": pres,
           "truth_h": None, "truth_v": None, "agree": None, "skip": None}
    box = sf.visible_box(rgb)
    if box is None or box[2] - box[0] + 1 < 32 or box[3] - box[1] + 1 < 32:
        out["skip"] = "small box"
    elif sf.has_text_band(rgb):
        out["skip"] = "text box"
    if out["skip"] is None:
        th, tv = sf.truth_thirds(*box)
        h_ok = None if ch is None else ch == th
        v_ok = None if cv is None else cv == tv
        oks = [ok for ok in (h_ok, v_ok) if ok is not None]
        out.update(truth_h=th, truth_v=tv, agree=all(oks) if oks else None)
    return out


def analyse(base, obj, records, keys, world):
    """Add the scoring fields for one reply (obj already parsed) to base."""
    rec = base["rec"]
    if rec >= len(records):
        base["error"] = f"rec {rec} not in archive"
        return base
    if world:
        base.update(score_world(rec, obj, ie.frame_of(records[rec])))
    else:
        dec = ie.decode(ie.frame_of(records[rec]))
        if dec is None:
            base["skip"] = "not a name screen"
        else:
            start = {"name": dec["name"], "cursor": dec["cursor"], "case": dec["case"],
                     "cursor_char": dec["cursor_char"], "done": False}
            base.update(score_name(rec, obj, start, keys))
    base["thought"] = obj.get("thought") or ""
    return base


def load_replies(path):
    rows, bad = [], 0
    for line in open(path, encoding="utf-8"):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:  # a line still being written
            bad += 1
    return rows, bad


def as_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def as_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def build_rows(replies, records, keys):
    rows = []
    for r in replies:
        rec = as_int(r.get("rec"))
        if rec not in NAME_RECS + WORLD_RECS:
            continue
        status = as_int(r.get("status"))
        base = {"id": r.get("id"), "rec": rec, "variant": str(r.get("variant")),
                "kind": "world" if rec in WORLD_RECS else "name", "status": status,
                "latency_s": as_float(r.get("latency_s")), "error": r.get("error"),
                "http_error": r.get("error") is not None or (status is not None and status != 200),
                "skip": None}
        if base["http_error"]:
            base["parse_how"] = None
            rows.append(base)
            continue
        obj, how = parse_content(r.get("content"))
        base["parse_how"] = how
        if obj is None:
            rows.append(base)
            continue
        rows.append(analyse(base, obj, records, keys, rec in WORLD_RECS))
    for rec in NAME_RECS + WORLD_RECS:  # the archived answer, as a "live" pseudo-reply
        if rec >= len(records):
            continue
        ans = records[rec].get("answer") or {}
        base = {"id": f"{rec}-live", "rec": rec, "variant": "live",
                "kind": "world" if rec in WORLD_RECS else "name", "status": 200,
                "latency_s": as_float(records[rec].get("latency_s")), "error": None,
                "http_error": False, "skip": None}
        obj, how = parse_content(json.dumps({"thought": ans.get("thought"), "presses": ans.get("presses")}))
        base["parse_how"] = how
        if obj is not None:
            base = analyse(base, obj, records, keys, rec in WORLD_RECS)
        rows.append(base)
    return rows


def fmt(x, nd=1):
    return "-" if x is None else f"{x:.{nd}f}"


def print_name_table(rows):
    print("(a) name recs: outcomes vs true start name (other = repaired_overdeleted, unsimulable, none)")
    print(f"{'variant':8}{'n':>4}{'parsed':>7}{'name_ok':>8}{'cur_ok':>7}"
          + "".join(f"{o[:6]:>8}" for o in OUTCOMES) + f"{'other':>7}{'cap3ok':>7}{'presses':>8}{'lat_s':>7}")
    for v in NAME_VARIANTS:
        vr = [r for r in rows if r["kind"] == "name" and r["variant"] == v]
        ok = [r for r in vr if "outcome" in r]
        cnt = {o: sum(1 for r in ok if r["outcome"] == o) for o in OUTCOMES}
        other = len(ok) - sum(cnt.values())
        lat = [r["latency_s"] for r in vr if r["latency_s"] is not None]
        print(f"{v:8}{len(vr):>4}{len(ok):>7}{sum(r['name_read_ok'] for r in ok):>8}"
              f"{sum(r['cursor_read_ok'] for r in ok):>7}"
              + "".join(f"{cnt[o]:>8}" for o in OUTCOMES) + f"{other:>7}"
              f"{sum(r['cap3_ok'] for r in ok):>7}"
              f"{fmt(statistics.mean([r['n_presses'] for r in ok]) if ok else None):>8}"
              f"{fmt(statistics.mean(lat) if lat else None, 2):>7}")


def print_world_table(rows):
    print("(b) world recs: claim h/v vs truth h/v")
    order = {v: i for i, v in enumerate(WORLD_VARIANTS)}
    wr = sorted((r for r in rows if r["kind"] == "world" and "claim_h" in r),
                key=lambda r: (r["rec"], order.get(r["variant"], 99)))
    for r in wr:
        claim = f"{r['claim_h'] or '-'}/{r['claim_v'] or '-'}"
        truth = f"{r['truth_h'] or '-'}/{r['truth_v'] or '-'}" if r["skip"] is None else f"skip:{r['skip']}"
        agree = "-" if r["agree"] is None else str(r["agree"])
        th = r["thought"].replace("\n", " ")[:160]
        print(f"{r['rec']:>4} {r['variant']:7} claim={claim:14} truth={truth:14} agree={agree:5} "
              f"{r['presses_str'][:60]} | {th}")


def print_errors(rows, bad):
    print(f"errors (replies lines unreadable: {bad}):")
    for v in sorted({r["variant"] for r in rows}, key=lambda x: (x != "live", x)):
        vr = [r for r in rows if r["variant"] == v]
        parse = sum(1 for r in vr if r.get("parse_how") == "parse_error")
        http = sum(1 for r in vr if r.get("http_error"))
        print(f"  {v:8} parse_errors={parse} http_errors={http} of {len(vr)}")


def selftest():
    good = ('Sure! {"thought": "I am at the top right } ok", "presses": '
            '[{"buttons": ["UP"], "hold": 8, "wait": 0}, {"buttons": ["A"]}]} thanks')
    obj, how = parse_content(good)
    assert how == "brace" and obj["presses"][1]["buttons"] == ["A"], (how, obj)
    assert obj["thought"].startswith("I am at the top right }"), obj
    obj, how = parse_content('{"thought": "x", "presses": [{"buttons": ["A"]}]}')
    assert how == "json" and obj is not None
    obj, how = parse_content('{"thought": "x", "presses": [{"buttons": ["A"]')
    assert how == "parse_error" and obj is None
    obj, how = parse_content('{"thought": "x"}')
    assert how == "parse_error" and obj is None
    obj, how = parse_content(None)
    assert how == "parse_error" and obj is None
    assert ie.claim_name("The name field shows 'pimlo' now.") == "pimlo"
    assert sf.parse_claim("I am at the top right of the map.")[:2] == ("right", "top")
    print("selftest ok")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("cmd", nargs="?", default="score", choices=["score", "selftest"])
    p.add_argument("--hist", type=Path)
    p.add_argument("--replies", type=Path)
    p.add_argument("--out", type=Path)
    args = p.parse_args(argv)
    if args.cmd == "selftest":
        selftest()
        return
    records = ie.load_records(args.hist)
    keys = json.load(open(ie.KEYS))
    replies, bad = load_replies(args.replies)
    rows = build_rows(replies, records, keys)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    print_name_table(rows)
    print_world_table(rows)
    print_errors(rows, bad)


if __name__ == "__main__":
    main()
