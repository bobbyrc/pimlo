import pytest

from pimlo.buttons import Press
from pimlo.experiments.record import SCRIPT, RecordedStep, Recording, record_session


def test_recording_round_trip(tmp_path):
    r = Recording(idle=[{0xC000: 1}], steps=[RecordedStep(Press(frozenset({"A"}), 1, 0), {0xC000: 1}, {0xC000: 2}, b"png")])
    r.save(tmp_path / "r.json")
    assert Recording.load(tmp_path / "r.json") == r


def test_script_shape():
    assert len(SCRIPT) == 10 and all((p.hold, p.wait) == (16, 16) for p in SCRIPT)


@pytest.mark.rom
def test_record_session_real_rom(emu_at_start):
    rec = record_session(emu_at_start, SCRIPT[:2], idle_frames=10)
    assert len(rec.idle) == 10 and len(rec.steps) == 2
    assert len(rec.steps[0].before) == 0x2000 + 0x7F and rec.steps[0].screenshot_png[:4] == b"\x89PNG"
