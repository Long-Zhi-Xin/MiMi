import numpy as np
from tools.process_clip import chroma_key, union_bbox, crop_frames, scale_frames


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


def _blob(x, y, w=100, h=80):
    fr = np.zeros((h, w, 4), np.uint8)
    fr[y:y + 10, x:x + 10, 3] = 255
    return fr


def test_union_bbox_covers_all_frames():
    l, t, r, b = union_bbox([_blob(10, 10), _blob(60, 40)], margin=0)
    assert (l, t, r, b) == (10, 10, 70, 50)


def test_union_bbox_margin_clamped_to_canvas():
    l, t, r, b = union_bbox([_blob(0, 0)], margin=8)
    assert (l, t) == (0, 0) and r <= 100 and b <= 80


def test_crop_frames():
    out = crop_frames([_blob(10, 10)], (10, 10, 70, 50))
    assert out[0].shape == (40, 60, 4)


def test_scale_frames_keeps_ratio():
    out = scale_frames([np.zeros((80, 60, 4), np.uint8)], target_h=40)
    assert out[0].shape == (40, 30, 4)
