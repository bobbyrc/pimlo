import hashlib
import json
import re
from types import SimpleNamespace

import numpy as np
import pytest

from pimlo import prompts, run_settings
from pimlo.config import Settings
from pimlo.motion import MotionSummary
from pimlo.notebook import MAX_PRESSES, Notebook
from pimlo.brief import player_brief
from pimlo.platform import Platform
from pimlo.planner_client import PlannerError, PlanResult, ReplyCutOff
from pimlo.buttons import Press
from pimlo.slow_brain import (CUT_OFF_TAIL_CHARS, MAX_REPLY_TOKENS, SlowDecision, TurnInput, SlowBrain,
                             TRAILING_TEXT_PROBLEM, Turn, _COMPACT_ORDER, _PressWatcher, _is_no_reply, _press_counts, _strict, _top_level_fields, build_prompt, build_sections, normalise_keys, parse, reflect_schema, schema, serve_reads)

GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144,
              ((0xC000, 0x2000), (0xFF80, 0x7F)))

GAME_WORDS = re.compile(r"\b(pok[eé]mon|gym|trainer|route|badge|oak|pallet|red|blue|town|battle)\b", re.I)


def inp(**kw):
    obs = SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={0xC000: 1})
    d = dict(platform=GB, obs=obs, previous_memory={0xC000: 0}, recent_memory=[], notebook=Notebook(platform=GB),
             actions=[f"act{i}" for i in range(12)], screen_changed=True, stuck=True,
             read_results="C000: 01", feedback=["bad"])
    d.update(kw)
    return TurnInput(**d)


def test_prompt_sections_and_no_game_words():
    text, png = build_prompt(inp())
    assert png[:4] == b"\x89PNG"
    for h in ("Your notebook:", "Your last actions:", "Screen changed since your last turn: yes",
              "You are flagged as stuck:", "Memory bytes that changed",
              "Bytes you asked to read:\nC000: 01", "Problems with your last answer:\nbad",
              "Choose up to 12 button presses"):
        assert h in text
    assert "act1\n" not in text and "act2\n" in text and text.index("act2") < text.index("act11")  # max 10, newest last
    assert not GAME_WORDS.search(player_brief(GB) + text)
    text2, _ = build_prompt(inp(stuck=False, actions=[], read_results="", feedback=[], previous_memory=None))
    assert "stuck" not in text2 and "last actions" not in text2 and "Problems" not in text2
    assert "Screen changed since your last turn: yes" in text2


def test_memory_flood_is_summarised_in_the_turn_prompt():
    prev = {a: 0 for a in range(0xC000, 0xC000 + 300)}
    obs = SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={a: 1 for a in prev})
    text, _ = build_prompt(inp(previous_memory=prev, obs=obs))
    assert "300 bytes changed, too many to list one by one." in text
    assert "0xC000-0xC12B (300)" in text and "0xC000: 0 → 1" not in text


def test_memory_list_hides_bytes_that_change_while_idle():
    obs = SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={0xC000: 2, 0xC001: 2})
    idle = [({0xC001: 0}, {0xC001: 5})] * 3  # 0xC001 changes with nothing pressed
    text, _ = build_prompt(inp(previous_memory={0xC000: 1, 0xC001: 1}, obs=obs, recent_memory=[], idle_memory=idle))
    assert "0xC000: 1 → 2" in text
    assert "0xC001" not in text


def test_parse_drops_invalid_items_and_reports_them():
    data = {"thought": "t", "presses": [
        {"buttons": ["A"], "hold": 4, "wait": 4},
        {"buttons": ["JUMP"], "hold": 4, "wait": 4},
        {"buttons": ["A"], "hold": 0, "wait": 4},
        {"routine": "nope"}],
        "read": [{"start": "0xC000", "length": 4096}]}
    d = parse(data, Notebook(platform=GB), GB)
    assert len(d.presses) == 1 and d.reads == [] and len(d.problems) == 4


@pytest.mark.parametrize("data, key", [
    ({"presses": 5}, "presses"),
    ({"read": "x"}, "read"),
    ({"notebook": {"op": "add"}}, "notebook"),
    ([1], "JSON object"),
])
def test_parse_non_list_fields_do_not_raise(data, key):
    d = parse(data, Notebook(platform=GB), GB)
    assert d.presses == [] and d.reads == [] and d.ops == []
    assert any(key in p for p in d.problems)


def test_parse_caps_presses_at_max():
    press = {"buttons": ["A"], "hold": 4, "wait": 4}
    d = parse({"presses": [press] * (MAX_PRESSES + 3)}, Notebook(platform=GB), GB)
    assert len(d.presses) == MAX_PRESSES
    assert any("too many presses" in p for p in d.problems)


def test_parse_accepts_press_without_wait():
    d = parse({"presses": [{"buttons": ["RIGHT"], "hold": 8}]}, Notebook(platform=GB), GB)
    assert d.problems == [] and d.presses[0].wait == 0


def test_routine_expands():
    nb = Notebook(platform=GB)
    assert nb.apply([{"op": "routine", "name": "go", "presses": [
        {"buttons": ["UP"], "hold": 2, "wait": 1}, {"buttons": ["A"], "hold": 2, "wait": 1}]}], 0) == []
    d = parse({"thought": "", "presses": [{"routine": "go"}]}, nb, GB)
    assert len(d.presses) == 2 and d.problems == []


class Fake:
    model = "?"

    def __init__(self, exc=None):
        self.exc, self.calls, self.schemas, self.max_tokens_seen = exc, [], [], []

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        user = "\n\n".join(user) if isinstance(user, list) else user
        self.calls.append((self.model, reasoning))
        self.schemas.append(schema)
        self.max_tokens_seen.append(max_tokens)
        if self.exc:
            raise self.exc
        return PlanResult({"thought": "x", "presses": []}, None, 1.5, 7, 9, None)


def test_failed_call_returns_empty_decision(tmp_path):
    d = SlowBrain(Fake(PlannerError("boom")), Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert d.presses == [] and any("boom" in p for p in d.problems)
    assert d.completion_tokens is None


def test_turn_caps_reply_tokens(tmp_path):
    fake = Fake()
    SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert fake.max_tokens_seen == [MAX_REPLY_TOKENS] and MAX_REPLY_TOKENS == 1024


def test_completion_tokens_filled(tmp_path):
    d = SlowBrain(Fake(), Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert (d.prompt_tokens, d.completion_tokens) == (7, 9)


def test_escalate_uses_escalation_model(tmp_path):
    f = Fake()
    b = SlowBrain(f, Settings(data_dir=tmp_path, slow_model="s", escalation_model="e"))
    assert b.take_turn(inp(), True).model == "e" and b.take_turn(inp(), False).model == "s"
    assert [c[0] for c in f.calls] == ["e", "s"]


def test_reasoning_always_off(tmp_path):
    f = Fake()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(), True)
    assert f.calls[0][1] == "off"


def test_thinking_setting_turns_reasoning_on_and_raises_the_limit(tmp_path):
    from pimlo.slow_brain import THINKING_MAX_TOKENS
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    run_settings.save(run_dir, "thinking", True)
    f = Fake()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=run_dir), False)
    assert f.calls[0][1] == "on" and f.max_tokens_seen == [THINKING_MAX_TOKENS]


def test_no_settings_file_keeps_reasoning_off_and_the_reply_limit(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    f = Fake()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=run_dir), False)
    assert f.calls[0][1] == "off" and f.max_tokens_seen == [MAX_REPLY_TOKENS]


def test_serve_reads_unmapped():
    assert serve_reads({0xC000: 0xAB, 0xC001: 1}, [(0xC000, 3)], 4) == "C000: AB 01 unmapped"


def test_schema_requires_expect():
    from pimlo.slow_brain import reflect_schema
    for strict in (False, True):
        for compact in (False, True):
            for reply in (False, True):
                s = schema(GB.buttons, strict=strict, reply=reply, compact=compact)
                assert "expect" in s["required"]
                if not strict:
                    assert list(s["required"]) == ["thought", "expect", "presses"] + (["reply"] if reply else [])
    assert "expect" not in reflect_schema(GB.buttons)["properties"]


def test_parse_reads_expect():
    assert parse({"thought": "", "presses": [], "expect": "menu opens"}, Notebook(platform=GB), GB).expect == "menu opens"
    assert parse({"thought": "", "presses": []}, Notebook(platform=GB), GB).expect == ""
    for bad in (5, None, ["x"]):
        d = parse({"thought": "", "presses": [], "expect": bad}, Notebook(platform=GB), GB)
        assert d.expect == "" and d.problems == []


def test_parse_read_of_unmapped_address_names_readable_ranges():
    d = parse({"thought": "", "presses": [], "read": [{"start": "0000", "length": 16}]}, Notebook(platform=GB), GB)
    assert d.reads == [] and any("readable: " in p for p in d.problems)


def _turn(i, **kw):
    d = dict(thought=f"thought {i}", buttons=["A"], expect=f"expect {i}", screen_changed=True, notebook=[])
    d.update(kw)
    return Turn(**d)


def test_prompt_turns_exact_format():
    t = _turn(0, thought="turn at it", buttons=["A", "B+UP"], expect="menu opens", screen_changed=True,
              notebook=["add lesson: x", "vote l3 +1"])
    u = _turn(1, thought="wait", buttons=["START"], expect="", screen_changed=None, notebook=[])
    text, _ = build_prompt(inp(recent_turns=[t, u]))
    assert "Your recent turns (oldest first; they show earlier screens, not this one):\n" in text
    assert ("- pressed: A, B+UP | expected: menu opens | screen changed after: yes | notebook: add lesson: x; vote l3 +1\n"
            "- pressed: START | expected: - | screen changed after: not yet | notebook: -") in text
    assert "turn at it" not in text and "thought:" not in text


def test_prompt_turns_last_six_and_truncated():
    turns = [_turn(i, thought="t" * 200, expect="e" * 200) for i in range(8)]
    text, _ = build_prompt(inp(recent_turns=turns))
    section = text.split("Your recent turns (oldest first; they show earlier screens, not this one):\n")[1].split("\n\n")[0]
    lines = section.split("\n")
    assert len(lines) == 6
    assert lines[0].startswith("- pressed: ") and "t" * 10 not in section
    assert ("expected: " + "e" * 120 + " |") in lines[0] and "e" * 121 not in lines[0]


