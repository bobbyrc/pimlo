from pathlib import Path

import pytest

from pimlo.config import load_settings
from pimlo.planner_client import PlannerClient, PlannerError


@pytest.mark.aspen
def test_live_plan_with_screenshot():
    s = load_settings()
    png = (Path(__file__).parent / "fixtures/screen.png").read_bytes()
    r = PlannerClient(s.planner_url, s.planner_model, s.bonsai_server_api_key, s.planner_timeout_s).complete_json(
        "You look at a game screen. Reply in JSON.", "What text is on screen?",
        png, {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
    assert "START" in r.data["text"].upper()


@pytest.mark.aspen
def test_rejects_missing_key():
    s = load_settings()
    with pytest.raises(PlannerError):
        PlannerClient(s.planner_url, s.planner_model, None, 30).complete_json("s", "u", None, {})
