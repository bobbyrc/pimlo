import json
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pimlo import prompts
from pimlo.brief import (player_brief, without_before_after, without_button_labels_note, without_fixed_region, without_game_facts,
                         without_movement_summary, without_press_locations, without_press_outcomes, without_reflect, without_screen_now, without_show_removed)
from pimlo.config import Settings
from pimlo.notebook import Notebook, readable
from pimlo.platform import Platform
from pimlo.planner_client import PlanResult
from pimlo import run_settings
from pimlo.slow_brain import TurnInput, SlowBrain, Turn, build_prompt, build_sections

GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144,
              ((0xC000, 0x2000), (0xFF80, 0x7F)))

GOLDEN = Path(__file__).parent / "data" / "prompt_golden.json"
IDS = [
    "player_brief", "turn_operator_latest", "turn_operator_new", "turn_operator_history", "turn_now", "turn_notebook", "turn_removed",
    "turn_recent", "turn_line", "turn_presses", "turn_actions", "turn_screen_changed", "turn_screen_seen",
    "turn_screen_new", "turn_game_facts", "turn_fact_location", "turn_fact_player_marker", "turn_fact_entities",
    "turn_fact_counter", "turn_fact_dwell", "turn_motion", "turn_motion_cut", "turn_motion_goal", "turn_motion_since_cut",
    "turn_fixed_region", "turn_affordances", "turn_stuck", "turn_stuck_repeat", "turn_stuck_unchanged", "turn_stuck_goal", "turn_stuck_generic",
    "turn_goal_stale", "turn_memory",
    "turn_reads", "turn_problems", "turn_closing", "turn_closing_pair", "turn_reflect",
]
GAME_WORDS = re.compile(r"pok[eé]mon|game ?boy|nintendo|pallet|\boak\b|\bgym|badge|trainer", re.I)


def _rich_inputs() -> dict[str, TurnInput]:
    notebook = Notebook(platform=GB)
    notebook.apply([{"op": "goal", "text": "find the exit"},
                    {"op": "add", "kind": "belief", "text": "walls block", "evidence": "tried twice"},
                    {"op": "add", "kind": "lesson", "text": "A opens things"}], 1.0)
    notebook.apply([{"op": "add", "kind": "place", "text": "start room"}], 1.0)

    def obs():
        return SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={0xC000: 1, 0xC001: 5})

    turns = [Turn("t1", ["A"], "door opens", True, ["add lesson: x"]), Turn("t2", [], "", None, [])]
    common = dict(platform=GB, obs=obs(), previous_memory={0xC000: 0, 0xC001: 5}, recent_memory=[], notebook=notebook,
                  actions=["a1", "a2"], read_results="C000: 01", feedback=["bad thing"], recent_turns=turns)
    latest = TurnInput(**common, screen_changed=True, stuck=True,
                       operator_new=[], operator_latest="stay here",
                       operator_history=[("operator", "old msg"), ("pimlo", "ok"), ("operator", "stay here")])
    new = TurnInput(**common, screen_changed=False, stuck=False,
                    operator_new=["go left", "  now  up "], operator_latest="",
                    operator_history=[("operator", "old msg"), ("pimlo", "ok"), ("operator", "stay here")])
    return {"latest": latest, "new": new}


def _inp(**kw) -> TurnInput:
    obs = SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={0xC000: 1})
    d = dict(platform=GB, obs=obs, previous_memory=None, recent_memory=[], notebook=Notebook(platform=GB), actions=[],
             screen_changed=True, stuck=False, read_results="", feedback=[])
    d.update(kw)
    return TurnInput(**d)


class Recorder:
    model = "?"

    def __init__(self):
        self.calls = []

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        user = "\n\n".join(user) if isinstance(user, list) else user
        self.calls.append((self.model, system, user))
        return PlanResult({"thought": "x", "presses": []}, None, 1.5, 7, 9, None)


def test_prompts_match_golden():
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert without_screen_now(without_reflect(without_before_after(without_press_outcomes(without_press_locations(without_fixed_region(without_show_removed(without_game_facts(without_button_labels_note(without_movement_summary(player_brief(GB))))))))))) == golden["system"]  # the default turn sends this
    for name, inp in _rich_inputs().items():
        assert build_prompt(inp)[0] == golden["user"][name], name


def _sections_text(inp, **kw) -> str:
    return "\n\n".join(build_sections(inp, **kw))


