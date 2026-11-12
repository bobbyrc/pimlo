"""Name-entry screen decoder, emulator key table, simulator and episode table.

Measurement for the Pokemon Red name-entry screen (read-only analysis, no product code).
Scratch dir below is $S; the archive is $S/hist, the snapshot is $S/run/snapshot-1794503931.state.

Rerun from the repo root (uv run picks up the project environment):

  uv run python docs/measurements/input_effects.py glyphs --hist $S/hist
  uv run python docs/measurements/input_effects.py selftest --hist $S/hist
  uv run python docs/measurements/input_effects.py keys --snapshot $S/run/snapshot-1794503931.state
  uv run python docs/measurements/input_effects.py selftest --hist $S/hist
  uv run python docs/measurements/input_effects.py episode --hist $S/hist --out $S/episode.jsonl
"""

import argparse
import base64
import collections
import gzip
import io
import json
import re
import statistics
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
GLYPHS = HERE / "input_effects_glyphs.json"
KEYS = HERE / "input_effects_keys.json"
TARGET = "pimlo"
DIRS = ["UP", "DOWN", "LEFT", "RIGHT"]

# keyboard layout by case, indexed [row-1][col-1]; rows 4-5 identical in both cases
_LOWER = [
    list("abcdefghi"),
    list("jklmnopqr"),
    list("stuvwxyz") + [""],
    ["×", "(", ")", ":", ";", "[", "]", "<PK>", "<MN>"],
    ["-", "?", "!", "♂", "♀", "/", ".", ",", "<ED>"],
]
_UPPER = [list("ABCDEFGHI"), list("JKLMNOPQR"), list("STUVWXYZ") + [""]] + _LOWER[3:]
LAYOUT = {"lower": _LOWER, "upper": _UPPER}


def kchar(case, r, c):
    return LAYOUT[case][r - 1][c - 1]


# ---------------------------------------------------------------- frames and records


