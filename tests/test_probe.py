import json

import pytest

from pimlo.config import load_settings
from pimlo.probe import main


@pytest.mark.rom
def test_probe_offline_keys(capsys, monkeypatch, tmp_path):
    # keep the ROM where it is but send the probe's work dir to tmp_path
    monkeypatch.setenv("PIMLO_ROM_PATH", str(load_settings().rom_path))
    monkeypatch.setenv("PIMLO_DATA_DIR", str(tmp_path))
    main(["--frames", "120", "--no-laya", "--no-planner"])
    out = json.loads(capsys.readouterr().out)
    assert out["emulator_fps"] > 60          # headless runs faster than real time
    assert out["laya_p50_ms"] is None and out["planner_response"] is None
    assert out["rss_mb"] > 0 and out["screenshot_bytes"] > 0