def test_prompt_turns_section_after_notebook_and_absent_when_empty():
    text, _ = build_prompt(inp(recent_turns=[_turn(0)]))
    assert text.index("Your notebook:") < text.index("Your recent turns") < text.index("Your last actions:")
    text2, _ = build_prompt(inp(recent_turns=[]))
    assert "Your recent turns" not in text2


OPERATOR_HEAD = ('New message from your operator (the person running this stream). Read it, follow it, '
                 'and answer it in "reply":\n')


def test_operator_message_is_first_and_exact():
    text, _ = build_prompt(inp(operator_new=["go left", "  now  up "]))
    assert text.startswith(OPERATOR_HEAD + "go left\nnow up\n\n")
    assert text.index("New message") < text.index("Your last actions:")
    plain, _ = build_prompt(inp(operator_new=[]))
    assert "operator" not in plain.lower()


def test_operator_latest_line_says_turns_left():
    text, _ = build_prompt(inp(operator_latest="take the stairs", operator_latest_turns=7))
    assert text.startswith("Your operator's latest instruction, shown here for 7 more turns after this one:\ntake the stairs")


def test_turns_left_changes_nothing_without_a_latest_message():
    assert build_prompt(inp())[0] == build_prompt(inp(operator_latest_turns=5))[0]


def test_operator_history_is_last_eight_oldest_first_and_truncated():
    hist = [("operator", f"m{i}") for i in range(10)] + [("pimlo", "x" * 400)]
    text, _ = build_prompt(inp(operator_history=hist))
    head = "Earlier conversation with your operator (oldest first):\n"
    assert text.count(head) == 1
    section = text.split(head)[1].split("\n\n")[0]
    lines = section.split("\n")
    assert lines[0] == "- operator: m3" and len(lines) == 8
    assert lines[-1] == "- you: " + "x" * 300


def test_operator_history_section_comes_after_new_message():
    text, _ = build_prompt(inp(operator_new=["hi"], operator_history=[("operator", "old")]))
    assert text.index("New message") < text.index("Earlier conversation") < text.index("Your last actions:")
    text2, _ = build_prompt(inp(operator_history=[]))
    assert "Earlier conversation" not in text2


def test_parse_reply_string_or_empty():
    assert parse({"thought": "t", "presses": [], "reply": "on it"}, Notebook(platform=GB), GB).reply == "on it"
    assert parse({"thought": "t", "presses": []}, Notebook(platform=GB), GB).reply == ""
    assert parse({"thought": "t", "presses": [], "reply": 5}, Notebook(platform=GB), GB).reply == ""
    assert "reply" in schema(GB.buttons)["properties"] and "reply" not in schema(GB.buttons)["required"]


def test_operator_turn_requires_reply_and_schema_unchanged(tmp_path):
    f = Fake()
    b = SlowBrain(f, Settings(data_dir=tmp_path))
    b.take_turn(inp(operator_new=["hi"]), False)
    b.take_turn(inp(), False)
    assert f.schemas[0]["required"] == ["thought", "expect", "presses", "reply"]
    assert f.schemas[1] == schema(GB.buttons)
    assert schema(GB.buttons)["required"] == ["thought", "expect", "presses"]


LATEST_HEAD = "Your operator's latest instruction, shown here for 5 more turns after this one:\n"


def test_latest_instruction_is_first_part_when_no_new_message():
    text, _ = build_prompt(inp(operator_latest="stay in the gym", operator_latest_turns=5))
    assert text.startswith(LATEST_HEAD + "stay in the gym\n\n")
    assert build_prompt(inp())[0].count("latest instruction") == 0


def test_latest_instruction_hidden_when_new_message_present():
    text, _ = build_prompt(inp(operator_new=["go left"], operator_latest="stay in the gym",
                               operator_history=[("operator", "stay in the gym")]))
    assert "latest instruction" not in text
    assert text.startswith(OPERATOR_HEAD + "go left\n\n")
    assert text.count("stay in the gym") == 1  # only as an ordinary history line


def test_latest_instruction_leaves_history_but_older_entries_stay():
    hist = [("operator", "first"), ("pimlo", "ok"), ("operator", "stay in the gym")]
    text, _ = build_prompt(inp(operator_latest="stay in the gym", operator_history=hist))
    assert text.count("stay in the gym") == 1
    section = text.split("Earlier conversation with your operator (oldest first):\n")[1].split("\n\n")[0]
    assert section == "- operator: first\n- you: ok"


def test_no_history_section_when_only_latest_instruction_is_in_history():
    text, _ = build_prompt(inp(operator_latest="x", operator_latest_turns=5, operator_history=[("operator", "x")]))
    assert text.startswith(LATEST_HEAD + "x\n\n") and "Earlier conversation" not in text


def test_press_counts_singles_with_zeros_then_combinations():
    turns = [_turn(0, buttons=["RIGHT", "RIGHT", "A"]), _turn(1, buttons=["RIGHT+UP", "DOWN+LEFT"]),
             _turn(2, buttons=["RIGHT+UP"])]
    expected = "RIGHT 2, A 1, B 0, SELECT 0, START 0, UP 0, DOWN 0, LEFT 0; together: RIGHT+UP 2, DOWN+LEFT 1"
    assert _press_counts(turns, GB.buttons) == expected
    assert _press_counts(turns + [_turn(3, buttons=["", "A"])], GB.buttons) == expected.replace("RIGHT 2, A 1", "A 2, RIGHT 2")


def test_press_counts_repeat_suffix_counts_once():
    turns = [_turn(0, buttons=["LEFT x8"]), _turn(1, buttons=["LEFT+UP x4", "LEFT"])]
    assert _press_counts(turns, GB.buttons) == (
        "LEFT 2, A 0, B 0, SELECT 0, START 0, UP 0, DOWN 0, RIGHT 0; together: LEFT+UP 1")


def test_press_counts_line_uses_all_turns_and_goal_streak():
    nb = Notebook(platform=GB)
    nb.apply([{"op": "goal", "text": "g"}], 1.0)
    turns = [_turn(i, buttons=["A"], goal="old") for i in range(6)] + [_turn(i, buttons=["B"], goal="g") for i in range(4)]
    text, _ = build_prompt(inp(recent_turns=turns, notebook=nb))
    assert "In your last 10 turns you pressed: " in text
    assert "for the last 4 of them." in text
    assert text.index("Your recent turns") < text.index("In your last 10 turns") < text.index("Your last actions:")
    assert "In your last" not in build_prompt(inp(recent_turns=[]))[0]


class ReplyFake(Fake):
    def __init__(self, reply):
        super().__init__()
        self.reply = reply

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        user = "\n\n".join(user) if isinstance(user, list) else user
        self.schemas.append(schema)
        return PlanResult({"thought": "x", "presses": [], "reply": self.reply}, None, 1.5, 7, 9, None)


def test_reply_dropped_without_new_operator_message(tmp_path):
    b = SlowBrain(ReplyFake("on it"), Settings(data_dir=tmp_path))
    assert b.take_turn(inp(operator_new=[]), False).reply == ""
    assert b.take_turn(inp(operator_new=["hi"]), False).reply == "on it"


@pytest.mark.parametrize("reply", ["None", "{}"])
def test_junk_reply_dropped_on_operator_turn(tmp_path, reply):
    b = SlowBrain(ReplyFake(reply), Settings(data_dir=tmp_path))
    assert b.take_turn(inp(operator_new=["hi"]), False).reply == ""


@pytest.mark.parametrize("text, junk", [('"None"', True), ("'null'", True), (" {} ", True), ("[]", True),
                                        ("", True), ("None.", True), ("null!", True), ("ok.", False),
                                        ("on it", False)])
def test_is_no_reply(text, junk):
    assert _is_no_reply(text) is junk


def test_history_keeps_only_first_real_reply_after_each_operator_message():
    hist = [("operator", "go up"), ("pimlo", "ok"), ("pimlo", "None"), ("pimlo", "exploring"), ("pimlo", "{}"),
            ("operator", "go left"), ("pimlo", "{}")]
    text, _ = build_prompt(inp(operator_history=hist))
    section = text.split("Earlier conversation with your operator (oldest first):\n")[1].split("\n\n")[0]
    assert section.split("\n") == ["- operator: go up", "- you: ok", "- operator: go left"]


OPERATOR_HEAD_SECTION = 'New message from your operator (the person running this stream).'


def test_build_sections_split_into_three_groups_and_join_to_the_prompt():
    nb = Notebook(platform=GB)
    nb.apply([{"op": "goal", "text": "g"}], 1.0)
    make = lambda: inp(operator_new=["go left"], operator_history=[("operator", "old")], notebook=nb,
                       recent_turns=[_turn(0)])
    sections = build_sections(make())
    assert len(sections) == 3
    assert sections[0].startswith(OPERATOR_HEAD_SECTION)
    assert sections[1].startswith("Your notebook:")
    assert sections[2].startswith("Your recent turns")
    assert "\n\n".join(sections) == build_prompt(make())[0]


def test_build_sections_without_operator_has_no_operator_group():
    # the notebook part always renders (it says "Goal: (none)" when empty), so there are two groups
    sections = build_sections(inp())
    assert len(sections) == 2 and sections[0].startswith("Your notebook:")
    assert "\n\n".join(sections) == build_prompt(inp())[0]


def test_build_sections_screen_new_line_follows_screen_changed_in_last_section():
    from pimlo.screens import Visit
    sections = build_sections(inp(screen_visit=Visit(True, 0, None, 1)))
    assert len(sections) == 2
    last = sections[-1]
    changed = "Screen changed since your last turn: yes"
    line = "This screen is new: you have not seen it before. New screens in your last 50 turns: 1."
    assert changed + "\n\n" + line in last


def test_build_sections_screen_seen_line():
    from pimlo.screens import Visit
    sections = build_sections(inp(screen_visit=Visit(False, 2, 3, 0)))
    assert "you have seen it 2 times before, last 3 turns ago" in sections[-1]


def test_build_sections_without_screen_visit_has_no_screen_line():
    sections = build_sections(inp())
    text = "\n\n".join(sections)
    assert "This screen" not in text
    assert len(sections) == len(build_sections(inp(screen_visit=None)))


