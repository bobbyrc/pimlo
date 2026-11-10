import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from pimlo.progress import (CONFIRM_PROBES, PROBE_EVERY_FRAMES, SUSPECT_CONFIRM_PROBES,
                            SUSPECT_KIND, V1_NAMES, WRITE_EVERY_S, Counts, Probe, ProgressCollector,
                            count_events, event_kind, load_probe, read_events, upgrade_progress,
                            upgrade_sample)

DATA = Path(__file__).parent / "data"

CAT = [{"id": "first_badge", "label": "First badge", "kind": "badge"},
       {"id": "rival", "label": "Rival", "kind": "story"}]
CAT6 = [{"id": f"m{i}", "label": f"M{i}", "kind": "story"} for i in range(6)]
DOC_KEYS = {"version", "updated", "game_probe", "probe_error", "totals", "phases", "state",
            "display", "milestones", "areas"}
TOTAL_KEYS = {"wall_s", "emulated_s", "emulated_estimated", "frames", "turns", "turn_failures",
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
        {"t": 1, "kind": "turn", "presses": 3},
        {"t": 2, "kind": "fast"},
        {"t": 3, "kind": "turn_failed"},
        {"t": 4, "kind": "escalate"},
        {"t": 5, "kind": "stuck"},
        {"t": 10, "kind": "turn", "presses": "x"},  # a bad presses value adds no presses
        {"t": 20, "kind": "start"},
        {"t": 25, "kind": "turn", "presses": 1},
    ]
    c = count_events(events)
    assert c == Counts(turns=3, turn_failures=1, escalations=1, presses=5, fast_presses=1,
                       stuck=1, sessions=2, wall_s=15.0)


def test_events_before_first_start_add_no_wall_time():
    c = count_events([{"t": 5, "kind": "turn", "presses": 1}])
    assert c.turns == 1 and c.wall_s == 0.0 and c.sessions == 0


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
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock(), fps=59.7275)
    assert not (tmp_path / "progress.json").exists()  # the constructor writes nothing
    c.observe(1, {})
    doc = read_doc(tmp_path)
    assert set(doc) == DOC_KEYS
    assert set(doc["totals"]) == TOTAL_KEYS
    assert doc["version"] == 2 and doc["game_probe"] is True and doc["probe_error"] is None


def test_no_rewrite_before_write_interval_unless_milestone(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock, fps=59.7275)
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
    next_frame = observe_each(c, 60, CONFIRM_PROBES - 1)
    assert read_doc(tmp_path)["milestones"][1]["reached"] is None  # not yet confirmed
    observe_each(c, next_frame, 1)
    assert read_doc(tmp_path)["milestones"][1]["reached"] is not None  # written at once


def test_milestone_record_has_totals_at_that_moment(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock, fps=59.7275)
    c.on_event("start", {})
    c.on_event("turn", {"presses": 2})
    c.on_event("turn", {"presses": 0})
    c.on_event("fast", {})
    clock.advance(7)
    box["r"] = {"reached": ["first_badge"]}
    observe_each(c, PROBE_EVERY_FRAMES, CONFIRM_PROBES)
    doc = read_doc(tmp_path)
    m = doc["milestones"]
    assert [x["id"] for x in m] == ["first_badge", "rival"]
    assert m[0]["label"] == "First badge" and m[0]["kind"] == "badge"
    assert m[0]["reached"]["turns"] == 2 and m[0]["reached"]["presses"] == 3
    assert m[0]["reached"]["wall_s"] == pytest.approx(7.0)
    assert m[1]["reached"] is None


def test_steps_count_position_changes_but_not_the_first_observation(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock, fps=59.7275)
    for frame, pos in [(8, [0, 0, 0]), (16, [0, 1, 0]), (24, [0, 1, 0]), (32, [0, 1, 1])]:
        box["r"] = {"position": pos}
        c.observe(frame, {})
    c.flush()
    assert read_doc(tmp_path)["totals"]["steps"] == 2


def test_steps_stay_null_without_a_probe(tmp_path):
    c = ProgressCollector(tmp_path, None, clock=Clock(), fps=59.7275)
    c.observe(8, {})
    c.flush()
    doc = read_doc(tmp_path)
    assert doc["totals"]["steps"] is None and doc["game_probe"] is False


