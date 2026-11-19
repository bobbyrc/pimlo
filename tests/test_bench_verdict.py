"""Scoring and verdict for comparisons (benchmark.trial_score, sign_flip_p, guards, judge, CLI)."""

import json

import pytest

from pimlo.benchmark import (
    SCORE_KEYS,
    STAGE2_PAIRS,
    guards,
    judge,
    main,
    sign_flip_p,
    trial_score,
)


def _write_events(run_dir, events, progress_doc=None):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    if progress_doc is not None:
        (run_dir / "progress.json").write_text(json.dumps(progress_doc))
    return run_dir


# -- trial_score -------------------------------------------------------------------------------

def test_trial_score_stops_at_nth_turn(tmp_path):
    events = [
        {"t": 1, "kind": "turn_start", "screen_new": True},
        {"t": 2, "kind": "turn", "latency_s": 2.0},
        {"t": 3, "kind": "stuck"},
        {"t": 4, "kind": "turn_start", "screen_new": True},
        {"t": 5, "kind": "turn", "latency_s": 4.0},
        {"t": 6, "kind": "turn_start", "screen_new": False},
        {"t": 7, "kind": "turn", "latency_s": 6.0},
        # after the 3rd turn: must not count
        {"t": 8, "kind": "turn_start", "screen_new": True},
        {"t": 9, "kind": "stuck"},
        {"t": 10, "kind": "turn_failed"},
        {"t": 11, "kind": "turn", "latency_s": 100.0},
    ]
    run = _write_events(tmp_path / "run", events)
    score = trial_score(run, 3)
    assert set(score) == set(SCORE_KEYS)
    assert score["turns"] == 3
    assert score["new_screens"] == 2
    assert score["stuck"] == 1
    assert score["turn_failures"] == 0
    assert score["latency_median_s"] == 4.0


def test_trial_score_missing_folder(tmp_path):
    score = trial_score(tmp_path / "nope", 3)
    assert score == {"turns": 0, "new_screens": 0, "stuck": 0, "turn_failures": 0,
                     "latency_median_s": None, "areas": 0, "milestones": 0, "screen_memory_ok": True}


def test_trial_score_areas_and_milestones_count_truthy_reached(tmp_path):
    doc = {"areas": [{"reached": {"turns": 1}}, {"reached": None}, {"id": "x"}],
           "milestones": [{"reached": True}, {"reached": False}]}
    run = _write_events(tmp_path / "run", [], progress_doc=doc)
    score = trial_score(run, 5)
    assert score["areas"] == 1
    assert score["milestones"] == 1


def test_trial_score_non_list_progress_values_give_zero(tmp_path):
    run = _write_events(tmp_path / "run", [], progress_doc={"areas": "many", "milestones": 3})
    score = trial_score(run, 5)
    assert score["areas"] == 0
    assert score["milestones"] == 0


def test_trial_score_broken_progress_file_gives_zero(tmp_path):
    run = _write_events(tmp_path / "run", [{"kind": "turn", "latency_s": 1.0}])
    (run / "progress.json").write_text("{not json")
    score = trial_score(run, 5)
    assert score["turns"] == 1
    assert score["areas"] == 0
    assert score["milestones"] == 0


def test_trial_score_old_look_kind_counts_as_turn(tmp_path):
    events = [
        {"t": 1, "kind": "look_start", "screen_new": True},
        {"t": 2, "kind": "look", "latency_s": 3.0},
    ]
    run = _write_events(tmp_path / "run", events)
    score = trial_score(run, 1)
    assert score["turns"] == 1
    assert score["new_screens"] == 1
    assert score["latency_median_s"] == 3.0


def _screen_run(tmp_path, screens_doc, events=None):
    """Turn starts: new, turn, new, not new, turn. The 2nd turn ends the run at 3 turn starts."""
    events = events if events is not None else [
        {"t": 1, "kind": "turn_start", "screen_new": True},
        {"t": 2, "kind": "turn", "latency_s": 1.0},
        {"t": 3, "kind": "turn_start", "screen_new": True},
        {"t": 4, "kind": "turn_start", "screen_new": False},
        {"t": 5, "kind": "turn", "latency_s": 1.0},
    ]
    run = _write_events(tmp_path / "run", events)
    if screens_doc is not None:
        (run / "screens.json").write_text(json.dumps(screens_doc))
    return run


AGREE = {"version": 1, "turn": 3, "screens": [["aa", 1, 1, 1], ["bb", 1, 3, 3]]}


def test_trial_score_screen_memory_agrees(tmp_path):
    assert trial_score(_screen_run(tmp_path, AGREE), 2)["screen_memory_ok"] is True


def test_trial_score_screen_memory_one_row_fewer_disagrees(tmp_path):
    doc = {"version": 1, "turn": 3, "screens": [["aa", 1, 1, 1]]}
    assert trial_score(_screen_run(tmp_path, doc), 2)["screen_memory_ok"] is False


def test_trial_score_screen_memory_missing_file_disagrees(tmp_path):
    assert trial_score(_screen_run(tmp_path, None), 2)["screen_memory_ok"] is False


