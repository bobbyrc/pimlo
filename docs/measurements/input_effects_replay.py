"""Build replay request cases for the input-effects experiment (analysis only; no product code).

Each archived slow turn (the turn archive written by pimlo.history) is rebuilt as the request the bot
would send, with the variants the experiment compares. Requests are built by the product's own
PlannerClient.complete_json, with _post replaced by a function that records the URL and body and stops
the call, so nothing reaches a model server and headers (which hold credentials) are never kept.

Commands (run from the repo root):

  uv run python docs/measurements/input_effects_replay.py build \
      --hist $S/hist --events $S/run/events.jsonl --name-recs 84,90 \
      --world 250:$S/run/snapshot-1794505131.state --out $S/cases.jsonl

  uv run python docs/measurements/input_effects_replay.py check --cases $S/cases.jsonl

Variants (name recs): base, po, ba, think, cap3, large. (world recs): base, ba, po, marker.
"""

import argparse
import base64
import difflib
import gzip
import io
import json
import sys
import tempfile
from unittest import mock
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo import game_facts, prompts, run_settings, slow_brain
from pimlo.brief import (player_brief, without_affordances, without_before_after, without_button_labels_note,
                         without_game_facts, without_memory_diffs, without_movement_summary, without_press_outcomes,
                         without_reflect, without_repeat, without_show_removed)
from pimlo.buttons import shown
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.memory import snapshot_memory
from pimlo.model_profiles import compact_schema, strict_schema
from pimlo.notebook import _press
from pimlo.planner_client import PlannerClient
from pimlo.progress import load_probe
from pimlo.screen import grid_png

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
    for f in sorted(hist.rglob("turns-*.jsonl"), key=lambda p: p.name):
        for line in f.read_text(encoding="utf-8").splitlines():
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

    def archived_system(self, i: int) -> str:
        sha = self.recs[i]["system"]["sha"]
        assert sha in self.sys_text, f"rec {i}: system text for sha {sha} not in the archive"
        return self.sys_text[sha]

    def frame(self, i: int) -> np.ndarray:
        fr = self.recs[i].get("frame")
        assert fr and fr["sha"] in self.frame_b64, f"rec {i}: no frame png in the archive"
        return decode_png(base64.b64decode(self.frame_b64[fr["sha"]]))

    def aligned(self, i: int) -> None:
        """turn_start event i is the start of record i (checked by time; the mapping is by order)."""
        assert i + 1 < len(self.ts), f"no turn_start after index {i}"
        assert self.ts[i]["t"] < self.recs[i]["t"] < self.ts[i + 1]["t"], f"turn_start/record {i} out of order"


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


def schema_for(platform) -> dict:
    return slow_brain.schema(platform.buttons, strict=strict_schema(MODEL), reply=False,
                             compact=compact_schema(MODEL))


def case(ctx: Ctx, rec: int, variant: str, system: str, user, images, *, reasoning="off",
         max_tokens=slow_brain.MAX_REPLY_TOKENS) -> dict:
    url, payload = request_for(ctx.client, system, user, images, reasoning=reasoning, max_tokens=max_tokens,
                               schema=schema_for(ctx.platform))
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
        marks = ctx.ts[j + 1].get("press_outcomes")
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
    assert ctx.ts[rec]["t"] < stamp < ctx.ts[rec + 1]["t"], "snapshot is not between this turn_start and the next"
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
    base = {c["rec"]: c for c in cases if c["variant"] == "base"}
    for c in cases:
        b = base[c["rec"]]
        keys = sorted(k for k in set(c["payload"]) | set(b["payload"]) if c["payload"].get(k) != b["payload"].get(k))
        system, user, images = _parts(c["payload"])
        b_system, b_user, _ = _parts(b["payload"])
        print(f"{c['id']:12} keys_differ={keys or '-'} system_changed={system != b_system} "
              f"user_changed={user != b_user} system_len={len(system)} user_len={len(user)} images={images}")
    print("(base rows: keys_differ and the *_changed flags compare with base of the same rec)")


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
    c = sub.add_parser("check")
    c.add_argument("--cases", required=True)
    c.set_defaults(fn=check)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
