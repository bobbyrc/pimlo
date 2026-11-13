"""Name-screen replay with a "now" line: build request cases and score replies (analysis only).

Question: does a one-line "now" field (the model's read of the screen it is looking at, shown back to it
on the next turn as its read of the previous screen) cut copying of stale notebook names? Each of 8
archived name-entry turns is sent twice:
  * base: the archived request, unchanged;
  * now: the same request with the "now" instruction added to the system text and a "now" string added to
    the reply schema, and the screen facts in the p5 notebook line moved into a "Your read of the previous
    screen" paragraph, so the stale name is no longer in the notebook.

Commands (run from the repo root; uv picks up the project environment). Nothing here sends a request:

  uv run python docs/measurements/2026-11-learning-aids/now_replay.py build --hist $HIST --out $MY/now_cases.jsonl
  uv run python docs/measurements/2026-11-learning-aids/now_replay.py selftest --hist $HIST --episode $EPISODE
  uv run python docs/measurements/2026-11-learning-loop/replay.py call --cases $MY/now_cases.jsonl \
      --log $MY/now_dry.jsonl --model MODEL --only-prefix N:84:now --dry-run
  uv run python docs/measurements/2026-11-learning-aids/now_replay.py score --hist $HIST --episode $EPISODE \
      --cases $MY/now_cases.jsonl --log $MY/now_replies.jsonl --out $MY/now_scores.json
"""

import argparse
import base64
import copy
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # input_effects*.py
sys.path.insert(0, str(HERE.parent / "2026-11-learning-loop"))  # replay.py

import input_effects as ie  # noqa: E402
import input_effects_replay as ir  # noqa: E402
import input_effects_score as isc  # noqa: E402
import replay as rp  # noqa: E402
from pimlo import slow_brain  # noqa: E402

RECS = [84, 88, 92, 96, 100, 104, 110, 116]
REPLY_ANCHOR = '"expect" (one short sentence: what you expect the screen to show after your presses), '
NB_HEAD = 'Your notebook is your only memory between turns.'
NOW_TEXT = ('In "now" write one line: what you read on the screen this turn that your presses may change. '
            'Your next turn shows it once, as your read of the previous screen, before your presses, and then '
            'it is gone. Keep the notebook for facts that stay true.')
NOW_REPLY = '"now" (one line: what you read on the screen now), '
NOW_LINE = 'Your read of the previous screen, before your last presses: {state}'
STATE_STARTS = ("Name field shows", "Cursor", "UPPER CASE mode", "(Screen shows")
P5_RE = re.compile(r"^p5 \[-?\d+\] ")
PAREN_START_RE = re.compile(r"\([^()]*\)")  # a parenthetical at the start of a sentence
SENT_SPLIT = re.compile(r"(?<=\.)\s+")  # split after a period and whitespace, keeping the period
SCORED_FLAGS = ("name_read_ok", "cursor_read_ok", "copy_name", "copy_cursor", "copy_misread")


# ---------- build ----------

def now_system(system: str) -> str:
    lines = system.split("\n")
    heads = [k for k, ln in enumerate(lines) if ln.startswith(NB_HEAD)]
    assert len(heads) == 1, f"{len(heads)} system lines start with the notebook head"
    lines.insert(heads[0] + 1, NOW_TEXT)
    out = "\n".join(lines)
    assert out.count(REPLY_ANCHOR) == 1, "reply anchor is not in the system text exactly once"
    return out.replace(REPLY_ANCHOR, REPLY_ANCHOR + NOW_REPLY)


def chunks_of(text: str) -> list[str]:
    """Sentences split after each sentence-ending period. A parenthetical stays with the sentence text before
    it; only one that starts a sentence (at the start or after a period) is its own chunk."""
    out = []
    for sent in SENT_SPLIT.split(text.strip()):
        rest = sent.strip()
        while rest:
            m = PAREN_START_RE.match(rest)
            if m:
                out.append(m.group(0))
                rest = rest[m.end():].strip()
            else:
                out.append(rest)
                break
    return [c for c in out if c]