def test_phases_count_transitions_only(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock, fps=59.7275)
    for i, phase in enumerate(["overworld", "overworld", "wild_battle", "overworld"], 1):
        box["r"] = {"phase": phase}
        c.observe(i * PROBE_EVERY_FRAMES, {})
    c.flush()
    assert read_doc(tmp_path)["phases"] == {"wild_battle": 1, "overworld": 1}


def test_areas_in_first_visit_order_without_duplicates(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock, fps=59.7275)
    frame = PROBE_EVERY_FRAMES
    for area in ["1", "2", "1", "3"]:
        box["r"] = {"area": {"id": area, "label": f"Area {area}"}}
        frame = observe_each(c, frame, CONFIRM_PROBES)
    c.flush()
    areas = read_doc(tmp_path)["areas"]
    assert [a["id"] for a in areas] == ["1", "2", "3"]
    assert areas[1]["label"] == "Area 2" and "t" in areas[1]["reached"]


def test_probe_error_is_reported_once_and_play_totals_continue(tmp_path):
    errors = []

    def boom(memory):
        raise ValueError("boom")

    c = ProgressCollector(tmp_path, Probe(fn=boom, catalog=CAT), on_error=errors.append,
                          clock=Clock(), fps=59.7275)
    c.on_event("turn", {"presses": 1})
    c.observe(PROBE_EVERY_FRAMES, {})
    c.observe(3 * PROBE_EVERY_FRAMES, {})
    c.flush()
    assert len(errors) == 1 and "boom" in errors[0]
    doc = read_doc(tmp_path)
    assert doc["probe_error"] == "ValueError: boom"
    assert doc["game_probe"] is False
    assert doc["totals"]["turns"] == 1


def test_restore_keeps_milestones_areas_steps_and_adds_new_counts(tmp_path):
    clock, box = Clock(), {"r": {}}
    c1 = ProgressCollector(tmp_path, probe_of(box), clock=clock, fps=59.7275)
    c1.on_event("start", {})
    clock.advance(100)
    c1.on_event("turn", {"presses": 4})
    box["r"] = {"reached": ["first_badge"], "area": {"id": "7", "label": "Home"},
                "position": [0, 0, 0]}
    frame = observe_each(c1, 800, CONFIRM_PROBES)  # frames 800-816; stamped at 816
    box["r"] = {"position": [0, 1, 0]}
    c1.observe(frame, {})  # frame 824
    c1.flush()

    clock.t = 200.0  # a new process
    c2 = ProgressCollector(tmp_path, probe_of({"r": {"position": [5, 5, 5]}}), clock=clock, fps=59.7275)
    c2.on_event("start", {})
    clock.advance(50)
    c2.observe(16, {})  # the first position of this process is not a step
    c2.flush()
    doc = read_doc(tmp_path)
    t = doc["totals"]
    assert t["wall_s"] == pytest.approx(150.0)
    assert t["frames"] == 824 + 16 and t["emulated_estimated"] is False
    assert t["turns"] == 1 and t["presses"] == 4 and t["sessions"] == 2
    assert t["steps"] == 1
    assert doc["milestones"][0]["reached"]["turns"] == 1
    assert [a["id"] for a in doc["areas"]] == ["7"]


def test_restore_without_probe_keeps_reached_milestones(tmp_path):
    clock, box = Clock(), {"r": {"reached": ["first_badge"]}}
    first = ProgressCollector(tmp_path, probe_of(box), clock=clock, fps=59.7275)
    observe_each(first, PROBE_EVERY_FRAMES, CONFIRM_PROBES)
    first.flush()
    c = ProgressCollector(tmp_path, None, clock=clock, fps=59.7275)
    c.flush()
    m = read_doc(tmp_path)["milestones"]
    assert m[0]["id"] == "first_badge" and m[0]["reached"] is not None