def test_take_turn_passes_sections_as_a_list(tmp_path):
    class ListFake(Fake):
        def __init__(self):
            super().__init__()
            self.users = []  # a shared list: take_turn calls a copy of the client

        def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
            self.users.append(user)
            return PlanResult({"thought": "x", "presses": []}, None, 1.5, 7, 9, None)

    f = ListFake()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(operator_new=["hi"]), False)
    assert isinstance(f.users[0], list) and len(f.users[0]) == 3  # operator, notebook, the rest


def test_top_level_fields_stops_at_the_first_incomplete_field():
    assert _top_level_fields('{"thought": "a", "presses": [{"buttons": ["A"]}], "expect": "b') == {
        "thought": "a", "presses": [{"buttons": ["A"]}]}
    # a "presses" inside a string is not a key (the string is unterminated, so nothing complete)
    assert _top_level_fields('{"thought": "x \\"presses\\": [] y') == {}
    assert _top_level_fields('{"a": 1') == {}
    assert _top_level_fields('{"a": 1,') == {"a": 1}


def test_top_level_fields_needs_a_comma_between_members():
    assert _top_level_fields('{"thought": "go" "presses": [{"buttons": ["A"]}]}') == {"thought": "go"}


def test_top_level_fields_pretty_printed():
    text = '{\n  "thought": "a",\n  "presses": [\n    {"buttons": ["UP"], "hold": 2}\n  ],\n  "expect": "'
    assert _top_level_fields(text) == {"thought": "a", "presses": [{"buttons": ["UP"], "hold": 2}]}


class StreamFake:
    """Feeds `reply` to on_partial one character at a time, recording how far it got."""

    model = "?"

    def __init__(self, reply, exc=None, cut=None):
        self.reply, self.exc, self.cut = reply, exc, cut  # cut: prefix length to stop at before raising
        self.fed = 0

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        end = self.cut if self.cut is not None else len(self.reply)
        for i in range(1, end + 1):
            self.fed = i
            if on_partial is not None:
                on_partial(self.reply[:i])
        if self.exc:
            raise self.exc
        return PlanResult(json.loads(self.reply), None, 1.0, 1, 1, None)


PRESS_REPLY = ('{"thought": "go", "presses": [{"buttons": ["UP"], "hold": 4}], "expect": "moved", '
               '"notebook": []}')


def test_presses_are_handed_over_before_the_reply_finishes(tmp_path):
    handed = []
    fake = StreamFake(PRESS_REPLY)
    fed_at = []
    def on_presses(presses, thought):
        handed.append(presses)
        fed_at.append(fake.fed)
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(
        inp(on_presses=on_presses), False)
    assert len(handed) == 1 and fed_at[0] < PRESS_REPLY.index('"expect"')
    assert handed[0] == parse(json.loads(PRESS_REPLY), Notebook(platform=GB), GB).presses
    assert d.presses == handed[0]


def test_presses_callback_gets_the_thought_as_its_second_argument(tmp_path):
    thoughts = []
    SlowBrain(StreamFake(PRESS_REPLY), Settings(data_dir=tmp_path)).take_turn(
        inp(on_presses=lambda p, t: thoughts.append(t)), False)
    assert thoughts == ["go"]

def test_schema_accepts_wait_only_presses_and_rejects_empty_ones():
    items = schema(GB.buttons)["properties"]["presses"]["items"]
    def accepted(p): return any(set(b["required"]) <= p.keys() for b in items["anyOf"])
    assert not accepted({}) and not accepted({"hold": 8})
    assert accepted({"wait": 30}) and accepted({"buttons": ["A"], "hold": 8}) and accepted({"routine": "x"})
    assert "minItems" not in items["anyOf"][0]["properties"]["buttons"]


def test_parse_rejects_empty_press_with_feedback():
    d = parse({"thought": "t", "presses": [{}]}, Notebook(platform=GB), GB)
    assert d.presses == [] and any('to do nothing, send {"wait": 30}' in p for p in d.problems)


def test_parse_keeps_wait_only_press():
    d = parse({"thought": "t", "presses": [{"wait": 30}, {"buttons": ["A"]}]}, Notebook(platform=GB), GB)
    assert d.presses == [Press(frozenset(), 0, 30), Press(frozenset({"A"}), 8, 0)] and d.problems == []


def test_wait_only_presses_are_handed_over_early(tmp_path):
    reply = '{"thought": "wait", "presses": [{"wait": 30}], "expect": "same screen", "notebook": []}'
    handed = []
    fake = StreamFake(reply)
    fed_at = []
    def on_presses(presses, thought):
        handed.append(presses)
        fed_at.append(fake.fed)
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(inp(on_presses=on_presses), False)
    assert handed == [[Press(frozenset(), 0, 30)]] and fed_at[0] < reply.index('"expect"')
    assert d.presses == handed[0]


def test_unknown_routine_is_left_out_of_handed_over_presses(tmp_path):
    reply = ('{"thought": "t", "presses": [{"routine": "nope"}, {"buttons": ["A"], "hold": 2}], "expect": ""}')
    handed = []
    d = SlowBrain(StreamFake(reply), Settings(data_dir=tmp_path)).take_turn(
        inp(on_presses=lambda p, t: handed.append(p)), False)
    assert handed == [[Press(frozenset({"A"}), 2, 0)]] and d.presses == handed[0]


def test_cut_off_after_presses_keeps_them_and_reports_it(tmp_path):
    cut = PRESS_REPLY.index('"expect"')  # the presses array is complete, the rest is not
    fake = StreamFake(PRESS_REPLY, exc=PlannerError("boom"), cut=cut + len('"expect": "mo'))
    handed = []
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(
        inp(on_presses=lambda p, t: handed.append(p)), False)
    assert len(handed) == 1 and d.presses == handed[0] and d.thought == "go"
    assert any("cut off after its presses" in p and "boom" in p for p in d.problems)
    assert not any(p.startswith("planner call failed") for p in d.problems)


def test_cut_off_reply_keeps_streamed_tail_in_answer(tmp_path):
    cut = PRESS_REPLY.index('"expect"') + len('"expect": "mo')
    fake = StreamFake(PRESS_REPLY, exc=PlannerError("boom"), cut=cut)
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(inp(on_presses=lambda p, t: None), False)
    assert d.answer["cut_off_tail"] == PRESS_REPLY[:cut]
    assert d.answer["thought"] == "go" and "presses" in d.answer
    assert not any(p.startswith("unknown field") for p in d.problems)  # parse() must get the plain partial, not cut_off_tail


def test_runaway_tail_is_capped(tmp_path):
    reply = '{"thought": "go", "presses": [{"buttons": ["UP"], "hold": 4}], "expect": "' + "x" * 5000
    fake = StreamFake(reply, exc=PlannerError("reply hit the 1024-token limit"))
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(inp(on_presses=lambda p, t: None), False)
    assert len(d.answer["cut_off_tail"]) == CUT_OFF_TAIL_CHARS
    assert d.answer["cut_off_tail"] == reply[-CUT_OFF_TAIL_CHARS:]
    assert any("reply hit the 1024-token limit" in p for p in d.problems)