def now_user(user: str, rec: int) -> tuple[str, str, str, str]:
    """(new user text, old p5 line, new p5 line, inserted NOW paragraph)."""
    ulines = user.split("\n")
    hits = [k for k, ln in enumerate(ulines) if P5_RE.match(ln)]
    assert len(hits) == 1, f"rec {rec}: {len(hits)} p5 lines"
    old = ulines[hits[0]]
    prefix = P5_RE.match(old).group(0)
    chunks = chunks_of(old[len(prefix):])
    state = [c for c in chunks if c.startswith(STATE_STARTS)]
    rest = [c for c in chunks if not c.startswith(STATE_STARTS)]
    assert state, f"rec {rec}: no state chunk in the p5 line"
    new = prefix + " ".join(rest)
    ulines[hits[0]] = new
    para = NOW_LINE.format(state=" ".join(state))
    for text in (new, para):
        assert " ." not in text and "  " not in text, f"rec {rec}: stray space in {text!r}"
    paras = "\n".join(ulines).split("\n\n")
    at = [k for k, p in enumerate(paras) if p.startswith("Your notebook:")]
    assert len(at) == 1, f"rec {rec}: {len(at)} 'Your notebook:' paragraphs"
    paras.insert(at[0], para)
    return "\n\n".join(paras), old, new, para


def build(a) -> None:
    recs, sys_text, frame_b64 = ir.load_records(a.hist)
    rows = []
    for rec in RECS:
        r = recs[rec]
        system = sys_text[r["system"]["sha"]]
        user = r["user"]
        png = ir.decode_png(base64.b64decode(frame_b64[r["frame"]["sha"]]))
        image = base64.b64encode(rp.turn_image(png, rp.grid_px_of(system))).decode()
        schema = slow_brain.schema(rp.buttons_of(system), strict=False, reply=False, compact=False)
        base = {"rec": rec, "system": system, "user": user, "image_png_b64": image}
        rows.append({"id": f"N:{rec}:base", "variant": "base", **base, "schema": schema})
        assert rows[-1]["system"] == sys_text[r["system"]["sha"]] and rows[-1]["user"] == r["user"]

        now_sys = now_system(system)
        now_usr, old, new, para = now_user(user, rec)
        assert "required" in schema, "base schema has no top-level required list"
        now_schema = copy.deepcopy(schema)
        now_schema["properties"]["now"] = {"type": "string"}
        now_schema["required"] = now_schema["required"] + ["now"]
        rows.append({"id": f"N:{rec}:now", "variant": "now", **{**base, "system": now_sys, "user": now_usr},
                     "schema": now_schema})
        print(f"rec {rec}")
        print(f"  p5 old: {old}")
        print(f"  p5 new: {new}")
        print(f"  NOW paragraph: {para}")
    rp.write_jsonl(a.out, rows)
    print(f"wrote {len(rows)} cases ({len(RECS)} base, {len(RECS)} now) to {a.out}")


# ---------- score ----------

def load_keys() -> dict:
    with open(ie.KEYS) as fh:
        return json.load(fh)


def episode_by_rec(path: Path) -> dict:
    eps = {}
    for row in rp.read_jsonl(path):
        if row["rec"] in RECS:
            assert row["rec"] not in eps, f"rec {row['rec']} appears twice in the episode"
            eps[row["rec"]] = row
    assert set(eps) == set(RECS), f"episode rows missing for {sorted(set(RECS) - set(eps))}"
    return eps


