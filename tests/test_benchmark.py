"""Benchmark CLI: reads run folders (collector and pre-collector) and must never write to them."""

import json
from pathlib import Path

from pimlo import benchmark, progress
from pimlo.benchmark import analyze, fmt_dur, main, render
from pimlo.platform import Platform
from pimlo.runs import Game


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _write_run(run_dir, *, game=None, name="Run", events=()):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(
        json.dumps({"id": run_dir.name, "name": name, "game": game, "created": 0}))
    if events:
        (run_dir / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return run_dir


def _fingerprint(d):
    return sorted((str(p.relative_to(d)), p.stat().st_size, p.stat().st_mtime_ns)
                  for p in d.rglob("*") if p.is_file())


CATALOG = [{"id": "m1", "label": "First", "kind": "story"}]


def _probe_fn(memory):
    v = memory[0xC000]
    return {"state": {"v": v}, "display": [{"key": "v", "label": "Value", "value": str(v)}],
            "position": [0, v, 0], "area": {"id": "0", "label": "Start"}, "phase": "overworld",
            "reached": ["m1"] if v >= 2 else []}


def test_collector_run_reports_totals_and_milestone(tmp_path):
    run = _write_run(tmp_path / "coll", name="Alpha", game="X-GameBoy")
    clock = FakeClock()
    c = progress.ProgressCollector(run, progress.Probe(_probe_fn, CATALOG), clock=clock, fps=59.7275)
    clock.t = 0
    c.on_event("start", {})
    clock.t = 5
    c.on_event("turn", {"presses": 2})
    clock.t = 10
    c.observe(8, {0xC000: 1})
    clock.t = 15
    c.on_event("turn", {"presses": 2})
    clock.t = 20
    c.observe(16, {0xC000: 2})  # m1 reached: 2 turns, 20 s
    clock.t = 25
    c.on_event("turn", {"presses": 2})
    clock.t = 30
    c.observe(24, {0xC000: 2})
    c.observe(32, {0xC000: 2})
    c.flush()
    before = _fingerprint(run)

    rep = analyze(run, {})
    assert _fingerprint(run) == before
    assert rep["source"] == "collector"
    assert rep["totals"]["turns"] == 3
    assert rep["milestones"][0]["reached"] == {"turns": 2, "wall_s": 20.0, "approx": False}
    text = render([rep])
    assert "Alpha" in text
    assert "## Time to milestone" in text
    assert "First" in text
    assert "2 turns" in text


def test_pre_collector_run_without_game(tmp_path):
    run = _write_run(tmp_path / "old", name="Old", game="X-GameBoy", events=[
        {"t": 1000.0, "kind": "start"},
        {"t": 1040.0, "kind": "look", "presses": 3},
        {"t": 1080.0, "kind": "look", "presses": 3},
        {"t": 1120.0, "kind": "look", "presses": 3},
    ])
    rep = analyze(run, {})
    assert rep["source"] == "snapshots"
    assert rep["totals"]["turns"] == 3
    assert rep["totals"]["wall_s"] == 120
    assert rep["totals"]["emulated_estimated"] is True
    assert any("X-GameBoy" in n for n in rep["notes"])
    text = render([rep])
    assert "| Steps | — |" in text


class FakeEmu:
    platform = Platform(("A",), 60.0, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

    def __init__(self):
        self.blob = b""
        self.closed = False

    def restore(self, blob):
        self.blob = blob

    def read_memory(self, addr, n):
        data = bytearray(n)
        if addr == 0xC000:
            data[0] = self.blob[0]
        return bytes(data)

    def close(self):
        self.closed = True


def test_snapshot_path_without_memory_map_gives_no_milestones(tmp_path, monkeypatch):
    mod_name = "bench_nomap_probe_mod"
    (tmp_path / f"{mod_name}.py").write_text(
        "CATALOG = [{'id': 'm1', 'label': 'First', 'kind': 'story'}]\n"
        "def probe(memory):\n"
        "    return {'reached': ['m1']}\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    integ = tmp_path / "integ"
    integ.mkdir()
    (integ / "progress_probe.json").write_text(json.dumps({"module": mod_name}))
    rom = tmp_path / "rom.gb"
    rom.write_bytes(b"x")
    game = Game(id="Fake-GameBoy", integration_dir=integ, rom_path=rom, supported=True)

    run = _write_run(tmp_path / "snap", name="Snap", game="Fake-GameBoy", events=[
        {"t": 900, "kind": "start"},
        {"t": 950, "kind": "look", "presses": 1},
    ])
    (run / "snapshot-1000.state").write_bytes(b"\x00")

    class NoMapEmu(FakeEmu):
        platform = Platform(("A",), 60.0, 160, 144)

    emu = NoMapEmu()
    rep = analyze(run, {"Fake-GameBoy": game}, emu_factory=lambda g, work: emu)
    assert "no memory map for this game's emulator: no milestones" in rep["notes"]
    assert rep["milestones"] == []
    assert emu.closed


def test_snapshot_path_finds_milestone_from_snapshots(tmp_path, monkeypatch):
    mod_name = "bench_fake_probe_mod"
    (tmp_path / f"{mod_name}.py").write_text(
        "CATALOG = [{'id': 'm1', 'label': 'First', 'kind': 'story'}]\n"
        "def probe(memory):\n"
        "    return {'state': {}, 'display': [{'key': 'k', 'label': 'Badges', 'value': '1'}],\n"
        "            'position': [0, 0, 0], 'area': {'id': '0', 'label': 'Start'},\n"
        "            'phase': 'overworld', 'reached': ['m1'] if memory[0xC000] == 1 else []}\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    integ = tmp_path / "integ"
    integ.mkdir()
    (integ / "progress_probe.json").write_text(json.dumps({"module": mod_name}))
    rom = tmp_path / "rom.gb"
    rom.write_bytes(b"x")
    game = Game(id="Fake-GameBoy", integration_dir=integ, rom_path=rom, supported=True)

    run = _write_run(tmp_path / "snap", name="Snap", game="Fake-GameBoy", events=[
        {"t": 900, "kind": "start"},
        {"t": 950, "kind": "look", "presses": 1},
        {"t": 1500, "kind": "look", "presses": 1},
        {"t": 1900, "kind": "look", "presses": 1},
        {"t": 2500, "kind": "look", "presses": 1},
    ])
    (run / "snapshot-1000.state").write_bytes(b"\x00")
    (run / "snapshot-2000.state").write_bytes(b"\x01")
    before = _fingerprint(run)

    emu = FakeEmu()
    calls = []

    def factory(g, work):
        calls.append(g.id)
        return emu

    rep = analyze(run, {"Fake-GameBoy": game}, emu_factory=factory)
    assert _fingerprint(run) == before
    assert calls == ["Fake-GameBoy"]
    assert emu.closed
    assert rep["milestones"][0]["reached"] == {"turns": 3, "wall_s": 1000.0, "approx": True}
    assert len(rep["curve"]) == 2
    assert rep["curve"][0]["milestones"] == 0
    assert rep["curve"][1]["milestones"] == 1
    assert rep["display"] == [{"key": "k", "label": "Badges", "value": "1"}]
    text = render([rep])
    assert "≤ 3 turns" in text
    # totals say 4 turns, so only checkpoint 10 is shown, and 10 > 4 gives "—"
    assert "| 10 | — |" in text


def test_curve_cell_rule_unknown_before_oldest_snapshot():
    totals = {k: 0 for k in benchmark.TOTAL_KEYS}
    totals["turns"] = 40
    rep = {"id": "a", "name": "A", "game": None, "source": "snapshots", "totals": totals,
           "display": [], "milestones": [], "areas": None, "notes": [],
           "curve": [{"turns": 20, "wall_s": 1.0, "milestones": 2, "areas": None}]}
    text = render([rep])
    assert "| 10 | ? |" in text
    assert "| 25 | ≤ 2 |" in text
    assert "| 50 | — |" in text


def test_main_report_prints_summary(tmp_path, capsys):
    run_a = _write_run(tmp_path / "a", name="Alpha", game=None,
                       events=[{"t": 1.0, "kind": "start"}, {"t": 2.0, "kind": "look"}])
    run_b = _write_run(tmp_path / "b", name="Beta", game=None,
                       events=[{"t": 1.0, "kind": "start"}])
    roms = tmp_path / "roms"
    roms.mkdir()
    games = tmp_path / "games"
    games.mkdir()
    main(["report", str(run_a), str(run_b),
          "--roms-dir", str(roms), "--games-root", str(games)])
    out = capsys.readouterr().out
    assert "## Summary" in out
    assert "| Measure | Alpha | Beta |" in out


def test_fmt_dur():
    assert fmt_dur(0) == "0:00:00"
    assert fmt_dur(3725.4) == "1:02:05"
    assert fmt_dur(None) == "—"


def test_snapshot_path_with_raising_probe_reports_note_and_unreached(tmp_path, monkeypatch):
    mod_name = "bench_raising_probe_mod"
    (tmp_path / f"{mod_name}.py").write_text(
        "CATALOG = [{'id': 'm1', 'label': 'First', 'kind': 'story'}]\n"
        "def probe(memory):\n"
        "    raise RuntimeError('probe broke')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    integ = tmp_path / "integ"
    integ.mkdir()
    (integ / "progress_probe.json").write_text(json.dumps({"module": mod_name}))
    rom = tmp_path / "rom.gb"
    rom.write_bytes(b"x")
    game = Game(id="Fake-GameBoy", integration_dir=integ, rom_path=rom, supported=True)

    run = _write_run(tmp_path / "snap", name="Snap", game="Fake-GameBoy", events=[
        {"t": 900, "kind": "start"},
        {"t": 950, "kind": "look", "presses": 1},
        {"t": 1500, "kind": "look", "presses": 1},
    ])
    (run / "snapshot-1000.state").write_bytes(b"\x00")
    (run / "snapshot-2000.state").write_bytes(b"\x01")
    emu = FakeEmu()

    rep = analyze(run, {"Fake-GameBoy": game}, emu_factory=lambda g, work: emu)
    assert "progress probe failed: probe broke" in rep["notes"]
    assert rep["milestones"][0]["reached"] is None
    assert emu.closed


DATA = Path(__file__).parent / "data"


def _collector_run(tmp_path, doc, history):
    run = _write_run(tmp_path / "coll-doc", name="Live", game=None)
    (run / progress.PROGRESS_FILE).write_text(json.dumps(doc))
    (run / progress.HISTORY_FILE).write_text("".join(json.dumps(x) + "\n" for x in history))
    return run


def test_v1_progress_doc_is_read(tmp_path):
    doc = json.loads((DATA / "progress_v1_live.json").read_text(encoding="utf-8"))
    run = _collector_run(tmp_path, doc, [
        {"t": 1.0, "wall_s": 10.0, "looks": 10, "milestones": 0, "areas": 1},
        {"t": 2.0, "wall_s": 20.0, "looks": 20, "milestones": 0, "areas": 1},
        {"t": 3.0, "wall_s": 30.0, "turns": 30, "milestones": 1, "areas": 1},
        {"t": 4.0, "wall_s": 40.0, "turns": 40, "milestones": 1, "areas": 1},
    ])
    rep = analyze(run, {})
    assert rep["source"] == "collector"
    assert rep["totals"]["turns"] == doc["totals"]["looks"]
    assert rep["totals"]["turn_failures"] == doc["totals"]["look_failures"]
    got = next(m for m in rep["milestones"] if m["id"] == "got_starter")
    assert got["reached"]["turns"] == 7897
    assert [p["turns"] for p in rep["curve"]] == [10, 20, 30, 40]
    text = render([rep])
    assert f"| Turns | {doc['totals']['looks']} |" in text
    assert f"| Turn failures | {doc['totals']['look_failures']} |" in text
    assert "7897 turns" in text


def test_v2_progress_doc_is_read(tmp_path):
    doc = {"version": 2, "totals": {"turns": 5, "turn_failures": 1, "wall_s": 5.0,
                                    "emulated_s": 5.0, "emulated_estimated": False, "frames": 300,
                                    "escalations": 0, "presses": 0, "fast_presses": 0, "stuck": 0,
                                    "sessions": 1, "steps": 0},
           "display": [], "phases": {}, "state": {}, "game_probe": False, "probe_error": None,
           "milestones": [{"id": "m1", "label": "First", "kind": "story",
                           "reached": {"turns": 4, "wall_s": 4.0, "emulated_s": 4.0,
                                       "presses": 0, "t": 0}}],
           "areas": []}
    run = _collector_run(tmp_path, doc, [
        {"t": 1.0, "wall_s": 10.0, "turns": 10, "milestones": 0, "areas": None},
        {"t": 2.0, "wall_s": 20.0, "turns": 20, "milestones": 1, "areas": None},
    ])
    rep = analyze(run, {})
    assert rep["source"] == "collector"
    assert rep["totals"]["turns"] == 5
    assert rep["totals"]["turn_failures"] == 1
    assert rep["milestones"][0]["reached"] == {"turns": 4, "wall_s": 4.0, "approx": False}
    assert [p["turns"] for p in rep["curve"]] == [10, 20]


def test_unknown_version_falls_back(tmp_path):
    run = _collector_run(tmp_path, {"version": 3, "totals": {}, "milestones": [], "areas": []}, [])
    assert analyze(run, {})["source"] != "collector"


def test_events_only_mixed_kinds(tmp_path):
    run = _write_run(tmp_path / "mixed", name="Mixed", game=None)
    (run / "events.jsonl").write_bytes((DATA / "events_mixed.jsonl").read_bytes())
    totals = analyze(run, {})["totals"]
    assert totals["turns"] == 3
    assert totals["turn_failures"] == 2
    assert totals["stuck"] == 2
    assert totals["sessions"] == 2
