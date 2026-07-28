import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from tools.process_clip import chroma_key, union_bbox, crop_frames, scale_frames
from tools.process_clip import process

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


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


def test_union_bbox_margin_clamped_both_sides():
    l, t, r, b = union_bbox([_blob(90, 70)], margin=8)  # blob spans to x=99, y=79
    assert (r, b) == (100, 80)


def _make_green_video(tmp: Path) -> Path:
    src = tmp / "src"
    src.mkdir()
    for i in range(12):
        img = Image.new("RGB", (160, 120), (0, 255, 0))
        d = ImageDraw.Draw(img)
        d.ellipse([40 + i, 30, 100 + i, 90], fill=(120, 90, 60))
        img.save(src / f"{i:03d}.png")
    video = tmp / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "12",
                    "-i", str(src / "%03d.png"), "-pix_fmt", "yuv420p", str(video)],
                   check=True)
    return video


@requires_ffmpeg
def test_process_end_to_end(tmp_path):
    video = _make_green_video(tmp_path)
    root = tmp_path / "assets"
    process(video, name="walk_left", fps=12, kind="loop", height=60,
            ring_entry=0, facing="left", assets_root=root)
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    m = manifest["clips"]["walk_left"]
    assert m["kind"] == "loop" and m["facing"] == "left"
    assert m["frames"] >= 10 and m["size"][1] == 60
    assert m["anchor"] == [m["size"][0] // 2, m["size"][1]]
    first = np.asarray(Image.open(root / "walk_left" / "frame_000.png"))
    assert first.shape[2] == 4
    assert first[0, 0, 3] < 30          # 角落（原绿幕处）应透明
    assert (root / "walk_left" / f"frame_{m['frames'] - 1:03d}.png").exists()


@requires_ffmpeg
def test_process_updates_existing_manifest(tmp_path):
    video = _make_green_video(tmp_path)
    root = tmp_path / "assets"
    process(video, "a", 12, "loop", 60, 0, "front", root)
    process(video, "b", 12, "loop", 60, 0, "front", root)
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    assert set(manifest["clips"]) == {"a", "b"}
