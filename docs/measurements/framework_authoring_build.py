"""Build builder-request cases for the framework-mode authoring experiment (analysis only; no product code).

Each case is the request a builder model would receive: the frozen brief (framework_authoring_texts.py) for one
variant, a real archived player turn, and the screen of a saved game state. Requests are built by the product's
PlannerClient.complete_json, with _post replaced by a function that records the URL and body and stops the call,
so nothing reaches a model server. Headers (which hold credentials) are dropped, and no credential is read.

Commands (run from the repo root; $IE and $SP are any scratch folders holding copies of the input-effects run
folder and history archive, and of the name-screen decoder input_effects.py):

  uv run python docs/measurements/framework_authoring_build.py build --hist $IE/hist --run $IE/run \
      --snapshots 1794503931,1794504231,1794504531 --samples dsl=2,py=2,dsl_think=1 \
      --decoder $SP/ie/input_effects.py --out $SP/cases.jsonl

  uv run python docs/measurements/framework_authoring_build.py check --cases $SP/cases.jsonl

Another builder model (a remote profile, e.g. OpenRouter), with --variant-name labelling the cases:

  uv run python docs/measurements/framework_authoring_build.py build ... --samples dsl=1 --variant-name dsl_haiku \
      --model anthropic/claude-haiku-5.5 --decoder $SP/ie/input_effects.py --out $SP/haiku/cases_h0.jsonl

Variants: dsl and py (reasoning off, 1024 tokens), dsl_think (reasoning on, 4096 tokens). The --samples key picks
the brief and the reasoning mode; --variant-name (one sample key only) replaces the label in each case's id and
"variant" field.
"""

import argparse
import base64
import contextlib
import gzip
import importlib.util
import io
import json
import re
import sys
import tempfile
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import framework_authoring_texts as texts  # noqa: E402

from pimlo.brief import platform_values  # noqa: E402
from pimlo.config import load_settings  # noqa: E402
from pimlo.emulator import RetroEmulator  # noqa: E402
from pimlo.model_profiles import provider  # noqa: E402
from pimlo.planner_client import PlannerClient  # noqa: E402
from pimlo.screen import grid_png  # noqa: E402
from pimlo.slow_brain import _strict as strict_form  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
INTEGRATION = ROOT / "src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy"
MODEL = "bt0/qwen3.8-flash-next"  # the default --model
URL_PREFIX = "https://ai.bt0.dev/v1"  # the URL prefix of a model without a provider (bt0)
PLACEHOLDER = "placeholder:placeholder"  # stands in for the bt0 credential during build only
PAIR_BEFORE = "Choose up to 12 button presses"
NAMED_HEAD = "Named values: "
LEFTOVER = ("{grid_px}", "{buttons}", "{fps}", "{max_hold}", "{tap}", "{max_wait}", "{example_button}",
            "{repeat_settle}", "{hex_address}", "{hex_digits}", "{memory}")
IDLE_FRAMES = 30
WINDOW_S = 120
PIXEL_WINDOW_S = 300  # walk task: archived turns this close to the snapshot time are candidates


def load_records(hist: Path):
    """Records in file-name order. system.text and frame.png appear only on the first record with each sha,
    so they are collected by sha across all records."""
    recs: list[dict] = []
    files = sorted((p for p in hist.rglob("turns-*") if p.name.endswith((".jsonl", ".jsonl.gz"))),
                   key=lambda p: p.name)
    for f in files:
        opener = gzip.open if f.name.endswith(".gz") else open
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


class _Captured(Exception):
    """Raised by the fake _post to stop the call after the request is built."""

    def __init__(self, url: str, payload: bytes):
        super().__init__("captured")
        self.url, self.payload = url, payload


def request_for(client: PlannerClient, system: str, user, images, *, reasoning: str, max_tokens: int, schema: dict,
                url_prefix: str):
    def fake_post(url, payload, headers, deadline, on_line=None, redact=()):  # headers are dropped, never stored
        raise _Captured(url, payload)

    client._post = fake_post
    try:
        client.complete_json(system, user, images, schema, max_tokens=max_tokens, reasoning=reasoning)
    except _Captured as c:
        url, payload = c.url, c.payload
    else:
        raise AssertionError("no request was built")
    assert url.startswith(url_prefix), f"unexpected URL prefix: {url[:40]}"
    return url, json.loads(payload)


