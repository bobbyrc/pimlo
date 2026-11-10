"""What the loaded emulator core is: its buttons, frame rate, screen size and readable memory.

Everything console-dependent reaches the rest of pimlo through one Platform, built from the running
core (pimlo.emulator), so any stable-retro game gets correct prompts, limits and timings. Timings are
chosen in seconds and converted to frames with the core's own frame rate.
"""

import math
from dataclasses import dataclass

# Each turn's screenshot waits this long after the last press. Games show a press 5-25 frames
# (up to about 0.42 s) after it, so waiting only until the screen stops changing would fire before
# the press shows (the bug fixed in PR #16); a fixed half second covers that delay. The brief says
# the next screen comes "about half a second after your last press".
SETTLE_S = 0.5
# A repeated press idles at least this long before its screen check, so a move still animating is
# not read as "nothing changed" (16 frames at ~60 fps; docs/measurements/2026-11-move-and-see.md).
REPEAT_SETTLE_S = 0.26
MAX_HOLD_S = 1.0  # longest hold a press may ask for
MAX_WAIT_S = 2.0  # longest wait after a press
TAP_S = 0.13  # a tap, the default hold (8 frames at ~60 fps)
GRID_CELLS = 10  # the screenshot grid has about this many cells across


@dataclass(frozen=True)
class Platform:
    buttons: tuple[str, ...]
    fps: float
    width: int  # screen size in game pixels
    height: int
    # Readable memory as (start, length). Empty: the memory map is unknown, so no memory reads.
    regions: tuple[tuple[int, int], ...] = ()

    def __post_init__(self) -> None:
        if not self.buttons:
            raise ValueError("a platform needs at least one button")
        if not (self.fps > 0 and self.width > 0 and self.height > 0):
            raise ValueError(f"bad platform: fps {self.fps}, screen {self.width}x{self.height}")

    def frames(self, seconds: float) -> int:
        """Whole frames lasting at least `seconds` at this platform's frame rate."""
        return math.ceil(seconds * self.fps - 1e-9)  # the epsilon keeps 0.5 s at 60 fps at 30, not 31

    @property
    def settle_frames(self) -> int:
        return self.frames(SETTLE_S)

    @property
    def repeat_settle(self) -> int:
        return self.frames(REPEAT_SETTLE_S)

    @property
    def max_hold(self) -> int:
        return self.frames(MAX_HOLD_S)

    @property
    def max_wait(self) -> int:
        return self.frames(MAX_WAIT_S)

    @property
    def tap(self) -> int:
        return self.frames(TAP_S)

    @property
    def address_digits(self) -> int:
        """Hex digits of the highest readable address, in whole bytes; 0 when no memory is readable."""
        if not self.regions:
            return 0
        top = max(start + length for start, length in self.regions) - 1
        return 2 * max(1, math.ceil(top.bit_length() / 8))

    @property
    def grid_px(self) -> int:
        """Screenshot grid spacing in game pixels: about GRID_CELLS cells across, a multiple of 8."""
        return max(8, round(self.width / GRID_CELLS / 8) * 8)