def test_bootstrap_from_events_when_no_progress_file(tmp_path):
    write_events(tmp_path / "events.jsonl", [
        {"t": 1000.0, "kind": "start"},
        {"t": 1050.0, "kind": "turn", "presses": 2},
        {"t": 1100.0, "kind": "turn", "presses": 1},
    ])
    c = ProgressCollector(tmp_path, None, clock=Clock(1100.0), fps=59.7275)
    c.flush()
    t = read_doc(tmp_path)["totals"]
    assert t["turns"] == 2 and t["presses"] == 3
    assert t["emulated_estimated"] is True
    assert t["frames"] == round(100.0 * 59.7275)


def test_frames_estimate_uses_platform_fps(tmp_path):
    write_events(tmp_path / "events.jsonl", [
        {"t": 1000.0, "kind": "start"},
        {"t": 1100.0, "kind": "turn", "presses": 1},
    ])
    c = ProgressCollector(tmp_path, None, clock=Clock(1100.0), fps=50.0)
    c.flush()
    assert read_doc(tmp_path)["totals"]["frames"] == 5000


def test_corrupt_progress_file_is_treated_as_missing(tmp_path):
    write_events(tmp_path / "events.jsonl", [{"t": 1.0, "kind": "start"},
                                             {"t": 2.0, "kind": "turn", "presses": 0}])
    (tmp_path / "progress.json").write_text("{not json")
    c = ProgressCollector(tmp_path, None, clock=Clock(2.0), fps=59.7275)
    c.flush()
    assert read_doc(tmp_path)["totals"]["turns"] == 1


def test_history_lines_are_appended_and_parse(tmp_path):
    (tmp_path / "progress.jsonl").write_text('{"t": 0, "earlier": true}\n')  # an earlier run's line
    c = ProgressCollector(tmp_path, None, clock=Clock(), fps=59.7275)
    c.flush()
    c.flush()
    lines = (tmp_path / "progress.jsonl").read_text().splitlines()
    assert len(lines) == 3
    assert json.loads(lines[0]) == {"t": 0, "earlier": True}
    for line in lines[1:]:
        rec = json.loads(line)
        assert {"t", "wall_s", "emulated_s", "turns", "presses", "steps", "milestones", "areas",
                "state"} <= set(rec)


def test_write_failure_never_raises_and_reports_once(tmp_path, monkeypatch):
    errors = []

    def no_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", no_replace)
    (tmp_path / "progress.jsonl").mkdir()  # appending to a directory fails with an OSError
    c = ProgressCollector(tmp_path, None, on_error=errors.append, clock=Clock(), fps=59.7275)
    c.observe(8, {})
    c.flush()
    assert len(errors) == 2  # one for progress.json, one for progress.jsonl
    assert "disk full" in errors[0] and "history" in errors[1]


def test_on_event_tolerates_odd_fields(tmp_path):
    c = ProgressCollector(tmp_path, None, clock=Clock(), fps=59.7275)
    c.on_event("turn", {"presses": None})
    c.on_event("turn", {"presses": "3"})
    c.on_event("turn", {"presses": True})
    c.on_event("stuck", {})
    c.flush()
    t = read_doc(tmp_path)["totals"]
    assert t["turns"] == 3 and t["presses"] == 0 and t["stuck"] == 1


def _assert_broken_declaration_keeps_totals(tmp_path):
    p = load_probe(tmp_path)
    assert p is not None and p.catalog == []  # a failing probe, not a crash
    errors = []
    c = ProgressCollector(tmp_path, p, on_error=errors.append, clock=Clock(), fps=59.7275)
    c.on_event("turn", {"presses": 1})
    c.observe(PROBE_EVERY_FRAMES, {})
    doc = read_doc(tmp_path)
    assert "failed to load" in doc["probe_error"]
    assert doc["game_probe"] is False
    assert len(errors) == 1 and "failed to load" in errors[0]
    assert doc["totals"]["turns"] == 1  # generic totals still written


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
    c = ProgressCollector(tmp_path, p, clock=Clock(), fps=59.7275)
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
                          on_error=lambda msg: None, clock=Clock(), fps=59.7275)
    c.observe(PROBE_EVERY_FRAMES, {})
    c.observe(2 * PROBE_EVERY_FRAMES, {})  # raises here; the probe is disabled
    c.flush()
    doc = read_doc(tmp_path)
    assert doc["game_probe"] is False
    assert [(m["id"], m["label"]) for m in doc["milestones"]] == [
        ("first_badge", "First badge"), ("rival", "Rival")]