def load_records(hist_dir: Path) -> list[dict]:
    """All archive records in file-name order; frame.png and system.text resolved by sha."""
    recs = []
    files = sorted(p for p in Path(hist_dir).iterdir() if p.name.endswith((".jsonl", ".jsonl.gz")))
    for f in files:
        opener = gzip.open if f.name.endswith(".gz") else open
        with opener(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    recs.append(json.loads(line))
    png, text = {}, {}
    for r in recs:
        fr = r.get("frame") or {}
        if fr.get("png"):
            png.setdefault(fr["sha"], fr["png"])
        sy = r.get("system") or {}
        if sy.get("text"):
            text.setdefault(sy["sha"], sy["text"])
    for r in recs:
        fr = r.get("frame") or {}
        if not fr.get("png") and fr.get("sha") in png:
            fr["png"] = png[fr["sha"]]
        sy = r.get("system") or {}
        if not sy.get("text") and sy.get("sha") in text:
            sy["text"] = text[sy["sha"]]
    return recs


def frame_of(rec: dict) -> np.ndarray:
    """(144,160,3) uint8 RGB screen the model saw at turn start."""
    im = Image.open(io.BytesIO(base64.b64decode(rec["frame"]["png"]))).convert("RGB")
    return np.asarray(im, dtype=np.uint8)


# ---------------------------------------------------------------- tiles and glyph matching


def tiles(frame: np.ndarray) -> np.ndarray:
    """Binary tiles [row 0..17, col 0..19, 8, 8]; dark = mean RGB < 128."""
    dark = frame.mean(axis=2) < 128
    return dark.reshape(18, 8, 20, 8).transpose(0, 2, 1, 3)


def hexkey(t: np.ndarray) -> str:
    return f"{int.from_bytes(np.packbits(t.reshape(-1)).tobytes(), 'big'):016x}"


def ham(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


_CACHE = {}


def _glyph_data():
    if "g" not in _CACHE:
        g = json.loads(GLYPHS.read_text(encoding="utf-8"))
        _CACHE["g"] = (g["glyphs"], g["cursor"], g["title_player"])
    return _CACHE["g"]


def read_tile(h: str, glyphs: dict) -> str:
    """Exact template match, else nearest template within Hamming distance 3, else '?'."""
    if h in glyphs:
        return glyphs[h]
    best = min(glyphs, key=lambda k: ham(k, h))
    return glyphs[best] if ham(best, h) <= 3 else "?"


# ---------------------------------------------------------------- decoder


def decode(frame: np.ndarray):
    """Name-entry state from a frame, or None when the frame is not the name screen."""
    glyphs, cursor_hex, title_hex = _glyph_data()
    T = tiles(frame)
    nonblank = T.reshape(18, 20, -1).any(axis=2)
    if not (nonblank[4].all() and nonblank[14].all() and nonblank[5, 2]):
        return None
    # cursor: exact template anywhere in the keyboard area, else nearest within 3 bits
    pos = [(r, c) for r in range(5, 16) for c in range(20)]
    hexes = {p: hexkey(T[p]) for p in pos}
    found = [p for p in pos if hexes[p] == cursor_hex]
    if not found:
        near = [p for p in pos if ham(hexes[p], cursor_hex) <= 3]
        if not near:
            return None
        found = [min(near, key=lambda p: ham(hexes[p], cursor_hex))]
    r, c = found[0]
    if (r, c) == (15, 1):
        cursor, cursor_is_toggle = [6, 1], True
    else:
        cursor, cursor_is_toggle = [(r - 5) // 2 + 1, (c + 1) // 2], False
    # case from the first keyboard letter
    h52 = hexkey(T[5, 2])
    hex_of = {v: k for k, v in glyphs.items()}
    case = "lower" if ham(h52, hex_of["a"]) <= ham(h52, hex_of["A"]) else "upper"
    # name from row 2, cols 10..16
    name = ""
    for c in range(10, 17):
        if not nonblank[2, c]:
            if name:
                break
            continue
        name += read_tile(hexkey(T[2, c]), glyphs)
    row1 = [hexkey(T[1, c]) for c in range(20)]
    if row1 == title_hex:
        title = "player"
    elif nonblank[1].any():
        title = "rival"
    else:
        title = "other"
    cchar = "<CASE>" if cursor_is_toggle else kchar(case, *cursor)
    return {"case": case, "name": name, "cursor": cursor, "cursor_char": cchar, "title": title}


# ---------------------------------------------------------------- simulator


def _cell(d_or_state):
    return f"{d_or_state['cursor'][0]},{d_or_state['cursor'][1]}"


def sim(state: dict, presses: list, keys: dict) -> dict:
    """Simulate presses on a name-entry state. Unknown behaviour returns {"unsimulable": reason}."""
    name, cur, case, done = state["name"], tuple(state["cursor"]), state["case"], state.get("done", False)
    start = tuple(keys["start_cell"]) if "start_cell" in keys else (2, 9)

    def out(extra=None):
        res = {"name": name, "cursor": list(cur), "case": case, "done": done}
        if extra:
            res.update(extra)
        return res

    def apply_effect(eff):
        nonlocal name, cur, case
        if eff.get("off"):
            return "left the name screen"
        name, cur, case = eff["name"], tuple(eff["cursor"]), eff["case"]
        return None

    for p in presses:
        btns = set(p["buttons"])
        if len(btns) != 1:
            return out({"unsimulable": f"multi-button press {sorted(btns)}"})
        b = next(iter(btns))
        n = int(p.get("repeat", 1) or 1)
        for _ in range(n):
            before = (name, cur, case, done)
            key = f"{cur[0]},{cur[1]}"
            why = None
            if b in DIRS:
                dest = keys["move"].get(key, {}).get(b)
                if dest is None:
                    why = f"no measured move {b} from {key}"
                elif dest == "off":
                    why = f"move {b} from {key} left the screen"
                else:
                    cur = tuple(int(x) for x in dest.split(","))
            elif b == "A":
                ent = keys["a"].get(key)
                if ent is None:
                    why = f"no measured A at {key}"
                elif ent["type"] == "other" and ent.get("note") == "no change":
                    pass
                elif ent["type"] == "case":
                    case = "upper" if case == "lower" else "lower"
                elif ent["type"] == "char":
                    if len(name) >= 7:
                        af = keys["a_full"]["on_letter"]
                        if af["cursor_before"] == list(cur) and af["name_after"] == name:
                            cur = tuple(af["cursor_after"])  # measured: cursor jumps to <ED> again
                        else:
                            why = "A with 7 letters on this cell not measured as no-op"
                    else:
                        ch = kchar(case, *cur)
                        name += ch if ch.isalpha() else ent["char"]
                        if len(name) == 7:
                            cur = tuple(keys["auto_cursor_at_7"])  # the game jumps to <ED>
                elif ent["type"] == "other" and kchar(case, *cur) == "<ED>":
                    done = True
                else:
                    why = f"A at {key} is {ent.get('note', ent['type'])}"
            elif b in ("START", "SELECT"):
                if cur != start:
                    why = f"{b} away from start cell"
                else:
                    why = apply_effect(keys[b.lower()])
            elif b == "B":
                # measured: B deletes the last letter and leaves cursor and case alone
                # (b_one, b_empty); on an empty name it changes nothing
                if name != "":
                    name = name[:-1]
            else:
                why = f"unknown button {b}"
            if why:
                return out({"unsimulable": why})
            if (name, cur, case, done) == before:
                break  # the bot stops a repeat at the first unchanged repetition
    return out()


# ---------------------------------------------------------------- glyphs


def cmd_glyphs(args):
    recs = load_records(Path(args.hist))
    f52 = frame_of(recs[52])
    f55 = frame_of(recs[55])
    T52, T55 = tiles(f52), tiles(f55)
    glyphs, collisions = {}, []

    def add(h, ch, src):
        if h in glyphs and glyphs[h] != ch:
            collisions.append({"hex": h, "kept": glyphs[h], "dropped": ch, "from": src})
            return
        glyphs.setdefault(h, ch)

    # lower case: letters rows 1-3 and single-tile symbols rows 4-5 from rec 52
    for kr in range(1, 6):
        for kc in range(1, 10):
            ch = kchar("lower", kr, kc)
            t = T52[5 + 2 * (kr - 1), 2 * kc]
            if ch and len(ch) == 1 and t.any():
                add(hexkey(t), ch, "rec 52 lower")
    # upper case letters rows 1-3 from rec 55 (upper keyboard)
    for kr in range(1, 4):
        for kc in range(1, 10):
            ch = kchar("upper", kr, kc)
            t = T55[5 + 2 * (kr - 1), 2 * kc]
            if ch and t.any():
                add(hexkey(t), ch, "rec 55 upper")
    cursor = hexkey(T52[7, 5])
    title = [hexkey(T52[1, c]) for c in range(20)]
    out = {
        "glyphs": glyphs,
        "cursor": cursor,
        "title_player": title,
        "source": {"lower": "rec 52 keyboard tiles", "upper": "rec 55 keyboard tiles",
                   "cursor": "rec 52 tile (7,5)", "title_player": "rec 52 row 1"},
        "collisions": collisions,
    }
    GLYPHS.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"glyphs: {len(glyphs)} templates, collisions: {len(collisions)}")
    for c in collisions:
        print("  collision", c)
    print("wrote", GLYPHS)


# ---------------------------------------------------------------- selftest


def cmd_selftest(args):
    recs = load_records(Path(args.hist))
    dec = {i: decode(frame_of(recs[i])) for i in [0, 14, 45, 46, 47, 48, 49, 52, 53, 54, 55]}
    checks = []

    def check(label, ok, got):
        checks.append(ok)
        print(("PASS " if ok else "FAIL ") + label + f"  got={got}")

    check("rec 0 is not the name screen", dec[0] is None, dec[0])
    d = dec[52]
    check("rec 52 name hjrl cursor [2,3] l lower player",
          d and d["name"] == "hjrl" and d["cursor"] == [2, 3] and d["cursor_char"] == "l"
          and d["case"] == "lower" and d["title"] == "player", d)
    for i, name, cc in [(45, "do", "o"), (47, "p", "p"), (48, "phpop", "p"), (49, "", "p")]:
        d = dec[i]
        check(f"rec {i} name {name!r} cursor_char {cc!r}",
              d and d["name"] == name and d["cursor_char"] == cc, d)
    d = dec[46]
    check("rec 46 name 'a' cursor [1,1]", d and d["name"] == "a" and d["cursor"] == [1, 1], d)
    d = dec[54]
    check("rec 54 name hjrlqfk lower", d and d["name"] == "hjrlqfk" and d["case"] == "lower", d)
    d = dec[55]
    check("rec 55 upper, hjrlqfk, cursor_char <ED>",
          d and d["case"] == "upper" and d["name"] == "hjrlqfk" and d["cursor_char"] == "<ED>", d)
    d = dec[14]
    check("rec 14 upper, AAA, cursor [1,1]",
          d and d["case"] == "upper" and d["name"] == "AAA" and d["cursor"] == [1, 1], d)
    if KEYS.exists():
        keys = json.loads(KEYS.read_text(encoding="utf-8"))
        for a, b in [(47, 48), (52, 53)]:
            s = dec[a]
            st = {"name": s["name"], "cursor": s["cursor"], "case": s["case"]}
            res = sim(st, recs[a]["answer"]["presses"], keys)
            want = decode(frame_of(recs[b]))
            want = want["name"] if want else None
            check(f"sim rec {a} presses -> rec {b} name", res.get("name") == want and "unsimulable" not in res,
                  res)
    else:
        print("SKIP sim checks: no keys file yet")
    print(f"selftest: {sum(checks)}/{len(checks)} passed")
    return 0 if all(checks) else 1


# ---------------------------------------------------------------- keys (emulator)


def cmd_keys(args):
    import tempfile

    from pimlo.buttons import Press, apply_press
    from pimlo.config import load_settings
    from pimlo.emulator import RetroEmulator

    s = load_settings()
    INT = ROOT / "src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy"
    snap = Path(args.snapshot).read_bytes()
    with tempfile.TemporaryDirectory() as w:
        emu = RetroEmulator(s.game, INT, s.rom_path, Path(w))
        emu.restore(snap)
        for _ in range(30):
            emu.step(frozenset())
        start_dec = decode(emu.frame())
        assert start_dec and start_dec["case"] == "lower" and start_dec["name"] == "", start_dec
        assert start_dec["cursor"] == [2, 9], start_dec
        start_blob = emu.snapshot()

        def press(blob, btn, hold=8, wait=4):
            emu.restore(blob)
            apply_press(emu, Press(frozenset({btn}) if btn else frozenset(), hold=hold, wait=wait))
            for _ in range(30):
                emu.step(frozenset())
            return emu.snapshot()

        def read(blob=None):
            return decode(emu.frame())

        def k(d):
            return f"{d['cursor'][0]},{d['cursor'][1]}"

        lower_case_tag = "lower"

        def cell_rc(cell):
            return [int(x) for x in cell.split(",")]

        def explore(blob0, dec0, do_a):
            blobs = {k(dec0): blob0}
            queue = [k(dec0)]
            move, akeys = {}, {}
            while queue:
                cell = queue.pop(0)
                blob = blobs[cell]
                move[cell] = {}
                for dn in DIRS:
                    nb = press(blob, dn)
                    d = read()
                    if d is None:
                        move[cell][dn] = "off"
                        continue
                    dest = k(d)
                    move[cell][dn] = dest
                    if dest not in blobs:
                        blobs[dest] = nb
                        queue.append(dest)
                if do_a:
                    nb = press(blob, "A")
                    d = read()
                    if d is None:
                        akeys[cell] = {"type": "other", "note": "left name screen"}
                    elif d["case"] != "lower":
                        akeys[cell] = {"type": "other", "note": "case flipped to upper"}
                    elif d["cursor"] != [int(x) for x in cell.split(",")]:
                        akeys[cell] = {"type": "other", "note": f"cursor moved to {d['cursor']}"}
                    elif d["name"] == "":
                        akeys[cell] = {"type": "other", "note": "no change"}
                    elif d["cursor_char"] == "<CASE>":
                        akeys[cell] = {"type": "case"}
                    elif len(d["name"]) == 1 and d["name"] == kchar(lower_case_tag, *cell_rc(cell)):
                        akeys[cell] = {"type": "char", "char": d["name"]}
                    else:
                        akeys[cell] = {"type": "other", "note": f"name became {d['name']!r}, expected {kchar(lower_case_tag, *cell_rc(cell))!r}"}
                    if cell == "6,1":
                        akeys[cell] = {"type": "case"}
            return blobs, move, akeys

        lower_blobs, move_lower, a_lower = explore(start_blob, start_dec, True)
        # the toggle cell's blob is the one after moving onto it; A on it flips case
        upper_blob = press(lower_blobs["6,1"], "A")
        upper_dec = decode(emu.frame())
        assert upper_dec and upper_dec["case"] == "upper", upper_dec
        _, move_upper, _ = explore(upper_blob, upper_dec, False)
        diffs = []
        for cell, dd in move_lower.items():
            for dn, dest in dd.items():
                ud = move_upper.get(cell, {}).get(dn, "n/a")
                if ud != dest:
                    diffs.append({"cell": cell, "dir": dn, "lower": dest, "upper": ud})

        def effect(blob, btn_seq):
            b = blob
            for btn in btn_seq:
                b = press(b, btn)
            d = read()
            if d is None:
                return {"off": True}
            return {"name": d["name"], "cursor": d["cursor"], "case": d["case"]}

        start_eff = effect(start_blob, ["START"])
        select_eff = effect(start_blob, ["SELECT"])
        one_blob = press(start_blob, "A")  # 'r' typed
        b_one = effect(one_blob, ["B"])
        b_empty = effect(start_blob, ["B"])
        blob = start_blob
        for _ in range(7):
            blob = press(blob, "A")
        d7 = read()
        auto7 = d7["cursor"]
        b2, dd = blob, d7
        for _ in range(6):  # walk the cursor back onto a letter
            b2 = press(b2, "UP")
            dd = read()
            if dd is None or dd["cursor_char"].isalpha():
                break
        on_letter_cur = dd["cursor"] if dd else None
        press(b2, "A")
        d8 = read()
        ed_blob = press(blob, "A")
        ed_left = decode(emu.frame()) is None
        a_full = {
            "on_letter": {"cursor_before": on_letter_cur, "name_before": d7["name"],
                          "name_after": d8["name"] if d8 else None,
                          "cursor_after": d8["cursor"] if d8 else None,
                          "case_after": d8["case"] if d8 else None, "left": d8 is None},
            "on_ed": {"name_before": d7["name"], "left": ed_left},
        }
        upper_pairs = len(diffs)
    out = {
        "move": move_lower,
        "a": a_lower,
        "start": start_eff,
        "select": select_eff,
        "b_one": b_one,
        "b_empty": b_empty,
        "a_full": a_full,
        "upper_moves_differ": diffs,
        "start_cell": [2, 9],
        "auto_cursor_at_7": auto7,
    }
    KEYS.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("keys: lower cells", len(move_lower), "upper cells", len(move_upper), "upper diffs", upper_pairs)
    print("wrote", KEYS)


# ---------------------------------------------------------------- episode table


NAME_RE = re.compile(r"(?:name field|name|field)\s+(?:currently\s+)?(?:shows|is showing|displays|now shows)\s*(?:only\s+)?'([^']*)'", re.I)
EMPTY_RE = re.compile(r"name field is empty|name field is empty again|all underscores|name is empty", re.I)
CUR_RE = re.compile(r"cursor (?:is |appears to be |seems to be )?(?:currently |already |now )?(?:on|at) '([^']+)'", re.I)


def norm(n):
    return re.sub(r"[-_ ·]", "", n)


NAME_PATTERNS = [
    NAME_RE,
    re.compile(r"name entry(?: screen)? (?:shows|is showing|displays) '([^']*)'", re.I),
    re.compile(r"with '([^']*)' (?:already )?(?:entered|typed)", re.I),
    re.compile(r"name field (?:currently )?(?:has|contains) '([^']*)'", re.I),
    re.compile(r"(?:shows|showing) '([^']*)' (?:in|as) the name", re.I),
]


def claim_name(text):
    for pat in NAME_PATTERNS:
        m = pat.search(text or "")
        if m:
            return norm(m.group(1))
    if EMPTY_RE.search(text or ""):
        return ""
    return None


def claim_cursor(text):
    m = CUR_RE.search(text or "")
    return m.group(1) if m else None


def nb_claims(user):
    if "Your notebook:" not in user:
        return None, None
    lines = user[user.index("Your notebook:"):].split("\n")
    line = None
    for ln in lines[1:]:
        if not ln.strip():
            break
        if "Name field shows" in ln or "name field shows" in ln:
            line = ln
            break
    if line is None:
        return None, None
    return claim_name(line), claim_cursor(line)


def prefix(n):
    n, t, i = n.lower(), TARGET, 0
    while i < min(len(n), len(t)) and n[i] == t[i]:
        i += 1
    return i


def wrong(n):
    return len(n) - prefix(n)


def outcome(s, r):
    if s is None or r is None:
        return None
    if r == s:
        return "neutral"
    if wrong(r) == 0 and prefix(r) > prefix(s):
        return "advanced"
    if wrong(s) > 0 and wrong(r) == 0 and prefix(r) >= prefix(s):
        return "repaired"
    if wrong(s) > 0 and wrong(r) == 0 and prefix(r) < prefix(s):
        return "repaired_overdeleted"
    return "regressed"


def presses_str(presses):
    parts = []
    for p in presses:
        b = "+".join(sorted(set(p["buttons"])))
        rep = int(p.get("repeat", 1) or 1)
        parts.append(b + (f"x{rep}" if rep > 1 else ""))
    return " ".join(parts)


def sim_trace(state, presses, keys):
    """Name after each repetition (repeats expanded); stops where the bot would stop a repeat."""
    st = {"name": state["name"], "cursor": list(state["cursor"]), "case": state["case"], "done": False}
    trace = []
    for p in presses:
        for _ in range(int(p.get("repeat", 1) or 1)):
            res = sim(st, [{"buttons": p["buttons"]}], keys)
            if "unsimulable" in res:
                trace.append(f"unsimulable: {res['unsimulable']}")
                return trace
            nxt = {k: res[k] for k in ("name", "cursor", "case", "done")}
            changed = nxt != st
            st = nxt
            trace.append(st["name"])
            if not changed:
                break
    return trace


def cmd_episode(args):
    keys = json.loads(KEYS.read_text(encoding="utf-8"))
    recs = load_records(Path(args.hist))
    decs = [decode(frame_of(r)) for r in recs]
    rows = []
    for i, r in enumerate(recs):
        d = decs[i]
        if d is None or r.get("answer") is None:
            continue
        ans = r["answer"]
        presses = ans.get("presses") or []
        th = ans.get("thought") or ""
        cn = claim_name(th)
        cc = claim_cursor(th)
        nbn, nbc = nb_claims(r.get("user") or "")
        true_state = {"name": d["name"], "cursor": d["cursor"], "case": d["case"], "done": False}
        st = sim(true_state, presses, keys)
        sim_true = st.get("unsimulable") and f"unsimulable: {st['unsimulable']}" or st["name"]
        nxt = decs[i + 1] if i + 1 < len(recs) else None
        next_true = nxt["name"] if nxt else None
        if "unsimulable" in st or next_true is None:
            m_next = None
        else:
            m_next = st["name"] == next_true
        sim_claimed = None
        if cn is not None and cc is not None:
            cell = None
            for prefer in ([1, 2, 3], [4, 5]):
                for rr in prefer:
                    for cidx in range(1, 10):
                        ch = kchar(d["case"], rr, cidx)
                        if ch and ch.lower() == cc.lower() and cell is None:
                            cell = [rr, cidx]
                if cell:
                    break
            if cell is not None:
                cs = {"name": cn, "cursor": cell, "case": d["case"], "done": False}
                sc = sim(cs, presses, keys)
                sim_claimed = sc.get("unsimulable") and f"unsimulable: {sc['unsimulable']}" or sc["name"]
        o_true = outcome(d["name"], None if sim_true.startswith("unsimulable") else sim_true)
        claim_ok_sim = sim_claimed is not None and not sim_claimed.startswith("unsimulable")
        o_claim = outcome(cn, sim_claimed if claim_ok_sim else None)
        read_name_ok = cn is not None and cn.lower() == d["name"].lower()
        read_cur_ok = cc is not None and cc.lower() == d["cursor_char"].lower()
        raw = [sorted(set(p["buttons"])) for p in presses]
        pure_b = bool(raw) and all(b == ["B"] for b in raw)
        if sim_true.startswith("unsimulable"):
            cat = "unsimulable"
        elif m_next is False:
            cat = "d_mismatch"
        elif pure_b:
            if cn is None:
                cat = "unparsed"
            elif cn.lower() != d["name"].lower():
                cat = "a_misread"
            else:
                so = sim({"name": cn, "cursor": d["cursor"], "case": d["case"], "done": False}, presses, keys)
                o_b = outcome(cn, None if "unsimulable" in so else so["name"])
                cat = "b_plan" if o_b not in ("advanced", "repaired") else "ok"
        elif cn is None or cc is None:
            cat = "unparsed"
        elif not (read_name_ok and read_cur_ok):
            cat = "a_misread"
        elif not claim_ok_sim:
            cat = "unsimulable_claim"
        elif o_claim not in ("advanced", "repaired"):
            cat = "b_plan"
        else:
            cat = "ok"
        trace = sim_trace(true_state, presses, keys)
        first_err, prev = None, d["name"]
        for idx, nm in enumerate(trace):
            if nm.startswith("unsimulable"):
                break
            if wrong(nm) > 0 and wrong(prev) == 0:
                first_err = idx
                break
            prev = nm
        n_pr = sum(int(p.get("repeat", 1) or 1) for p in presses)
        rows.append({
            "rec": i, "turn": i + 1,
            "t": datetime.fromtimestamp(r["t"]).astimezone().isoformat(timespec="seconds"),
            "title": d["title"], "true": d, "claimed_name": cn, "claimed_cursor": cc,
            "nb_name": nbn, "nb_cursor": nbc, "presses": presses_str(presses),
            "n_presses": n_pr,
            "sim_true": sim_true, "next_true": next_true, "sim_matches_next": m_next,
            "sim_claimed": sim_claimed, "outcome_true": o_true, "outcome_claimed": o_claim,
            "category": cat,
            "sim_trace": trace,
            "first_error_press": first_err,
            "blind_after_error": (n_pr - first_err - 1) if first_err is not None else None,
            "saw_expected": None,
            "_raw_buttons": raw,
        })
    by_key = {(row["rec"], row["title"]): row for row in rows}
    for row in rows:
        prev = by_key.get((row["rec"] - 1, row["title"]))
        if prev is None or prev["sim_claimed"] is None or prev["sim_claimed"].startswith("unsimulable"):
            continue
        cn = row["claimed_name"]
        row["saw_expected"] = bool(cn is not None and cn.lower() == prev["sim_claimed"].lower()
                                   and cn.lower() != row["true"]["name"].lower())
    with open(args.out, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"episode rows: {len(rows)} -> {args.out}")
    summarise(rows)


def summarise(rows):
    for title in ["player", "rival", "other"]:
        rs = [r for r in rows if r["title"] == title]
        if not rs:
            continue
        cats = collections.Counter(r["category"] for r in rs)
        name_ok = sum(1 for r in rs if r["claimed_name"] is not None and r["claimed_name"].lower() == r["true"]["name"].lower())
        cur_ok = sum(1 for r in rs if r["claimed_cursor"] is not None and r["claimed_cursor"].lower() == r["true"]["cursor_char"].lower())
        stale = 0
        for r in rs:
            if r["claimed_name"] is None or r["nb_name"] is None:
                continue
            if (r["claimed_name"], r["claimed_cursor"]) == (r["nb_name"], r["nb_cursor"]) and (
                    r["nb_name"].lower() != r["true"]["name"].lower()
                    or (r["nb_cursor"] or "").lower() != r["true"]["cursor_char"].lower()):
                stale += 1
        npr = [r["n_presses"] for r in rs]
        dele = [r for r in rs if r["_raw_buttons"] and all(b == ["B"] for b in r["_raw_buttons"])]
        dele_pref = [r for r in dele if prefix(r["true"]["name"]) > 0]
        print(f"[{title}] rows={len(rs)} categories={dict(cats)}")
        print(f"  name read correct={name_ok}  cursor read correct={cur_ok}  copied stale notebook={stale}")
        print(f"  n_presses mean={statistics.mean(npr):.2f} median={statistics.median(npr)}")
        print(f"  pure-deletion turns={len(dele)}  of which true name had prefix>0: {len(dele_pref)}")
        print(f"  outcome_claimed={dict(collections.Counter(str(r['outcome_claimed']) for r in rs))}")
        se = collections.Counter(str(r["saw_expected"]) for r in rs)
        print(f"  saw_expected true={se.get('True', 0)} false={se.get('False', 0)} n/a={se.get('None', 0)}")
        am = [r for r in rs if r["category"] == "a_misread"]
        am_se = sum(1 for r in am if r["saw_expected"] is True)
        am_nb = sum(1 for r in am if r["nb_name"] is not None and r["claimed_name"] == r["nb_name"])
        print(f"  a_misread={len(am)}  of which saw_expected true={am_se}  equal notebook claim={am_nb}")
        fe = [r for r in rs if r["first_error_press"] is not None]
        if fe:
            bl = [r["blind_after_error"] for r in fe]
            share = sum(1 for b in bl if b >= 3) / len(bl)
            print(f"  first error rows={len(fe)} blind_after_error mean={statistics.mean(bl):.2f} "
                  f"median={statistics.median(bl)} share>=3={share:.2f}")
        else:
            print("  first error rows=0")
    print("d_mismatch rows:")
    for r in rows:
        if r["category"] == "d_mismatch":
            print(f"  rec {r['rec']} presses: {r['presses']} | sim_true={r['sim_true']!r} next_true={r['next_true']!r}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("glyphs")
    g.add_argument("--hist", required=True)
    g.set_defaults(fn=cmd_glyphs)
    t = sub.add_parser("selftest")
    t.add_argument("--hist", required=True)
    t.set_defaults(fn=cmd_selftest)
    k = sub.add_parser("keys")
    k.add_argument("--snapshot", required=True)
    k.set_defaults(fn=cmd_keys)
    e = sub.add_parser("episode")
    e.add_argument("--hist", required=True)
    e.add_argument("--out", required=True)
    e.set_defaults(fn=cmd_episode)
    args = ap.parse_args(argv)
    rc = args.fn(args)
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