def test_trial_score_screen_memory_rows_after_cutoff_are_ignored(tmp_path):
    doc = {"version": 1, "turn": 9, "screens": [["aa", 1, 1, 1], ["bb", 1, 3, 3], ["cc", 1, 7, 7]]}
    assert trial_score(_screen_run(tmp_path, doc), 2)["screen_memory_ok"] is True


def test_trial_score_screen_memory_no_turn_starts_is_ok(tmp_path):
    run = _write_events(tmp_path / "run", [{"t": 1, "kind": "turn", "latency_s": 1.0}])
    assert trial_score(run, 1)["screen_memory_ok"] is True


# -- sign_flip_p -------------------------------------------------------------------------------

def test_sign_flip_p_all_positive():
    assert sign_flip_p([1, 1, 1]) == pytest.approx(1 / 8)


def test_sign_flip_p_empty():
    assert sign_flip_p([]) == 1.0


def test_sign_flip_p_all_zero():
    assert sign_flip_p([0, 0]) == 1.0


def test_sign_flip_p_symmetric():
    assert sign_flip_p([1, -1]) == pytest.approx(0.75)


def test_sign_flip_p_handles_a_full_stage():
    assert sign_flip_p([10] * STAGE2_PAIRS) == pytest.approx(1 / 2 ** STAGE2_PAIRS)


def test_sign_flip_p_matches_brute_force():
    import itertools
    import random
    rng = random.Random(7)
    for _ in range(50):
        diffs = [rng.choice([rng.randint(-30, 30), rng.uniform(-5, 5)]) for _ in range(rng.randint(1, 10))]
        obs = sum(diffs)
        brute = sum(1 for signs in itertools.product((1, -1), repeat=len(diffs))
                    if sum(s * d for s, d in zip(signs, diffs)) >= obs - 1e-9) / 2 ** len(diffs)
        assert sign_flip_p(diffs) == pytest.approx(brute)


# -- guards ------------------------------------------------------------------------------------

def _t(**over):
    base = {"turns": 100, "new_screens": 10, "stuck": 2, "turn_failures": 0,
            "latency_median_s": 10.0, "areas": 3, "milestones": 1}
    return {**base, **over}


def _all_ok(result):
    return all(v == "ok" for v in result.values())


def test_guards_all_ok_when_identical():
    assert _all_ok(guards([_t()], [_t()]))


def test_guards_stuck_fails_when_much_higher():
    result = guards([_t(stuck=5)], [_t(stuck=3)])
    assert result["stuck"].startswith("fail: stuck median 5 vs baseline 3")
    assert _all_ok({k: v for k, v in result.items() if k != "stuck"})


def test_guards_stuck_small_absolute_rise_is_ok():
    # 1.5 is 50% above 1, but the rise is under one stuck event
    assert guards([_t(stuck=1.5)], [_t(stuck=1)])["stuck"] == "ok"


def test_guards_areas_fail_when_lower():
    result = guards([_t(areas=2)], [_t(areas=3)])
    assert result["areas"].startswith("fail: areas")


def test_guards_milestones_fail_when_lower():
    result = guards([_t(milestones=0)], [_t(milestones=1)])
    assert result["milestones"].startswith("fail: milestones")


def test_guards_failures_fail_when_share_rises_past_five_points():
    result = guards([_t(turn_failures=10)], [_t(turn_failures=0)])
    assert result["failures"].startswith("fail: failure share")


def test_guards_latency_fails_when_30_percent_slower():
    result = guards([_t(latency_median_s=14.0)], [_t(latency_median_s=10.0)])
    assert result["latency"].startswith("fail: latency median 14 vs baseline 10")


def test_guards_screens_fail_when_a_baseline_trial_disagrees():
    result = guards([_t()], [_t(screen_memory_ok=False)])
    assert result["screens"] == "fail: screen memory disagrees with screen_new in 1 trial(s)"


def test_guards_screens_ok_when_missing_key():
    assert guards([_t()], [_t()])["screens"] == "ok"


def test_guards_ignore_none_values():
    assert guards([_t(latency_median_s=None), _t(latency_median_s=10.0)],
                  [_t(latency_median_s=10.0)])["latency"] == "ok"
    assert guards([_t(latency_median_s=None)], [_t(latency_median_s=10.0)])["latency"] == "ok"


# -- judge -------------------------------------------------------------------------------------

def _t_arm(arm, pair, stage, new, latency=10.0, done=True):
    return {"arm": arm, "pair": pair, "stage": stage, "done": done, "turns": 100,
            "new_screens": new, "stuck": 2, "turn_failures": 0,
            "latency_median_s": latency, "areas": 3, "milestones": 1}


def _trials(pairs, stage="tuning", v_latency=10.0):
    """pairs: (variant new_screens, baseline new_screens) per pair number from 1."""
    out = []
    for i, (v, b) in enumerate(pairs, 1):
        out.append(_t_arm("variant", i, stage, v, latency=v_latency))
        out.append(_t_arm("baseline", i, stage, b))
    return out


