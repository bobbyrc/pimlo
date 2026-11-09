import json

import pytest

from pimlo.probe import main


@pytest.mark.rom
def test_probe_offline_keys(capsys):
    main(["--frames", "120", "--no-laya", "--no-planner"])
    out = json.loads(capsys.readouterr().out)
    assert out["emulator_fps"] > 60          # headless runs faster than real time
    assert out["laya_p50_ms"] is None and out["planner_response"] is None
    assert out["rss_mb"] > 0 and out["screenshot_bytes"] > 0
