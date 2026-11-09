"""Screen aids for the vision model: a gridded screenshot and a did-it-change check."""

import io

import numpy as np
from PIL import Image


def grid_png(frame: np.ndarray, scale: int = 3, every: int = 16) -> bytes:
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