def test_failed_call_keeps_streamed_tail(tmp_path):
    text = '{"thought": "go", "presses": [{"butt'
    d = SlowBrain(StreamFake(text, exc=PlannerError("boom")), Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert d.answer == {"cut_off_tail": text}


def test_failed_call_with_nothing_streamed_has_no_answer(tmp_path):
    d = SlowBrain(StreamFake("", exc=PlannerError("boom")), Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert d.answer is None


def test_cut_off_before_presses_is_a_failed_call(tmp_path):
    fake = StreamFake('{"thought": "go", "presses": [{"butt', exc=PlannerError("boom"))
    handed = []
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(
        inp(on_presses=lambda p, t: handed.append(p)), False)
    assert handed == [] and d.presses == []
    assert any(p.startswith("planner call failed") and "boom" in p for p in d.problems)


def test_cut_off_after_presses_reports_real_latency_and_tokens(tmp_path):
    cut = PRESS_REPLY.index('"expect"')
    exc = ReplyCutOff("reply hit the 1024-token limit", 16.2, 3000, 1024)
    fake = StreamFake(PRESS_REPLY, exc=exc, cut=cut + len('"expect": "mo'))
    handed = []
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(
        inp(on_presses=lambda p, t: handed.append(p)), False)
    assert d.latency_s == 16.2 and d.prompt_tokens == 3000 and d.completion_tokens == 1024
    assert len(handed) == 1 and d.presses == handed[0]


def test_cut_off_before_presses_reports_real_latency_and_tokens(tmp_path):
    exc = ReplyCutOff("reply hit the 1024-token limit", 16.2, 3000, 1024)
    fake = StreamFake('{"thought": "go", "presses": [{"butt', exc=exc)
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert d.presses == []
    assert d.latency_s == 16.2 and d.prompt_tokens == 3000 and d.completion_tokens == 1024


def test_decision_carries_ttft_and_finish_reason_of_a_successful_call(tmp_path):
    class Timed(StreamFake):
        def complete_json(self, *a, **k):
            r = super().complete_json(*a, **k)
            return PlanResult(r.data, None, 1.0, 1, 1, None, ttft_s=0.25, finish_reason="stop")

    d = SlowBrain(Timed(PRESS_REPLY), Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert d.ttft_s == 0.25 and d.finish_reason == "stop"


def test_cut_off_turn_carries_ttft_and_finish_length(tmp_path):
    exc = ReplyCutOff("reply hit the 1024-token limit", 16.2, 3000, 1024, ttft_s=0.4)
    fake = StreamFake('{"thought": "go", "presses": [{"butt', exc=exc)
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert d.ttft_s == 0.4 and d.finish_reason == "length"


def test_cut_off_after_presses_carries_ttft_and_finish_length(tmp_path):
    cut = PRESS_REPLY.index('"expect"')
    exc = ReplyCutOff("reply hit the 1024-token limit", 16.2, 3000, 1024, ttft_s=0.4)
    fake = StreamFake(PRESS_REPLY, exc=exc, cut=cut + len('"expect": "mo'))
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(inp(on_presses=lambda p, t: None), False)
    assert d.ttft_s == 0.4 and d.finish_reason == "length"


def test_plain_planner_error_has_no_ttft_or_finish_reason(tmp_path):
    fake = StreamFake('{"thought": "go", "presses": [{"butt', exc=PlannerError("timed out"))
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert d.ttft_s is None and d.finish_reason is None


def test_plain_planner_error_keeps_zero_latency_and_no_tokens(tmp_path):
    fake = StreamFake('{"thought": "go", "presses": [{"butt', exc=PlannerError("timed out"))
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert d.latency_s == 0.0 and d.prompt_tokens is None and d.completion_tokens is None


def test_streaming_works_without_on_presses(tmp_path):
    d = SlowBrain(StreamFake(PRESS_REPLY), Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert len(d.presses) == 1 and d.problems == []


def test_missing_comma_in_streamed_reply_hands_over_no_presses(tmp_path):
    reply = '{"thought": "go" "presses": [{"buttons": ["UP"]}]}'
    handed = []
    fake = StreamFake(reply, exc=PlannerError("planner content is not JSON: x"))
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(
        inp(on_presses=lambda p, t: handed.append(p)), False)
    assert handed == [] and d.presses == []
    assert any(p.startswith("planner call failed") for p in d.problems)


class RecordFake(Fake):
    def __init__(self, data):
        super().__init__()
        self.data, self.users, self.systems = data, [], []

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        self.users.append("\n\n".join(user) if isinstance(user, list) else user)
        self.systems.append(system)
        return PlanResult(self.data, None, 1.5, 7, 9, None)


def test_success_decision_carries_prompt_and_answer(tmp_path):
    data = {"thought": "look", "presses": []}
    f = RecordFake(data)
    d = SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=tmp_path), False)
    last = json.loads((tmp_path / "last_prompt.json").read_text(encoding="utf-8"))
    assert d.prompt["user"] == f.users[0] == last["user"]
    assert d.prompt["system"] == f.systems[0] == last["system"]
    assert d.prompt["t"] == last["t"]
    assert list(last) == ["t", "model", "system", "user"]
    assert d.answer == data


def test_planner_failure_decision_has_prompt_and_no_answer(tmp_path):
    d = SlowBrain(Fake(PlannerError("boom")), Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert d.prompt is not None and d.prompt["user"] and d.prompt["system"]
    assert d.answer is None


def test_cut_off_after_presses_answer_holds_thought_and_presses(tmp_path):
    cut = PRESS_REPLY.index('"expect"')
    fake = StreamFake(PRESS_REPLY, exc=PlannerError("boom"), cut=cut + len('"expect": "mo'))
    d = SlowBrain(fake, Settings(data_dir=tmp_path)).take_turn(inp(on_presses=lambda p, t: None), False)
    assert d.answer["thought"] == "go"
    assert d.answer["presses"] == [{"buttons": ["UP"], "hold": 4}]
    assert d.prompt is not None


def test_slow_decision_positional_construction_defaults_to_none():
    d = SlowDecision("t", [], [], [], [], "m", 0.0, None, None)
    assert d.prompt is None and d.answer is None


def _stats():
    from pimlo.affordances import ActionStats
    return [ActionStats("UP", {"new": 0, "other": 0, "changed": 0, "nothing": 4}, 3)]


def test_build_sections_affordance_line_follows_screen_seen_line():
    from pimlo.screens import Visit
    sections = build_sections(inp(screen_visit=Visit(False, 2, 3, 0), affordances=_stats()))
    parts = "\n\n".join(sections).split("\n\n")
    i = next(i for i, p in enumerate(parts) if p.startswith("On this screen before"))
    assert parts[i] == "On this screen before (what each set of presses you sent from here led to, this run): " \
        "UP → nothing changed 4×. Buttons not pressed on their own on this screen yet: A, B, SELECT, START, DOWN, LEFT, RIGHT."
    assert parts[i - 1].startswith("This screen: you have seen it 2 times before")


def test_build_sections_affordance_line_off_or_empty_has_no_line():
    from pimlo.screens import Visit
    text = "\n\n".join(build_sections(inp(screen_visit=Visit(False, 2, 3, 0), affordances=_stats()),
                                     None, True, False))
    assert "On this screen before" not in text
    for stats in (None, []):
        text = "\n\n".join(build_sections(inp(screen_visit=Visit(False, 2, 3, 0), affordances=stats)))
        assert "On this screen before" not in text
    assert "On this screen before" in "\n\n".join(build_sections(inp(affordances=_stats())))


def test_build_sections_untried_lists_buttons_only_pressed_in_combinations():
    from pimlo.affordances import ActionStats
    stats = [ActionStats("UP then SELECT", {"new": 0, "other": 0, "changed": 28, "nothing": 0}, 2),
             ActionStats("SELECT", {"new": 0, "other": 0, "changed": 0, "nothing": 70}, 1)]
    text = "\n\n".join(build_sections(inp(affordances=stats)))
    line = next(p for p in text.split("\n\n") if p.startswith("On this screen before"))
    untried = line.split("Buttons not pressed on their own on this screen yet: ")[1].rstrip(".").split(", ")
    assert "UP" in untried
    assert "SELECT" not in untried


def _new_screen():
    from pimlo.screens import Visit
    return Visit(True, 0, None, 1)


def _goal_notebook(goal="find the exit"):
    notebook = Notebook(platform=GB)
    notebook.apply([{"op": "goal", "text": goal}], 1.0)
    return notebook


def test_goal_stale_line_after_repeated_trips():
    text = "\n\n".join(build_sections(inp(notebook=_goal_notebook(), goal_trips=3, goal_age=40)))
    assert ('Your goal "find the exit" has been the same for 40 turns, and you have been stuck 3 times under it.'
            in text)


def test_goal_stale_line_absent_below_threshold_without_goal_or_switched_off():
    assert "has been the same for" not in "\n\n".join(build_sections(inp(notebook=_goal_notebook(), goal_trips=2)))
    assert "has been the same for" not in "\n\n".join(build_sections(inp(goal_trips=5)))
    text = "\n\n".join(build_sections(inp(notebook=_goal_notebook(), goal_trips=3), None, True, True, False))
    assert "has been the same for" not in text


def _motion():
    return MotionSummary(10, -48, -16, 112, None, 16, -96, -32, 144, "goal")


def test_movement_line_after_screen_line_only_when_switched_on():
    from pimlo.screens import prompt_line as screen_line
    turn = inp(screen_visit=_new_screen(), motion=_motion())
    text = "\n\n".join(build_sections(turn, movement_summary=True))
    line = ("Your view moved over your last 10 turns: 3 left, 1 up net, 7 cells walked. "
            "Since you set your goal 16 turns ago: 6 left, 2 up net, 9 cells walked.")
    assert line in text.split("\n\n")
    assert text.index(line) > text.index(screen_line(turn.screen_visit, prompts.defaults()))
    assert "Your view moved" not in "\n\n".join(build_sections(turn))
    assert "Your view moved" not in "\n\n".join(build_sections(inp(screen_visit=_new_screen()), movement_summary=True))


def test_take_turn_movement_switch_default_off_then_on(tmp_path):
    class UserRecorder(Fake):
        def __init__(self):
            super().__init__()
            self.users, self.systems = [], []

        def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
            self.users.append("\n\n".join(user) if isinstance(user, list) else user)
            self.systems.append(system)
            return super().complete_json(system, user, img, schema, reasoning, on_partial)

    rec = UserRecorder()
    turn = inp(screen_visit=_new_screen(), motion=_motion(), run_dir=tmp_path)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(turn, False)
    assert "The movement line" not in rec.systems[-1] and " how far the view has scrolled lately," not in rec.systems[-1]
    assert "Your view moved" not in rec.users[-1]
    run_settings.save(tmp_path, "movement_summary", True)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(turn, False)
    assert "The movement line" in rec.systems[-1]
    assert "Your view moved over your last" in rec.users[-1]


def test_take_turn_honours_goal_staleness_switch(tmp_path):
    from pimlo import run_settings

    class UserRecorder(Fake):
        def __init__(self):
            super().__init__()
            self.users = []  # shared with the copy take_turn makes of the client

        def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
            self.users.append("\n\n".join(user) if isinstance(user, list) else user)
            return super().complete_json(system, user, img, schema, reasoning, on_partial)

    rec = UserRecorder()
    turn = inp(screen_visit=_new_screen(), notebook=_goal_notebook(), goal_trips=3, goal_age=40, run_dir=tmp_path)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(turn, False)  # default: stale goal on
    assert "has been the same for 40" in rec.users[-1]
    run_settings.save(tmp_path, "goal_staleness", False)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(turn, False)
    assert "has been the same for" not in rec.users[-1]


def test_affordance_line_default_wording():
    from pimlo.affordances import ActionStats
    stats = [ActionStats("SELECT", {"new": 0, "other": 0, "changed": 0, "nothing": 6}, 1)]
    text = "\n\n".join(build_sections(inp(affordances=stats)))
    assert "On this screen before (what each set of presses you sent from here led to, this run): " \
        "SELECT → nothing changed 6×. Buttons not pressed on their own on this screen yet: " in text


def test_turn_line_shows_repeat_outcomes_after_the_buttons():
    t = _turn(0, buttons=["LEFT"], repeats=("LEFT x8 ran 3 of 8: the screen did not change after repeat 3, so it stopped",))
    text, _ = build_prompt(inp(recent_turns=[t]))
    assert ("- pressed: LEFT (LEFT x8 ran 3 of 8: the screen did not change after repeat 3, so it stopped) | "
            "expected: expect 0 | screen changed after: yes | notebook: -") in text


def test_take_turn_button_labels_switch_default_off_then_on(tmp_path):
    from pimlo.brief import _LABELS_SENTENCE

    class SystemRecorder(Fake):
        def __init__(self):
            super().__init__()
            self.systems = []

        def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
            self.systems.append(system)
            return super().complete_json(system, user, img, schema, reasoning, on_partial)

    rec = SystemRecorder()
    turn = inp(run_dir=tmp_path)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(turn, False)
    assert _LABELS_SENTENCE not in rec.systems[-1]
    run_settings.save(tmp_path, "button_labels_note", True)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(turn, False)
    assert _LABELS_SENTENCE in rec.systems[-1]


def test_turn_line_without_repeats_is_unchanged():
    text, _ = build_prompt(inp(recent_turns=[_turn(0, buttons=["A", "B"])]))
    assert "- pressed: A, B | expected: expect 0 | screen changed after: yes | notebook: -" in text


def test_schema_press_allows_repeat_and_it_is_optional():
    press = schema(GB.buttons)["properties"]["presses"]["items"]["anyOf"][0]
    assert press["properties"]["repeat"] == {"type": "integer"}
    assert "repeat" not in press["required"]
    assert schema(GB.buttons)["properties"]["presses"]["items"]["anyOf"][1]["properties"].get("repeat") is None


def test_take_turn_repeat_presses_switch_strips_the_sentence(tmp_path):
    from pimlo import run_settings
    from pimlo.brief import _REPEAT_SENTENCE

    class SystemRecorder(Fake):
        def __init__(self):
            super().__init__()
            self.systems = []

        def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
            self.systems.append(system)
            return super().complete_json(system, user, img, schema, reasoning, on_partial)

    rec = SystemRecorder()
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=tmp_path), False)  # default on
    assert player_brief(GB, _REPEAT_SENTENCE) in rec.systems[-1]
    run_settings.save(tmp_path, "repeat_presses", False)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=tmp_path), False)
    assert player_brief(GB, _REPEAT_SENTENCE) not in rec.systems[-1] and '"repeat"' not in rec.systems[-1]


