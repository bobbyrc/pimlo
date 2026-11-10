"""aspen-memwatch.sh: memory-pressure and swap alerts, run in dry-run mode (no network)."""

import os
import subprocess
from pathlib import Path

import pytest

if not os.path.exists("/bin/sh"):
    pytest.skip("/bin/sh is not available", allow_module_level=True)

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "aspen" / "aspen-memwatch.sh"


def run_proc(state, *args, level=1, swap=100, secrets=None, check=True):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("MEMWATCH_", "SWAP_")) and k != "NTFY_ACCESS_TOKEN"
    }
    # Default to a missing secrets file so a real token on the host never leaks into tests.
    env.update(
        MEMWATCH_DRY="1",
        MEMWATCH_STATE=str(state),
        MEMWATCH_PRESSURE=str(level),
        MEMWATCH_SWAP_MB=str(swap),
        MEMWATCH_SECRETS=str(secrets or state / "no-secrets.env"),
    )
    return subprocess.run(
        ["/bin/sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, check=check
    )


def run(state, *args, level=1, swap=100):
    proc = run_proc(state, *args, level=level, swap=swap)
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


def test_token_from_secrets_file_is_used_and_never_printed(tmp_path):
    secrets = tmp_path / "secrets.env"
    secrets.write_text('OTHER_KEY=x\nNTFY_ACCESS_TOKEN="tk_test"\n')
    proc = run_proc(tmp_path, level=2, swap=100, secrets=secrets)
    posts = [line.split("|") for line in proc.stdout.splitlines() if "POST|" in line]
    assert len(posts) == 1
    assert posts[0][-1] == "auth"
    assert "tk_test" not in proc.stdout
    assert "tk_test" not in proc.stderr


def test_no_token_and_missing_secrets_file_posts_noauth(tmp_path):
    posts = run(tmp_path, level=2, swap=100)
    assert len(posts) == 1
    assert posts[0][-1] == "noauth"


def test_non_numeric_pressure_exits_1_without_posting(tmp_path):
    proc = run_proc(tmp_path, level="abc", check=False)
    assert proc.returncode == 1
    assert "unexpected level" in proc.stderr
    assert "POST|" not in proc.stdout


def test_non_numeric_swap_exits_1(tmp_path):
    proc = run_proc(tmp_path, swap="1.5G", check=False)
    assert proc.returncode == 1
    assert "unexpected swap" in proc.stderr


def test_crlf_export_token_is_trimmed(tmp_path):
    secrets = tmp_path / "secrets.env"
    secrets.write_bytes(b"export NTFY_ACCESS_TOKEN=tk_x\r\n")
    proc = run_proc(tmp_path, level=2, swap=100, secrets=secrets)
    posts = [line.split("|") for line in proc.stdout.splitlines() if "POST|" in line]
    assert len(posts) == 1
    assert posts[0][-1] == "auth"
    assert "tk_x" not in proc.stdout
    assert "tk_x" not in proc.stderr
