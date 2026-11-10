"""Button presses: which buttons, how many frames held, how many frames to wait after."""

from dataclasses import dataclass

REPEAT_MAX = 16
# Idle frames each repeat waits at least, so the screen check sees where the press ended:
# checked right after the press, a step still animating hid 119 of 122 walls
# (docs/measurements/2026-11-move-and-see.md).
REPEAT_SETTLE = 16  # Compatibility value (16 frames at ~60 fps); Platform.repeat_settle is the source.
MAX_HOLD = 60  # compatibility limits in frames; Platform.max_hold / max_wait are the source
MAX_WAIT = 120


@dataclass(frozen=True)
class Press:
    buttons: frozenset[str]
    hold: int
    wait: int
    repeat: int = 1

    def validate(self, valid_buttons: tuple[str, ...], max_hold: int = MAX_HOLD, max_wait: int = MAX_WAIT) -> None:
        unknown = self.buttons - set(valid_buttons)
        if unknown:
            raise ValueError(f"unknown buttons {sorted(unknown)}; valid: {valid_buttons}")
        lo = 1 if self.buttons else 0  # a press with no buttons only waits
        if not lo <= self.hold <= max_hold:
            raise ValueError(f"hold must be {lo}-{max_hold} frames, got {self.hold}")
        if not 0 <= self.wait <= max_wait:
            raise ValueError(f"wait must be 0-{max_wait} frames, got {self.wait}")
        if not 1 <= self.repeat <= REPEAT_MAX:
            raise ValueError(f"repeat must be 1-{REPEAT_MAX}, got {self.repeat}")
        if self.repeat > 1 and not self.buttons:
            raise ValueError("repeat needs buttons")


def limits(emu) -> tuple[int, int]:
    """(longest hold, longest wait) in frames for this emulator's platform."""
    p = getattr(emu, "platform", None)  # shortcut: test fakes without a platform get the compatibility limits
    return (p.max_hold, p.max_wait) if p else (MAX_HOLD, MAX_WAIT)


def apply_press(emu, press: Press) -> None:
    """Validate, then hold the buttons for `hold` frames and idle for `wait` frames."""
    press.validate(emu.buttons, *limits(emu))
    for _ in range(press.hold):
        emu.step(press.buttons)
    for _ in range(press.wait):
        emu.step(frozenset())


def label(press: Press) -> str:
    """How a press is shown in history and logs: its buttons joined by +, or "wait N" when it presses nothing."""
    return "+".join(sorted(press.buttons)) or f"wait {press.hold + press.wait}"


def shown(press: Press) -> str:
    """How a press is shown to the model and on the admin page: its label, plus " xN" when it repeats."""
    return label(press) + (f" x{press.repeat}" if press.repeat > 1 else "")


def describe(press: Press) -> str:
    """A press in full for logs: "A hold 8 wait 4 x2", or just "wait N" when it presses nothing."""
    if not press.buttons:
        return label(press)
    return f"{label(press)} hold {press.hold} wait {press.wait}" + (
        f" x{press.repeat}" if press.repeat > 1 else "")


def repeat_note(press: Press, ran: int, stopped: str) -> str:
    """What the model is told after a repeated press: how many ran and why it ended."""
    if stopped == "unchanged":
        return (f"{shown(press)} ran {ran} of {press.repeat}: the screen did not change after "
                f"repeat {ran}, so it stopped")
    return f"{shown(press)} ran all {press.repeat}: the screen changed after each one"
