import io

import numpy as np
from PIL import Image

from pimlo.screen import changed, grid_png


def test_grid_png_size_and_grid_only():
    frame = np.full((144, 160, 3), 200, dtype=np.uint8)
    img = np.asarray(Image.open(io.BytesIO(grid_png(frame, every=16))).convert("RGB"))
    assert img.shape == (432, 480, 3)
    assert (img[0, :] != 200).any() and (img[:, 0] != 200).any()  # grid lines drawn
    assert (img[1:48, 1:48] == 200).all()  # inside a cell: untouched
    assert (img[:, 48] != 200).all() and (img[48, :] != 200).all()


def test_grid_png_every_sets_cell_size():
    frame = np.full((64, 64, 3), 200, dtype=np.uint8)
    img = np.asarray(Image.open(io.BytesIO(grid_png(frame, every=32))).convert("RGB"))
    assert img.shape == (192, 192, 3)
    assert (img[0, :] != 200).all() and (img[96, :] != 200).all()  # lines at 0 and 96 (32 px * 3)
    assert (img[:, 0] != 200).all() and (img[:, 96] != 200).all()
    assert (img[48, 1:95] == 200).all() and (img[1:95, 48] == 200).all()  # no line at 48


def test_changed():
    a = np.zeros((4, 4, 3), dtype=np.uint8)
    b = a.copy()
    assert not changed(a, b)
    b[2, 2, 1] = 1
    assert changed(a, b)
