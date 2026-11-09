"""Thin client over laya-coreml for multiple-choice decisions."""

import time
from dataclasses import dataclass

import laya_coreml as laya


class LayaBudgetError(ValueError):
    """Input does not fit Laya's 96-token budget."""


@dataclass(frozen=True)
class Decision:
    choice: str
    probs: dict[str, float]
    low_confidence: bool
    latency_ms: float
    prompt_tokens: int | None


def parse_choice(result: dict, key: str) -> tuple[str, dict[str, float], bool, int | None]:
    ans = result["answers"][key]
    tokens = (result.get("usage") or {}).get("input_tokens")
    return ans["choice"], dict(ans["probabilities"]), bool(ans.get("low_confidence", False)), tokens


def _raise_if_cut(usage: dict) -> None:
    """The library cuts over-long input silently and only reports it in `usage`; fail loudly instead."""
    cuts = []
    if usage.get("truncated"):  # int when several windows; test > 0, not `is True`
        cuts.append(f"state cut by {usage.get('state_tokens_dropped', 0)} of {usage.get('state_tokens', '?')} tokens")
    if usage.get("truncated_questions"):
        cuts.append(f"questions truncated: {usage['truncated_questions']}")
    if usage.get("options"):
        cuts.append(f"options lost their own token span: {usage['options']}")
    if cuts:
        raise LayaBudgetError("; ".join(cuts))


class Decider:
    def __init__(self, bundle: str, min_confidence: float = 0.6, local_files_only: bool = False):
        if not 0.0 <= min_confidence <= 1.0:
            raise ValueError(f"min_confidence must be in [0, 1], got {min_confidence!r}")
        self._agent = laya.load(bundle, local_files_only=local_files_only)
        self._min_confidence = min_confidence

    def choose(self, state: str, question: str, options: dict[str, str]) -> Decision:
        q = {"q": {"type": "choice", "instructions": question, "criteria": options}}
        t0 = time.perf_counter()
        try:
            result = self._agent.predict(state, q, min_confidence=self._min_confidence)
        except ValueError as e:
            # shortcut: the library has no budget exception class (runtime.py raises a bare ValueError), so match its message; revisit on laya-coreml upgrade
            if "option markers fit in max_len" not in str(e):
                raise
            raise LayaBudgetError(str(e)) from e
        ms = (time.perf_counter() - t0) * 1000
        _raise_if_cut(result.get("usage") or {})
        choice, probs, low, tokens = parse_choice(result, "q")
        return Decision(choice, probs, low, ms, tokens)

    def yes_no_batch(self, states: list[str], question: str) -> list[float]:
        """P(yes) per state under one shared yes/no question (`noul` answers are P(yes) floats)."""
        q = {"q": {"type": "noul", "instructions": question}}
        results = self._agent.predict_batch(states, q, min_confidence=self._min_confidence)
        for r in results:
            _raise_if_cut(r.get("usage") or {})
        return [float(r["answers"]["q"]["noul"]) for r in results]