def test_press_outcomes_mark_each_press_when_on():
    inp = _inp(recent_turns=[Turn("t", ["C", "Y", "START"], "e", True, [], press_outcomes=(True, False, True))])
    assert "- pressed: C (changed), Y (no change), START (changed) |" in _sections_text(inp, press_outcomes=True)


def test_press_outcomes_off_leaves_the_line_unchanged():
    known = _inp(recent_turns=[Turn("t", ["C", "Y", "START"], "e", True, [], press_outcomes=(True, False, True))])
    unknown = _inp(recent_turns=[Turn("t", ["C", "Y", "START"], "e", True, [], press_outcomes=None)])
    off = _sections_text(known, press_outcomes=False)
    assert off == _sections_text(unknown, press_outcomes=True)
    assert off == _sections_text(known)
    assert "- pressed: C, Y, START |" in off


def test_press_outcomes_length_mismatch_is_shown_unmarked():
    inp = _inp(recent_turns=[Turn("t", ["C", "Y", "START"], "e", True, [], press_outcomes=(True,))])
    assert "- pressed: C, Y, START |" in _sections_text(inp, press_outcomes=True)


def test_press_outcomes_with_repeat_note():
    inp = _inp(recent_turns=[Turn("t", ["RIGHT x8"], "e", True, [], repeats=("RIGHT x8 ran 3 of 8: x",),
                                  press_outcomes=(True,))])
    assert "- pressed: RIGHT x8 (changed) (RIGHT x8 ran 3 of 8: x) |" in _sections_text(inp, press_outcomes=True)


def test_press_outcomes_brief_sentence_only_when_on(tmp_path):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    sentence = 'each press is marked "(changed)" or "(no change)"'
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(_inp(run_dir=run_dir), False)
    assert sentence not in rec.calls[-1][1]
    assert rec.calls[-1][1] == golden["system"]
    run_settings.save(run_dir, "press_outcomes", True)
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(_inp(run_dir=run_dir), False)
    assert sentence in rec.calls[-1][1]


def test_turn_without_overrides_sends_golden_system_and_user(tmp_path):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    for name, inp in _rich_inputs().items():
        rec = Recorder()
        SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(inp, False)
        assert rec.calls == [(Settings.slow_model, golden["system"], golden["user"][name])], name


def test_defaults_keys_and_placeholders():
    d = prompts.defaults()
    assert list(d) == IDS
    for spec in prompts.REGISTRY:
        for p in spec.placeholders:
            assert "{" + p + "}" in spec.default, (spec.id, p)


def test_override_round_trip_and_file_location(tmp_path):
    prompts.set_prompt(tmp_path, "turn_closing", "CLOSE NOW {x} {grid_px}")
    assert (tmp_path / "prompts" / "turn_closing.txt").read_text(encoding="utf-8") == "CLOSE NOW {x} {grid_px}"
    assert prompts.get_text(tmp_path, "turn_closing") == "CLOSE NOW {x} {grid_px}"
    (p,) = [p for p in prompts.list_prompts(tmp_path) if p.id == "turn_closing"]
    assert p.overridden is True and p.text == "CLOSE NOW {x} {grid_px}" and p.default == prompts.defaults()["turn_closing"]
    assert not list((tmp_path / "prompts").glob("*.tmp"))


def test_reset_removes_override_and_second_reset_is_noop(tmp_path):
    prompts.set_prompt(tmp_path, "turn_stuck", "calm down {x} {why}")
    prompts.reset_prompt(tmp_path, "turn_stuck")
    assert not (tmp_path / "prompts" / "turn_stuck.txt").exists()
    prompts.reset_prompt(tmp_path, "turn_stuck")
    assert prompts.get_text(tmp_path, "turn_stuck") == prompts.defaults()["turn_stuck"]


def test_set_prompt_rejects_bad_input_without_writing(tmp_path):
    with pytest.raises(ValueError, match="unknown prompt"):
        prompts.set_prompt(tmp_path, "nope", "x")
    with pytest.raises(ValueError, match="prompt text is empty"):
        prompts.set_prompt(tmp_path, "turn_stuck", "   \n")
    with pytest.raises(ValueError, match=r"missing placeholders: \{buttons\}, \{fps\}, \{memory\}"):
        prompts.set_prompt(tmp_path, "player_brief", "no placeholders here")
    assert not (tmp_path / "prompts").exists()


