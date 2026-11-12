import numpy as np

from pimlo.buttons import Press
from pimlo.stuck import StuckFlag

A = Press(frozenset({"A"}), 4, 0)
B = Press(frozenset({"B"}), 4, 0)


def test_repeat_trip():
    flag = StuckFlag(repeat_limit=3, unchanged_limit=100)
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)
    assert not flag.tripped()
    flag.on_press_outcome(A, False)
    assert flag.tripped()


def test_different_press_breaks_repeat_run():
    flag = StuckFlag(repeat_limit=3, unchanged_limit=100)
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(B, False)
    flag.on_press_outcome(A, False)
    assert not flag.tripped()


def test_six_changed_identical_presses_never_trip_repeat():
    flag = StuckFlag(repeat_limit=6, unchanged_limit=100)
    for _ in range(20):
        flag.on_press(A, True, False)
        flag.on_press_outcome(A, True)
    assert not flag.tripped()


def test_unknown_outcome_counts_as_repeat():
    flag = StuckFlag(repeat_limit=6, unchanged_limit=100)
    for _ in range(5):
        flag.on_press(A, False, False)
        flag.on_press_outcome(A, None)
    assert not flag.tripped()
    flag.on_press(A, False, False)
    flag.on_press_outcome(A, None)
    assert flag.tripped()
    assert flag.reason == "repeat"


def test_changed_press_breaks_repeat_run():
    flag = StuckFlag(repeat_limit=6, unchanged_limit=100)
    for _ in range(5):
        flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, True)
    for _ in range(5):
        flag.on_press_outcome(A, False)
    assert not flag.tripped()
    flag.on_press_outcome(A, False)
    assert flag.tripped()
    assert flag.reason == "repeat"


def test_on_press_alone_never_trips_repeat():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100)
    for _ in range(20):
        flag.on_press(A, True, True)
    assert not flag.tripped()


def test_unchanged_trip():
    flag = StuckFlag(repeat_limit=100, unchanged_limit=3)
    flag.on_press(A, False, False)
    flag.on_press(B, False, False)
    assert not flag.tripped()
    flag.on_press(A, False, False)
    assert flag.tripped()


def test_change_resets_unchanged_run():
    flag = StuckFlag(repeat_limit=100, unchanged_limit=3)
    flag.on_press(A, False, False)
    flag.on_press(B, False, False)
    flag.on_press(A, False, True)  # a named value changed
    flag.on_press(B, False, False)
    flag.on_press(A, False, False)
    assert not flag.tripped()


def test_on_progress_resets_counters():
    flag = StuckFlag(repeat_limit=3, unchanged_limit=100)
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)
    flag.on_progress()
    flag.on_press_outcome(A, False)
    assert not flag.tripped()
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)
    assert flag.tripped()


def test_on_progress_clears_trip_count():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100)
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)  # trip 1
    flag.on_progress()
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)  # trip 2, but progress happened in between
    assert not flag.escalate()


def test_escalate_only_after_two_trips_without_progress():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100)
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)
    flag.tripped()  # the bot consumed trip 1
    assert not flag.escalate()
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)  # trip 2
    assert flag.escalate()


def test_escalate_resets_after_returning_true():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100)
    for _ in range(2):
        flag.on_press_outcome(A, False)
        flag.on_press_outcome(A, False)
    assert flag.escalate()
    assert not flag.escalate()
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)  # one trip only
    assert not flag.escalate()


def test_tripped_is_one_shot():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100)
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)
    assert flag.tripped()
    assert not flag.tripped()


def test_signature_same_frame_same_string_different_frame_differs():
    flag = StuckFlag()
    frame = np.zeros((144, 160, 3), dtype=np.uint8)
    same = frame.copy()
    other = frame.copy()
    other[10, 10, 0] = 1
    assert flag.signature(frame) == flag.signature(same)
    assert flag.signature(frame) != flag.signature(other)


def test_goal_trip():
    flag = StuckFlag(goal_limit=3)
    flag.on_turn("g")
    flag.on_turn("g")
    assert not flag.tripped()
    flag.on_turn("g")
    assert flag.tripped()
    assert flag.reason == "goal"


def test_goal_change_restarts_count():
    flag = StuckFlag(goal_limit=3)
    flag.on_turn("g")
    flag.on_turn("g")
    flag.on_turn("h")
    flag.on_turn("h")
    assert not flag.tripped()
    flag.on_turn("h")
    assert flag.tripped()