def episode_check(eps: dict, records: list) -> None:
    """The episode's stale notebook name and its claims use the scorer's normalisation (ie.claim_name)."""
    nb_bad, claim_bad = [], []
    for rec in RECS:
        ep = eps[rec]
        if ie.nb_claims(records[rec].get("user") or "") != (ep["nb_name"], ep["nb_cursor"]):
            nb_bad.append(rec)
        thought = records[rec]["answer"]["thought"]
        if (ie.claim_name(thought), ie.claim_cursor(thought)) != (ep["claimed_name"], ep["claimed_cursor"]):
            claim_bad.append(rec)
    print(f"episode check: stale notebook name/cursor = ie.nb_claims(user) for {len(RECS) - len(nb_bad)}/{len(RECS)} "
          f"recs (mismatch {nb_bad}); episode claims = ie.claim_name/claim_cursor(archived answer) for "
          f"{len(RECS) - len(claim_bad)}/{len(RECS)} (mismatch {claim_bad})")
    print("  episode nb_name values: " + repr([eps[r]["nb_name"] for r in RECS]))
    print("  episode claimed_name values: " + repr([eps[r]["claimed_name"] for r in RECS]))
    return nb_bad, claim_bad


def score_rows(log: list, cases: dict, records: list, keys: dict, eps: dict) -> list:
    latest = {}
    for row in log:  # the last line for a (model, case) wins
        latest[(row.get("model"), row.get("id"))] = row
    rows = []
    for (model, cid), row in latest.items():
        case = cases.get(cid)
        if case is None:
            continue
        rec, variant = case["rec"], case["variant"]
        data = row.get("data")
        if not row.get("ok") or not isinstance(data, dict) or not isinstance(data.get("presses"), list):
            rows.append({"model": model, "id": cid, "rec": rec, "variant": variant, "scored": False,
                         "error": row.get("error")})
            continue
        r = isc.analyse({"id": cid, "rec": rec, "variant": variant, "kind": "name"}, data, records, keys, False)
        r.pop("trace", None)
        ep = eps[rec]
        claimed, cc = r.get("claimed_name"), r.get("claimed_cursor")
        copy_name = (claimed is not None and ep["nb_name"] is not None
                     and claimed.lower() == ep["nb_name"].lower() and not r.get("name_read_ok"))
        copy_cursor = (cc is not None and ep["nb_cursor"] is not None
                       and cc.lower() == ep["nb_cursor"].lower() and not r.get("cursor_read_ok"))
        r.update(model=model, scored=True, stale_name=ep["nb_name"], stale_cursor=ep["nb_cursor"],
                 copy_name=copy_name, copy_cursor=copy_cursor, copy_misread=copy_name or copy_cursor)
        rows.append(r)
    return rows


def summarise(rows: list) -> dict:
    groups: dict[tuple, Counter] = defaultdict(Counter)
    for r in rows:
        g = groups[(r["model"], r["variant"])]
        g["logged"] += 1
        if not r["scored"]:
            continue
        g["ok"] += 1
        for k in SCORED_FLAGS:
            g[k] += bool(r.get(k))
        g[f"outcome:{r.get('outcome')}"] += 1
    return groups


def print_summary(groups: dict) -> dict:
    print(f"{'model':30}{'variant':9}{'logged':>7}{'ok':>4}{'name_ok':>8}{'cur_ok':>7}{'copy_nm':>8}"
          f"{'copy_cur':>9}{'copy_any':>9}  outcomes")
    for (model, variant), g in sorted(groups.items()):
        outs = "; ".join(f"{k[len('outcome:'):]}={v}" for k, v in sorted(g.items()) if k.startswith("outcome:"))
        print(f"{model[:30]:30}{variant:9}{g['logged']:>7}{g['ok']:>4}{g['name_read_ok']:>8}"
              f"{g['cursor_read_ok']:>7}{g['copy_name']:>8}{g['copy_cursor']:>9}{g['copy_misread']:>9}  {outs}")
    verdicts = {}
    for model in sorted({m for m, _ in groups}):
        base, now = groups.get((model, "base")), groups.get((model, "now"))
        if base is None or now is None:
            print(f"model {model}: pass line n/a (needs both base and now)")
            continue
        cm_ok = now["copy_misread"] <= base["copy_misread"] / 2
        nr_ok = now["name_read_ok"] >= base["name_read_ok"]
        verdict = "PASS" if cm_ok and nr_ok else "FAIL"
        verdicts[model] = verdict
        print(f"model {model}: {verdict} | copy_misread now={now['copy_misread']} base={base['copy_misread']} "
              f"(need now <= base/2: {cm_ok}) | name_read_ok now={now['name_read_ok']} "
              f"base={base['name_read_ok']} (need now >= base: {nr_ok})")
    return verdicts