def test_unknown_id_is_rejected_everywhere(tmp_path):
    with pytest.raises(ValueError, match="unknown prompt 'nope'"):
        prompts.get_text(tmp_path, "nope")
    with pytest.raises(ValueError, match="unknown prompt 'nope'"):
        prompts.reset_prompt(tmp_path, "nope")


def test_fill_touches_only_given_names_and_is_single_pass():
    text = '{"a": {x}} {name+1} {buttons} {fps}'
    assert prompts.fill(text, {"buttons": "A"}) == '{"a": {x}} {name+1} A {fps}'
    assert prompts.fill("{buttons}", {"buttons": "{fps}", "fps": "60"}) == "{fps}"
    assert prompts.fill("{x}", {}) == "{x}"


def test_each_default_is_game_agnostic():
    for text in prompts.defaults().values():
        assert not GAME_WORDS.search(text), text[:80]


def test_hot_reload_applies_on_next_turn(tmp_path):
    rec = Recorder()
    brain = SlowBrain(rec, Settings(data_dir=tmp_path))
    brain.take_turn(_inp(), False)
    prompts.set_prompt(tmp_path, "turn_closing", "CLOSE NOW {grid_px}")
    brain.take_turn(_inp(), False)
    first, second = rec.calls[0][2], rec.calls[1][2]
    assert not first.endswith("CLOSE NOW 16") and second.endswith(f"CLOSE NOW {GB.grid_px}")


def test_player_brief_override_changes_next_system(tmp_path):
    rec = Recorder()
    brain = SlowBrain(rec, Settings(data_dir=tmp_path))
    # an override must keep every placeholder the registry requires
    prompts.set_prompt(tmp_path, "player_brief", "B {buttons} F {fps} M {memory} G {grid_px} T {tap} H {max_hold} "
                       "W {max_wait} S {settle_frames} R {repeat_settle} D {hex_digits} X {hex_address} E {example_button}")
    brain.take_turn(_inp(), False)
    expected = (f"B {', '.join(GB.buttons)} F {round(GB.fps)} M {readable(GB.regions, 4)} G {GB.grid_px} T {GB.tap} "
                f"H {GB.max_hold} W {GB.max_wait} S {GB.settle_frames} R {GB.repeat_settle} D 4 X XXXX E A")
    assert rec.calls[0][1] == expected


def test_broken_overrides_fall_back_and_are_reported(tmp_path):
    d = tmp_path / "prompts"
    d.mkdir()
    (d / "turn_stuck.txt").write_bytes(b"\xff\xfe")
    (d / "player_brief.txt").write_text("B {buttons} only", encoding="utf-8")
    rec = Recorder()
    decision = SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(_inp(stuck=True), False)
    assert rec.calls[0][1] == without_screen_now(without_reflect(without_before_after(without_press_outcomes(without_press_locations(without_fixed_region(without_show_removed(without_game_facts(without_button_labels_note(
        without_movement_summary(player_brief(GB, prompts.defaults()["player_brief"])))))))))))  # switch off by default
    assert "You are flagged as stuck:" in rec.calls[0][2]
    notes = " ".join(decision.problems)
    assert "turn_stuck" in notes and "player_brief" in notes
    listed = {p.id: p for p in prompts.list_prompts(tmp_path)}
    for pid in ("turn_stuck", "player_brief"):
        assert listed[pid].overridden is True and listed[pid].text == prompts.defaults()[pid]
        assert listed[pid].error


@pytest.mark.parametrize("pid, content, cause", [
    ("turn_stuck", b"\xff\xfe", "unreadable"),
    ("player_brief", b"B {buttons} only", "missing placeholders"),
])
def test_broken_override_is_listed_with_error_and_default_text(tmp_path, pid, content, cause):
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / f"{pid}.txt").write_bytes(content)
    (p,) = [p for p in prompts.list_prompts(tmp_path) if p.id == pid]
    assert p.overridden is True and p.text == p.default == prompts.defaults()[pid]
    assert cause in p.error
    texts, problems = prompts.effective_texts(tmp_path)
    assert texts[pid] == prompts.defaults()[pid] and any(pid in m for m in problems)


def test_unreadable_override_is_listed_with_error(tmp_path):
    (tmp_path / "prompts" / "turn_stuck.txt").mkdir(parents=True)  # a directory: read_bytes raises OSError
    (p,) = [p for p in prompts.list_prompts(tmp_path) if p.id == "turn_stuck"]
    assert p.overridden is True and p.text == p.default
    assert "unreadable" in p.error
    texts, problems = prompts.effective_texts(tmp_path)
    assert texts["turn_stuck"] == prompts.defaults()["turn_stuck"] and any("turn_stuck" in m for m in problems)


