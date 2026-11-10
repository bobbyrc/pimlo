"""aspen-memwatch.sh: memory-pressure and swap alerts, run in dry-run mode (no network)."""

import os
import subprocess
from pathlib import Path

import pytest

if not os.path.exists("/bin/sh"):
    pytest.skip("/bin/sh is not available", allow_module_level=True)

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "aspen" / "aspen-memwatch.sh"


def run(state, *args, level=1, swap=100):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MEMWATCH_", "SWAP_"))}
    env.update(
        MEMWATCH_DRY="1",
        MEMWATCH_STATE=str(state),
        MEMWATCH_PRESSURE=str(level),
        MEMWATCH_SWAP_MB=str(swap),
    )
    proc = subprocess.run(
        ["/bin/sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, check=True
    )
    return [line.split("|") for line in proc.stdout.splitlines() if "POST|" in line]


def test_normal_pressure_and_low_swap_post_nothing(tmp_path):
    assert run(tmp_path, level=1, swap=100) == []


def test_warn_posts_once_then_normal_clears(tmp_path):
    posts = run(tmp_path, level=2, swap=100)
    assert len(posts) == 1
    assert posts[0][1] == "aspen memory pressure: warn"
    assert run(tmp_path, level=2, swap=100) == []
    posts = run(tmp_path, level=1, swap=100)
    assert len(posts) == 1
    assert posts[0][1] == "aspen memory pressure: normal"


def test_critical_title(tmp_path):
    posts = run(tmp_path, level=4, swap=100)
    assert len(posts) == 1
    assert "critical" in posts[0][1]


def test_swap_alert_hysteresis(tmp_path):
    posts = run(tmp_path, swap=9000)
    assert len(posts) == 1
    assert posts[0][1] == "aspen swap: 9000 MB"
    assert run(tmp_path, swap=7000) == []
    posts = run(tmp_path, swap=5000)
    assert len(posts) == 1
    assert "back under 6144" in posts[0][3]


def test_test_flag_posts_without_touching_state(tmp_path):
    posts = run(tmp_path, "--test", level=1, swap=100)
    assert len(posts) == 1
    assert posts[0][1] == "aspen-memwatch: test"
    assert not (tmp_path / "state").exists()
