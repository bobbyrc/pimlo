"""Summarise a pimlo bench run: new screens, button use, escalations, failures and prompt facts.

Read-only. Reads events.jsonl and progress.jsonl from RUN_DIR (a missing or damaged line counts as
empty). Play time comes from progress.jsonl (wall_s), as in pure_bench.py. --history takes turn-history
JSONL files (gzip allowed) and adds prompt and token facts. --contact OUT_PNG (needs --history) writes
a tile grid of the new-screen records the model saw, with captions; it is the only file written.
--json prints one JSON object instead of one key: value line per field.

Usage:
  uv run python docs/measurements/ps2_bench.py RUN_DIR [--history FILE ...] [--contact OUT_PNG]
      [--max-tiles 48] [--cols 6] [--json]
  uv run python docs/measurements/ps2_bench.py --selftest
"""
import argparse, base64, collections, io, json, os, re, sys, tempfile

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from night_bench import _events, _kind, _num  # noqa: E402
from pure_bench import _hms, _history, _play, _stats, render  # noqa: E402

NEW_TXT = "This screen is new: you have not seen it before."
MEM_TXT = "Memory bytes that changed since your last turn"
FLOOD_TXT = "too many to list one by one"
FLOOD_RE = re.compile(r"(\d+) bytes changed, too many to list one by one")
FAIL_KINDS = ("turn_failed", "turn_discarded", "fatal")
GAP, CAP_H, BG, WHITE = 4, 42, (40, 40, 40), (255, 255, 255)


def _at(by_t, t):  # h:mm:ss of epoch t, or None without progress samples
    p = _play(by_t, t)
    return None if p is None else _hms(p)


def _r1(x):
    return round(float(x), 1) if _num(x) else None


def _user(r):
    return r["user"] if isinstance(r.get("user"), str) else ""


def _sha(r):
    f = r.get("frame")
    return f.get("sha") if isinstance(f, dict) else None


def _parts(s):  # "A+B x3" -> A, B; "wait 30" -> wait; "START" -> START
    s = re.sub(r" x\d+$", "", s.strip())
    if s.startswith("wait"):
        return ["wait"]
    return [p.strip() for p in s.split("+") if p.strip()]


