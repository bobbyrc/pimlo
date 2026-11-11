"""Screen aids for the vision model: a gridded screenshot and a did-it-change check."""

import io
import math

import numpy as np
from PIL import Image

TARGET_AREA = 480 * 432  # a 160x144 screen at x3: the image size every play measurement so far used
MAX_SCALE = 3  # never larger than today's x3


def scale_for(width: int, height: int) -> int:
    """The integer upscale nearest the one that would make the image today's 480x432
    (integer so every game pixel stays a whole square and the grid stays on pixel edges)."""
    return max(1, min(MAX_SCALE, round(math.sqrt(TARGET_AREA / (width * height)))))


def grid_png(frame: np.ndarray, scale: int | None = None, *, every: int) -> bytes:
    if scale is None:
        scale = scale_for(frame.shape[1], frame.shape[0])
    big = np.repeat(np.repeat(frame, scale, axis=0), scale, axis=1).astype(np.uint16)
    step = every * scale
    for i in range(0, big.shape[0], step):
        big[i] = (big[i] + 128) // 2
    for j in range(0, big.shape[1], step):
        big[:, j] = (big[:, j] + 128) // 2
    buf = io.BytesIO()
    Image.fromarray(big.astype(np.uint8)).save(buf, "PNG")
    return buf.getvalue()


def changed(a: np.ndarray, b: np.ndarray) -> bool:
    return bool((a != b).any())