@pytest.mark.parametrize("pid, content", [
    ("turn_stuck", b"\xff\xfe"),
    ("player_brief", b"B {buttons} only"),
])
def test_reset_clears_broken_override(tmp_path, pid, content):
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / f"{pid}.txt").write_bytes(content)
    prompts.reset_prompt(tmp_path, pid)
    (p,) = [p for p in prompts.list_prompts(tmp_path) if p.id == pid]
    assert p.overridden is False and p.error is None and p.text == p.default


def test_error_is_none_for_valid_and_absent_overrides(tmp_path):
    prompts.set_prompt(tmp_path, "turn_closing", "CLOSE NOW {x} {grid_px}")
    listed = {p.id: p for p in prompts.list_prompts(tmp_path)}
    assert listed["turn_closing"].overridden is True and listed["turn_closing"].error is None
    assert listed["turn_stuck"].overridden is False and listed["turn_stuck"].error is None


def test_last_prompt_json_is_written(tmp_path):
    rec = Recorder()
    brain = SlowBrain(rec, Settings(data_dir=tmp_path, slow_model="s", escalation_model="e"))
    inp = _inp(run_dir=tmp_path)
    decision = brain.take_turn(inp, True)
    record = json.loads((tmp_path / "last_prompt.json").read_text(encoding="utf-8"))
    assert set(record) == {"t", "model", "system", "user"}
    assert record["model"] == "e" == decision.model
    assert record["user"] == rec.calls[0][2]
    assert record["system"] == rec.calls[0][1]
    assert decision.problems == []


def test_unwritable_run_dir_is_reported_not_raised(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    decision = SlowBrain(Recorder(), Settings(data_dir=tmp_path)).take_turn(_inp(run_dir=blocker), False)
    assert decision.presses == []
    assert any("last_prompt.json" in p for p in decision.problems)


def test_lone_surrogate_in_operator_text_is_reported_not_raised(tmp_path):
    decision = SlowBrain(Recorder(), Settings(data_dir=tmp_path)).take_turn(
        _inp(operator_new=["hi \ud800"], run_dir=tmp_path), False)
    assert any("last_prompt.json" in p for p in decision.problems)


def test_set_prompt_twice_leaves_only_the_prompt_file(tmp_path):
    prompts.set_prompt(tmp_path, "turn_stuck", "calm {x} {why}")
    prompts.set_prompt(tmp_path, "turn_stuck", "calm again {why}")
    assert sorted(p.name for p in (tmp_path / "prompts").iterdir()) == ["turn_stuck.txt"]


def test_stuck_default_no_longer_pushes_untried_buttons():
    assert "buttons you have used least" not in prompts.defaults()["turn_stuck"]
    assert "several presses in a row" not in prompts.defaults()["turn_stuck"]
    for s in prompts.REGISTRY:
        assert re.search(r"\blook\b", s.default, re.I) is None, s.id
        assert re.search(r"\blook\b", s.description, re.I) is None, s.id


def test_memory_diffs_off_drops_section_and_brief_mentions(tmp_path):
    from pimlo import run_settings
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    inp = _inp(previous_memory={0xC000: 0}, run_dir=run_dir)
    rec = Recorder()
    brain = SlowBrain(rec, Settings(data_dir=tmp_path / "data"))
    brain.take_turn(inp, False)
    assert "Memory bytes that changed since your last turn" in rec.calls[-1][2]
    assert "the memory bytes that changed," in rec.calls[-1][1]

    run_settings.save(run_dir, "memory_diffs", False)
    brain.take_turn(inp, False)
    assert "Memory bytes that changed" not in rec.calls[-1][2]
    assert "changed bytes" not in rec.calls[-1][1].lower()
    assert "bytes that changed" not in rec.calls[-1][1].lower()
    assert "ask to read it every turn" in rec.calls[-1][1]
    last = json.loads((run_dir / "last_prompt.json").read_text(encoding="utf-8"))
    assert last["system"] == rec.calls[-1][1]
    assert last["user"] == rec.calls[-1][2]

    run_settings.save(run_dir, "memory_diffs", True)
    brain.take_turn(inp, False)
    assert "Memory bytes that changed since your last turn" in rec.calls[-1][2]
    assert "the memory bytes that changed," in rec.calls[-1][1]


def test_memory_diffs_off_keeps_reads(tmp_path):
    from pimlo import run_settings
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    run_settings.save(run_dir, "memory_diffs", False)
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path / "data")).take_turn(
        _inp(read_results="C000: 01", run_dir=run_dir), False)
    assert "Bytes you asked to read:" in rec.calls[-1][2]


