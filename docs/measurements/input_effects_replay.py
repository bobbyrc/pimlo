"""Build replay request cases for the input-effects experiment (analysis only; no product code).

Each archived slow turn (the turn archive written by pimlo.history) is rebuilt as the request the bot
would send, with the variants the experiment compares. Requests are built by the product's own
PlannerClient.complete_json, with _post replaced by a function that records the URL and body and stops
the call, so nothing reaches a model server and headers (which hold credentials) are never kept.

Commands (run from the repo root):

  uv run python docs/measurements/input_effects_replay.py build \
      --hist $S/hist --events $S/run/events.jsonl --name-recs 84,90 \
      --world 250:$S/run/snapshot-1794505131.state --out $S/cases.jsonl

  uv run python docs/measurements/input_effects_replay.py build2 \
      --hist $S/hist --events $S/run/events.jsonl --name-recs 84,88 \
      --chain-snapshot $S/run/snapshot-1794503931.state --chain-rec 76 \
      --world-snapshots $S/run/snapshot-*.state --max-world 7 --out $S/r2/cases.jsonl --render $S/r2/render

  uv run python docs/measurements/input_effects_replay.py check --cases $S/cases.jsonl

Variants (name recs): base, po, ba, think, cap3, large. (world recs): base, ba, po, marker.
build2 (name recs): base, cap (press_cap), loc (press_locations, marks from a chain replay of the presses);
(world recs, from a snapshot and the presses of the turn that followed it): wbase, fixed (fixed_region).
"""

import argparse
import base64
import bisect
import difflib
import gzip
import io
import json
import sys
import tempfile
from collections import deque
from dataclasses import replace
from unittest import mock
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo import game_facts, motion, prompts, run_settings, slow_brain
from pimlo.brief import (player_brief, with_press_cap, without_affordances, without_before_after,
                         without_button_labels_note, without_fixed_region, without_game_facts, without_memory_diffs,
                         without_movement_summary, without_press_locations, without_press_outcomes, without_reflect,
                         without_repeat, without_show_removed)
from pimlo.buttons import shown
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.memory import snapshot_memory
from pimlo.model_profiles import compact_schema, strict_schema
from pimlo.notebook import _press
from pimlo.planner_client import PlannerClient
from pimlo.progress import load_probe
from pimlo.screen import grid_png
from pimlo.slow_brain import _turn_line
from pimlo.motion import FixedRegion, cells_text, change_regions, fixed_cells

ROOT = Path(__file__).resolve().parents[2]
INTEGRATION = ROOT / "src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy"
MODEL = "bt0/qwen3.8-flash-next"
URL_PREFIX = "https://ai.bt0.dev/v1"
RUN_ON = ("memory_diffs", "affordances", "goal_staleness", "repeat_presses")  # the run's four switches; all others off
LINE_HEAD = "- pressed: "
PAIR_BEFORE = "Choose up to 12 button presses"
PLACEHOLDER = "placeholder:placeholder"  # stands in for the bt0 credential during build only


def run_settings_for(on: dict) -> dict:
    s = {k: k in RUN_ON for k in run_settings.DEFAULTS}
    s.update(on)
    return s


def system_for(platform, on: dict) -> str:
    """The system text, built as slow_brain.take_turn builds it: template, then the without_* calls for each
    switch that is off, then player_brief fills the console values."""
    st = run_settings_for(on)
    system = prompts.defaults()["player_brief"]  # no override file: the registry default
    if not st["memory_diffs"]:
        system = without_memory_diffs(system)
    if not st["affordances"]:
        system = without_affordances(system)
    if not st["repeat_presses"]:
        system = without_repeat(system)
    if not st["movement_summary"]:
        system = without_movement_summary(system)
    if not st["button_labels_note"]:
        system = without_button_labels_note(system)
    if not game_facts.enabled(st):
        system = without_game_facts(system)
    if not st["show_removed"]:
        system = without_show_removed(system)
    if not st["press_outcomes"]:
        system = without_press_outcomes(system)
    if not st["before_after"]:
        system = without_before_after(system)
    if not st["press_locations"]:
        system = without_press_locations(system)
    if not st["fixed_region"]:
        system = without_fixed_region(system)
    if st["press_cap"]:
        system = with_press_cap(system, run_settings.PRESS_CAP)
    if not st["reflect"]:
        system = without_reflect(system)
    return player_brief(platform, system)


def turn_png(frame: np.ndarray, scale: int | None = None, *, grid_px: int) -> bytes:
    """The turn image as slow_brain.take_turn makes it: grid_png at the product's scale (scale None) or at scale."""
    return grid_png(frame, scale, every=grid_px)


def decode_png(data: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))


