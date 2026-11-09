"""Fast-brain questions: slot templates filled from memory values, answered by Laya yes/no batches."""

import re
from dataclasses import dataclass


class TemplateError(ValueError):
    """A state template has an unknown slot or malformed braces."""


_SLOT = re.compile(r"\{([a-z_][a-z0-9_]*)([+-]\d+)?\}")


def fill(template: str, values: dict[str, int]) -> str:
    def sub(m: re.Match) -> str:
        name, off = m.group(1), m.group(2)
        if name not in values:
            raise TemplateError(f"unknown slot {name!r} in {template!r}")
        return str(values[name] + (int(off) if off else 0))

    out = _SLOT.sub(sub, template)
    if "{" in out or "}" in out:
        raise TemplateError(f"malformed braces in {template!r}")
    return out


@dataclass(frozen=True)
class FastQuestion:
    question: str
    options: dict[str, str]  # button name -> state template


def decide(fq: FastQuestion, values: dict[str, int], decider) -> tuple[str, dict[str, float]]:
    if not fq.options:
        raise TemplateError("no options")
    question = fill(fq.question, values)
    states = [fill(t, values) for t in fq.options.values()]
    probs = dict(zip(fq.options, decider.yes_no_batch(states, question)))
    return max(probs, key=probs.get), probs  # max keeps the first of equal values