def _held_out(pairs):
    return _trials(pairs, stage="held_out")


def test_judge_five_tuning_pairs_is_undecided():
    result = judge(_trials([(50, 40)] * 5))
    assert result["verdict"] is None
    assert result["next"] == "tuning"
    assert result["reasons"] == ["5 of 6 tuning pairs"]


def test_judge_stage1_loss_on_nonpositive_mean():
    result = judge(_trials([(40, 50)] * 6))
    assert result["verdict"] == "loss"
    assert result["next"] is None


def test_judge_six_positive_pairs_wait_for_stage2():
    result = judge(_trials([(50, 40)] * 6))
    assert result["verdict"] is None
    assert result["next"] == "tuning"


def test_judge_full_stage2_of_positive_pairs_passes():
    result = judge(_trials([(50, 40)] * STAGE2_PAIRS))
    assert result["verdict"] is None
    assert result["next"] == "held_out"
    assert result["stages"]["tuning"]["p"] == pytest.approx(1 / 2 ** STAGE2_PAIRS)


def test_judge_held_out_confirms_win():
    trials = _trials([(50, 40)] * STAGE2_PAIRS) + _held_out([(50, 40)] * 6)
    result = judge(trials)
    assert result["verdict"] == "win"
    assert result["next"] is None


def test_judge_held_out_negative_is_inconclusive():
    trials = _trials([(50, 40)] * STAGE2_PAIRS) + _held_out([(40, 50)] * 6)
    result = judge(trials)
    assert result["verdict"] == "inconclusive"


MIXED = [1, 0, 2, -1, 1, 0, -1, 1, 0, 1, -1, 1] * 2  # first six sum to +3, all 24 to +8
assert len(MIXED) == STAGE2_PAIRS


def test_judge_small_mixed_diffs_are_inconclusive():
    diffs = MIXED
    result = judge(_trials([(40 + d, 40) for d in diffs]))
    assert result["verdict"] == "inconclusive"
    assert result["next"] is None


def test_judge_aa_six_negative_pairs_do_not_stop_at_stage1():
    result = judge(_trials([(40, 50)] * 6), aa=True)
    assert result["verdict"] is None
    assert result["next"] == "tuning"


def test_judge_aa_full_stage_of_mixed_pairs_inconclusive():
    diffs = MIXED
    result = judge(_trials([(40 + d, 40) for d in diffs]), aa=True)
    assert result["verdict"] == "inconclusive"


def test_judge_aa_full_stage_negative_mean_is_loss():
    diffs = [-3, 1] * (STAGE2_PAIRS // 2)
    result = judge(_trials([(40 + d, 40) for d in diffs]), aa=True)
    assert result["verdict"] == "loss"


def test_judge_ignores_incomplete_pair():
    trials = _trials([(50, 40)] * 5)
    trials.append(_t_arm("variant", 6, "tuning", 50))
    trials.append(_t_arm("baseline", 6, "tuning", 40, done=False))
    result = judge(trials)
    assert result["verdict"] is None
    assert result["reasons"] == ["5 of 6 tuning pairs"]


def test_judge_stage1_guard_failure_is_loss():
    result = judge(_trials([(50, 40)] * 6, v_latency=20.0))
    assert result["verdict"] == "loss"
    assert any(r.startswith("stage 1 guard latency") for r in result["reasons"])


def test_judge_stage1_screen_memory_failure_is_loss():
    trials = _trials([(50, 40)] * 6)
    trials[0]["screen_memory_ok"] = False  # pair 1, variant arm
    result = judge(trials)
    assert result["verdict"] == "loss"
    assert any(r.startswith("stage 1 guard screens:") for r in result["reasons"])


# -- verdict CLI -------------------------------------------------------------------------------

def test_verdict_cli_prints_recomputed_verdict(tmp_path, capsys):
    result_dir = tmp_path / "cmp"
    trials = []
    for pair in range(1, 7):
        for arm, screens in (("variant", 3), ("baseline", 1)):
            folder = result_dir / "runs" / f"{arm}-{pair:02d}"
            events = []
            for i in range(3):
                events.append({"t": i, "kind": "turn_start", "screen_new": i < screens})
                events.append({"t": i, "kind": "turn", "latency_s": 1.0})
            _write_events(folder, events)
            (folder / "screens.json").write_text(json.dumps(
                {"version": 1, "turn": 3, "screens": [[f"k{i}", 1, i + 1, i + 1] for i in range(screens)]}))
            trials.append({"arm": arm, "pair": pair, "stage": "tuning", "done": True})
    (result_dir / "result.json").write_text(json.dumps(
        {"turns": 3, "variant": {"x": True}, "verdict": None, "trials": trials}))

    main(["verdict", str(result_dir)])
    out = json.loads(capsys.readouterr().out)
    assert out["verdict"] is None
    assert out["stored_verdict"] is None
    assert out["matches"] is True
    assert out["reasons"] == [f"6 of {STAGE2_PAIRS} tuning pairs"]
    assert out["stages"]["tuning"]["pairs"] == 6
    assert out["stages"]["tuning"]["mean_diff"] == 2
