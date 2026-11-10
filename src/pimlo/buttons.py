"""Button presses: which buttons, how many frames held, how many frames to wait after."""

from dataclasses import dataclass

# A repeat's idle frames come from Platform.repeat_settle (docs/measurements/2026-11-move-and-see.md).
REPEAT_MAX = 16


@dataclass(frozen=True)
class Press:
    buttons: frozenset[str]
    hold: int
    wait: int
    repeat: int = 1

    def validate(self, platform) -> None:
        """Raise ValueError unless this press is valid on `platform` (its buttons and its hold/wait limits)."""
        unknown = self.buttons - set(platform.buttons)
        if unknown:
            raise ValueError(f"unknown buttons {sorted(unknown)}; valid: {platform.buttons}")
        lo = 1 if self.buttons else 0  # a press with no buttons only waits
        if not lo <= self.hold <= platform.max_hold:
            raise ValueError(f"hold must be {lo}-{platform.max_hold} frames, got {self.hold}")
        if not 0 <= self.wait <= platform.max_wait:
            raise ValueError(f"wait must be 0-{platform.max_wait} frames, got {self.wait}")
        if not 1 <= self.repeat <= REPEAT_MAX:
            raise ValueError(f"repeat must be 1-{REPEAT_MAX}, got {self.repeat}")
        if self.repeat > 1 and not self.buttons:
            raise ValueError("repeat needs buttons")


def apply_press(emu, press: Press) -> None:
    """Validate, then hold the buttons for `hold` frames and idle for `wait` frames."""
    press.validate(emu.platform)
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
