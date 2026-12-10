import json
from pathlib import Path

import pytest
from pet.assets import load_gaze, load_library


def _write_manifest(root: Path):
    (root / "idle_sit").mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({"clips": {
        "idle_sit": {"dir": "idle_sit", "frames": 3, "fps": 12, "kind": "loop",
                     "ring_entry": 0, "facing": "front",
                     "size": [300, 400], "anchor": [150, 400]}}}), "utf-8")


def test_load_library(tmp_path):
    _write_manifest(tmp_path)
    lib = load_library(tmp_path)
    clip = lib["idle_sit"]
    assert clip.frames == 3 and clip.kind == "loop" and clip.size == (300, 400)
    assert clip.frame_path(2) == tmp_path / "idle_sit" / "frame_002.png"


def test_missing_manifest_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_library(tmp_path)


def test_clip_optional_band_fields(tmp_path):
    (tmp_path / "g").mkdir()
    (tmp_path / "manifest.json").write_text(json.dumps({"clips": {
        "g": {"dir": "g", "frames": 100, "fps": 24, "kind": "ring",
              "ring_entry": 8, "facing": "front",
              "size": [300, 400], "anchor": [150, 400],
              "h_left": 20, "h_right": 80}}}), "utf-8")
    clip = load_library(tmp_path)["g"]
    assert clip.h_left == 20 and clip.h_right == 80


def test_clip_band_fields_default_none(tmp_path):
    _write_manifest(tmp_path)
    clip = load_library(tmp_path)["idle_sit"]
    assert clip.h_left is None and clip.h_right is None


def _write_gaze_manifest(root: Path):
    _write_manifest(root)
    (root / "gaze" / "k_1_1").mkdir(parents=True)
    data = {"clips": {
        "idle_sit": {"dir": "idle_sit", "frames": 3, "fps": 12, "kind": "loop",
                     "ring_entry": 0, "facing": "front", "size": [300, 400], "anchor": [150, 400]},
        "idle_v2": {"dir": "idle_v2", "frames": 49, "fps": 12, "kind": "loop",
                    "ring_entry": 0, "facing": "front", "size": [453, 674], "anchor": [224, 674],
                    "ext": "webp"}},
        "gaze": {"dir": "gaze", "ext": "webp", "yaws": [-40, 0, 40], "pitches": [35, 0],
                 "size": [453, 674], "anchor": [224, 674], "head": [231, 180],
                 "clips": {"k_0_0": 1, "k_0_1": 1, "k_0_2": 1, "k_1_0": 1, "k_1_1": 1, "k_1_2": 1,
                           "h_0_0": 9, "h_1_0": 9, "h_1_1": 9, "v_0_0": 7}}}   # h_0_1 / v_1_0 / v_2_0 缺失
    (root / "manifest.json").write_text(json.dumps(data), "utf-8")


def test_load_gaze_returns_none_for_legacy_library(tmp_path):
    _write_manifest(tmp_path)
    assert load_gaze(tmp_path) is None


def test_load_gaze_builds_grid_and_paths(tmp_path):
    _write_gaze_manifest(tmp_path)
    gaze = load_gaze(tmp_path)
    assert gaze.grid.yaws == [-40, 0, 40] and gaze.grid.pitches == [35, 0]
    assert gaze.grid.h_frames == [[9, None], [9, 9]]          # 行 × 列区间
    assert gaze.grid.v_frames == [[7], [None], [None]]        # 列 × 行区间
    assert gaze.size == (453, 674) and gaze.anchor == (224, 674) and gaze.head == (231, 180)
    assert gaze.frame_path("h_1_1", 8) == tmp_path / "gaze" / "h_1_1" / "frame_008.webp"
    paths = list(gaze.paths())                                # 按使用频率排，供启动期预热
    assert len(paths) == 6 + 9 * 3 + 7
    order = []
    for p in paths:
        if p.parent.name not in order:
            order.append(p.parent.name)
    assert order == ["k_1_1", "k_1_0", "k_1_2", "k_0_1", "k_0_0", "k_0_2",   # 结点（靠中间行、中间列的先）
                     "v_0_0", "h_1_1", "h_1_0", "h_0_0"]                     # 垂直过渡 → 水平过渡（靠中间的先）
    assert paths[0].name == "frame_000.webp"
    clip = gaze.clip                                          # 包装成普通剪辑：摆放逻辑复用
    assert (clip.name, clip.kind, clip.ext, clip.size, clip.anchor) == ("gaze", "gaze", "webp", (453, 674), (224, 674))


def test_clip_format_comes_from_manifest(tmp_path):
    _write_gaze_manifest(tmp_path)
    lib = load_library(tmp_path)
    assert lib["idle_sit"].ext == "png" and lib["idle_sit"].frame_path(0).suffix == ".png"
    assert lib["idle_v2"].frame_path(3).name == "frame_003.webp"