def test_every_goal_limit_turns_trips_again():
    flag = StuckFlag(goal_limit=2)
    results = []
    for _ in range(6):
        flag.on_turn("g")
        results.append(flag.tripped())
    assert results == [False, True, False, True, False, True]


def test_on_progress_does_not_reset_goal_age():
    flag = StuckFlag(goal_limit=3)
    flag.on_turn("g")
    flag.on_turn("g")
    flag.on_progress()
    flag.on_turn("g")
    assert flag.tripped()


def test_two_goal_trips_without_progress_escalate():
    flag = StuckFlag(goal_limit=1)
    flag.on_turn("g")
    flag.on_turn("g")
    assert flag.escalate()


def test_press_trip_reasons():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100)
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)
    assert flag.reason == "repeat"
    flag = StuckFlag(repeat_limit=100, unchanged_limit=2)
    flag.on_press(A, False, False)
    flag.on_press(B, False, False)
    assert flag.reason == "unchanged"
    flag = StuckFlag(repeat_limit=2, unchanged_limit=2)
    flag.on_press(A, False, False)
    flag.on_press_outcome(A, False)
    flag.on_press(A, False, False)  # both limits hit by this press: the unchanged trip comes first
    flag.on_press_outcome(A, False)  # its trip reset the repeat count, so no repeat trip yet
    assert flag.reason == "unchanged"


def test_empty_goal_counts():
    flag = StuckFlag(goal_limit=3)
    for _ in range(3):
        flag.on_turn("")
    assert flag.tripped()


def test_rewording_keeps_goal_count():
    flag = StuckFlag(goal_limit=3)
    flag.on_turn("Find the exit door of this room")
    flag.on_turn("Find the exit door of the room")
    flag.on_turn("find an exit door of this room")
    assert flag.tripped()
    assert flag.reason == "goal"


def test_different_topic_restarts_count():
    flag = StuckFlag(goal_limit=3)
    flag.on_turn("Find the exit door of this room")
    flag.on_turn("Find the exit door of this room")
    flag.on_turn("Talk to the person at the desk")
    assert flag.goal_age == 1
    assert flag.goal_trips == 0


def test_goal_trips_count_all_reasons_and_survive_progress():
    flag = StuckFlag(repeat_limit=2, unchanged_limit=100, goal_limit=1000)
    flag.on_turn("explore the cave")
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)
    assert flag.goal_trips == 1
    flag.on_progress()
    assert flag.goal_trips == 1
    flag.on_press_outcome(A, False)
    flag.on_press_outcome(A, False)
    assert flag.goal_trips == 2
    flag.on_turn("open the menu and look")
    assert flag.goal_trips == 0


def test_goal_trip_does_not_reset_goal_age():
    flag = StuckFlag(goal_limit=2)
    for _ in range(4):
        flag.on_turn("g")
    assert flag.goal_age == 4
    assert flag.goal_trips == 2


def test_empty_goal_never_matches_a_topic():
    flag = StuckFlag(goal_limit=3)
    flag.on_turn("")
    flag.on_turn("")
    flag.on_turn("explore the cave")
    assert flag.goal_age == 1


# night-bench CONTROL first-run-20261110-003012, 2026-11-10 01:03-01:51: 159 turns, then the same goal shortened; 49 stuck trips in all
def test_reworded_goal_from_a_real_run_keeps_its_count():
    flag = StuckFlag(goal_limit=10**6)
    for i in range(159):
        flag.on_turn("Select badge #2 and see what happens")
        if i % 20 == 19:
            flag._trip("unchanged")
    trips = flag.goal_trips
    assert trips == 7
    for _ in range(553):
        flag.on_turn("Select badge #2")
    assert flag.goal_age == 159 + 553
    assert flag.goal_trips == trips


def test_count_is_the_threshold_or_the_goal_age():
    flag = StuckFlag(repeat_limit=3, unchanged_limit=4, goal_limit=2)
    assert flag.count() == 0
    flag._trip("repeat")
    assert flag.count() == 3
    flag._trip("unchanged")
    assert flag.count() == 4
    for _ in range(4):
        flag.on_turn("find the exit")
    assert flag.reason == "goal" and flag.count() == 4  # second goal trip: the goal is 4 turns old, not the limit 2