OP = [{"op": "goal", "text": "g"}]


@pytest.mark.parametrize("key, canon, value", [
    ("notebook-op", "notebook", OP), ("notebook_op", "notebook", OP), ("expectates", "expect", "e"),
    ("expect-screen-changed", "expect", "e"), ("Thought", "thought", "t"), (" presses ", "presses", []),
    ("notebook_ops", "notebook", OP), ("notes", "notebook", OP), ("expect_screen_changed", "expect", "e"),
    ("expected", "expect", "e"), ("expectation", "expect", "e"), ("press", "presses", []),
    ("thoughts", "thought", "t"), ("reads", "read", []), ("replies", "reply", "r"),
])
def test_parse_accepts_misspelled_key_names(key, canon, value):
    data = {"thought": "t", "presses": []}
    data.pop(canon, None)
    data[key] = value
    d = parse(data, Notebook(platform=GB), GB)
    assert not any("unknown field" in p for p in d.problems)
    assert {"notebook": d.ops, "expect": d.expect, "thought": d.thought, "presses": d.presses, "read": d.reads,
            "reply": d.reply}[canon] == value


def test_parse_misspelled_notebook_and_expect_are_read():
    d = parse({"thought": "t", "presses": [], "notebook-op": [{"op": "goal", "text": "g"}], "expect ": "e"},
              Notebook(platform=GB), GB)
    assert d.ops == [{"op": "goal", "text": "g"}] and d.expect == "e"
    assert not any("unknown field" in p for p in d.problems)


def test_repaired_key_is_reported_as_read_as():
    d = parse({"thought": "t", "presses": [], "expected": "e"}, Notebook(platform=GB), GB)
    assert d.expect == "e" and d.problems == ["field 'expected' read as 'expect'"]


def test_repair_reads_near_misses_and_refuses_unrelated_keys():
    from pimlo.slow_brain import _repair
    assert _repair("raed") == "read"
    assert _repair("mood") is None
    assert _repair("xyz") is None


def test_parse_reports_unrelated_key_as_unknown():
    d = parse({"thought": "t", "presses": [], "xyz": 1}, Notebook(platform=GB), GB)
    assert d.problems == ["unknown field 'xyz' ignored; use: thought, presses, expect, notebook, read, reply"]


def test_parse_reports_unknown_key_once():
    d = parse({"thought": "t", "presses": [], "mood": "happy"}, Notebook(platform=GB), GB)
    assert d.problems == ["unknown field 'mood' ignored; use: thought, presses, expect, notebook, read, reply"]


def test_parse_exact_key_wins_over_alias():
    d = parse({"thought": "t", "presses": [], "notebook": [{"op": "goal", "text": "a"}],
               "notebook_op": [{"op": "goal", "text": "b"}]}, Notebook(platform=GB), GB)
    assert d.ops == [{"op": "goal", "text": "a"}]
    assert len(d.problems) == 1 and "'notebook_op'" in d.problems[0]


def test_parse_non_dict_reply_reports_and_does_not_raise():
    d = parse(["x"], Notebook(platform=GB), GB)
    assert d.problems == ["reply was not a JSON object"] and d.presses == []


def test_normalise_keys_skips_non_string_keys_as_unknown():
    problems: list[str] = []
    assert normalise_keys({"thought": "t", 5: "x"}, problems) == {"thought": "t"}
    assert len(problems) == 1 and "5" in problems[0]


def test_schema_is_closed_everywhere_it_matters():
    press_items = schema(GB.buttons)["properties"]["presses"]["items"]["anyOf"]
    assert schema(GB.buttons)["additionalProperties"] is False
    assert all(p["additionalProperties"] is False for p in press_items)
    assert schema(GB.buttons)["properties"]["read"]["items"]["additionalProperties"] is False
    ops = {b["properties"]["op"]["enum"][0]: b for b in schema(GB.buttons)["properties"]["notebook"]["items"]["anyOf"]}
    assert set(ops) == {"add", "vote", "edit", "merge", "forget", "goal", "routine", "name", "fast", "clear_fast"}
    assert all(b["additionalProperties"] is False and b["required"][0] == "op" for b in ops.values())
    assert ops["fast"]["properties"]["options"] == {"type": "object", "additionalProperties": {"type": "string"}}
    assert ops["routine"]["properties"]["presses"]["items"] == schema(GB.buttons)["properties"]["presses"]["items"]


def _in_schema_order(op: dict) -> dict:
    """The op as a grammar-constrained model writes it: it writes keys in its natural order (the fixture's), but the
    grammar only allows keys in schema property order, so a key that comes after a later-ordered key is lost."""
    branch = next(b for b in schema(GB.buttons)["properties"]["notebook"]["items"]["anyOf"]
                  if b["properties"]["op"]["enum"] == [op["op"]])
    order, out, last = list(branch["properties"]), {}, -1
    for k, v in op.items():
        if k in order and order.index(k) > last:
            out[k], last = v, order.index(k)
    return json.loads(json.dumps(out))


# Every notebook op the schema allows, written the way the fixture model writes them.
_ALL_OPS = [
    {"op": "add", "kind": "place", "text": "door at the top left", "evidence": "walked there"},
    {"op": "add", "kind": "lesson", "text": "UP moves the cursor up", "evidence": "tried twice"},
    {"op": "add", "kind": "lesson", "text": "B closes the window", "evidence": "once"},
    {"op": "edit", "id": "p1", "text": "CANCEL is at bottom; press UP to go up.", "evidence": "menu"},
    {"op": "vote", "id": "p1", "delta": 1},
    {"op": "merge", "ids": ["l1", "l2"], "text": "UP moves up and B closes", "evidence": "both"},
    {"op": "goal", "text": "leave the room"},
    {"op": "routine", "name": "walk", "presses": [{"buttons": ["UP"], "hold": 8, "wait": 0, "repeat": 4}]},
    {"op": "name", "name": "x", "address": "C0F3"},
    {"op": "fast", "question": "Which way to x=4? x is {x}", "options": {"UP": "x is {x}, below 4", "DOWN": "x is {x}, above 4"}},
    {"op": "clear_fast"},
    {"op": "forget", "id": "l1"},
]


def test_every_notebook_op_survives_its_schema_order():
    # ARM3: the flat op schema put "name" before "text", so edits came out as {"op":"edit","id":"p1","name":...}
    nb = Notebook(platform=GB)
    ops = _ALL_OPS
    for i, op in enumerate(ops):
        assert _in_schema_order(op) == op, op  # nothing lost to the key order
        assert nb.apply([_in_schema_order(op)], float(i)) == [], op
    assert nb.goal == "leave the room" and "walk" in nb.routines and nb.named == {"x": 0xC0F3}
    assert set(nb.entries) == {"p1"} and nb.entries["p1"].text == "CANCEL is at bottom; press UP to go up."


def test_watcher_starts_on_misspelled_presses_key():
    got = []
    w = _PressWatcher(Notebook(platform=GB), GB, lambda p, t: got.append(p))
    w.feed('{"thought": "x", "Presses": [{"buttons": ["A"]}], ')
    assert len(got) == 1 and len(got[0]) == 1


def _notebook_with_forgotten_entry():
    notebook = Notebook(platform=GB)
    notebook.apply([{"op": "add", "kind": "lesson", "text": "walls block the way"}], 1.0)
    notebook.apply([{"op": "forget", "id": "l1"}], 2.0)
    return notebook


def test_build_sections_removed_block_only_when_switched_on():
    notebook = _notebook_with_forgotten_entry()
    turn = inp(notebook=notebook)
    on = "\n\n".join(build_sections(turn, show_removed=True))
    assert "Recently removed from your notebook" in on and "l1" in on
    off = "\n\n".join(build_sections(turn, show_removed=False))
    assert "Recently removed" not in off
    assert "Recently removed" not in "\n\n".join(build_sections(turn))


def test_build_sections_removed_block_absent_without_removals():
    assert "Recently removed" not in "\n\n".join(build_sections(inp(), show_removed=True))


def test_build_sections_removed_block_sits_in_notebook_group():
    turn = inp(notebook=_notebook_with_forgotten_entry(), recent_turns=[_turn(1)])
    text = "\n\n".join(build_sections(turn, show_removed=True))
    assert text.index("Recently removed") < text.index("Your recent turns")


