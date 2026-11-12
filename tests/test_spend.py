import json
from datetime import datetime

import pytest

from pimlo.spend import DEFAULT_CAP_USD, Spend


def at(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp()


def test_totals_for_today_and_run(tmp_path):
    clock = [at("2026-11-11T12:00:00Z")]
    s = Spend(tmp_path / "spend.json", "run-a", now=lambda: clock[0])
    s.add(1.5)
    s.add(0.25)
    assert s.today() == 1.75
    assert s.run_total() == 1.75


def test_two_runs_share_the_file(tmp_path):
    path = tmp_path / "spend.json"
    clock = [at("2026-11-11T12:00:00Z")]
    now = lambda: clock[0]  # noqa: E731
    Spend(path, "run-a", now=now).add(1.0)
    Spend(path, "run-b", now=now).add(2.0)
    a = Spend(path, "run-a", now=now)
    b = Spend(path, "run-b", now=now)
    assert a.today() == 3.0 and a.run_total() == 1.0
    assert b.today() == 3.0 and b.run_total() == 2.0


def test_utc_day_rollover_resets_today_only(tmp_path):
    clock = [at("2026-11-11T23:59:59Z")]
    s = Spend(tmp_path / "spend.json", "run-a", now=lambda: clock[0])
    s.add(2.0)
    assert s.today() == 2.0
    clock[0] = at("2026-11-12T00:00:01Z")
    assert s.today() == 0.0
    assert s.run_total() == 2.0
    assert s.snapshot()["day"] == "2026-11-12"


def test_totals_and_cap_persist_across_instances(tmp_path):
    path = tmp_path / "spend.json"
    clock = [at("2026-11-11T12:00:00Z")]
    now = lambda: clock[0]  # noqa: E731
    first = Spend(path, "run-a", now=now)
    first.add(3.0)
    first.set_cap(25)
    again = Spend(path, "run-a", now=now)
    assert again.today() == 3.0
    assert again.run_total() == 3.0
    assert again.cap() == 25.0


def test_file_has_the_designed_shape(tmp_path):
    path = tmp_path / "spend.json"
    clock = [at("2026-11-11T12:00:00Z")]
    s = Spend(path, "run-a", now=lambda: clock[0])
    s.add(1.5)
    data = json.loads(path.read_text())
    assert data == {"cap_usd": 10.0, "days": {"2026-11-11": 1.5}, "runs": {"run-a": 1.5}}


@pytest.mark.parametrize("bad", [True, False, -1, -0.5, float("nan"), float("inf"), 10001, "5", None])
def test_set_cap_rejects_bad_values(tmp_path, bad):
    s = Spend(tmp_path / "spend.json", "run-a", now=lambda: 0.0)
    with pytest.raises(ValueError):
        s.set_cap(bad)


@pytest.mark.parametrize("good", [0, 10000, 2.5])
def test_set_cap_accepts_bounds(tmp_path, good):
    s = Spend(tmp_path / "spend.json", "run-a", now=lambda: 0.0)
    s.set_cap(good)
    assert s.cap() == good


def test_over_cap_is_true_at_exactly_the_cap(tmp_path):
    clock = [at("2026-11-11T12:00:00Z")]
    s = Spend(tmp_path / "spend.json", "run-a", now=lambda: clock[0])
    s.set_cap(2.0)
    s.add(1.0)
    assert s.over_cap() is False
    s.add(1.0)
    assert s.over_cap() is True


def test_default_cap(tmp_path):
    s = Spend(tmp_path / "missing.json", "run-a", now=lambda: 0.0)
    assert s.cap() == 10.0 == DEFAULT_CAP_USD


def test_corrupt_file_falls_back_to_defaults(tmp_path):
    path = tmp_path / "spend.json"
    path.write_text("{not json")
    s = Spend(path, "run-a", now=lambda: at("2026-11-11T12:00:00Z"))
    assert s.cap() == 10.0
    assert s.today() == 0.0
    assert s.run_total() == 0.0


def test_non_dict_and_wrong_typed_fields_use_defaults(tmp_path):
    path = tmp_path / "spend.json"
    path.write_text("[1, 2]")
    assert Spend(path, "run-a", now=lambda: 0.0).cap() == 10.0

    path.write_text(json.dumps({"cap_usd": "high", "days": [1], "runs": {"run-a": "x", "run-b": 2.0}}))
    s = Spend(path, "run-a", now=lambda: at("2026-11-11T12:00:00Z"))
    assert s.cap() == 10.0
    assert s.today() == 0.0
    assert s.run_total() == 0.0
    assert Spend(path, "run-b", now=lambda: at("2026-11-11T12:00:00Z")).run_total() == 2.0


def test_zero_and_invalid_adds_do_nothing(tmp_path):
    path = tmp_path / "spend.json"
    s = Spend(path, "run-a", now=lambda: 0.0)
    assert s.add(0) is None
    assert s.add(-1) is None
    assert s.add(float("nan")) is None
    assert not path.exists()


def test_add_returns_error_string_when_parent_is_a_file(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    s = Spend(blocker / "spend.json", "run-a", now=lambda: at("2026-11-11T12:00:00Z"))
    err = s.add(1.0)
    assert isinstance(err, str) and err
    assert s.today() == 1.0
    assert s.run_total() == 1.0


def test_snapshot_keys_and_values(tmp_path):
    s = Spend(tmp_path / "spend.json", "run-a", now=lambda: at("2026-11-11T12:00:00Z"))
    s.add(1.23456789)
    assert s.snapshot() == {"day": "2026-11-11", "today_usd": 1.234568,
                            "run_usd": 1.234568, "cap_usd": 10.0}


def test_huge_integer_entry_is_ignored(tmp_path):
    path = tmp_path / "spend.json"
    path.write_text(json.dumps({"cap_usd": 5, "days": {"2026-11-11": 10**400}, "runs": {}}))
    s = Spend(path, "run-a", now=lambda: at("2026-11-11T12:00:00Z"))
    assert s.today() == 0.0
    assert s.cap() == 5.0


def test_set_cap_keeps_old_value_when_save_fails(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    s = Spend(blocker / "spend.json", "run-a", now=lambda: 0.0)
    old = s.cap()
    with pytest.raises(OSError):
        s.set_cap(2.0)
    assert s.cap() == old
