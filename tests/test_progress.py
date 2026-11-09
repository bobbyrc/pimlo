import json
import os
import sys

import pytest

from pimlo.progress import (PROBE_EVERY_FRAMES, WRITE_EVERY_S, Counts, Probe,
                            ProgressCollector, count_events, load_probe, read_events)
from pimlo.runtime import FPS

CAT = [{"id": "first_badge", "label": "First badge", "kind": "badge"},
       {"id": "rival", "label": "Rival", "kind": "story"}]
DOC_KEYS = {"version", "updated", "game_probe", "probe_error", "totals", "phases", "state",
            "display", "milestones", "areas"}
TOTAL_KEYS = {"wall_s", "emulated_s", "emulated_estimated", "frames", "looks", "look_failures",
              "escalations", "presses", "fast_presses", "stuck", "sessions", "steps"}


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def probe_of(box, catalog=CAT):
    """A probe whose result is whatever the test put in box['r'] last."""
    return Probe(fn=lambda memory: box["r"], catalog=catalog)


def read_doc(run_dir):
    return json.loads((run_dir / "progress.json").read_text())


def write_events(path, events):
    path.write_text("".join(json.dumps(e) + "\n" for e in events))


def test_count_events_over_two_sessions():
    events = [
        {"t": 0, "kind": "start"},
        {"t": 1, "kind": "look", "presses": 3},
        {"t": 2, "kind": "fast"},
        {"t": 3, "kind": "look_failed"},
        {"t": 4, "kind": "escalate"},
        {"t": 5, "kind": "stuck"},
        {"t": 10, "kind": "look", "presses": "x"},  # a bad presses value adds no presses
        {"t": 20, "kind": "start"},
        {"t": 25, "kind": "look", "presses": 1},
    ]
    c = count_events(events)
    assert c == Counts(looks=3, look_failures=1, escalations=1, presses=5, fast_presses=1,
                       stuck=1, sessions=2, wall_s=15.0)


def test_events_before_first_start_add_no_wall_time():
    c = count_events([{"t": 5, "kind": "look", "presses": 1}])
    assert c.looks == 1 and c.wall_s == 0.0 and c.sessions == 0


def test_read_events_orders_rotated_file_first_and_skips_bad_lines(tmp_path):
    write_events(tmp_path / "events.jsonl.1", [{"t": 1, "kind": "a"}])
    (tmp_path / "events.jsonl").write_text('{"t": 2, "kind": "b"}\n{not json\n[1, 2]\n'
                                           '{"t": 3, "kind": "c"}\n')
    assert [e["kind"] for e in read_events(tmp_path)] == ["a", "b", "c"]


def test_read_events_missing_files_yield_nothing(tmp_path):
    assert list(read_events(tmp_path)) == []


def test_load_probe_none_for_no_dir_or_no_declaration(tmp_path):
    assert load_probe(None) is None
    assert load_probe(tmp_path) is None


def test_load_probe_imports_the_declared_module(tmp_path, monkeypatch):
    (tmp_path / "probe_mod_for_test.py").write_text(
        'CATALOG = [{"id": "a", "label": "A", "kind": "story"}]\n'
        'def probe(memory):\n    return {"state": {"n": len(memory)}}\n')
    (tmp_path / "progress_probe.json").write_text('{"module": "probe_mod_for_test"}')
    monkeypatch.syspath_prepend(str(tmp_path))
    p = load_probe(tmp_path)
    assert isinstance(p, Probe)
    assert p.catalog == [{"id": "a", "label": "A", "kind": "story"}]
    assert p.fn({1: 2}) == {"state": {"n": 1}}
    sys.modules.pop("probe_mod_for_test", None)


def test_first_observe_writes_all_keys(tmp_path):
    box = {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock())
    assert not (tmp_path / "progress.json").exists()  # the constructor writes nothing
    c.observe(1, {})
    doc = read_doc(tmp_path)
    assert set(doc) == DOC_KEYS
    assert set(doc["totals"]) == TOTAL_KEYS
    assert doc["version"] == 1 and doc["game_probe"] is True and doc["probe_error"] is None