def _bins(starts, new, by_t):  # new turn_starts per 600 play seconds, up to the last turn_start
    plays = [p for p in (_play(by_t, e["t"]) for e in starts) if p is not None]
    if not plays:
        return []
    counts = [0] * (int(max(plays) // 600) + 1)
    for e in new:
        p = _play(by_t, e["t"])
        if p is not None and p >= 0:
            counts[int(p // 600)] += 1
    return counts


def _buttons(turns):
    total, per = collections.Counter(), collections.defaultdict(collections.Counter)
    for e in turns:
        model = e.get("model") if isinstance(e.get("model"), str) else "unknown"
        presses = e.get("buttons") if isinstance(e.get("buttons"), list) else []
        for b in presses:
            if isinstance(b, str):
                for name in _parts(b):
                    total[name] += 1
                    per[model][name] += 1
    return dict(total.most_common()), {m: dict(c.most_common()) for m, c in per.items()}


def _turn_row(e, by_t):
    thought = e.get("thought")
    return {"play": _at(by_t, e["t"]), "model": e.get("model"), "latency_s": _r1(e.get("latency_s")),
            "ttft_s": _r1(e.get("ttft_s")), "finish_reason": e.get("finish_reason"),
            "buttons": e.get("buttons"), "thought": thought[:300] if isinstance(thought, str) else None,
            "goal": e.get("goal")}


def _escalations(turns, by_t):  # each escalated turn, and the nearest earlier non-escalated turn
    esc, prev, last_plain = [], [], None
    for e in turns:
        if e.get("escalated") is True:
            esc.append(_turn_row(e, by_t))
            prev.append(_turn_row(last_plain, by_t) if last_plain else None)
        else:
            last_plain = e
    return esc, prev


def _failures(ev, by_t):
    out = []
    for e in ev:
        if _kind(e) in FAIL_KINDS:
            d = e["error"] if "error" in e else {k: v for k, v in e.items() if k not in ("t", "kind")}
            text = d if isinstance(d, str) else json.dumps(d, ensure_ascii=False, default=str)
            out.append({"play": _at(by_t, e["t"]), "kind": _kind(e), "error": text[:300]})
    return out


def _history_stats(recs):
    users = [_user(r) for r in recs]
    flood = [u for u in users if FLOOD_TXT in u]
    flood_counts = [int(m.group(1)) for m in (FLOOD_RE.search(u) for u in flood) if m]

    def by_model(field):
        g = collections.defaultdict(list)
        for r in recs:
            if _num(r.get(field)):
                g[str(r.get("model"))].append(r[field])
        return {m: _stats(v) for m, v in g.items()}

    return {
        "prompts_with_memory": sum(MEM_TXT in u for u in users),
        "prompts_with_flood": len(flood),
        "flood_counts": flood_counts,
        "flood_counts_stats": _stats(flood_counts),
        "prompt_tokens_stats": by_model("prompt_tokens"),
        "completion_tokens_stats": by_model("completion_tokens"),
        "new_screen_records": sum(NEW_TXT in u for u in users),
    }


def _spread(items, m):  # m items evenly spaced by index, always the first and the last
    if len(items) <= m:
        return items
    if m <= 1:  # one item: avoids the division by m - 1 below
        return items[:1]
    n = len(items)
    return [items[int(i * (n - 1) / (m - 1) + 0.5)] for i in range(m)]


def _sheet(tiles, cols, out):  # tiles: [(PIL image, [caption lines])], native size, dark background
    tw = max(im.width for im, _ in tiles)
    th = max(im.height for im, _ in tiles)
    cols = max(1, cols)
    rows = -(-len(tiles) // cols)
    sheet = Image.new("RGB", (cols * tw + (cols - 1) * GAP, rows * (th + CAP_H) + (rows - 1) * GAP), BG)
    draw, font = ImageDraw.Draw(sheet), ImageFont.load_default(size=14)
    for i, (im, lines) in enumerate(tiles):
        x, y = (i % cols) * (tw + GAP), (i // cols) * (th + CAP_H + GAP)
        sheet.paste(im, (x, y))
        for j, line in enumerate(lines):
            draw.text((x + 4, y + th + 4 + j * 18), line, fill=WHITE, font=font)
    sheet.save(out, optimize=True)


def _contact(recs, by_t, max_tiles, cols, out):
    pngs = {}
    for r in recs:
        f = r.get("frame")
        if isinstance(f, dict) and isinstance(f.get("sha"), str) and isinstance(f.get("png"), str):
            pngs.setdefault(f["sha"], f["png"])  # the png is sent only the first time a sha appears
    news = [(k, r) for k, r in enumerate([r for r in recs if NEW_TXT in _user(r)], 1)]
    usable = [(k, r) for k, r in news if _sha(r) in pngs]
    tiles = []
    for k, r in _spread(usable, max(1, max_tiles)):
        try:
            im = Image.open(io.BytesIO(base64.b64decode(pngs[_sha(r)]))).convert("RGB")
        except (ValueError, OSError):
            continue
        model = r.get("model") if isinstance(r.get("model"), str) else "?"
        tiles.append((im, [f"{_at(by_t, r['t']) or '?'}  {model.split('-')[0]}", f"#{k}"]))
    if not tiles:
        return 0, None
    _sheet(tiles, cols, out)
    return len(tiles), out


def build(run_dir, files=(), contact=None, max_tiles=48, cols=6):
    def path(name):
        return os.path.join(run_dir, name)

    pairs = [(float(s["t"]), float(s["wall_s"])) for s in _events(path("progress.jsonl"))
             if _num(s.get("t")) and _num(s.get("wall_s"))]
    by_t = sorted(pairs)
    ev = [e for e in _events(path("events.jsonl")) if _num(e.get("t"))]
    starts = [e for e in ev if _kind(e) == "turn_start"]
    new = [e for e in starts if e.get("screen_new") is True]
    turns = [e for e in ev if _kind(e) == "turn"]
    buttons, buttons_by_model = _buttons(turns)
    esc, esc_prev = _escalations(turns, by_t)
    lens = [len(e["buttons"]) for e in turns if isinstance(e.get("buttons"), list)]
    per = _bins(starts, new, by_t)
    rep = {
        "screens_new_total": len(new),
        "screens_per_10min": per,
        "screens_cumulative_10min": [sum(per[:i + 1]) for i in range(len(per))],
        "buttons": buttons,
        "buttons_by_model": buttons_by_model,
        "presses_per_turn": round(sum(lens) / len(lens), 2) if lens else None,
        "escalated_turns": esc,
        "escalated_prev": esc_prev,
        "turn_failed": _failures(ev, by_t),
    }
    if files:
        recs = sorted((r for f in files for r in _history(f) if _num(r.get("t"))), key=lambda r: r["t"])
        rep.update(_history_stats(recs))
        if contact:
            n, out = _contact(recs, by_t, max_tiles, cols, contact)
            rep["contact_tiles"], rep["contact_path"] = n, out
    return rep


def selftest():
    base = 1_800_000_000.0

    def write(d, name, rows):
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows) + "garbage {\n")  # a bad line is skipped

    with tempfile.TemporaryDirectory() as d:
        write(d, "progress.jsonl", [{"t": base, "wall_s": 0}, {"t": base + 1000, "wall_s": 1000}])
        write(d, "events.jsonl", [
            {"t": base + 10, "kind": "turn_start", "model": "m-1", "screen_new": True, "screen_seen": 0},
            {"t": base + 700, "kind": "turn_start", "model": "m-1", "screen_new": True, "screen_seen": 0},
            {"t": base + 705, "kind": "turn_start", "model": "m-1", "screen_new": False, "screen_seen": 2},
            {"t": base + 12, "kind": "turn", "model": "m-1", "escalated": False, "thought": "x" * 400,
             "buttons": ["A+B x3", "wait 30", "START"], "latency_s": 1.25, "ttft_s": 0.5},
            {"t": base + 20, "kind": "turn", "model": "m-2", "escalated": True, "buttons": ["UP"]},
            {"t": base + 30, "kind": "turn_failed", "error": "boom"},
            {"t": base + 32, "kind": "turn_discarded", "why": "stale"},
        ])
        png = io.BytesIO()
        Image.new("RGB", (4, 4), (200, 30, 30)).save(png, format="PNG")
        b64 = base64.b64encode(png.getvalue()).decode()
        flood = f"{MEM_TXT} (old → new):\n7117 bytes changed, too many to list one by one.\n\n{NEW_TXT}"
        hist = os.path.join(d, "turns-1.jsonl")
        write(d, "turns-1.jsonl", [
            {"t": base + 10, "model": "ornith-1.5-35b-a3b", "user": flood, "frame": {"sha": "a", "png": b64},
             "prompt_tokens": 100, "completion_tokens": 9},
            {"t": base + 700, "model": "qwen3.8-27b", "user": NEW_TXT, "frame": {"sha": "a"},
             "prompt_tokens": 300, "completion_tokens": 3},
        ])
        out = os.path.join(d, "sheet.png")
        rep = build(d, [hist], out, 48, 2)
        json.dumps(rep, default=str)
        render(rep)

        assert rep["screens_new_total"] == 2, rep["screens_new_total"]
        assert rep["screens_per_10min"] == [1, 1], rep["screens_per_10min"]
        assert rep["screens_cumulative_10min"] == [1, 2], rep["screens_cumulative_10min"]
        assert rep["buttons"] == {"A": 1, "B": 1, "wait": 1, "START": 1, "UP": 1}, rep["buttons"]
        assert rep["buttons_by_model"]["m-2"] == {"UP": 1}, rep["buttons_by_model"]
        assert rep["presses_per_turn"] == 2.0, rep["presses_per_turn"]
        assert len(rep["escalated_turns"]) == 1 and rep["escalated_turns"][0]["play"] == "0:00:20"
        assert rep["escalated_prev"][0]["play"] == "0:00:12"
        assert len(rep["escalated_prev"][0]["thought"]) == 300
        assert [f["error"] for f in rep["turn_failed"]] == ["boom", '{"why": "stale"}'], rep["turn_failed"]
        assert rep["prompts_with_memory"] == 1 and rep["prompts_with_flood"] == 1
        assert rep["flood_counts"] == [7117], rep["flood_counts"]
        assert rep["new_screen_records"] == 2, rep["new_screen_records"]
        assert rep["prompt_tokens_stats"]["qwen3.8-27b"]["n"] == 1
        assert rep["contact_tiles"] == 2, rep["contact_tiles"]
        with Image.open(out) as im:
            assert im.size == (2 * 4 + GAP, 4 + CAP_H), im.size  # two native 4x4 tiles, one row
    assert _spread(list(range(10)), 4) == [0, 3, 6, 9]
    assert _spread(list(range(10)), 3) == [0, 5, 9]
    assert _spread(list(range(5)), 1) == [0]
    print("selftest ok")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("run_dir", nargs="?")
    ap.add_argument("--history", nargs="+", default=[], metavar="FILE")
    ap.add_argument("--contact", metavar="OUT_PNG")
    ap.add_argument("--max-tiles", type=int, default=48)
    ap.add_argument("--cols", type=int, default=6)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.run_dir:
        ap.error("RUN_DIR is required")
    if args.contact and not args.history:
        ap.error("--contact needs --history")
    rep = build(args.run_dir, args.history, args.contact, args.max_tiles, args.cols)
    print(json.dumps(rep, ensure_ascii=False, default=str) if args.json else render(rep))


if __name__ == "__main__":
    main()