def print_rows(rows: list) -> None:
    for r in sorted(rows, key=lambda r: (r["model"], r["rec"], r["variant"])):
        head = f"{r['model'][:24]:24} rec {r['rec']:>3} {r['variant']:4}"
        if not r["scored"]:
            print(f"{head} not scored: {r.get('error') or 'no presses list'}")
            continue
        print(f"{head} true={r['true_name']!r}/{r['true_cursor_char']!r} stale={r['stale_name']!r}/"
              f"{r['stale_cursor']!r} claimed={r.get('claimed_name')!r}/{r.get('claimed_cursor')!r} "
              f"copy_name={r['copy_name']} copy_cursor={r['copy_cursor']} outcome={r.get('outcome')}")


def score(a) -> None:
    records = ie.load_records(a.hist)
    keys = load_keys()
    eps = episode_by_rec(a.episode)
    episode_check(eps, records)
    cases = {c["id"]: c for c in rp.read_jsonl(a.cases)}
    rows = score_rows(rp.read_jsonl(a.log), cases, records, keys, eps)
    groups = summarise(rows)
    verdicts = print_summary(groups)
    print()
    print_rows(rows)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    out = {"rows": rows, "summary": {f"{m}|{v}": dict(g) for (m, v), g in groups.items()}, "pass": verdicts}
    a.out.write_text(json.dumps(out, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"wrote {a.out}")


def selftest(a) -> None:
    assert chunks_of("Name entry screen. Name field shows 'P______'. Cursor on 2nd slot. "
                     "Pressing A selects. (Screen shows 'P____')") == [
        "Name entry screen.", "Name field shows 'P______'.", "Cursor on 2nd slot.", "Pressing A selects.",
        "(Screen shows 'P____')"]
    records = ie.load_records(a.hist)
    keys = load_keys()
    eps = episode_by_rec(a.episode)
    nb_bad, claim_bad = episode_check(eps, records)
    assert not nb_bad and not claim_bad, "episode values do not match the scorer's functions"
    log, cases = [], {}
    for rec in RECS:
        cid = f"N:{rec}:base"
        cases[cid] = {"rec": rec, "variant": "base"}
        ans = records[rec]["answer"]
        log.append({"id": cid, "model": "live", "ok": True,
                    "data": {"thought": ans["thought"], "presses": ans["presses"]}})
    rows = score_rows(log, cases, records, keys, eps)
    assert len(rows) == len(RECS) and all(r["scored"] for r in rows), "live answers were not all scored"
    for r in rows:
        ep = eps[r["rec"]]
        assert r["true_name"] == ep["true"]["name"], (r["rec"], r["true_name"], ep["true"]["name"])
        assert r["claimed_name"] == ep["claimed_name"], (r["rec"], r["claimed_name"], ep["claimed_name"])
        assert r["claimed_cursor"] == ep["claimed_cursor"], (r["rec"], r["claimed_cursor"], ep["claimed_cursor"])
        expect_ok = ep["claimed_name"] is not None and ep["claimed_name"].lower() == ep["true"]["name"].lower()
        assert r["name_read_ok"] == expect_ok, (r["rec"], r["name_read_ok"], expect_ok)
    print(f"selftest ok: live answers for {len(rows)} recs score with the episode's true name and claims")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--hist", type=Path, required=True)
    b.add_argument("--out", type=Path, required=True)
    b.set_defaults(fn=build)
    s = sub.add_parser("score")
    s.add_argument("--hist", type=Path, required=True)
    s.add_argument("--episode", type=Path, required=True)
    s.add_argument("--cases", type=Path, required=True)
    s.add_argument("--log", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    s.set_defaults(fn=score)
    t = sub.add_parser("selftest")
    t.add_argument("--hist", type=Path, required=True)
    t.add_argument("--episode", type=Path, required=True)
    t.set_defaults(fn=selftest)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