def test_no_rewrite_before_write_interval_unless_milestone(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock)
    c.observe(1, {})
    assert read_doc(tmp_path)["updated"] == 0.0
    clock.advance(1)
    c.observe(20, {})
    assert read_doc(tmp_path)["updated"] == 0.0  # still the first write
    clock.advance(WRITE_EVERY_S)
    c.observe(40, {})
    assert read_doc(tmp_path)["updated"] == pytest.approx(1 + WRITE_EVERY_S)
    clock.advance(1)
    box["r"] = {"reached": ["rival"]}
    c.observe(60, {})  # a milestone is written at once
    assert read_doc(tmp_path)["milestones"][1]["reached"] is not None


def test_milestone_record_has_totals_at_that_moment(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock)
    c.on_event("start", {})
    c.on_event("look", {"presses": 2})
    c.on_event("look", {"presses": 0})
    c.on_event("fast", {})
    clock.advance(7)
    box["r"] = {"reached": ["first_badge"]}
    c.observe(PROBE_EVERY_FRAMES, {})
    doc = read_doc(tmp_path)
    m = doc["milestones"]
    assert [x["id"] for x in m] == ["first_badge", "rival"]
    assert m[0]["label"] == "First badge" and m[0]["kind"] == "badge"
    assert m[0]["reached"]["looks"] == 2 and m[0]["reached"]["presses"] == 3
    assert m[0]["reached"]["wall_s"] == pytest.approx(7.0)
    assert m[1]["reached"] is None


def test_steps_count_position_changes_but_not_the_first_observation(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock)
    for frame, pos in [(8, [0, 0, 0]), (16, [0, 1, 0]), (24, [0, 1, 0]), (32, [0, 1, 1])]:
        box["r"] = {"position": pos}
        c.observe(frame, {})
    c.flush()
    assert read_doc(tmp_path)["totals"]["steps"] == 2


def test_steps_stay_null_without_a_probe(tmp_path):
    c = ProgressCollector(tmp_path, None, clock=Clock())
    c.observe(8, {})
    c.flush()
    doc = read_doc(tmp_path)
    assert doc["totals"]["steps"] is None and doc["game_probe"] is False


def test_phases_count_transitions_only(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock)
    for i, phase in enumerate(["overworld", "overworld", "wild_battle", "overworld"], 1):
        box["r"] = {"phase": phase}
        c.observe(i * PROBE_EVERY_FRAMES, {})
    c.flush()
    assert read_doc(tmp_path)["phases"] == {"wild_battle": 1, "overworld": 1}


def test_areas_in_first_visit_order_without_duplicates(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock)
    for i, area in enumerate(["1", "2", "1", "3"], 1):
        box["r"] = {"area": {"id": area, "label": f"Area {area}"}}
        c.observe(i * PROBE_EVERY_FRAMES, {})
    c.flush()
    areas = read_doc(tmp_path)["areas"]
    assert [a["id"] for a in areas] == ["1", "2", "3"]
    assert areas[1]["label"] == "Area 2" and "t" in areas[1]["reached"]


def test_probe_error_is_reported_once_and_play_totals_continue(tmp_path):
    errors = []

    def boom(memory):
        raise ValueError("boom")

    c = ProgressCollector(tmp_path, Probe(fn=boom, catalog=CAT), on_error=errors.append,
                          clock=Clock())
    c.on_event("look", {"presses": 1})
    c.observe(PROBE_EVERY_FRAMES, {})
    c.observe(3 * PROBE_EVERY_FRAMES, {})
    c.flush()
    assert len(errors) == 1 and "boom" in errors[0]
    doc = read_doc(tmp_path)
    assert doc["probe_error"] == "ValueError: boom"
    assert doc["game_probe"] is False
    assert doc["totals"]["looks"] == 1


