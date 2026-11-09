import io

import numpy as np
from PIL import Image

from pimlo.screen import changed, grid_png


def test_grid_png_size_and_grid_only():
    frame = np.full((144, 160, 3), 200, dtype=np.uint8)
    img = np.asarray(Image.open(io.BytesIO(grid_png(frame))).convert("RGB"))
    assert img.shape == (432, 480, 3)
    assert (img[0, :] != 200).any() and (img[:, 0] != 200).any()  # grid lines drawn
    assert (img[1:48, 1:48] == 200).all()  # inside a cell: untouched
    assert (img[:, 48] != 200).all() and (img[48, :] != 200).all()


def test_changed():
    a = np.zeros((4, 4, 3), dtype=np.uint8)
    b = a.copy()
    assert not changed(a, b)
    b[2, 2, 1] = 1
    assert changed(a, b)