def load_records(hist: Path):
    """Records in file-name order. system.text and frame.png appear only on the first record with each sha,
    so they are collected by sha across all records."""
    recs: list[dict] = []
    files = [*hist.rglob("turns-*.jsonl"), *hist.rglob("turns-*.jsonl.gz")]
    for f in sorted(files, key=lambda p: p.name):
        opener = gzip.open if f.name.endswith(".gz") else open  # the archive gzips closed segments
        with opener(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    recs.append(json.loads(line))
    sys_text: dict[str, str] = {}
    frame_b64: dict[str, str] = {}
    for r in recs:
        if "text" in r["system"]:
            sys_text[r["system"]["sha"]] = r["system"]["text"]
        fr = r.get("frame")
        if fr and "png" in fr:
            frame_b64[fr["sha"]] = fr["png"]
    return recs, sys_text, frame_b64


def split_sections(user: str, texts: dict[str, str]) -> list[str]:
    """The archived user text as the product's section list. build_sections returns up to three groups
    (operator, notebook, the rest), each a "\\n\\n" join of its parts, and take_turn passes that list to
    complete_json, which sends one user message per group (the last carries the images). The archive keeps
    only the joined text, so the groups are recovered from the paragraphs: leading operator paragraphs, then
    the notebook paragraph (and its "Recently removed" paragraph when present), then the rest."""
    paras = user.split("\n\n")
    op_heads = tuple(texts[k].split("{")[0] for k in ("turn_operator_latest", "turn_operator_new", "turn_operator_history"))
    nb_head = texts["turn_notebook"].split("{")[0]
    removed_head = texts["turn_removed"].split("{")[0]
    i = 0
    op: list[str] = []
    while i < len(paras) and paras[i].startswith(op_heads):
        op.append(paras[i])
        i += 1
    nb: list[str] = []
    if i < len(paras) and paras[i].startswith(nb_head):
        nb.append(paras[i])
        i += 1
    if i < len(paras) and paras[i].startswith(removed_head):
        nb.append(paras[i])
        i += 1
    rest = paras[i:]
    assert not any(p.startswith(nb_head) for p in rest), "a second notebook paragraph: the split is wrong"
    sections = ["\n\n".join(g) for g in (op, nb, rest) if g]
    assert "\n\n".join(sections) == user
    return sections


def shown_of(rec: dict, platform) -> list[str]:
    """The labels the bot recorded for this turn's presses (slow_brain: Turn.buttons = shown(press))."""
    answer = rec.get("answer")
    if not isinstance(answer, dict) or not isinstance(answer.get("presses"), list):
        raise AssertionError(f"record at t={rec['t']} has no press list")
    out = []
    for item in answer["presses"]:
        if isinstance(item, dict) and "routine" in item:
            raise AssertionError("a routine press: the recent line cannot be matched without the notebook")
        try:
            out.append(shown(_press(item, platform)))
        except ValueError as e:
            raise AssertionError(f"press does not validate: {e}") from e
    return out


def template_pieces(tpl: str) -> tuple[str, str, str, str]:
    """The literal text around the four placeholders of turn_line (pressed, expected, changed, notebook)."""
    head = tpl.split("{pressed}")[0]
    sep1 = tpl.split("{pressed}")[1].split("{expected}")[0]
    sep2 = tpl.split("{expected}")[1].split("{changed}")[0]
    sep3 = tpl.split("{changed}")[1].split("{notebook}")[0]
    assert tpl.split("{notebook}")[1] == "", "turn_line has text after {notebook}"
    return head, sep1, sep2, sep3


def mark_line(line: str, marks, texts: dict[str, str]) -> str:
    """One recent-turn line with each press marked, as slow_brain._turn_line does when press_outcomes is on.
    Unmarked (the line returned as it was) when there are no marks or their count is not the press count."""
    tpl = texts["turn_line"]
    head, sep1, sep2, sep3 = template_pieces(tpl)
    body = line[len(head):]
    pressed, rest = body.split(sep1, 1)
    expected, rest = rest.split(sep2, 1)
    changed, notebook = rest.split(sep3, 1)
    fields = {"pressed": pressed, "expected": expected, "changed": changed, "notebook": notebook}
    assert prompts.fill(tpl, fields) == line, "a recent line does not match the turn_line template"
    buttons_part, paren, tail = pressed.partition(" (")
    suffix = paren + tail  # the repeat outcomes, kept as archived
    buttons = [] if buttons_part == "-" else buttons_part.split(", ")
    if marks is None or len(marks) != len(buttons):
        return line
    marked = ", ".join(f"{b} ({'changed' if c else 'no change'})" for b, c in zip(buttons, marks)) or "-"
    fields["pressed"] = marked + suffix
    return prompts.fill(tpl, fields)


class Ctx:
    def __init__(self, recs, sys_text, frame_b64, ts, platform, texts, client):
        self.recs, self.sys_text, self.frame_b64 = recs, sys_text, frame_b64
        self.ts, self.platform, self.texts, self.client = ts, platform, texts, client
        # record i began at turn_start rec_ts[i]: the latest turn_start at or before the record's time (a record's t
        # is its turn's start, 0.07 s after the event at most). turn_start events with no record (turns the archive
        # does not hold) shift the index, so records are never matched by position.
        times = [e["t"] for e in ts]
        self.rec_ts = [bisect.bisect_right(times, r["t"]) - 1 for r in recs]

    def archived_system(self, i: int) -> str:
        sha = self.recs[i]["system"]["sha"]
        assert sha in self.sys_text, f"rec {i}: system text for sha {sha} not in the archive"
        return self.sys_text[sha]

    def frame(self, i: int) -> np.ndarray:
        fr = self.recs[i].get("frame")
        assert fr and fr["sha"] in self.frame_b64, f"rec {i}: no frame png in the archive"
        return decode_png(base64.b64decode(self.frame_b64[fr["sha"]]))

    def aligned(self, i: int) -> None:
        """Record i's turn_start (rec_ts[i]) is the last turn_start before the record and the next one follows it."""
        k = self.rec_ts[i]
        assert k >= 0 and k + 1 < len(self.ts), f"no turn_start for record {i}"
        assert self.ts[k]["t"] <= self.recs[i]["t"] < self.ts[k + 1]["t"], f"turn_start/record {i} out of order"


class _Captured(Exception):
    """Raised by the fake _post to stop the call after the request is built."""

    def __init__(self, url: str, payload: bytes):
        super().__init__("captured")
        self.url, self.payload = url, payload


def request_for(client: PlannerClient, system: str, user, images, *, reasoning: str, max_tokens: int, schema: dict):
    def fake_post(url, payload, headers, deadline, on_line=None, redact=()):  # headers are dropped, never stored
        raise _Captured(url, payload)

    client._post = fake_post
    try:
        client.complete_json(system, user, images, schema, max_tokens=max_tokens, reasoning=reasoning)
    except _Captured as c:
        url, payload = c.url, c.payload
    else:
        raise AssertionError("no request was built")
    assert url.startswith(URL_PREFIX), f"unexpected URL prefix: {url[:40]}"
    return url, json.loads(payload)


def schema_for(platform, max_presses: int = slow_brain.MAX_PRESSES) -> dict:
    return slow_brain.schema(platform.buttons, strict=strict_schema(MODEL), reply=False,
                             compact=compact_schema(MODEL), max_presses=max_presses)


def case(ctx: Ctx, rec: int, variant: str, system: str, user, images, *, reasoning="off",
         max_tokens=slow_brain.MAX_REPLY_TOKENS, max_presses: int = slow_brain.MAX_PRESSES) -> dict:
    url, payload = request_for(ctx.client, system, user, images, reasoning=reasoning, max_tokens=max_tokens,
                               schema=schema_for(ctx.platform, max_presses))
    return {"id": f"{rec}-{variant}", "rec": rec, "variant": variant, "url": url, "payload": payload}


def mark_recent(ctx: Ctx, user: str, rec: int) -> str:
    """Re-render the recent-turn lines with press outcomes. Line k of this turn's list is record rec-n+k;
    its marks come from the turn_start event that begins the next turn (rec-n+k+1)."""
    texts = ctx.texts
    paras = user.split("\n\n")
    head = texts["turn_recent"].split("{")[0]
    idx = [i for i, p in enumerate(paras) if p.startswith(head)]
    assert len(idx) == 1, "expected one recent-turns paragraph"
    i = idx[0]
    lines = paras[i][len(head):].split("\n")
    n = len(lines)
    assert 1 <= n <= slow_brain.MAX_RECENT_TURNS and rec - n >= 0, f"rec {rec}: {n} recent lines"
    out = []
    for k, line in enumerate(lines):
        j = rec - n + k
        assert line.startswith(LINE_HEAD), "a recent line does not start with the turn_line head"
        ctx.aligned(j)
        ctx.aligned(j + 1)
        buttons_part = line[len(LINE_HEAD):].split(" | expected: ", 1)[0].split(" (", 1)[0]
        listed = [] if buttons_part == "-" else buttons_part.split(", ")
        assert listed == shown_of(ctx.recs[j], ctx.platform), f"recent line {k} is not record {j}"
        marks = ctx.ts[ctx.rec_ts[j] + 1].get("press_outcomes")  # the turn_start that ends record j's turn
        out.append(mark_line(line, marks, texts))
    paras[i] = head + "\n".join(out)
    return "\n\n".join(paras)


def closing_pair(ctx: Ctx, user: str) -> str:
    grid = str(ctx.platform.grid_px)
    closing = prompts.fill(ctx.texts["turn_closing"], {"grid_px": grid})
    assert user.endswith(closing), "archived user text does not end with the filled turn_closing"
    return user[: -len(closing)] + prompts.fill(ctx.texts["turn_closing_pair"], {"grid_px": grid})


def insert_marker(ctx: Ctx, user: str, block: str) -> str:
    """Insert the facts block where build_sections puts it: after the screen-changed line and, when there is
    one, the screen-visit line."""
    paras = user.split("\n\n")
    changed_head = ctx.texts["turn_screen_changed"].split("{")[0]
    idx = [i for i, p in enumerate(paras) if p.startswith(changed_head)]
    assert len(idx) == 1, "expected one screen-changed paragraph"
    i = idx[0]
    visit_heads = (ctx.texts["turn_screen_seen"].split("{")[0], ctx.texts["turn_screen_new"].split("{")[0])
    if i + 1 < len(paras) and paras[i + 1].startswith(visit_heads):
        i += 1
    return "\n\n".join(paras[: i + 1] + [block] + paras[i + 1:])


def name_cases(ctx: Ctx, rec: int) -> list[dict]:
    p = ctx.platform
    user = ctx.recs[rec]["user"]
    assert system_for(p, {}) == ctx.archived_system(rec), "system text differs from the archive (see diff)"
    sections = split_sections(user, ctx.texts)
    frame = ctx.frame(rec)
    grid = p.grid_px
    img = turn_png(frame, grid_px=grid)
    out = [case(ctx, rec, "base", system_for(p, {}), sections, img)]
    out.append(case(ctx, rec, "po", system_for(p, {"press_outcomes": True}),
                    split_sections(mark_recent(ctx, user, rec), ctx.texts), img))
    out.append(case(ctx, rec, "ba", system_for(p, {"before_after": True}),
                    split_sections(closing_pair(ctx, user), ctx.texts),
                    [turn_png(ctx.frame(rec - 1), grid_px=grid), img]))
    out.append(case(ctx, rec, "think", system_for(p, {}), sections, img, reasoning="on",
                    max_tokens=slow_brain.THINKING_MAX_TOKENS))
    assert user.count(PAIR_BEFORE) == 1, "cap3 substring must occur exactly once"
    out.append(case(ctx, rec, "cap3", system_for(p, {}),
                    split_sections(user.replace(PAIR_BEFORE, "Choose at most 3 button presses"), ctx.texts), img))
    out.append(case(ctx, rec, "large", system_for(p, {}), sections, turn_png(frame, 5, grid_px=grid)))
    return out


def world_cases(ctx: Ctx, rec: int, snap: Path) -> list[dict]:
    p = ctx.platform
    stamp = int(snap.stem.split("-")[-1])
    ctx.aligned(rec)
    k = ctx.rec_ts[rec]
    assert ctx.ts[k]["t"] < stamp < ctx.ts[k + 1]["t"], "snapshot is not between this turn_start and the next"
    user = ctx.recs[rec]["user"]
    assert system_for(p, {}) == ctx.archived_system(rec), "system text differs from the archive (see diff)"
    sections = split_sections(user, ctx.texts)
    frame = ctx.frame(rec)
    img = turn_png(frame, grid_px=p.grid_px)
    out = [case(ctx, rec, "base", system_for(p, {}), sections, img)]
    out.append(case(ctx, rec, "ba", system_for(p, {"before_after": True}),
                    split_sections(closing_pair(ctx, user), ctx.texts),
                    [turn_png(ctx.frame(rec - 1), grid_px=p.grid_px), img]))
    out.append(case(ctx, rec, "po", system_for(p, {"press_outcomes": True}),
                    split_sections(mark_recent(ctx, user, rec), ctx.texts), img))
    # marker: the game's own probe on the snapshot, exactly as progress.ProgressCollector.observe applies it
    blob = snap.read_bytes()
    try:
        blob = gzip.decompress(blob)
    except OSError:
        pass
    ctx.emu.restore(blob)
    ctx.emu.step()
    snap_frame = np.array(ctx.emu.frame())
    memory = snapshot_memory(ctx.emu.read_memory, p.regions)
    result = load_probe(INTEGRATION).fn(memory)
    records = [] if result.get("valid", True) is False else list(result.get("facts") or [])
    block = game_facts.prompt_block(records, None, frozenset({"player_marker"}), False, ctx.texts)
    assert block is not None, "no player marker in the snapshot's facts"
    print(f"marker block for rec {rec}:\n{block}", file=sys.stderr)
    diff = int((snap_frame != frame).any(axis=2).sum()) if snap_frame.shape == frame.shape else -1
    print(f"snapshot frame vs archived frame of rec {rec}: {diff} differing pixels (information only)", file=sys.stderr)
    out.append(case(ctx, rec, "marker", system_for(p, {"facts_player_marker": True}),
                    split_sections(insert_marker(ctx, user, block), ctx.texts), img))
    return out


def turn_from_line(line: str, texts: dict[str, str]) -> slow_brain.Turn:
    """The Turn behind one archived recent-turn line: its presses, expectation, screen answer, notebook ops and
    repeat outcomes, read back from the turn_line template. Rendering it again with _turn_line must give the line."""
    head, sep1, sep2, sep3 = template_pieces(texts["turn_line"])
    body = line[len(head):]
    pressed, rest = body.split(sep1, 1)
    expected, rest = rest.split(sep2, 1)
    changed, notebook = rest.split(sep3, 1)
    buttons_part, paren, tail = pressed.partition(" (")
    buttons = [] if buttons_part == "-" else buttons_part.split(", ")
    repeats = tuple(tail[:-1].split("; ")) if paren else ()  # tail is "outcome; outcome)"
    screen_changed = {"yes": True, "no": False, "not yet": None}[changed]
    ops = [] if notebook == "-" else notebook.split("; ")
    return slow_brain.Turn("", buttons, expected, screen_changed, ops, repeats=repeats)


def name_recent_loc(ctx: Ctx, user: str, rec: int, regions: dict) -> str:
    """The recent-turn lines of a name rec, re-rendered by slow_brain._turn_line with press_locations on. regions maps
    a record index to its measured per-press (changed, boxes, most), or None when its presses were not replayed;
    a line whose press count does not match is rendered unmarked, as the product does."""
    texts = ctx.texts
    paras = user.split("\n\n")
    head = texts["turn_recent"].split("{")[0]
    idx = [i for i, p in enumerate(paras) if p.startswith(head)]
    assert len(idx) == 1, "expected one recent-turns paragraph"
    i = idx[0]
    lines = paras[i][len(head):].split("\n")
    n = len(lines)
    assert 1 <= n <= slow_brain.MAX_RECENT_TURNS and rec - n >= 0, f"rec {rec}: {n} recent lines"
    out = []
    for k, line in enumerate(lines):
        j = rec - n + k
        assert line.startswith(LINE_HEAD), "a recent line does not start with the turn_line head"
        assert j in regions, f"record {j} is outside the chain replay"
        ctx.aligned(j)
        ctx.aligned(j + 1)
        t = turn_from_line(line, texts)
        assert t.buttons == shown_of(ctx.recs[j], ctx.platform), f"recent line {k} is not record {j}"
        assert _turn_line(t, texts) == line, f"recent line {k} does not re-render unmarked"
        if regions[j] is not None:
            t = replace(t, press_regions=tuple(regions[j]))
        out.append(_turn_line(t, texts, press_locations=True))
    paras[i] = head + "\n".join(out)
    return "\n\n".join(paras)


def press_items(presses, platform) -> list[tuple]:
    """The queue items GameLoop.submit builds for these presses: (buttons, press index on its first frame or None,
    repeat group or None, repetition number on its last frame or 0). Mirrors runtime.GameLoop.submit."""
    items: list[tuple] = []
    for idx, p in enumerate(presses):
        p.validate(platform)
        if p.repeat == 1:
            frames = [p.buttons] * p.hold + [frozenset()] * p.wait
            items += [(b, idx if i == 0 else None, None, 0) for i, b in enumerate(frames)]
            continue
        group = {"press": p, "ref": None}
        rep = [p.buttons] * p.hold + [frozenset()] * max(p.wait, platform.repeat_settle)
        for k in range(1, p.repeat + 1):
            for i, b in enumerate(rep):
                items.append((b, idx if (k == 1 and i == 0) else None, group, k if i == len(rep) - 1 else 0))
    return items


def replay_turn(emu, presses, platform) -> list[tuple[np.ndarray, np.ndarray]]:
    """Run one turn's presses through the emulator the way runtime.GameLoop does (one queue item per frame, the
    open press closed by the next press's first frame or, after the last, by repeat_settle idle frames, and a
    repetition that leaves the screen unchanged drops the rest of its press). Returns per press (before, after):
    the screen just before its first frame and the screen where its window closed."""
    queue = deque(press_items(presses, platform))
    out: list = [None] * len(presses)
    open_: tuple[int, np.ndarray] | None = None
    idle = 0
    while queue or open_ is not None:
        popped = bool(queue)
        b, first, group, check = queue.popleft() if popped else (frozenset(), None, None, 0)
        if first is not None:
            cur = np.array(emu.frame())
            if open_ is not None:
                out[open_[0]] = (open_[1], cur)
            open_ = (first, cur)
        if group is not None and group["ref"] is None:
            group["ref"] = np.array(emu.frame())
        emu.step(b)
        if check:  # runtime._check_repeat
            cur = np.array(emu.frame())
            same = np.array_equal(cur, group["ref"])
            if not same and check < group["press"].repeat:
                group["ref"] = cur
            elif same:
                while queue and queue[0][2] is group:
                    queue.popleft()
        idle = 0 if popped else idle + 1
        if open_ is not None and idle >= platform.repeat_settle:
            out[open_[0]] = (open_[1], np.array(emu.frame()))
            open_ = None
    assert all(o is not None for o in out), "a press never closed its window"
    return out


def outcome_of(before: np.ndarray, after: np.ndarray, grid_px: int) -> tuple[bool, tuple, bool, frozenset | None]:
    """(changed, boxes, most, fixed) for one press, as runtime._close_outcome computes them."""
    if np.array_equal(before, after):
        return (False, (), False, None)
    boxes, most = change_regions(before, after, grid_px)
    return (True, boxes, most, fixed_cells(before, after, grid_px))


def archived_presses(rec: dict, platform):
    """The presses the bot sent on this turn, parsed by slow_brain.parse_presses (the bot's own parser: defaults for
    hold and wait, validation against the platform). None when the turn has no press list (failed or no answer)."""
    answer = rec.get("answer")
    if rec.get("error") is not None or not isinstance(answer, dict) or not isinstance(answer.get("presses"), list):
        return None
    assert not any(isinstance(x, dict) and "routine" in x for x in answer["presses"]), \
        "a routine press: the chain cannot expand it without the notebook"
    problems: list[str] = []
    presses = slow_brain.parse_presses(answer["presses"], None, platform, problems)
    assert not problems, f"archived presses do not parse: {problems}"
    return presses


def idle(emu, frames: int) -> None:
    for _ in range(frames):
        emu.step(frozenset())


def frame_diff(a: np.ndarray, b: np.ndarray) -> int:
    """Pixels that differ between two frames (-1 when the shapes differ)."""
    if a.shape != b.shape:
        return -1
    return int((a != b).any(axis=2).sum())


def load_blob(path: Path) -> bytes:
    blob = path.read_bytes()
    try:
        return gzip.decompress(blob)
    except OSError:
        return blob


def stamp_of(path: Path) -> int:
    return int(path.stem.split("-")[-1])


def chain_replay(ctx: Ctx, emu, blob: bytes, start: int, end: int) -> tuple[dict, dict]:
    """Restore blob, settle 30 frames, then replay the archived presses of records start..end-1 in order, each
    followed by 60 idle frames. Returns ({record: per-press outcome or None}, {record: pixels differing from the
    archived frame of record+1}). A record with no press list is replayed as no presses."""
    p = ctx.platform
    emu.restore(blob)
    idle(emu, 30)
    regions: dict[int, list | None] = {}
    diffs: dict[int, int] = {}
    for j in range(start, end):
        presses = archived_presses(ctx.recs[j], p)
        if presses is None:
            regions[j] = None
        else:
            regions[j] = [outcome_of(b, a, p.grid_px)[:3] for b, a in replay_turn(emu, presses, p)]  # Turn.press_regions form
        idle(emu, 60)
        diffs[j] = frame_diff(np.array(emu.frame()), ctx.frame(j + 1))
        n = 0 if presses is None else len(presses)
        control = frame_diff(ctx.frame(j), ctx.frame(j + 1))  # the archived screens' own difference, for scale
        print(f"chain rec {j}: {n} presses, {diffs[j]} pixels differ from archived rec {j + 1} "
              f"(archived rec {j} vs {j + 1}: {control})", file=sys.stderr)
    return regions, diffs


def name_cases2(ctx: Ctx, rec: int, regions: dict) -> list[dict]:
    """Name rec: base, cap (press_cap: 3 presses) and loc (press_locations). Every case names its base."""
    p = ctx.platform
    user = ctx.recs[rec]["user"]
    assert system_for(p, {}) == ctx.archived_system(rec), "system text differs from the archive (see diff)"
    img = turn_png(ctx.frame(rec), grid_px=p.grid_px)
    assert user.count(PAIR_BEFORE) == 1, "the press-cap sentence must occur exactly once"
    cap_user = user.replace(PAIR_BEFORE, f"Choose up to {run_settings.PRESS_CAP} button presses")
    loc_user = name_recent_loc(ctx, user, rec, regions)
    out = [
        case(ctx, rec, "base", system_for(p, {}), split_sections(user, ctx.texts), img),
        case(ctx, rec, "cap", system_for(p, {"press_cap": True}), split_sections(cap_user, ctx.texts), img,
             max_presses=run_settings.PRESS_CAP),
        case(ctx, rec, "loc", system_for(p, {"press_locations": True}), split_sections(loc_user, ctx.texts), img),
    ]
    for c in out:
        c["base"] = f"{rec}-base"
    return out


def insert_fixed(ctx: Ctx, user: str, block: str) -> str:
    """The fixed-region line where build_sections puts it: after the view-movement line if present, else before the
    affordance line, else before the stuck line, else before the closing request."""
    texts = ctx.texts
    paras = user.split("\n\n")

    def at(head: str) -> list[int]:
        return [i for i, p in enumerate(paras) if p.startswith(head)]

    motion_at = at(texts["turn_motion"].split("{")[0]) + at(texts["turn_motion_cut"].split("{")[0])
    if motion_at:
        i = motion_at[0] + 1
    else:
        for head_id in ("turn_affordances", "turn_stuck", "turn_closing"):
            found = at(texts[head_id].split("{")[0])
            if found:
                i = found[0]
                break
        else:
            raise AssertionError("no place for the fixed-region line: no movement, affordance, stuck or closing paragraph")
    return "\n\n".join(paras[:i] + [block] + paras[i:])


def world_cases2(ctx: Ctx, rec: int, boxes_n: tuple[int, tuple]) -> list[dict]:
    """Prompt rec (the turn after the snapshot's turn): wbase (archived prompt) and fixed (with the fixed-region line).
    The image is the archived screen of rec, as in every case; the emulator's own frame is only compared in the report."""
    p = ctx.platform
    user = ctx.recs[rec]["user"]
    assert system_for(p, {}) == ctx.archived_system(rec), "system text differs from the archive (see diff)"
    img = turn_png(ctx.frame(rec), grid_px=p.grid_px)
    n, boxes = boxes_n
    block = prompts.fill(ctx.texts["turn_fixed_region"], {"n": str(n), "where": cells_text(boxes)})
    out = [
        case(ctx, rec, "wbase", system_for(p, {}), split_sections(user, ctx.texts), img),
        case(ctx, rec, "fixed", system_for(p, {"fixed_region": True}),
             split_sections(insert_fixed(ctx, user, block), ctx.texts), img),
    ]
    for c in out:
        c["base"] = f"{rec}-wbase"
    return out


def fmt_cells(cells) -> str:
    return "none" if cells is None else f"{len(cells)} cells {sorted(cells)[:8]}"


def render(out: Path, ctx: Ctx, cases: list[dict], name_rec: int | None, world_rec: int | None) -> None:
    """Text renderings for review: system and user of the base and each variant, a unified diff per variant against
    its base, and the thinking_escalated request as the payload keys that differ from the base request."""
    out.mkdir(parents=True, exist_ok=True)
    by = {c["id"]: c for c in cases}

    def text(c: dict) -> str:
        system, user, _ = _parts(c["payload"])
        return f"=== SYSTEM ===\n{system}\n\n=== USER ===\n{user}\n"

    groups = [(f"{name_rec}-base", [f"{name_rec}-cap", f"{name_rec}-loc"])] if name_rec is not None else []
    if world_rec is not None:
        groups.append((f"{world_rec}-wbase", [f"{world_rec}-fixed"]))
    for base_id, variant_ids in groups:
        base_text = text(by[base_id])
        (out / f"{base_id}.txt").write_text(base_text, encoding="utf-8")
        for vid in variant_ids:
            vtext = text(by[vid])
            (out / f"{vid}.txt").write_text(vtext, encoding="utf-8")
            diff = difflib.unified_diff(base_text.splitlines(keepends=True), vtext.splitlines(keepends=True),
                                        fromfile=base_id, tofile=vid)
            (out / f"{vid}.diff").write_text("".join(diff), encoding="utf-8")
    if name_rec is None:
        return
    p = ctx.platform
    sections = split_sections(ctx.recs[name_rec]["user"], ctx.texts)
    img = turn_png(ctx.frame(name_rec), grid_px=p.grid_px)
    _, think = request_for(ctx.client, system_for(p, {}), sections, img, reasoning="on",
                           max_tokens=slow_brain.THINKING_MAX_TOKENS, schema=schema_for(p))
    base_payload = by[f"{name_rec}-base"]["payload"]
    differing = {k: {"base": base_payload.get(k), "thinking_escalated": think.get(k)}
                 for k in sorted(set(base_payload) | set(think)) if base_payload.get(k) != think.get(k)}
    (out / f"{name_rec}-thinking_escalated.json").write_text(
        json.dumps(differing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"render: {sorted(differing)} differ for thinking_escalated (rec {name_rec})", file=sys.stderr)


def build2(a) -> None:
    s = load_settings()
    recs, sys_text, frame_b64 = load_records(Path(a.hist))
    events = [json.loads(line) for line in Path(a.events).read_text(encoding="utf-8").splitlines() if line.strip()]
    ts = [e for e in events if e.get("kind") == "turn_start"]
    name_recs = [int(x) for x in a.name_recs.split(",") if x.strip()]
    client = PlannerClient(s.planner_url, MODEL, None, 180)
    with mock.patch("pimlo.planner_client.auth_header",
                    return_value=("Basic " + base64.b64encode(PLACEHOLDER.encode()).decode(), (PLACEHOLDER,))), \
            tempfile.TemporaryDirectory() as work:
        emu = RetroEmulator(s.game, INTEGRATION, s.rom_path, Path(work))
        ctx = Ctx(recs, sys_text, frame_b64, ts, emu.platform, prompts.defaults(), client)
        ctx.emu = emu
        print(f"records {len(recs)}, turn_start events {len(ts)}, grid_px {emu.platform.grid_px}", file=sys.stderr)
        regions, _ = chain_replay(ctx, emu, load_blob(Path(a.chain_snapshot)), a.chain_rec, max(name_recs))
        cases: list[dict] = []
        for rec in ([] if a.skip_names else name_recs):
            cases += name_cases2(ctx, rec, regions)
        world_rec_cases: list[dict] = []
        record_of_ts = {k: i for i, k in enumerate(ctx.rec_ts)}
        grid = emu.platform.grid_px
        preferred = [1794504831, 1794505131, 1794505431, 1794505731]  # the order the product's chain is checked in

        def order(path: Path) -> tuple[int, int]:
            t = stamp_of(path)
            return (preferred.index(t) if t in preferred else len(preferred), t)

        world_done = 0
        for snap in sorted((Path(x) for x in a.world_snapshots), key=order):
            if world_done >= a.max_world:
                break
            stamp = stamp_of(snap)
            k = max((i for i, e in enumerate(ts) if e["t"] < stamp), default=-1)  # the snapshot lies in turn k
            assert k >= 0, f"{snap.name}: no turn_start before it"
            assert ts[k + 1]["t"] > stamp, f"{snap.name} is not between turn_start {k} and {k + 1}"
            print(f"world {snap.name}: between turn_start {k} and {k + 1}", file=sys.stderr)
            rec = record_of_ts.get(k)
            if rec is None or rec + 1 >= len(recs) or ctx.rec_ts[rec + 1] != k + 1:
                print("  skipped: this turn or the turn after it has no archived record", file=sys.stderr)
                continue
            emu.restore(load_blob(snap))
            idle(emu, 1)
            prev = np.array(emu.frame())  # the start screen of rec, the first screen of the chain
            print(f"  snapshot screen vs archived rec {rec}: {frame_diff(prev, ctx.frame(rec))} pixels", file=sys.stderr)
            fr = FixedRegion()  # fed once per turn from settled start screens, as bot._start_turn does
            found = None
            for j in range(rec, min(rec + 7, len(recs) - 1)):
                if j > rec and ctx.rec_ts[j] != ctx.rec_ts[j - 1] + 1:
                    print(f"  chain stops before rec {j}: a turn_start with no record", file=sys.stderr)
                    break
                presses = archived_presses(recs[j], emu.platform)
                if presses:
                    replay_turn(emu, presses, emu.platform)
                idle(emu, 60)
                cur = np.array(emu.frame())
                changed = not np.array_equal(prev, cur)
                fixed = fixed_cells(prev, cur, grid) if changed else None
                shift = motion.frame_shift(prev, cur) if changed else None
                diff = frame_diff(cur, ctx.frame(j + 1))
                fr.add(changed, fixed)
                region = fr.region()
                print(f"  rec {j} (presses {0 if not presses else len(presses)}) -> start of rec {j + 1}: "
                      f"changed {changed}, shift {shift}, fixed {fmt_cells(fixed)}, {diff} pixels vs archived, "
                      f"region {region}", file=sys.stderr)
                prev = cur
                if diff > 500:
                    print("  chain stopped: pixel difference over 500", file=sys.stderr)
                    break
                if region is not None:
                    found = (j + 1, region)
                    break
            if found is None:
                print("  no prompt from this snapshot", file=sys.stderr)
                continue
            p_rec, (n, boxes) = found
            hits = {cell: any(c0 <= cell[0] <= c1 and r0 <= cell[1] <= r1 for c0, r0, c1, r1 in boxes)
                    for cell in ((4, 3), (4, 4))}
            print(f"  prompt rec {p_rec}: region n={n} boxes={boxes}; contains (4,3): {hits[(4, 3)]}, (4,4): "
                  f"{hits[(4, 4)]} (information only, not in any prompt)", file=sys.stderr)
            world_rec_cases += world_cases2(ctx, p_rec, (n, boxes))
            world_done += 1
        cases += world_rec_cases
        for c in cases:
            assert PLACEHOLDER not in json.dumps(c["payload"]), f"case {c['id']}: placeholder leaked into the payload"
        if a.render:
            world_rec = world_rec_cases[0]["rec"] if world_rec_cases else None
            render(Path(a.render), ctx, cases, None if a.skip_names else name_recs[0], world_rec)
    with open(a.out, "w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    for c in cases:
        print(f"{c['id']:12} url={c['url']} messages={len(c['payload']['messages'])}", file=sys.stderr)
    print(f"wrote {len(cases)} cases to {a.out}", file=sys.stderr)


def build(a) -> None:
    s = load_settings()
    recs, sys_text, frame_b64 = load_records(Path(a.hist))
    events = [json.loads(line) for line in Path(a.events).read_text(encoding="utf-8").splitlines() if line.strip()]
    ts = [e for e in events if e.get("kind") == "turn_start"]
    name_recs = [int(x) for x in a.name_recs.split(",") if x.strip()]
    world = []
    for item in (a.world.split(",") if a.world else []):
        rec, _, path = item.partition(":")
        world.append((int(rec), Path(path)))
    client = PlannerClient(s.planner_url, MODEL, None, 180)
    # build never sends anything, and request_for discards the headers. The real credential is read only by
    # input_effects_call.py on apple, so the provider secret lookup returns a placeholder here.
    with mock.patch("pimlo.planner_client.auth_header",
                    return_value=("Basic " + base64.b64encode(PLACEHOLDER.encode()).decode(), (PLACEHOLDER,))), \
            tempfile.TemporaryDirectory() as work:
        emu = RetroEmulator(s.game, INTEGRATION, s.rom_path, Path(work))
        ctx = Ctx(recs, sys_text, frame_b64, ts, emu.platform, prompts.defaults(), client)
        ctx.emu = emu
        print(f"records {len(recs)}, turn_start events {len(ts)}, grid_px {emu.platform.grid_px}", file=sys.stderr)
        cases: list[dict] = []
        for rec in name_recs:
            cases += name_cases(ctx, rec)
        for rec, snap in world:
            cases += world_cases(ctx, rec, snap)
    for c in cases:
        assert PLACEHOLDER not in json.dumps(c["payload"]), f"case {c['id']}: placeholder leaked into the payload"
    with open(a.out, "w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    for c in cases:
        print(f"{c['id']:12} url={c['url']} messages={len(c['payload']['messages'])}", file=sys.stderr)
    print(f"wrote {len(cases)} cases to {a.out}", file=sys.stderr)


def _parts(payload: dict) -> tuple[str, str, int]:
    msgs = payload["messages"]
    sc = msgs[0]["content"]
    system = sc if isinstance(sc, str) else "".join(p["text"] for p in sc)
    texts, images = [], 0
    for m in msgs[1:]:
        c = m["content"]
        if isinstance(c, str):
            texts.append(c)
            continue
        for p in c:
            if p["type"] == "text":
                texts.append(p["text"])
            elif p["type"] == "image_url":
                images += 1
    return system, "\n\n".join(texts), images


def check(a) -> None:
    cases = [json.loads(line) for line in Path(a.cases).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_id = {c["id"]: c for c in cases}
    for c in cases:
        # build2 names each case's base ("base" field); older files base a rec on its "<rec>-base" case
        b = by_id[c.get("base", f"{c['rec']}-base")]
        keys = sorted(k for k in set(c["payload"]) | set(b["payload"]) if c["payload"].get(k) != b["payload"].get(k))
        system, user, images = _parts(c["payload"])
        b_system, b_user, _ = _parts(b["payload"])
        print(f"{c['id']:12} base={b['id']:12} keys_differ={keys or '-'} system_changed={system != b_system} "
              f"user_changed={user != b_user} system_len={len(system)} user_len={len(user)} images={images}")
    print("(keys_differ and the *_changed flags compare with the case's base)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--hist", required=True)
    b.add_argument("--events", required=True)
    b.add_argument("--name-recs", default="")
    b.add_argument("--world", default="", help="REC:SNAPSHOT_PATH[,REC:SNAPSHOT_PATH...]")
    b.add_argument("--out", required=True)
    b.set_defaults(fn=build)
    b2 = sub.add_parser("build2")
    b2.add_argument("--hist", required=True)
    b2.add_argument("--events", required=True)
    b2.add_argument("--name-recs", required=True)
    b2.add_argument("--chain-snapshot", required=True, help="the snapshot the chain replay starts from")
    b2.add_argument("--chain-rec", type=int, required=True, help="first record the chain replays")
    b2.add_argument("--world-snapshots", nargs="*", default=[], help="snapshots; each is paired with the turn before it")
    b2.add_argument("--max-world", type=int, default=7, help="stop after this many world prompts")
    b2.add_argument("--out", required=True)
    b2.add_argument("--render", default="", help="folder for text renderings (name rec and first world rec)")
    b2.add_argument("--skip-names", action="store_true", help="write only the world cases")
    b2.set_defaults(fn=build2)
    c = sub.add_parser("check")
    c.add_argument("--cases", required=True)
    c.set_defaults(fn=check)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