def test_event_kind_maps_old_names():
    assert event_kind("look") == "turn"
    assert event_kind("look_start") == "turn_start"
    assert event_kind("look_failed") == "turn_failed"
    assert event_kind("look_discarded") == "turn_discarded"
    assert event_kind("look_png_failed") == "turn_png_failed"
    for kind in ("turn", "fast", None, 3):
        assert event_kind(kind) == kind


def test_count_events_mixed_fixture(tmp_path):
    shutil.copy(DATA / "events_mixed.jsonl", tmp_path / "events.jsonl")
    c = count_events(read_events(tmp_path))
    assert c.turns == 3 and c.turn_failures == 2 and c.stuck == 2 and c.sessions == 2
    assert c.presses == 4
    assert c.wall_s == pytest.approx(6.0 + 7.0)


def test_collector_bootstraps_from_mixed_events(tmp_path):
    shutil.copy(DATA / "events_mixed.jsonl", tmp_path / "events.jsonl")
    ProgressCollector(tmp_path, None, clock=Clock(2007.0), fps=59.7275).flush()
    doc = read_doc(tmp_path)
    assert doc["version"] == 2
    assert doc["totals"]["turns"] == 3 and doc["totals"]["turn_failures"] == 2

    def keys(x):
        if isinstance(x, dict):
            for k, v in x.items():
                yield k
                yield from keys(v)
        elif isinstance(x, list):
            for v in x:
                yield from keys(v)

    assert not [k for k in keys(doc) if "look" in k]


def test_upgrade_progress_shapes(tmp_path):
    v2 = {"version": 2, "totals": {"turns": 1}}
    assert upgrade_progress(v2) is v2
    for bad in ({"version": 3}, {"version": "1"}, {"version": True}, [1], None, {}):
        assert upgrade_progress(bad) is None
    malformed = {"version": 1, "totals": "x", "milestones": 5,
                 "areas": [{"id": "a", "reached": None}, 7]}
    out = upgrade_progress(malformed)
    assert out["version"] == 2 and out["totals"] == "x" and out["milestones"] == 5
    assert out["areas"] == [{"id": "a", "reached": None}, 7]


def test_upgrade_progress_drops_old_key_when_new_present():
    out = upgrade_progress({"version": 1, "totals": {"looks": 1, "turns": 5}})
    assert out["totals"] == {"turns": 5}


def test_upgrade_sample():
    assert upgrade_sample({"looks": 5, "t": 1}) == {"turns": 5, "t": 1}
    assert upgrade_sample({"turns": 5, "t": 1}) == {"turns": 5, "t": 1}
    assert upgrade_sample([1, 2]) == [1, 2]


def test_collector_upgrades_live_v1_file(tmp_path):
    src = DATA / "progress_v1_live.json"
    before = src.read_bytes()
    shutil.copy(src, tmp_path / "progress.json")
    old = json.loads(before)
    catalog = [{"id": m["id"], "label": m["label"], "kind": m["kind"]} for m in old["milestones"]]
    probe = Probe(fn=lambda memory: {}, catalog=catalog)
    c = ProgressCollector(tmp_path, probe, clock=lambda: old["updated"] + 5, fps=59.7275)
    c.flush()
    new = read_doc(tmp_path)

    assert new["version"] == 2
    assert "looks" not in new["totals"] and "look_failures" not in new["totals"]
    for k, v in old["totals"].items():
        if k == "wall_s":
            assert v <= new["totals"]["wall_s"] <= v + 10
        elif k == "emulated_s":
            assert new["totals"][k] == pytest.approx(v)
        else:
            assert new["totals"][V1_NAMES.get(k, k)] == v

    assert [m["id"] for m in new["milestones"]] == [m["id"] for m in old["milestones"]]
    for nm, om in zip(new["milestones"], old["milestones"]):
        assert nm["label"] == om["label"] and nm["kind"] == om["kind"]
        if om["reached"] is None:
            assert nm["reached"] is None
        else:
            assert nm["reached"] == {V1_NAMES.get(k, k): v for k, v in om["reached"].items()}
    assert new["milestones"][0]["reached"]["turns"] == 7897

    assert len(new["areas"]) == len(old["areas"])
    for na, oa in zip(new["areas"], old["areas"]):
        assert na["id"] == oa["id"] and na["label"] == oa["label"]
        assert na["reached"] == {V1_NAMES.get(k, k): v for k, v in oa["reached"].items()}
    for key in ("phases", "state", "display"):
        assert new[key] == old[key]

    c.on_event("turn", {"presses": 2})
    c.on_event("look", {"presses": 1})
    c.on_event("turn_failed", {})
    c.flush()
    t = read_doc(tmp_path)["totals"]
    assert t["turns"] == old["totals"]["looks"] + 2
    assert t["turn_failures"] == old["totals"]["look_failures"] + 1
    assert t["presses"] == old["totals"]["presses"] + 3
    last = json.loads((tmp_path / "progress.jsonl").read_text().splitlines()[-1])
    assert "turns" in last and "looks" not in last
    assert src.read_bytes() == before