def test_restore_keeps_milestones_areas_steps_and_adds_new_counts(tmp_path):
    clock, box = Clock(), {"r": {}}
    c1 = ProgressCollector(tmp_path, probe_of(box), clock=clock)
    c1.on_event("start", {})
    clock.advance(100)
    c1.on_event("look", {"presses": 4})
    box["r"] = {"reached": ["first_badge"], "area": {"id": "7", "label": "Home"},
                "position": [0, 0, 0]}
    c1.observe(800, {})
    box["r"] = {"position": [0, 1, 0]}
    c1.observe(808, {})
    c1.flush()

    clock.t = 200.0  # a new process
    c2 = ProgressCollector(tmp_path, probe_of({"r": {"position": [5, 5, 5]}}), clock=clock)
    c2.on_event("start", {})
    clock.advance(50)
    c2.observe(16, {})  # the first position of this process is not a step
    c2.flush()
    doc = read_doc(tmp_path)
    t = doc["totals"]
    assert t["wall_s"] == pytest.approx(150.0)
    assert t["frames"] == 808 + 16 and t["emulated_estimated"] is False
    assert t["looks"] == 1 and t["presses"] == 4 and t["sessions"] == 2
    assert t["steps"] == 1
    assert doc["milestones"][0]["reached"]["looks"] == 1
    assert [a["id"] for a in doc["areas"]] == ["7"]


def test_restore_without_probe_keeps_reached_milestones(tmp_path):
    clock, box = Clock(), {"r": {"reached": ["first_badge"]}}
    first = ProgressCollector(tmp_path, probe_of(box), clock=clock)
    first.observe(PROBE_EVERY_FRAMES, {})
    first.flush()
    c = ProgressCollector(tmp_path, None, clock=clock)
    c.flush()
    m = read_doc(tmp_path)["milestones"]
    assert m[0]["id"] == "first_badge" and m[0]["reached"] is not None


def test_bootstrap_from_events_when_no_progress_file(tmp_path):
    write_events(tmp_path / "events.jsonl", [
        {"t": 1000.0, "kind": "start"},
        {"t": 1050.0, "kind": "look", "presses": 2},
        {"t": 1100.0, "kind": "look", "presses": 1},
    ])
    c = ProgressCollector(tmp_path, None, clock=Clock(1100.0))
    c.flush()
    t = read_doc(tmp_path)["totals"]
    assert t["looks"] == 2 and t["presses"] == 3
    assert t["emulated_estimated"] is True
    assert t["frames"] == round(100.0 * FPS)


def test_corrupt_progress_file_is_treated_as_missing(tmp_path):
    write_events(tmp_path / "events.jsonl", [{"t": 1.0, "kind": "start"},
                                             {"t": 2.0, "kind": "look", "presses": 0}])
    (tmp_path / "progress.json").write_text("{not json")
    c = ProgressCollector(tmp_path, None, clock=Clock(2.0))
    c.flush()
    assert read_doc(tmp_path)["totals"]["looks"] == 1


def test_history_lines_are_appended_and_parse(tmp_path):
    (tmp_path / "progress.jsonl").write_text('{"t": 0, "earlier": true}\n')  # an earlier run's line
    c = ProgressCollector(tmp_path, None, clock=Clock())
    c.flush()
    c.flush()
    lines = (tmp_path / "progress.jsonl").read_text().splitlines()
    assert len(lines) == 3
    assert json.loads(lines[0]) == {"t": 0, "earlier": True}
    for line in lines[1:]:
        rec = json.loads(line)
        assert {"t", "wall_s", "emulated_s", "looks", "presses", "steps", "milestones", "areas",
                "state"} <= set(rec)


def test_write_failure_never_raises_and_reports_once(tmp_path, monkeypatch):
    errors = []

    def no_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", no_replace)
    (tmp_path / "progress.jsonl").mkdir()  # appending to a directory fails with an OSError
    c = ProgressCollector(tmp_path, None, on_error=errors.append, clock=Clock())
    c.observe(8, {})
    c.flush()
    assert len(errors) == 2  # one for progress.json, one for progress.jsonl
    assert "disk full" in errors[0] and "history" in errors[1]


