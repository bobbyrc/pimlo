"""Stuck detection: trips when presses repeat, nothing changes, or the goal topic stays the same
for too many turns; escalates after repeated trips without progress."""

import hashlib

import numpy as np

from pimlo.buttons import Press

# the goal uses the notebook's topic test, so rewordings of one goal count as one
from pimlo.notebook import TOPIC, _topic_similarity


class StuckFlag:
    """Trips on repeated or unchanged presses, and on a goal topic held too long; repeats need the press outcome."""

    def __init__(self, repeat_limit: int = 6, unchanged_limit: int = 20, goal_limit: int = 200):
        self.repeat_limit = repeat_limit
        self.unchanged_limit = unchanged_limit
        self.goal_limit = goal_limit
        self.reason: str | None = None  # why the last trip happened: "repeat", "unchanged" or "goal"
        self._last: Press | None = None
        self._repeats = 0
        self._unchanged = 0
        self._goal: str | None = None
        self._goal_turns = 0
        self.goal_trips = 0  # trips (any reason) since the goal topic last changed
        self.goal_age = 0  # on_turn calls since the goal topic last changed; the goal trip does not reset it
        self._trips = 0  # trips since the last on_progress or escalate
        self._tripped = False

    def _trip(self, reason: str) -> None:
        self._tripped = True
        self._trips += 1
        self.goal_trips += 1
        self.reason = reason

    def on_press(self, press: Press, screen_changed: bool, named_changed: bool) -> None:
        """Counts presses that changed nothing for the "unchanged" trip; repeats are counted by on_press_outcome."""
        self._unchanged = 0 if screen_changed or named_changed else self._unchanged + 1
        if self._unchanged >= self.unchanged_limit:
            self._trip("unchanged")
            self._repeats = 0
            self._unchanged = 0

    def on_press_outcome(self, press: Press, changed: bool | None) -> None:
        """Counts identical presses that left the screen unchanged for the "repeat" trip; None (unknown) counts as unchanged."""
        if changed is True:
            self._repeats = 0
            self._last = press
            return
        self._repeats = self._repeats + 1 if press == self._last else 1
        self._last = press
        if self._repeats >= self.repeat_limit:
            self._trip("repeat")
            self._repeats = 0
            self._unchanged = 0

    def on_turn(self, goal: str) -> None:
        """Call once per turn with the notebook goal after that turn. Every goal_limit turns in a row under
        one goal topic (rewordings, char-trigram cosine >= notebook.TOPIC, count as the same goal) count as
        one trip, however much the screen changes."""
        if goal != self._goal:
            same_topic = bool(goal) and bool(self._goal) and _topic_similarity(goal, self._goal) >= TOPIC
            self._goal = goal  # compare the next goal with this wording
            if not same_topic:
                self._goal_turns = self.goal_age = self.goal_trips = 0
        self._goal_turns += 1
        self.goal_age += 1
        if self._goal_turns >= self.goal_limit:
            self._goal_turns = 0
            self._trip("goal")

    def on_progress(self) -> None:
        self._trips = 0
        self._repeats = 0
        self._unchanged = 0

    def tripped(self) -> bool:
        was = self._tripped
        self._tripped = False
        return was

    def escalate(self) -> bool:
        if self._trips >= 2:
            self._trips = 0
            return True
        return False

    def count(self) -> int:
        """The count behind the last trip (self.reason): identical presses in a row and presses without progress trip at
        their limit (the counters reset on a trip); for "goal", the turns under the current goal topic (goal_age), which a
        goal trip does not reset. 0 before any trip."""
        if self.reason == "goal":
            return self.goal_age
        return {"repeat": self.repeat_limit, "unchanged": self.unchanged_limit}.get(self.reason, 0)

    def signature(self, frame: np.ndarray) -> str:
        return hashlib.sha1(frame.tobytes()).hexdigest()
