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
        if not 1 <= self.hold <= 60:
            raise ValueError(f"hold must be 1-60 frames, got {self.hold}")
        if not 0 <= self.wait <= 120:
            raise ValueError(f"wait must be 0-120 frames, got {self.wait}")


def apply_press(emu, press: Press) -> None:
    """Validate, then hold the buttons for `hold` frames and idle for `wait` frames."""
    press.validate(emu.buttons)
    for _ in range(press.hold):
        emu.step(press.buttons)
    for _ in range(press.wait):
        emu.step(frozenset())
