import re
from pathlib import Path

FORBIDDEN = re.compile(r"set_value\(|set_variable\(|add_cheat\(|\.assign\(|memory\[[^\]]*\]\s*=(?!=)")


def test_no_memory_writes_in_source():
    src = Path(__file__).parent.parent / "src/pimlo"
    bad = [str(p) for p in src.rglob("*.py") if FORBIDDEN.search(p.read_text())]
    assert not bad, f"memory-write APIs used in: {bad}"