def load_decoder(path: Path):
    spec = importlib.util.spec_from_file_location("input_effects", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.decode


def turn_sections(user: str, closing: str) -> tuple[list[str], str]:
    """The archived user text cut before the answer instructions, as [turn body, closing], and its kept text."""
    paras = user.split("\n\n")
    assert any(p.startswith(PAIR_BEFORE) for p in paras), "no answer-instructions paragraph in the archived user text"
    kept = []
    for p in paras:
        if p.startswith(PAIR_BEFORE):
            break
        kept.append(p)
    kept_text = "\n\n".join(kept)
    return [texts.TURN_HEAD + "\n\n" + kept_text, closing], kept_text


def named_of(kept_text: str) -> dict:
    for line in kept_text.split("\n"):
        if line.startswith(NAMED_HEAD):
            out = {}
            for item in line[len(NAMED_HEAD):].split(", "):
                name, _, hexv = item.rpartition("=")
                out[name] = int(hexv, 16)
            return out
    return {}


def build(a) -> None:
    s = load_settings()
    recs, sys_text, frame_b64 = load_records(Path(a.hist))
    decode = load_decoder(Path(a.decoder))
    samples = {k: int(v) for k, v in (item.split("=") for item in a.samples.split(","))}
    snaps = [int(x) for x in a.snapshots.split(",") if x.strip()]
    client = PlannerClient(s.planner_url, a.model, None, 180)
    prov = provider(a.model)
    url_prefix = prov["base_url"] if prov is not None else URL_PREFIX
    if a.variant_name and len(samples) != 1:
        sys.exit("--variant-name needs exactly one --samples key")
    closing_text = texts.CLOSING_WALK if a.closing == "walk" else texts.CLOSING
    # --strict: the product's strict path, the same as a profile with "strict_schema": true. PlannerClient sends
    # json_schema.strict; slow_brain applies its _strict form to the schema (all keys required, optional ones nullable)
    strict_patch = (mock.patch("pimlo.planner_client.strict_schema", return_value=True) if a.strict
                    else contextlib.nullcontext())

    def record_frame(i: int):
        fr = recs[i].get("frame")
        if not fr or fr["sha"] not in frame_b64:
            return None
        return np.asarray(Image.open(io.BytesIO(base64.b64decode(frame_b64[fr["sha"]]))).convert("RGB"))

    def same_screen(d, start) -> bool:
        return d is not None and start is not None and d["name"] == start["name"] and d["cursor"] == start["cursor"]

    def pixel_match(T: int, frame: np.ndarray):
        """Walk task (the start screen is not a name screen): (record index, differing pixels). The archived turn
        within PIXEL_WINDOW_S whose frame is pixel-identical to `frame`, closest in time; else the one with the
        fewest differing pixels (only frames of the same shape are compared)."""
        scored = []
        for _, i in sorted((abs(r["t"] - T), i) for i, r in enumerate(recs) if abs(r["t"] - T) <= PIXEL_WINDOW_S):
            rf = record_frame(i)
            if rf is None or rf.shape != frame.shape:
                continue
            scored.append((i, int(np.count_nonzero(np.any(rf != frame, axis=-1)))))
        if not scored:
            sys.exit(f"T={T}: no comparable archived frame within {PIXEL_WINDOW_S} s")
        return min(scored, key=lambda x: x[1])  # ties keep the closer-in-time record (list is time-sorted)

    cases: list[dict] = []
    # build never sends anything, and request_for discards the headers. The real credential is read only by
    # input_effects_call.py, so the provider secret lookup returns a placeholder here.
    with mock.patch("pimlo.planner_client.auth_header",
                    return_value=("Basic " + base64.b64encode(PLACEHOLDER.encode()).decode(), (PLACEHOLDER,))), \
            strict_patch, tempfile.TemporaryDirectory() as work:
        emu = RetroEmulator(s.game, INTEGRATION, s.rom_path, Path(work))
        platform = emu.platform
        for T in snaps:
            emu.restore((Path(a.run) / f"snapshot-{T}.state").read_bytes())
            for _ in range(IDLE_FRAMES):
                emu.step(frozenset())
            frame = np.array(emu.frame())
            start = decode(frame)
            png = grid_png(frame, None, every=platform.grid_px)

            pixel_diff = None
            if start is None:
                chosen, pixel_diff = pixel_match(T, frame)
                record_match = pixel_diff == 0
            else:
                # the archived turn whose screen matches the saved state, closest in time; else the next turn
                cands = [(abs(r["t"] - T), i) for i, r in enumerate(recs) if abs(r["t"] - T) <= WINDOW_S]
                match = None
                for _, i in sorted(cands):
                    rf = record_frame(i)
                    if rf is not None and same_screen(decode(rf), start):
                        match = i
                        break
                if match is not None:
                    chosen, record_match = match, True
                else:
                    chosen = next(i for i, r in enumerate(recs) if r["t"] > T)
                    record_match = False
            rec = recs[chosen]
            rf = record_frame(chosen)
            record_start = decode(rf) if rf is not None else None

            sections, kept_text = turn_sections(rec["user"], closing_text)
            named = named_of(kept_text)
            for variant, n in samples.items():
                think = variant == "dsl_think"
                body = texts.DSL if variant.startswith("dsl") else texts.PY
                system = body
                for k, v in platform_values(platform).items():
                    system = system.replace("{" + k + "}", v)
                for ph in LEFTOVER:
                    assert ph not in system, f"placeholder {ph} left in the {variant} system text"
                schema = texts.dsl_schema(platform.buttons) if variant.startswith("dsl") else texts.py_schema()
                if a.strict:
                    schema = strict_form(schema)
                url, payload = request_for(client, system, sections, [png], reasoning="on" if think else "off",
                                           max_tokens=4096 if think else 1024, schema=schema,
                                           url_prefix=url_prefix)
                label = a.variant_name or variant
                for k in range(1, n + 1):
                    case = {"id": f"{T}-{label}-{k}", "rec": chosen, "variant": label,
                            "snapshot": f"snapshot-{T}.state", "url": url, "payload": payload,
                            "named": named, "start": start, "record_start": record_start,
                            "record_t": rec["t"], "record_match": record_match}
                    if pixel_diff is not None:
                        case["pixel_diff"] = pixel_diff
                    cases.append(case)
            print(f"T={T} start={start} record={chosen} record_t-T={rec['t'] - T:+.1f}s "
                  f"record_match={record_match} pixel_diff={pixel_diff}", file=sys.stderr)

    for c in cases:
        assert PLACEHOLDER not in json.dumps(c["payload"]), f"case {c['id']}: placeholder leaked into the payload"
    with open(a.out, "w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"wrote {len(cases)} cases to {a.out}", file=sys.stderr)


def _parts(payload: dict) -> tuple[str, str, int]:
    msgs = payload["messages"]
    sc = msgs[0]["content"]
    system = sc if isinstance(sc, str) else "".join(p["text"] for p in sc)
    texts_, images = [], 0
    for m in msgs[1:]:
        c = m["content"]
        if isinstance(c, str):
            texts_.append(c)
            continue
        for p in c:
            if p["type"] == "text":
                texts_.append(p["text"])
            elif p["type"] == "image_url":
                images += 1
    return system, "\n\n".join(texts_), images


def check(a) -> None:
    spec = importlib.util.spec_from_file_location("no_game_knowledge", ROOT / "tests/test_no_game_knowledge.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    words = mod.GAME_WORDS
    alternatives = "|".join(r"\s+".join(re.escape(part) for part in w.split()) for w in words)
    pattern = re.compile(rf"\b({alternatives})\b", re.IGNORECASE)

    cases = [json.loads(line) for line in Path(a.cases).read_text(encoding="utf-8").splitlines() if line.strip()]
    for c in cases:
        p = c["payload"]
        system, user, images = _parts(p)
        print(f"{c['id']:16} model={p['model']} system_chars={len(system)} user_chars={len(user)} "
              f"payload_bytes={len(json.dumps(p).encode())} images={images} max_tokens={p['max_tokens']} "
              f"keys={','.join(sorted(p))}")
        assert "anyOf" not in json.dumps(p["response_format"]), f"{c['id']}: anyOf in response_format"
        assert "placeholder" not in json.dumps(p).lower(), f"{c['id']}: placeholder in payload"
        hits = sorted({m.group(1).lower() for m in pattern.finditer(system)})
        assert not hits, f"{c['id']}: game words in system text: {hits}"
    print(f"check ok: {len(cases)} cases")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--hist", required=True)
    b.add_argument("--run", required=True, help="folder holding snapshot-<unixtime>.state files")
    b.add_argument("--snapshots", required=True, help="comma-separated unix times")
    b.add_argument("--samples", required=True, help="variant=count pairs, e.g. dsl=2,py=2,dsl_think=1")
    b.add_argument("--model", default=MODEL, help=f"builder model id (default {MODEL})")
    b.add_argument("--variant-name", default="",
                   help="label for the cases' variant field and ids, in place of the --samples key")
    b.add_argument("--strict", action="store_true",
                   help="build as the product does for a profile with strict_schema: true (json_schema.strict, and "
                        "the schema in slow_brain's strict form)")
    b.add_argument("--closing", choices=["name", "walk"], default="name",
                   help="closing line: name = texts.CLOSING, walk = texts.CLOSING_WALK")
    b.add_argument("--decoder", required=True, help="path to the name-screen decoder input_effects.py")
    b.add_argument("--out", required=True)
    b.set_defaults(fn=build)
    c = sub.add_parser("check")
    c.add_argument("--cases", required=True)
    c.set_defaults(fn=check)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
