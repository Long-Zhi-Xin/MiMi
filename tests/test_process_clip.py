import numpy as np
from tools.process_clip import chroma_key


def test_pure_green_becomes_transparent():
    img = np.zeros((4, 4, 3), np.uint8)
    img[..., 1] = 255
    out = chroma_key(img)
    assert out.shape == (4, 4, 4)
    assert out[..., 3].max() == 0


def test_cat_colors_stay_opaque():
    img = np.full((2, 2, 3), (120, 90, 60), np.uint8)  # 棕色毛
    out = chroma_key(img)
    assert out[..., 3].min() == 255


def test_despill_suppresses_green_cast():
    img = np.full((1, 1, 3), (100, 200, 100), np.uint8)  # 偏绿毛边
    out = chroma_key(img)
    assert out[0, 0, 1] <= max(out[0, 0, 0], out[0, 0, 2]) + 30


def test_edge_pixel_gets_partial_alpha():
    img = np.full((1, 1, 3), (100, 138, 100), np.uint8)  # greenness ≈ 0.149 ≈ threshold/2
    out = chroma_key(img)
    assert 0 < out[0, 0, 3] < 255