def test_collector_ignores_unknown_version(tmp_path):
    write_events(tmp_path / "events.jsonl", [{"t": 1.0, "kind": "start"},
                                             {"t": 2.0, "kind": "turn", "presses": 0}])
    (tmp_path / "progress.json").write_text(json.dumps({"version": 3}))
    c = ProgressCollector(tmp_path, None, clock=Clock(2.0), fps=59.7275)
    c.flush()
    assert read_doc(tmp_path)["totals"]["turns"] == 1


def observe_each(c, first_frame, n):
    """n observations, each one probe apart; returns the frame number for the next one."""
    for i in range(n):
        c.observe(first_frame + i * PROBE_EVERY_FRAMES, {})
    return first_frame + n * PROBE_EVERY_FRAMES


def history(run_dir):
    return [json.loads(x) for x in (run_dir / "progress.jsonl").read_text().splitlines()]


def test_invalid_probe_records_nothing_game_specific(tmp_path):
    box = {"r": {"valid": False, "display": [{"key": "status", "label": "Status",
                                              "value": "not started"}]}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock(), fps=59.7275)
    observe_each(c, PROBE_EVERY_FRAMES, 3)
    c.flush()
    doc = read_doc(tmp_path)
    assert all(m["reached"] is None for m in doc["milestones"])
    assert doc["areas"] == [] and doc["totals"]["steps"] is None and doc["phases"] == {}
    assert doc["state"] == {} and doc["display"] == box["r"]["display"]


def test_invalid_then_valid_counts_no_step_or_phase_from_the_gap(tmp_path):
    box = {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock(), fps=59.7275)
    box["r"] = {"position": [1, 1, 1], "phase": "a"}
    c.observe(PROBE_EVERY_FRAMES, {})
    box["r"] = {"valid": False, "display": []}
    c.observe(2 * PROBE_EVERY_FRAMES, {})
    box["r"] = {"position": [2, 2, 2], "phase": "b"}
    c.observe(3 * PROBE_EVERY_FRAMES, {})
    c.flush()
    doc = read_doc(tmp_path)
    assert doc["totals"]["steps"] == 0 and doc["phases"] == {}
    box["r"] = {"position": [3, 3, 3], "phase": "a"}
    c.observe(4 * PROBE_EVERY_FRAMES, {})
    c.flush()
    doc = read_doc(tmp_path)
    assert doc["totals"]["steps"] == 1 and doc["phases"] == {"a": 1}


def test_totals_keep_counting_while_invalid(tmp_path):
    box = {"r": {"valid": False, "display": []}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock(), fps=59.7275)
    c.observe(PROBE_EVERY_FRAMES, {})
    c.on_event("turn", {"presses": 2})
    c.flush()
    t = read_doc(tmp_path)["totals"]
    assert t["turns"] == 1 and t["presses"] == 2


