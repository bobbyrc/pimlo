import json
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo import journey
from pimlo.journey import JOURNEY_DIR, Journey, load_thumb


def _noise(seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, (144, 160, 3), dtype=np.uint8)


def test_new_screens_kept_and_repeat_or_blank_refused(tmp_path):
    j = Journey(tmp_path)
    assert j.consider(_noise(1), 1.0) is True
    assert j.consider(_noise(2), 2.0) is True
    assert j.consider(_noise(1), 3.0) is False  # same screen again
    assert j.consider(np.full((144, 160, 3), 128, np.uint8), 4.0) is False  # flat, blank
    assert len(j) == 2
    assert sorted(p.name for p in (tmp_path / JOURNEY_DIR).glob("*.png")) == ["000000.png", "000001.png"]
    assert not list((tmp_path / JOURNEY_DIR).glob("*.tmp"))


def test_bad_input_is_refused_without_raising(tmp_path):
    j = Journey(tmp_path)
    assert j.consider(None, 1.0) is False
    assert j.consider(np.zeros((144, 160), np.uint8), 1.0) is False
    assert j.consider(np.zeros((144, 160, 4), np.uint8), 1.0) is False
    assert j.consider(np.zeros((0, 160, 3), np.uint8), 1.0) is False
    assert len(j) == 0


def test_reload_keeps_items_and_picks(tmp_path):
    j = Journey(tmp_path)
    for seed in (1, 2, 3):
        assert j.consider(_noise(seed), float(seed))
    before = j.picks()
    again = Journey(tmp_path)
    assert len(again) == 3
    assert again.picks() == before
    assert again.consider(_noise(4), 4.0)
    assert again.picks()[-1].endswith("000003.png")


def test_malformed_index_loads_empty_without_raising(tmp_path):
    d = tmp_path / JOURNEY_DIR
    d.mkdir()
    for content in ["not json", json.dumps({"version": 2, "items": []}), json.dumps([1, 2]),
                    json.dumps({"version": 1, "items": [{"file": "../x.png", "fp": "zz", "t": 1}]})]:
        (d / "index.json").write_text(content)
        assert len(Journey(tmp_path)) == 0


def test_missing_png_items_are_skipped(tmp_path):
    j = Journey(tmp_path)
    assert j.consider(_noise(1), 1.0)
    (tmp_path / JOURNEY_DIR / "000000.png").unlink()
    assert len(Journey(tmp_path)) == 0


def test_huge_time_in_index_is_skipped_without_raising(tmp_path):
    j = Journey(tmp_path)
    assert j.consider(_noise(1), 1.0)
    index = tmp_path / JOURNEY_DIR / "index.json"
    item = json.loads(index.read_text())["items"][0]
    index.write_text('{"version": 1, "items": [{"file": "%s", "fp": "%s", "t": %s}]}'
                     % (item["file"], item["fp"], "9" * 400))
    assert len(Journey(tmp_path)) == 0


def test_huge_time_passed_to_consider_is_refused_and_leaves_no_file(tmp_path):
    assert Journey(tmp_path).consider(_noise(1), 10**400) is False
    assert not list((tmp_path / JOURNEY_DIR).glob("*.png"))


def test_failed_save_leaves_no_tmp_and_returns_false(tmp_path, monkeypatch):
    def partial_then_fail(self, fp, *args, **kwargs):
        Path(fp).write_bytes(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(Image.Image, "save", partial_then_fail)
    assert Journey(tmp_path).consider(_noise(1), 1.0) is False
    assert not list((tmp_path / JOURNEY_DIR).glob("*.tmp"))
    assert not list((tmp_path / JOURNEY_DIR).glob("*.png"))


def test_large_frame_saved_within_thumb_bounds(tmp_path):
    frame = np.random.default_rng(5).integers(0, 256, (576, 640, 3), dtype=np.uint8)
    assert Journey(tmp_path).consider(frame, 1.0)
    with Image.open(tmp_path / JOURNEY_DIR / "000000.png") as im:
        assert im.width <= 320 and im.height <= 288


def test_picks_spread_evenly_oldest_first_newest_last(tmp_path):
    j = Journey(tmp_path)
    j.items = [{"file": f"{i:06d}.png", "fp": f"{i:016x}", "t": float(i)} for i in range(10)]
    picks = j.picks(7)
    assert len(picks) == 7
    assert picks[0].endswith("000000.png")
    assert picks[-1].endswith("000009.png")
    assert list(j.picks(20)) == [str(tmp_path / JOURNEY_DIR / f"{i:06d}.png") for i in range(10)]


def test_cap_drops_every_second_and_deletes_files(tmp_path, monkeypatch):
    monkeypatch.setattr(journey, "JOURNEY_MIN_BITS", 1)
    monkeypatch.setattr(journey, "JOURNEY_MAX", 8)
    calls = iter(range(100))
    monkeypatch.setattr(journey, "fingerprint", lambda frame: (next(calls) << 8) | 0xFF)
    j = Journey(tmp_path)
    for i in range(9):
        assert j.consider(_noise(i), float(i))
    assert len(j) == 5
    assert j.items[-1]["file"] == "000008.png"
    on_disk = sorted(p.name for p in (tmp_path / JOURNEY_DIR).glob("*.png"))
    assert on_disk == sorted(item["file"] for item in j.items)
    assert len(Journey(tmp_path)) == 5


def test_load_thumb_fits_keeping_aspect_and_none_for_non_image(tmp_path):
    path = tmp_path / "a.png"
    Image.new("RGB", (160, 144), (10, 20, 30)).save(path)
    thumb = load_thumb(str(path), 92, 82)
    assert thumb is not None and thumb.size == (91, 82)
    bad = tmp_path / "bad.png"
    bad.write_text("nope")
    assert load_thumb(str(bad), 92, 82) is None
    assert load_thumb(str(tmp_path / "missing.png"), 92, 82) is None