def test_take_turn_removed_switch_default_off_then_on(tmp_path):
    from pimlo.brief import _REMOVED_SENTENCE

    class UserRecorder(Fake):
        def __init__(self):
            super().__init__()
            self.users, self.systems = [], []

        def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
            self.users.append("\n\n".join(user) if isinstance(user, list) else user)
            self.systems.append(system)
            return super().complete_json(system, user, img, schema, reasoning, on_partial)

    rec = UserRecorder()
    turn = inp(notebook=_notebook_with_forgotten_entry(), run_dir=tmp_path)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(turn, False)
    assert _REMOVED_SENTENCE not in rec.systems[-1]
    assert "Recently removed" not in rec.users[-1]
    run_settings.save(tmp_path, "show_removed", True)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(turn, False)
    assert _REMOVED_SENTENCE in rec.systems[-1]
    assert "Recently removed from your notebook" in rec.users[-1]


class ImgFake(Fake):
    def __init__(self):
        super().__init__()
        self.imgs, self.users, self.systems = [], [], []

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        self.imgs.append(img)
        self.users.append("\n\n".join(user) if isinstance(user, list) else user)
        self.systems.append(system)
        return PlanResult({"thought": "x", "presses": []}, None, 1.5, 7, 9, None)


def _pair_closing():
    return prompts.fill(prompts.defaults()["turn_closing_pair"], {"grid_px": str(GB.grid_px)})


def test_before_after_sends_previous_and_current_screen(tmp_path):
    run_settings.save(tmp_path, "before_after", True)
    prev = np.full((144, 160, 3), 255, np.uint8)
    f = ImgFake()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=tmp_path, previous_frame=prev), False)
    img = f.imgs[0]
    assert isinstance(img, list) and len(img) == 2 and all(isinstance(b, bytes) for b in img)
    assert img[0] != img[1]  # the earlier screen first, then the current one
    assert f.users[0].endswith(_pair_closing())


def test_before_after_without_earlier_screen_sends_one_image(tmp_path):
    run_settings.save(tmp_path, "before_after", True)
    f = ImgFake()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=tmp_path, previous_frame=None), False)
    assert isinstance(f.imgs[0], bytes)
    assert f.users[0].endswith(prompts.fill(prompts.defaults()["turn_closing"], {"grid_px": str(GB.grid_px)}))


def test_before_after_off_sends_one_image_and_no_pair_text(tmp_path):
    prev = np.full((144, 160, 3), 255, np.uint8)
    f = ImgFake()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=tmp_path, previous_frame=prev), False)
    assert isinstance(f.imgs[0], bytes)
    assert "two images" not in f.systems[0]
    assert not f.users[0].endswith(_pair_closing())


def test_reflect_lists_every_recent_turn_and_closes_with_review_request():
    turns = [_turn(i) for i in range(10)]
    head = "Your recent turns (oldest first; they show earlier screens, not this one):\n"
    text = "\n\n".join(build_sections(inp(recent_turns=turns), reflect=True))
    assert len(text.split(head)[1].split("\n\n")[0].split("\n")) == 10
    assert text.endswith(prompts.fill(prompts.defaults()["turn_reflect"], {"turns": "10"}))
    assert "last 10 turns" in text
    text_off = "\n\n".join(build_sections(inp(recent_turns=turns)))
    assert len(text_off.split(head)[1].split("\n\n")[0].split("\n")) == 6
    assert text_off.endswith(prompts.fill(prompts.defaults()["turn_closing"], {"grid_px": str(GB.grid_px)}))


def test_reflect_turn_asks_only_for_thought_and_notebook(tmp_path):
    f = Fake()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(reflect=True), True)
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(), False)
    assert set(f.schemas[0]["properties"]) == {"thought", "notebook"}
    assert "presses" in f.schemas[1]["properties"]


def test_reflect_turn_never_hands_over_presses_even_if_the_reply_has_them(tmp_path):
    reply = '{"thought": "t", "presses": [{"buttons": ["A"]}]}'  # a server ignoring the review schema
    review, plain = [], []
    SlowBrain(StreamFake(reply), Settings(data_dir=tmp_path)).take_turn(
        inp(reflect=True, on_presses=lambda p, t: review.append(p)), False)
    SlowBrain(StreamFake(reply), Settings(data_dir=tmp_path)).take_turn(
        inp(reflect=False, on_presses=lambda p, t: plain.append(p)), False)
    assert review == [] and len(plain) == 1


class SystemFake(Fake):
    def __init__(self):
        super().__init__()
        self.systems, self.users = [], []

    def complete_json(self, system, user, img, schema, **kw):
        self.systems.append(system)
        self.users.append("\n\n".join(user) if isinstance(user, list) else user)
        return super().complete_json(system, user, img, schema, **kw)


def test_reflect_sentence_follows_the_switch(tmp_path):
    f = SystemFake()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=tmp_path), False)
    assert "review turn" not in f.systems[-1]
    run_settings.save(tmp_path, "reflect", True)
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=tmp_path), False)
    assert "review turn" in f.systems[-1]


def _walk_objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object" and isinstance(node.get("properties"), dict):
            yield node
        for v in node.values():
            yield from _walk_objects(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk_objects(v)


def test_strict_schema_lists_every_property_as_required():
    s = schema(GB.buttons, strict=True)
    objects = list(_walk_objects(s))
    assert len(objects) > 5
    for d in objects:
        assert list(d["required"]) == list(d["properties"]) and d["additionalProperties"] is False
    assert list(s["required"])[:3] == ["thought", "expect", "presses"]
    assert s["properties"]["thought"]["type"] == "string"
    assert s["properties"]["expect"]["type"] == "string"
    assert s["properties"]["notebook"]["type"] == ["array", "null"]
    first = s["properties"]["presses"]["items"]["anyOf"][0]
    assert list(first["required"]) == ["buttons", "hold", "wait", "repeat"]
    assert first["properties"]["hold"]["type"] == ["integer", "null"]


def test_strict_review_schema_lists_every_property_as_required_and_has_no_presses():
    from pimlo.slow_brain import reflect_schema
    s = reflect_schema(GB.buttons, strict=True)
    assert list(s["properties"]) == ["thought", "notebook"]
    for d in _walk_objects(s):
        assert list(d["required"]) == list(d["properties"]) and d["additionalProperties"] is False


def test_strict_schema_keeps_reply_required_on_operator_turns():
    assert schema(GB.buttons, strict=True, reply=True)["properties"]["reply"]["type"] == "string"
    assert schema(GB.buttons, strict=True)["properties"]["reply"]["type"] == ["string", "null"]


def test_local_schema_has_no_nulls():
    assert '"null"' not in json.dumps(schema(GB.buttons))
    assert schema(GB.buttons) == schema(GB.buttons, strict=False)


def test_strict_fast_options_list_each_button():
    s = schema(GB.buttons, strict=True)
    branches = s["properties"]["notebook"]["items"]["anyOf"]
    fast = next(b for b in branches if b["properties"]["op"]["enum"] == ["fast"])
    assert list(fast["properties"]["options"]["properties"]) == list(GB.buttons)
    assert fast["properties"]["options"]["required"] == list(GB.buttons)


def test_strict_optional_enum_accepts_null():
    s = _strict({"type": "object", "properties": {"a": {"type": "string", "enum": ["x", "y"]},
                                                   "b": {"type": "string", "enum": ["x"]}},
                 "required": ["b"]})
    assert s["properties"]["a"] == {"type": ["string", "null"], "enum": ["x", "y", None]}
    assert s["properties"]["b"] == {"type": "string", "enum": ["x"]}  # a required enum stays as it was
    assert s["required"] == ["b", "a"]


def test_terra_profile_gets_strict_schema(tmp_path):
    f = Fake()
    SlowBrain(f, Settings(data_dir=tmp_path, slow_model="openai/gpt-6.1-terra")).take_turn(inp(), False)
    assert f.schemas[0] == schema(GB.buttons, strict=True)


def test_nulls_parse_as_absent():
    nb = Notebook(platform=GB)
    with_nulls = {"thought": "t", "presses": [{"buttons": ["A"], "hold": None, "wait": None, "repeat": None}],
                  "expect": None, "notebook": [{"op": "add", "kind": "lesson", "text": "A opens the menu",
                                                "evidence": None}], "read": None, "reply": None}
    without = {"thought": "t", "presses": [{"buttons": ["A"]}],
               "notebook": [{"op": "add", "kind": "lesson", "text": "A opens the menu"}]}
    a, b = parse(with_nulls, nb, GB), parse(without, nb, GB)
    assert a.presses == b.presses and a.ops == b.ops and a.reads == b.reads
    assert a.problems == b.problems == [] and a.expect == b.expect and a.reply == b.reply


def test_press_watcher_reads_null_fields():
    got = []
    w = _PressWatcher(Notebook(platform=GB), GB, lambda p, t: got.append(p))
    w.feed('{"thought": "t", "presses": [{"buttons": ["A"], "hold": null, "wait": null, "repeat": null}]')
    assert len(got) == 1 and len(got[0]) == 1


def test_strict_profile_gets_strict_schema(tmp_path, monkeypatch):
    f = Fake()
    b = SlowBrain(f, Settings(data_dir=tmp_path))
    monkeypatch.setattr("pimlo.slow_brain.strict_schema", lambda m: True)
    b.take_turn(inp(), False)
    assert '"null"' in json.dumps(f.schemas[0])
    monkeypatch.setattr("pimlo.slow_brain.strict_schema", lambda m: False)
    b.take_turn(inp(), False)
    assert f.schemas[-1] == schema(GB.buttons)


class TrailingFake:
    model = "?"

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        return PlanResult({"thought": "x", "presses": []}, None, 1.0, 1, 1, None, trailing_text=True)


def test_trailing_text_is_reported_next_turn(tmp_path):
    assert TRAILING_TEXT_PROBLEM in SlowBrain(TrailingFake(), Settings(data_dir=tmp_path)).take_turn(inp(), False).problems
    assert TRAILING_TEXT_PROBLEM not in SlowBrain(Fake(), Settings(data_dir=tmp_path)).take_turn(inp(), False).problems


def _walk(s):
    """Every dict inside a schema, depth first."""
    if isinstance(s, dict):
        yield s
        for v in s.values():
            yield from _walk(v)
    elif isinstance(s, list):
        for v in s:
            yield from _walk(v)


def test_default_schemas_are_byte_identical():
    # captured before compact_schema existed; a default-schema change must be deliberate
    got = [hashlib.sha256(json.dumps(s).encode()).hexdigest()
           for s in (schema(GB.buttons), schema(GB.buttons, strict=True, reply=True), reflect_schema(GB.buttons))]
    assert got == ["a8453a985a98e8c8ce5383fd954e808ac8f3fb3538f6758621d2d97d3e85e574",
                   "d657edc7eaa768297c534c659e434463610a0eaf4ff7ae1eaee0f53765ebf1be",
                   "932729c9393e406e165b47aae31b4e3dceea884d2067f41dab40d3fbbed4a3d1"]


def test_compact_notebook_op_has_no_anyof_of_ops():
    default_ops = [b["properties"]["op"]["enum"][0]
                   for b in schema(GB.buttons)["properties"]["notebook"]["items"]["anyOf"]]
    assert len(default_ops) == 10
    for s in (schema(GB.buttons, compact=True), reflect_schema(GB.buttons, compact=True)):
        item = s["properties"]["notebook"]["items"]
        assert item["type"] == "object" and item["required"] == ["op"] and item["additionalProperties"] is False
        assert item["properties"]["op"]["enum"] == default_ops
        assert list(item["properties"])[1:] == list(_COMPACT_ORDER)
    strict = schema(GB.buttons, strict=True, compact=True)
    assert strict["properties"]["notebook"]["items"]["properties"]["op"]["enum"] == default_ops
    for s in (schema(GB.buttons, compact=True), reflect_schema(GB.buttons, compact=True), strict):
        assert all(len(d["anyOf"]) <= 3 for d in _walk(s) if "anyOf" in d)


def _in_compact_order(op: dict) -> dict:
    order = list(schema(GB.buttons, compact=True)["properties"]["notebook"]["items"]["properties"])
    out, last = {}, -1
    for k, v in op.items():
        if k in order and order.index(k) > last:
            out[k], last = v, order.index(k)
    return json.loads(json.dumps(out))


def test_every_notebook_op_survives_the_compact_order():
    nb = Notebook(platform=GB)
    for i, op in enumerate(_ALL_OPS):
        assert _in_compact_order(op) == op, op  # nothing lost to the key order
        assert nb.apply([_in_compact_order(op)], float(i)) == [], op
    assert nb.goal == "leave the room" and "walk" in nb.routines and nb.named == {"x": 0xC0F3}
    assert set(nb.entries) == {"p1"} and nb.entries["p1"].text == "CANCEL is at bottom; press UP to go up."


_TYPES = {"string": str, "array": list, "object": dict, "null": type(None)}


def _is_type(value, t):
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, _TYPES[t])