def test_on_event_tolerates_odd_fields(tmp_path):
    c = ProgressCollector(tmp_path, None, clock=Clock())
    c.on_event("look", {"presses": None})
    c.on_event("look", {"presses": "3"})
    c.on_event("look", {"presses": True})
    c.on_event("stuck", {})
    c.flush()
    t = read_doc(tmp_path)["totals"]
    assert t["looks"] == 3 and t["presses"] == 0 and t["stuck"] == 1


def _assert_broken_declaration_keeps_totals(tmp_path):
    p = load_probe(tmp_path)
    assert p is not None and p.catalog == []  # a failing probe, not a crash
    errors = []
    c = ProgressCollector(tmp_path, p, on_error=errors.append, clock=Clock())
    c.on_event("look", {"presses": 1})
    c.observe(PROBE_EVERY_FRAMES, {})
    doc = read_doc(tmp_path)
    assert "failed to load" in doc["probe_error"]
    assert doc["game_probe"] is False
    assert len(errors) == 1 and "failed to load" in errors[0]
    assert doc["totals"]["looks"] == 1  # generic totals still written


def test_load_probe_bad_json_gives_failing_probe(tmp_path):
    (tmp_path / "progress_probe.json").write_text("{not json")
    _assert_broken_declaration_keeps_totals(tmp_path)


def test_load_probe_missing_module_gives_failing_probe(tmp_path):
    (tmp_path / "progress_probe.json").write_text('{"module": "no_such_probe_module_xyz"}')
    _assert_broken_declaration_keeps_totals(tmp_path)


def test_load_probe_module_raising_at_import_gives_failing_probe(tmp_path, monkeypatch):
    (tmp_path / "raises_at_import_probe_mod.py").write_text('raise ValueError("boom")\n')
    (tmp_path / "progress_probe.json").write_text('{"module": "raises_at_import_probe_mod"}')
    monkeypatch.syspath_prepend(str(tmp_path))
    _assert_broken_declaration_keeps_totals(tmp_path)


def test_load_probe_skips_malformed_catalog_entries(tmp_path, monkeypatch):
    (tmp_path / "malformed_catalog_probe_mod.py").write_text(
        'CATALOG = [None, 3, {"id": "ok", "label": "OK", "kind": "story"}]\n'
        "def probe(memory):\n    return {}\n")
    (tmp_path / "progress_probe.json").write_text('{"module": "malformed_catalog_probe_mod"}')
    monkeypatch.syspath_prepend(str(tmp_path))
    p = load_probe(tmp_path)
    assert p.catalog == [{"id": "ok", "label": "OK", "kind": "story"}]


def test_non_iterable_catalog_gives_failing_probe(tmp_path, monkeypatch):
    (tmp_path / "bad_catalog_probe_mod.py").write_text(
        "CATALOG = 5\ndef probe(memory):\n    return {}\n")
    (tmp_path / "progress_probe.json").write_text('{"module": "bad_catalog_probe_mod"}')
    monkeypatch.syspath_prepend(str(tmp_path))
    p = load_probe(tmp_path)
    c = ProgressCollector(tmp_path, p, clock=Clock())
    c.observe(PROBE_EVERY_FRAMES, {})
    assert "failed to load" in read_doc(tmp_path)["probe_error"]


def test_catalog_kept_after_probe_is_disabled(tmp_path):
    calls = []

    def flaky(memory):
        calls.append(1)
        if len(calls) >= 2:
            raise ValueError("late")
        return {}

    c = ProgressCollector(tmp_path, Probe(fn=flaky, catalog=CAT),
                          on_error=lambda msg: None, clock=Clock())
    c.observe(PROBE_EVERY_FRAMES, {})
    c.observe(2 * PROBE_EVERY_FRAMES, {})  # raises here; the probe is disabled
    c.flush()
    doc = read_doc(tmp_path)
    assert doc["game_probe"] is False
    assert [(m["id"], m["label"]) for m in doc["milestones"]] == [
        ("first_badge", "First badge"), ("rival", "Rival")]
