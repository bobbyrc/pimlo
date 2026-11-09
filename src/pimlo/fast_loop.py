"""Fast loop: asks Laya the notebook's fast question and turns the answer into one press, or hands back.

A hand-back returns control to the slow brain (a bigger model that can rewrite the notebook).
Knows nothing about any game.
"""

import time
from dataclasses import dataclass

from pimlo.buttons import Press
from pimlo.fast_brain import TemplateError, decide
from pimlo.laya_client import LayaBudgetError
from pimlo.notebook import Notebook


@dataclass(frozen=True)
class FastOutcome:
    press: Press | None
    probs: dict[str, float]
    handback: str | None
    latency_ms: float


class FastLoop:
    def __init__(self, decider, min_p: float = 0.6, no_change_limit: int = 8, hold: int = 16, wait: int = 4):
        self.decider = decider
        self.min_p = min_p
        self.no_change_limit = no_change_limit
        self.hold = hold
        self.wait = wait
        self._question = None  # fast question the streak below belongs to
        self._prev: dict[str, int] | None = None  # named values at the previous fast step
        self._streak = 0  # consecutive fast steps with unchanged named values

    def step(self, notebook: Notebook, memory: dict[int, int]) -> FastOutcome:
        fq = notebook.fast
        if fq is None:
            return FastOutcome(None, {}, "no fast question", 0.0)
        if fq != self._question:  # a new question starts a fresh streak
            self._question, self._prev, self._streak = fq, None, 0
        values = {}
        for name, addr in notebook.named.items():
            if addr not in memory:
                return self._bad_question(notebook, f"named value {name!r} unavailable")
            values[name] = memory[addr]
        self._streak = self._streak + 1 if values == self._prev else 0
        self._prev = values
        if self._streak >= self.no_change_limit:
            return FastOutcome(None, {}, "no change", 0.0)
        t0 = time.perf_counter()
        try:
            button, probs = decide(fq, values, self.decider)
        except (TemplateError, LayaBudgetError) as e:
            return self._bad_question(notebook, str(e))
        ms = (time.perf_counter() - t0) * 1000
        if probs[button] < self.min_p:
            return FastOutcome(None, probs, "low confidence", ms)
        return FastOutcome(Press(frozenset({button}), self.hold, self.wait), probs, None, ms)

    def _bad_question(self, notebook: Notebook, msg: str) -> FastOutcome:
        notebook.fast = None
        notebook.apply(
            [{"op": "add", "kind": "lesson", "text": f"fast question failed: {msg}", "evidence": "fast loop hand-back"}],
            time.time(),
        )
        return FastOutcome(None, {}, f"bad question: {msg}", 0.0)