def _errors(value, s, path="$"):
    """Problems with value under a schema: the subset the reply schemas use (no jsonschema package here)."""
    if "anyOf" in s and not any(not _errors(value, b, path) for b in s["anyOf"]):
        return [f"{path}: matches no anyOf branch"]
    types = s["type"] if isinstance(s.get("type"), list) else [s.get("type")]
    if "type" in s and not any(_is_type(value, t) for t in types):
        return [f"{path}: expected {s['type']}"]
    errs = []
    if "enum" in s and value not in s["enum"]:
        errs.append(f"{path}: {value!r} not in enum")
    if isinstance(value, dict):
        props = s.get("properties", {})
        errs += [f"{path}: missing {k}" for k in s.get("required", []) if k not in value]
        for k, v in value.items():
            if k in props:
                errs += _errors(v, props[k], f"{path}.{k}")
            elif s.get("additionalProperties") is False:
                errs.append(f"{path}: unknown key {k}")
            elif isinstance(s.get("additionalProperties"), dict):
                errs += _errors(v, s["additionalProperties"], f"{path}.{k}")
    if isinstance(value, list):
        if len(value) > s.get("maxItems", len(value)):
            errs.append(f"{path}: more than {s['maxItems']} items")
        for i, v in enumerate(value):
            errs += _errors(v, s.get("items", {}), f"{path}[{i}]")
    return errs


def test_variants_validate_the_same_replies():
    replies = [
        {"thought": "t", "expect": "", "presses": []},
        {"thought": "t", "expect": "", "presses": [{"buttons": ["A", "B"], "hold": 8, "wait": 0, "repeat": 2}]},
        {"thought": "t", "expect": "", "presses": [{"wait": 30}]},
        {"thought": "t", "expect": "", "presses": [{"routine": "walk"}]},
        {"thought": "t", "expect": "", "presses": [], "notebook": _ALL_OPS},
        {"thought": "t", "presses": [], "expect": "a door", "read": [{"start": "C000", "length": 4}]},
        {"thought": "t", "expect": "", "presses": [], "reply": "hello"},
    ]
    for reply in replies:
        for s in (schema(GB.buttons), schema(GB.buttons, compact=True)):
            assert _errors(reply, s) == [], reply
    sd = parse(json.loads(json.dumps(replies[4])), Notebook(platform=GB), GB)
    assert sd.ops == _ALL_OPS and sd.problems == []  # the shared parser reads every op of a valid reply
    bad = {"thought": "t", "expect": "", "presses": [], "notebook": [{"op": "goal", "text": "x", "colour": "red"}]}
    assert _errors(bad, schema(GB.buttons)) and _errors(bad, schema(GB.buttons, compact=True))


def test_compact_profile_gets_compact_schema(tmp_path, monkeypatch):
    f = Fake()
    b = SlowBrain(f, Settings(data_dir=tmp_path))
    monkeypatch.setattr("pimlo.slow_brain.compact_schema", lambda m: True)
    b.take_turn(inp(), False)
    items = f.schemas[0]["properties"]["notebook"]["items"]
    assert "anyOf" not in items and items["type"] == "object"
    monkeypatch.setattr("pimlo.slow_brain.compact_schema", lambda m: False)
    b.take_turn(inp(), False)
    assert f.schemas[-1] == schema(GB.buttons)


class PressesFake(Fake):
    """Replies with `n` presses, recording each call's schema and system text."""

    def __init__(self, n):
        super().__init__()
        self.n, self.systems, self.users = n, [], []

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        self.systems.append(system)
        self.users.append("\n\n".join(user) if isinstance(user, list) else user)
        super().complete_json(system, user, img, schema, reasoning, on_partial, max_tokens)
        return PlanResult({"thought": "x", "presses": [{"buttons": ["A"], "hold": 4}] * self.n}, None, 1.5, 7, 9, None)


def _press_cap_dir(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    run_settings.save(run_dir, "press_cap", True)
    return run_dir


def test_press_cap_off_keeps_twelve_and_todays_text(tmp_path):
    f = PressesFake(0)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=run_dir), False)
    assert f.schemas[-1]["properties"]["presses"]["maxItems"] == 12
    assert "Choose up to 12 button presses" in f.users[-1]
    assert "Send up to 12 presses per turn in" in f.systems[-1]
    assert "(this run's limit)" not in f.systems[-1]


def test_press_cap_on_limits_schema_text_and_reply(tmp_path):
    f = PressesFake(5)
    run_dir = _press_cap_dir(tmp_path)
    handed = []
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=run_dir, on_presses=lambda p, t: handed.append(p)), False)
    assert f.schemas[-1]["properties"]["presses"]["maxItems"] == 3
    assert "Choose up to 3 button presses" in f.users[-1] and "Choose up to 12" not in f.users[-1]
    assert "Send up to 3 presses per turn (this run's limit)" in f.systems[-1]
    assert "Send up to 12" not in f.systems[-1]


def test_press_cap_cuts_reply_to_three_with_problem_line(tmp_path):
    press = {"buttons": ["A"], "hold": 4}
    d = parse({"presses": [press] * 5}, Notebook(platform=GB), GB, 3)
    assert len(d.presses) == 3 and "too many presses; only the first 3 were used" in d.problems
    run_dir = _press_cap_dir(tmp_path)
    d = SlowBrain(PressesFake(5), Settings(data_dir=tmp_path)).take_turn(inp(run_dir=run_dir), False)
    assert len(d.presses) == 3 and "too many presses; only the first 3 were used" in d.problems


def test_press_cap_watcher_hands_over_at_most_three(tmp_path):
    handed = []
    reply = json.dumps({"thought": "go", "presses": [{"buttons": ["UP"], "hold": 4}] * 5, "expect": "x", "notebook": []})
    run_dir = _press_cap_dir(tmp_path)
    SlowBrain(StreamFake(reply), Settings(data_dir=tmp_path)).take_turn(
        inp(run_dir=run_dir, on_presses=lambda p, t: handed.append(p)), False)
    assert len(handed) == 1 and len(handed[0]) == 3
    watcher = _PressWatcher(Notebook(platform=GB), GB, lambda p, t: None, 3)
    watcher.feed(reply)
    assert len(watcher.presses) == 3


def test_schema_max_presses_sets_limit_and_default_is_twelve():
    assert schema(GB.buttons, max_presses=3)["properties"]["presses"]["maxItems"] == 3
    assert schema(GB.buttons)["properties"]["presses"]["maxItems"] == 12


def test_thinking_escalated_thinks_only_on_escalated_turns(tmp_path):
    from pimlo.slow_brain import THINKING_MAX_TOKENS
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    run_settings.save(run_dir, "thinking_escalated", True)
    f = Fake()
    b = SlowBrain(f, Settings(data_dir=tmp_path))
    b.take_turn(inp(run_dir=run_dir), True)
    b.take_turn(inp(run_dir=run_dir), False)
    assert [c[1] for c in f.calls] == ["on", "off"]
    assert f.max_tokens_seen == [THINKING_MAX_TOKENS, MAX_REPLY_TOKENS]


def test_thinking_escalated_does_not_think_on_a_review_turn(tmp_path):
    from pimlo.slow_brain import THINKING_MAX_TOKENS
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    run_settings.save(run_dir, "thinking_escalated", True)
    f = Fake()
    b = SlowBrain(f, Settings(data_dir=tmp_path))
    b.take_turn(inp(run_dir=run_dir, reflect=True), True)
    b.take_turn(inp(run_dir=run_dir), True)
    assert [c[1] for c in f.calls] == ["off", "on"]
    assert f.max_tokens_seen == [MAX_REPLY_TOKENS, THINKING_MAX_TOKENS]


