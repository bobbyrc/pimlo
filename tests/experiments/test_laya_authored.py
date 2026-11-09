import pytest

from pimlo.experiments.laya_authored import CASES, parse_fast_question, valid_moves
from pimlo.fast_brain import TemplateError


def test_valid_moves():
    assert valid_moves(5, 6, 9, 6) == {"RIGHT"}
    assert valid_moves(5, 6, 1, 9) == {"LEFT", "DOWN"}
    assert valid_moves(3, 3, 3, 3) == set()


def test_cases():
    assert len(CASES) == 20


def test_parse_fast_question_rejects_bad_slot():
    with pytest.raises(TemplateError):
        parse_fast_question({"question": "q", "options": {"UP": "{hp}", "DOWN": "d", "LEFT": "l", "RIGHT": "r"}})


def test_parse_fast_question_requires_all_buttons():
    with pytest.raises(ValueError):
        parse_fast_question({"question": "q", "options": {"UP": "u"}})


def test_parse_fast_question_ok():
    fq = parse_fast_question({"question": "q", "options": {"UP": "{y-1}", "DOWN": "d", "LEFT": "l", "RIGHT": "r"}})
    assert fq.options["UP"] == "{y-1}"