def test_burst_of_milestones_is_ignored_and_logged_once(tmp_path):
    box = {"r": {"reached": ["m0", "m1", "m2", "m3", "m4"], "area": {"id": "x", "label": "X"},
                 "position": [5, 5, 5]}}
    c = ProgressCollector(tmp_path, probe_of(box, CAT6), clock=Clock(), fps=59.7275)
    observe_each(c, PROBE_EVERY_FRAMES, 3)
    c.flush()
    doc = read_doc(tmp_path)
    assert all(m["reached"] is None for m in doc["milestones"])
    assert doc["areas"] == [] and doc["state"] == {} and doc["totals"]["steps"] is None
    suspect = [x for x in history(tmp_path) if x.get("kind") == SUSPECT_KIND]
    assert len(suspect) == 1 and suspect[0]["suspect"] == ["m0", "m1", "m2", "m3", "m4"]
    assert {"t", "wall_s", "turns", "milestones"} <= set(suspect[0])


def test_burst_confirmed_by_consecutive_probes_is_accepted(tmp_path):
    box = {"r": {"reached": ["m0", "m1", "m2", "m3", "m4"]}}
    c = ProgressCollector(tmp_path, probe_of(box, CAT6), clock=Clock(), fps=59.7275)
    next_frame = observe_each(c, PROBE_EVERY_FRAMES, SUSPECT_CONFIRM_PROBES - 1)
    assert c.milestones == {}
    observe_each(c, next_frame, 1)
    assert set(c.milestones) == {"m0", "m1", "m2", "m3", "m4"}


def test_burst_interrupted_restarts_the_count(tmp_path):
    box = {"r": {"reached": ["m0", "m1", "m2", "m3", "m4"]}}
    c = ProgressCollector(tmp_path, probe_of(box, CAT6), clock=Clock(), fps=59.7275)
    frame = observe_each(c, PROBE_EVERY_FRAMES, SUSPECT_CONFIRM_PROBES - 1)
    box["r"] = {}
    frame = observe_each(c, frame, 1)
    box["r"] = {"reached": ["m0", "m1", "m2", "m3", "m4"]}
    observe_each(c, frame, SUSPECT_CONFIRM_PROBES - 1)
    assert c.milestones == {}
    c.flush()
    assert sum(1 for x in history(tmp_path) if x.get("kind") == SUSPECT_KIND) == 2


def test_up_to_max_new_milestones_at_once_is_normal(tmp_path):
    box = {"r": {"reached": ["m0", "m1", "m2"]}}
    c = ProgressCollector(tmp_path, probe_of(box, CAT6), clock=Clock(), fps=59.7275)
    observe_each(c, PROBE_EVERY_FRAMES, CONFIRM_PROBES)
    assert set(c.milestones) == {"m0", "m1", "m2"}
    assert not [x for x in history(tmp_path) if x.get("kind") == SUSPECT_KIND]


def test_suspect_line_does_not_shift_sample_cadence(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box, CAT6), clock=clock, fps=59.7275)
    c.observe(PROBE_EVERY_FRAMES, {})
    before = c.last_sample
    clock.advance(5)
    box["r"] = {"reached": ["m0", "m1", "m2", "m3", "m4"]}
    c.observe(2 * PROBE_EVERY_FRAMES, {})
    assert c.last_sample == before
    assert any(x.get("kind") == SUSPECT_KIND for x in history(tmp_path))


def test_missing_valid_key_means_valid(tmp_path):
    box = {"r": {"reached": ["m0"]}}
    c = ProgressCollector(tmp_path, probe_of(box, CAT6), clock=Clock(), fps=59.7275)
    observe_each(c, PROBE_EVERY_FRAMES, CONFIRM_PROBES)
    assert set(c.milestones) == {"m0"}


def test_facts_and_spot_come_from_the_latest_valid_probe(tmp_path):
    fact = {"key": "location", "label": "Location", "value": "A"}
    box = {"r": {"facts": [fact], "area": {"id": "3", "label": "x"}, "xy": [5, 6]}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock(), fps=59.7275)
    assert c.facts == [] and c.spot is None
    c.observe(0, {})
    assert c.facts == [fact]
    assert c.spot == ("3", 5, 6)
    box["r"] = {"valid": False, "display": []}
    c.observe(PROBE_EVERY_FRAMES, {})
    assert c.facts == [] and c.spot is None


def test_valid_probe_without_facts_or_xy_gives_none(tmp_path):
    box = {"r": {"area": {"id": "3", "label": "x"}}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock(), fps=59.7275)
    c.observe(0, {})
    assert c.facts == [] and c.spot is None


