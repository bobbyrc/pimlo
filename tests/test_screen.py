import io

import numpy as np
from PIL import Image

from pimlo.screen import changed, grid_png, scale_for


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


def test_scale_for_lands_near_todays_image():
    assert scale_for(160, 144) == 3  # 480x432, today's image
    assert scale_for(320, 224) == 2  # 640x448
    assert scale_for(256, 224) == 2
    assert scale_for(64, 64) == 3  # capped at MAX_SCALE
    assert scale_for(2000, 2000) == 1  # never below x1


def test_320x224_frame_is_scaled_x2_with_grid_on_pixel_edges():
    frame = np.full((224, 320, 3), 200, dtype=np.uint8)
    img = np.asarray(Image.open(io.BytesIO(grid_png(frame, every=32))).convert("RGB"))
    assert img.shape == (448, 640, 3)
    for i in (0, 64, 128):  # grid rows and columns every 32 game px = 64 image px
        assert (img[i, :] != 200).all() and (img[:, i] != 200).all()
    assert (img[1:64, 1:64] == 200).all()  # inside a cell: untouched
    assert (img[32, 1:63] == 200).all() and (img[1:63, 32] == 200).all()  # no line at 32


def test_explicit_scale_still_wins():
    frame = np.full((144, 160, 3), 200, dtype=np.uint8)
    img = np.asarray(Image.open(io.BytesIO(grid_png(frame, 1, every=16))).convert("RGB"))
    assert img.shape == (144, 160, 3)


def test_changed():
    a = np.zeros((4, 4, 3), dtype=np.uint8)
    b = a.copy()
    assert not changed(a, b)
    b[2, 2, 1] = 1
    assert changed(a, b)
