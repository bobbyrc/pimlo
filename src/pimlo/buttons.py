"""Button presses: which buttons, how many frames held, how many frames to wait after."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Press:
    buttons: frozenset[str]
    hold: int
    wait: int

    def validate(self, valid_buttons: tuple[str, ...]) -> None:
        unknown = self.buttons - set(valid_buttons)
        if unknown:
            raise ValueError(f"unknown buttons {sorted(unknown)}; valid: {valid_buttons}")
        lo = 1 if self.buttons else 0  # a press with no buttons only waits
        if not lo <= self.hold <= 60:
            raise ValueError(f"hold must be {lo}-60 frames, got {self.hold}")
        if not 0 <= self.wait <= 120:
            raise ValueError(f"wait must be 0-120 frames, got {self.wait}")


def apply_press(emu, press: Press) -> None:
    """Validate, then hold the buttons for `hold` frames and idle for `wait` frames."""
    press.validate(emu.buttons)
    for _ in range(press.hold):
        emu.step(press.buttons)
    for _ in range(press.wait):
        emu.step(frozenset())


def label(press: Press) -> str:
    """How a press is shown in history and logs: its buttons joined by +, or "wait N" when it presses nothing."""
    return "+".join(sorted(press.buttons)) or f"wait {press.hold + press.wait}"


def describe(press: Press) -> str:
    """A press in full for logs: "A hold 8 wait 4", or just "wait N" when it presses nothing."""
    return f"{label(press)} hold {press.hold} wait {press.wait}" if press.buttons else label(press)