def test_thinking_on_makes_every_turn_think(tmp_path):
    from pimlo.slow_brain import THINKING_MAX_TOKENS
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    run_settings.save(run_dir, "thinking", True)
    f = Fake()
    SlowBrain(f, Settings(data_dir=tmp_path)).take_turn(inp(run_dir=run_dir), False)
    assert f.calls[0][1] == "on" and f.max_tokens_seen == [THINKING_MAX_TOKENS]


def _pressed_turn(**kw):
    from pimlo.slow_brain import Turn
    return Turn("t", ["RIGHT", "A", "B"], "e", True, [], **kw)


PRESS_LOCATIONS_TURN = ((True, ((5, 3, 5, 3),), False), (True, (), True), (False, (), False))


def _sections_text(turn, **kw):
    return "\n\n".join(build_sections(turn, **kw))


def test_press_locations_names_cells_per_press_when_on():
    t = _pressed_turn(press_regions=PRESS_LOCATIONS_TURN)
    text = _sections_text(inp(recent_turns=[t]), press_locations=True)
    assert "- pressed: RIGHT (changed column 5, row 3), A (changed most of the screen), B (no change) |" in text
    assert "- pressed: RIGHT, A, B |" in _sections_text(inp(recent_turns=[t]))


def test_press_locations_length_mismatch_renders_plain_list():
    t = _pressed_turn(press_regions=PRESS_LOCATIONS_TURN[:2])
    assert "- pressed: RIGHT, A, B |" in _sections_text(inp(recent_turns=[t]), press_locations=True)


def test_press_locations_takes_precedence_over_press_outcomes():
    t = _pressed_turn(press_regions=PRESS_LOCATIONS_TURN, press_outcomes=(False, False, False))
    text = _sections_text(inp(recent_turns=[t]), press_locations=True, press_outcomes=True)
    assert "- pressed: RIGHT (changed column 5, row 3), A (changed most of the screen), B (no change) |" in text


def test_press_locations_sentence_only_when_on(tmp_path):
    from pimlo.brief import _PRESS_LOCATIONS_SENTENCE
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    f = SystemFake()
    b = SlowBrain(f, Settings(data_dir=tmp_path))
    b.take_turn(inp(run_dir=run_dir), False)
    assert _PRESS_LOCATIONS_SENTENCE not in f.systems[-1]
    run_settings.save(run_dir, "press_locations", True)
    b.take_turn(inp(run_dir=run_dir), False)
    assert _PRESS_LOCATIONS_SENTENCE in f.systems[-1]


FIXED_LINE = ("After your last 4 turns in which the picture scrolled, the grid cells at column 4, row 3 stayed in place "
              "while the rest of the picture moved.")


def test_fixed_region_line_follows_movement_line_only_when_on():
    turn = inp(motion=_motion(), fixed_region=(4, ((4, 3, 4, 3),)))
    text = "\n\n".join(build_sections(turn, movement_summary=True, fixed_region=True))
    parts = text.split("\n\n")
    i = next(i for i, p in enumerate(parts) if p.startswith("Your view moved"))
    assert parts[i + 1] == FIXED_LINE
    assert FIXED_LINE not in "\n\n".join(build_sections(turn, movement_summary=True))
    assert FIXED_LINE not in "\n\n".join(build_sections(inp(motion=_motion(), fixed_region=None), fixed_region=True))


def test_fixed_region_sentence_only_when_on(tmp_path):
    from pimlo.brief import _FIXED_REGION_SENTENCE
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    f = SystemFake()
    b = SlowBrain(f, Settings(data_dir=tmp_path))
    turn = inp(run_dir=run_dir, fixed_region=(4, ((4, 3, 4, 3),)))
    b.take_turn(turn, False)
    assert _FIXED_REGION_SENTENCE not in f.systems[-1] and FIXED_LINE not in f.users[-1]
    run_settings.save(run_dir, "fixed_region", True)
    b.take_turn(turn, False)
    assert _FIXED_REGION_SENTENCE in f.systems[-1] and FIXED_LINE in f.users[-1]


# run setting screen_now

def _now_text(**kw):
    nb = Notebook(platform=GB)
    nb.apply([{"op": "goal", "text": "g"}], 1.0)
    return "\n\n".join(build_sections(inp(notebook=nb, **kw.pop("inp", {})), **kw))


def test_screen_now_schema_off_is_byte_identical_in_every_form():
    for strict in (False, True):
        for compact in (False, True):
            for reply in (False, True):
                base = schema(GB.buttons, strict=strict, reply=reply, compact=compact)
                assert schema(GB.buttons, strict=strict, reply=reply, compact=compact, now=False) == base
                assert "now" not in base["properties"] and "now" not in base["required"]


def test_screen_now_schema_on_adds_one_required_field_after_expect_in_every_form():
    for strict in (False, True):
        for compact in (False, True):
            for reply in (False, True):
                on = schema(GB.buttons, strict=strict, reply=reply, compact=compact, now=True)
                assert on["properties"]["now"] == {"type": "string"}
                assert on["required"].count("now") == 1
                if not strict:  # _strict sets its own property order; the plain form keeps insertion order
                    names = list(on["properties"])
                    assert names.index("now") == names.index("expect") + 1
                # nothing else changes: removing the field gives the switched-off schema
                del on["properties"]["now"]
                on["required"].remove("now")
                assert on == schema(GB.buttons, strict=strict, reply=reply, compact=compact)


def test_screen_now_build_sections_line_sits_before_notebook_paragraph():
    from pimlo.brief import _NOW_SENTENCE
    line = "Your read of the previous screen, before your last presses: name shows ab"
    text = _now_text(inp={"previous_now": "name shows ab"}, screen_now=True)
    assert line + "\n\nYour notebook:" in text
    assert text.index(line) < text.index("Your notebook:")
    assert _NOW_SENTENCE not in text  # the sentence is in the system prompt, not the turn prompt


def test_screen_now_line_only_when_on_and_set():
    line = "Your read of the previous screen, before your last presses:"
    assert line in _now_text(inp={"previous_now": "name shows ab"}, screen_now=True)
    assert line not in _now_text(inp={"previous_now": ""}, screen_now=True)
    assert line not in _now_text(inp={"previous_now": "name shows ab"}, screen_now=False)
    assert line not in _now_text(inp={"previous_now": "name shows ab"})  # default off


def test_screen_now_parse_keeps_field_when_on_and_reports_it_when_off():
    data = {"thought": "t", "presses": [], "expect": "e", "now": "  a  box\n at top "}
    d = parse(data, Notebook(platform=GB), GB, now=True)
    assert d.now == "a box at top" and d.problems == []
    assert parse({"thought": "t", "presses": [], "now": 5}, Notebook(platform=GB), GB, now=True).now == ""
    off = parse(data, Notebook(platform=GB), GB)
    assert off.now == ""
    assert off.problems == ["unknown field 'now' ignored; use: thought, presses, expect, notebook, read, reply"]


def test_screen_now_take_turn_sends_switch_text_and_schema_only_when_on(tmp_path):
    from pimlo.brief import _NOW_REPLY, _NOW_SENTENCE

    class Recorder(Fake):
        def __init__(self):
            super().__init__()
            self.systems, self.user_texts = [], []

        def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
            self.systems.append(system)
            self.user_texts.append("\n\n".join(user) if isinstance(user, list) else user)
            return super().complete_json(system, user, img, schema, reasoning, on_partial, max_tokens)

    rec = Recorder()
    turn = inp(run_dir=tmp_path, previous_now="name shows ab")
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(turn, False)
    assert _NOW_SENTENCE not in rec.systems[-1] and _NOW_REPLY not in rec.systems[-1]
    assert "now" not in rec.schemas[-1]["properties"]
    assert "Your read of the previous screen" not in rec.user_texts[-1]
    run_settings.save(tmp_path, "screen_now", True)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(turn, False)
    assert _NOW_SENTENCE in rec.systems[-1] and _NOW_REPLY in rec.systems[-1]
    assert "now" in rec.schemas[-1]["properties"] and "now" in rec.schemas[-1]["required"]
    assert "Your read of the previous screen, before your last presses: name shows ab" in rec.user_texts[-1]


def test_screen_now_key_is_exact_only_and_near_misses_still_repair_to_notebook():
    goal = {"op": "goal", "text": "g"}
    nb = Notebook(platform=GB)
    off = parse({"thought": "t", "presses": [], "note": [goal]}, nb, GB)
    on = parse({"thought": "t", "presses": [], "expect": "e", "now": "x", "note": [goal]}, nb, GB, now=True)
    assert "field 'note' read as 'notebook'" in off.problems
    assert "field 'note' read as 'notebook'" in on.problems  # not dropped as a near miss of "now"
    assert on.ops == [goal] and on.now == "x"
    not_key = parse({"thought": "t", "presses": [], "not": "x"}, nb, GB, now=True)
    assert not_key.now == ""
    assert not_key.problems == ["unknown field 'not' ignored; use: thought, presses, expect, notebook, read, reply, now"]


def test_screen_now_review_turn_stores_no_now(tmp_path):
    from pimlo.slow_brain import SlowBrain as _SB

    class ReplyFake(Fake):
        def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
            return PlanResult({"thought": "x", "presses": [], "now": "a box"}, None, 1.5, 7, 9, None)

    run_settings.save(tmp_path, "screen_now", True)
    d = _SB(ReplyFake(), Settings(data_dir=tmp_path)).take_turn(inp(run_dir=tmp_path, reflect=True), False)
    assert d.now == ""
    d = _SB(ReplyFake(), Settings(data_dir=tmp_path)).take_turn(inp(run_dir=tmp_path), False)
    assert d.now == "a box"


def test_screen_now_required_puts_now_right_after_expect_in_every_form():
    for strict in (False, True):
        for reply in (False, True):
            req = schema(GB.buttons, strict=strict, reply=reply, now=True)["required"]
            assert req.index("now") == req.index("expect") + 1, (strict, reply, req)
            assert req.count("now") == 1


def test_screen_now_text_is_clipped_to_the_cap():
    from pimlo.slow_brain import NOW_MAX_CHARS
    d = parse({"thought": "t", "presses": [], "now": "word " * 200}, Notebook(platform=GB), GB, now=True)
    assert d.now == " ".join(["word"] * 200)[:NOW_MAX_CHARS]  # collapsed first, then clipped
    assert len(d.now) == NOW_MAX_CHARS

