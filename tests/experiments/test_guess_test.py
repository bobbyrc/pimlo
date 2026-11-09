import pytest

from pimlo.buttons import Press
from pimlo.discovery import Test, confirmed, run_test
from pimlo.experiments.guess_test import SYSTEM, build_user, parse_answer, run_trial, score_beliefs


class Result:
    def __init__(self, data):
        self.data, self.latency_s = data, 0.1


class ScriptedClient:
    def __init__(self, answers):
        self.answers = list(answers)

    def complete_json(self, *a, **k):
        return Result(self.answers.pop(0))


def ans(addr, button, pred, meaning="x position"):
    return {"experiment": {"address": addr, "button": button, "predicted_change": pred},
            "beliefs": [{"address": addr, "meaning": meaning}]}


def test_prompt_copy():
    u = build_user("TABLE", "")
    assert u.endswith("Table:\nTABLE\n\nExperiments so far:\n(none)\n\nChoose your next experiment and list your current beliefs.")
    assert "unknown video game" in SYSTEM


def test_parse_answer_masked_and_bad():
    masks = {"m0001": 0xD362}
    t = parse_answer(ans("m0001", "RIGHT", 1), masks)
    assert t.address == 0xD362 and t.press.hold == 16 and t.press.wait == 16
    assert parse_answer(ans("zzz", "RIGHT", 1), masks) is None


def test_score_beliefs():
    b = [{"address": "0xD362", "meaning": "player x"}, {"address": "0xD361", "meaning": "score"}]
    assert score_beliefs(b, {"x": 0xD362, "y": 0xD361}, {}) == {"x": True, "y": False}


def test_run_trial_stops_early_and_wastes_bad_round(emu_fake):
    answers = [ans("junk", "RIGHT", 1), ans("0xC000", "RIGHT", 16), ans("0xC000", "LEFT", -16)]
    out = run_trial(emu_fake, ScriptedClient(answers), "T", None, {}, {"x": 0xC000}, rounds=12)
    assert out["wasted"] == 1 and out["rounds_used"] == 3
    assert confirmed(out["results"]) == {0xC000}


def test_run_trial_unmapped_address_is_wasted_round(emu_fake):
    def bad_read(a, n):
        if a == 0x1:
            raise ValueError("unmapped")
        return bytes([emu_fake.mem])

    emu_fake.read_memory = bad_read
    out = run_trial(emu_fake, ScriptedClient([ans("0x1", "RIGHT", 16), ans("0xC000", "RIGHT", 16)]),
                    "T", None, {}, {"x": 0xC000}, rounds=2)
    assert out["wasted"] == 1 and out["rounds_used"] == 2 and len(out["results"]) == 1
    assert "unmapped" in out["rounds"][0]["error"]


@pytest.mark.rom
def test_run_test_right_moves_x(emu_at_start):
    r = run_test(emu_at_start, Test(0xD362, Press(frozenset({"RIGHT"}), 16, 16), 1))
    assert r.held and r.actual_delta == 1