def test_build_sections_memory_diffs_flag():
    from pimlo.slow_brain import build_sections
    inp = _rich_inputs()["latest"]
    on = build_sections(inp)
    off = build_sections(inp, None, memory_diffs=False)
    assert any("Memory bytes that changed" in s for s in on)
    assert not any("Memory bytes that changed" in s for s in off)
    assert "Bytes you asked to read:" in "\n\n".join(off)
    on_paras = "\n\n".join(on).split("\n\n")
    off_paras = "\n\n".join(off).split("\n\n")
    assert off_paras == [p for p in on_paras if not p.startswith("Memory bytes that changed")]


def test_affordances_off_drops_line_and_brief_sentence(tmp_path):
    from pimlo import run_settings
    from pimlo.affordances import ActionStats
    from pimlo.brief import _AFFORDANCE_SENTENCE
    from pimlo.screens import Visit
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    stats = [ActionStats("UP", {"new": 0, "other": 0, "changed": 0, "nothing": 4}, 3)]
    inp = _inp(run_dir=run_dir, screen_visit=Visit(False, 2, 3, 0), affordances=stats)
    rec = Recorder()
    brain = SlowBrain(rec, Settings(data_dir=tmp_path / "data"))
    brain.take_turn(inp, False)
    assert "On this screen before" in rec.calls[-1][2]
    assert "what your presses did on this screen before" in rec.calls[-1][1]
    assert _AFFORDANCE_SENTENCE in rec.calls[-1][1]

    run_settings.save(run_dir, "affordances", False)
    brain.take_turn(inp, False)
    assert "On this screen before" not in rec.calls[-1][2]
    assert "what your presses did on this screen before" not in rec.calls[-1][1]
    assert _AFFORDANCE_SENTENCE not in rec.calls[-1][1]
    last = json.loads((run_dir / "last_prompt.json").read_text(encoding="utf-8"))
    assert last["system"] == rec.calls[-1][1]
    assert last["user"] == rec.calls[-1][2]

    run_settings.save(run_dir, "affordances", True)
    brain.take_turn(inp, False)
    assert "On this screen before" in rec.calls[-1][2]
    assert _AFFORDANCE_SENTENCE in rec.calls[-1][1]



def test_stuck_line_states_facts_without_instructions():
    d = prompts.defaults()
    for pid in ("turn_stuck", "turn_stuck_repeat", "turn_stuck_unchanged", "turn_stuck_goal", "turn_stuck_generic"):
        low = d[pid].lower()
        for word in ("vote it", "vote them", "edit it", "forget", "set a new", "check ", "leave every", "should", " try "):
            assert word not in low, (pid, word)
    assert "An entry at [1] is deleted by a single -1." in d["turn_stuck"]


@pytest.mark.parametrize("reason, count, why", [
    ("repeat", 6, "you sent the same press 6 times in a row."),
    ("unchanged", 20, "in your last 20 presses, no turn started on a screen you had not seen before and no named byte changed."),
    ("goal", 200, "your goal has been on one topic for 200 turns in a row (rewordings count as the same goal)."),
    (None, 0, "your recent presses repeated, reached no new screen, or stayed under one goal for many turns."),
])
def test_stuck_line_names_the_reason_and_count(reason, count, why):
    text = _sections_text(_inp(stuck=True, stuck_reason=reason, stuck_count=count))
    assert f"You are flagged as stuck: {why} An entry at [1] is deleted by a single -1." in text


def test_no_stuck_line_when_not_stuck():
    assert "flagged as stuck" not in _sections_text(_inp(stuck=False, stuck_reason="repeat", stuck_count=6))


def test_screen_now_sentence_and_reply_fragment_are_removed_when_off():
    from pimlo.brief import PLAYER, _NOW_REPLY, _NOW_SENTENCE, without_screen_now
    assert _NOW_SENTENCE in PLAYER and _NOW_REPLY in PLAYER
    off = without_screen_now(PLAYER)
    assert _NOW_SENTENCE not in off and _NOW_REPLY not in off
    assert off == PLAYER.replace("\n" + _NOW_SENTENCE, "").replace(_NOW_REPLY, "")
