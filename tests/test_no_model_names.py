"""Product code never names a model; per-model settings live in src/pimlo/model_profiles/ (owner, 2026-11-10)."""
import re
from pathlib import Path

from pimlo.config import Settings
from pimlo.model_profiles import load_profiles

SRC = Path(__file__).resolve().parent.parent / "src" / "pimlo"
FAMILIES = ["bonsai", "gemma", "ornith", "laya", "qwen", "llama", "mistral", "mixtral", "deepseek", "granite",
            "gpt-oss", "prismml", "openrouter", "claude", "gemini"]
# A family at the start of a word in any case ("laya_bundle", "no_laya") or capitalised anywhere ("useGemma",
# "LayaBudgetError"); "playable" does not count.
FAMILY_RE = re.compile(r"(?<![A-Za-z0-9])(?i:" + "|".join(FAMILIES) + ")|" + "|".join(f.capitalize() for f in FAMILIES))
MODEL_IDS = sorted({Settings.slow_model, Settings.escalation_model, Settings.laya_bundle, *load_profiles()})
# config.py holds the deployment's default model ids (owner rule 7); experiments/ are research scripts taking --model.
SKIP_DIRS = {"model_profiles", "experiments", "__pycache__"}
SKIP_FILES = {"config.py"}

_KEY = "config field bonsai_server_api_key; rename it in config.py (another stream owns it now)"
_LAYA = "the fast layer's in-process Laya library interface (purity audit 4.13 keeps it)"
_ADMIN = "comment with example model ids (admin_static/ is another stream's now)"
# Names in files this change may not edit, one entry per (file, name): a new name in an unlisted file, or a
# new name in a listed file, fails; so does an entry that no longer matches. More uses of a listed name in
# the same file are not caught. Adding an entry needs a reviewer's eye.
KNOWN = {
    ("admin_static/app.js", "bonsai"): _ADMIN,
    ("admin_static/app.js", "qwen"): _ADMIN,
    ("admin_static/app.js", "ternary-bonsai-2-9b"): _ADMIN,
    ("bench_runner.py", "bonsai"): _KEY,
    ("bench_runner.py", "laya"): _LAYA,
    ("bot.py", "bonsai"): _KEY,
    ("bot.py", "laya"): _LAYA,
    ("fast_brain.py", "laya"): _LAYA,
    ("fast_loop.py", "laya"): _LAYA,
    ("laya_client.py", "laya"): _LAYA,
    ("probe.py", "bonsai"): _KEY,
    ("probe.py", "laya"): _LAYA,
    ("service.py", "bonsai"): _KEY,
    ("service.py", "laya"): _LAYA,
}


def _files():
    """Every text file under src/pimlo outside the skipped places; binary files (images, fonts) are left out."""
    for path in sorted(SRC.rglob("*")):
        rel = path.relative_to(SRC)
        if not path.is_file() or set(rel.parts[:-1]) & SKIP_DIRS or rel.as_posix() in SKIP_FILES:
            continue
        try:
            yield rel.as_posix(), path.read_bytes().decode()
        except UnicodeDecodeError:
            continue


def _names(text: str) -> set[str]:
    found = {m.group(0).lower() for m in FAMILY_RE.finditer(text)}
    return found | {model for model in MODEL_IDS if model in text}


def test_detector():
    assert _names("client.model = 'ternary-bonsai-2-9b'") == {"bonsai", "ternary-bonsai-2-9b"}
    assert _names("if 'gemma' in model:") == {"gemma"}
    assert _names("raise LayaBudgetError") == {"laya"}
    assert _names("--no-laya") == {"laya"}
    assert _names("a playable game") == set()
    assert _names("def useGemma(): pass") == {"gemma"}
    assert _names("model = 'gpt-oss-20b'") == {"gpt-oss"}
    assert _names("base = 'https://openrouter.ai/api/v1'") == {"openrouter"}


def test_no_model_names_in_product_code():
    found = {(rel, name) for rel, text in _files() for name in _names(text)}
    new = sorted(found - KNOWN.keys())
    stale = sorted(KNOWN.keys() - found)
    assert not new, f"model names in product code; put per-model settings in model_profiles/: {new}"
    assert not stale, f"KNOWN entries that no longer match; remove them: {stale}"
