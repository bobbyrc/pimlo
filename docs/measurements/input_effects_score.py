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


SCORE2_RECS = [84, 88, 92, 96, 100, 104, 110, 116]
SCORE2_VARIANTS = ["live", "p1_base", "base", "cap", "loc"]
OUT_KEYS = ["advanced", "repaired", "repaired_overdeleted", "neutral", "regressed", "unsimulable"]
WORLD_IDS = ["296-wbase", "296-fixed"]
OUT_SHORT = {"advanced": "adv", "repaired": "rep", "repaired_overdeleted": "repOD",
             "neutral": "neu", "regressed": "reg", "unsimulable": "unsim"}


def first_error(true_name, trace):
    """Index in the repeat-expanded trace of the first press that puts a wrong letter on a clean name."""
    prev = true_name
    for i, name in enumerate(trace):
        if name.startswith("unsimulable"):
            break
        if ie.wrong(name) > ie.wrong(prev) and ie.wrong(prev) == 0:
            return i
        prev = name
    return None


def name_rows(replies, records, keys, want):
    """Scored name-rec rows for the logged variants in want (no archive live rows)."""
    sel = [r for r in replies if as_int(r.get("rec")) in SCORE2_RECS and str(r.get("variant")) in want]
    return [r for r in build_rows(sel, records, keys) if r["variant"] != "live"]


def live_rows(records, keys):
    """The archived answer per name rec, with no latency (the log has none for it)."""
    rows = [r for r in build_rows([], records, keys)
            if r["variant"] == "live" and r["rec"] in SCORE2_RECS]
    for r in rows:
        r["latency_s"] = None
    return rows


def add_error_fields(r):
    fe = first_error(r["true_name"], r["trace"]) if "trace" in r else None
    r["first_error_press"] = fe
    r["blind_after_error"] = None if fe is None else r["n_presses"] - fe - 1
    return r


def print_score2_table(rows):
    head = (f"{'variant':9}{'n':>4}{'unscr':>6}{'nameOK':>7}{'curOK':>6}"
            + "".join(f"{OUT_SHORT[o]:>7}" for o in OUT_KEYS)
            + f"{'items':>6}{'presses':>8}{'1stErr':>7}{'blindM':>7}{'blindX':>7}{'lat_s':>7}")
    print("score2 (n = replies, unscr = no name score; outcomes: " + ", ".join(
        f"{OUT_SHORT[o]}={o}" for o in OUT_KEYS) + ")")
    print(head)
    for v in SCORE2_VARIANTS:
        vr = [r for r in rows if r["variant"] == v]
        ok = [r for r in vr if "outcome" in r]
        cnt = [sum(1 for r in ok if r["outcome"] == o) for o in OUT_KEYS]
        blind = [r["blind_after_error"] for r in ok if r["blind_after_error"] is not None]
        lat = [r["latency_s"] for r in vr if r["latency_s"] is not None]
        print(f"{v:9}{len(vr):>4}{len(vr) - len(ok):>6}"
              f"{sum(r['name_read_ok'] for r in ok):>7}{sum(r['cursor_read_ok'] for r in ok):>6}"
              + "".join(f"{c:>7}" for c in cnt)
              + f"{fmt(statistics.mean([r['n_press_items'] for r in ok]) if ok else None):>6}"
              + f"{fmt(statistics.mean([r['n_presses'] for r in ok]) if ok else None):>8}"
              + f"{sum(1 for r in ok if r['first_error_press'] is not None):>7}"
              + f"{fmt(statistics.mean(blind) if blind else None):>7}"
              + f"{fmt(max(blind) if blind else None, 0):>7}"
              + f"{fmt(statistics.mean(lat) if lat else None, 2):>7}")


def print_score2_lines(rows):
    print("per rec: result_name (outcome, presses n)")
    for rec in SCORE2_RECS:
        rr = [r for r in rows if r["rec"] == rec]
        t = next((r for r in rr if "true_name" in r), None)
        if t is None:
            print(f"rec {rec}: not a name screen or no reply")
            continue
        parts = []
        for v in SCORE2_VARIANTS:
            r = next((x for x in rr if x["variant"] == v), None)
            if r is None:
                cell = "-"
            elif "outcome" not in r:
                cell = "unscored"
            else:
                res = "UNSIM" if r["result_name"] is None else repr(r["result_name"])
                cell = f"{res} ({r['outcome']}, presses {r['n_presses']})"
            parts.append(f"{v}: {cell}")
        print(f"rec {rec} true {t['true_name']!r} cursor {t['true_cursor_char']!r} | " + " | ".join(parts))


def print_world2(path):
    if path is None or not path.exists():
        print("world: skipped (no --replies2 file)")
        return
    replies, _ = load_replies(path)
    for want in WORLD_IDS:
        row = next((r for r in replies if r.get("id") == want), None)
        if row is None:
            print(f"== {want}: missing ==")
            continue
        obj, _ = parse_content(row.get("content"))
        if obj is None:
            print(f"== {want}: unparseable reply ==")
            continue
        try:
            pres = ie.presses_str(obj["presses"])
        except Exception:
            pres = json.dumps(obj["presses"])
        print(f"== {want} ==")
        print("thought: " + (obj.get("thought") or ""))
        print("presses: " + pres)


def score2(args):
    records = ie.load_records(args.hist)
    keys = json.load(open(ie.KEYS))
    r2, bad = load_replies(args.replies)
    p1, bad1 = load_replies(args.phase1)
    rows = name_rows(r2, records, keys, {"base", "cap", "loc"})
    for r in name_rows(p1, records, keys, {"base"}):
        r["variant"] = "p1_base"  # the phase-1 log's base, kept apart from the r2 base
        rows.append(r)
    rows += live_rows(records, keys)
    rows = [add_error_fields(r) for r in rows]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    print_score2_table(rows)
    print_score2_lines(rows)
    print_world2(args.replies2)
    print(f"(replies lines unreadable: r2={bad} phase1={bad1})")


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
    # first_error: index of the first press that adds a wrong letter to a clean name
    assert first_error("pimlo", ["p", "pi", "pimlo", "pimlox"]) == 3
    assert first_error("pimlo", ["pimlo", "pimlx"]) == 1
    assert first_error("pimlo", ["xpimlo"]) == 0
    assert first_error("pimlo", ["pimlx", "pimlxa"]) == 0
    assert first_error("pimlo", ["pimlo", "unsimulable: x"]) is None
    assert first_error("pimlo", []) is None
    print("selftest ok")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("cmd", nargs="?", default="score", choices=["score", "score2", "selftest"])
    p.add_argument("--hist", type=Path)
    p.add_argument("--replies", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--phase1", type=Path, help="score2: phase-1 reply log (its base rows)")
    p.add_argument("--replies2", type=Path, help="score2: world replies (optional)")
    args = p.parse_args(argv)
    if args.cmd == "selftest":
        selftest()
        return
    if args.cmd == "score2":
        score2(args)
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