def test_probe_that_raises_clears_facts_and_spot(tmp_path):
    fact = {"key": "location", "label": "Location", "value": "A"}
    state = {"fail": False}

    def fn(memory):
        if state["fail"]:
            raise RuntimeError("boom")
        return {"facts": [fact], "area": {"id": "3", "label": "x"}, "xy": [5, 6]}

    c = ProgressCollector(tmp_path, Probe(fn=fn, catalog=CAT), on_error=lambda tb: None, clock=Clock(), fps=59.7275)
    c.observe(0, {})
    assert c.facts == [fact] and c.spot == ("3", 5, 6)
    state["fail"] = True
    c.observe(PROBE_EVERY_FRAMES, {})
    assert c.facts == [] and c.spot is None


def test_single_probe_milestone_is_not_stamped(tmp_path):
    box = {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock(), fps=59.7275)
    frame = PROBE_EVERY_FRAMES
    for result in [{}, {"reached": ["rival"]}, {}, {}]:
        box["r"] = result
        frame = observe_each(c, frame, 1)
    assert c.milestones == {}
    c.flush()
    assert all(m["reached"] is None for m in read_doc(tmp_path)["milestones"])


def test_milestone_streak_broken_restarts(tmp_path):
    box = {"r": {"reached": ["rival"]}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock(), fps=59.7275)
    frame = observe_each(c, PROBE_EVERY_FRAMES, CONFIRM_PROBES - 1)
    box["r"] = {}
    frame = observe_each(c, frame, 1)
    box["r"] = {"reached": ["rival"]}
    frame = observe_each(c, frame, CONFIRM_PROBES - 1)
    assert c.milestones == {}
    observe_each(c, frame, 1)
    assert set(c.milestones) == {"rival"}


def test_milestone_stamped_with_first_probe_of_streak(tmp_path):
    clock, box = Clock(), {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock, fps=59.7275)
    c.on_event("start", {})
    clock.advance(7)
    c.on_event("turn", {"presses": 2})
    box["r"] = {"reached": ["rival"]}
    frame = observe_each(c, PROBE_EVERY_FRAMES, 1)
    for _ in range(CONFIRM_PROBES - 1):
        clock.advance(3)
        c.on_event("turn", {"presses": 1})
        frame = observe_each(c, frame, 1)
    rec = c.milestones["rival"]
    assert rec["wall_s"] == pytest.approx(7.0)
    assert rec["turns"] == 1
    assert rec["t"] == 7.0


def test_invalid_probe_breaks_the_streak(tmp_path):
    box = {"r": {"reached": ["rival"]}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock(), fps=59.7275)
    frame = observe_each(c, PROBE_EVERY_FRAMES, CONFIRM_PROBES - 1)
    box["r"] = {"valid": False, "display": []}
    frame = observe_each(c, frame, 1)
    box["r"] = {"reached": ["rival"]}
    observe_each(c, frame, CONFIRM_PROBES - 1)
    assert c.milestones == {}


def test_single_probe_area_is_not_recorded(tmp_path):
    box = {"r": {}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=Clock(), fps=59.7275)
    box["r"] = {"area": {"id": "1", "label": "One"}}
    frame = observe_each(c, PROBE_EVERY_FRAMES, CONFIRM_PROBES)
    box["r"] = {"area": {"id": "2", "label": "Two"}}
    frame = observe_each(c, frame, 1)
    box["r"] = {"area": {"id": "1", "label": "One"}}
    observe_each(c, frame, 3)
    c.flush()
    assert [a["id"] for a in c.areas] == ["1"]


def test_area_stamped_with_first_probe_of_streak(tmp_path):
    clock, box = Clock(4.0), {"r": {"area": {"id": "5", "label": "Five"}}}
    c = ProgressCollector(tmp_path, probe_of(box), clock=clock, fps=59.7275)
    frame = PROBE_EVERY_FRAMES
    for _ in range(CONFIRM_PROBES):
        frame = observe_each(c, frame, 1)
        clock.advance(1)
    assert c.areas[0]["reached"]["t"] == 4
