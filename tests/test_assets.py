import json
from pathlib import Path

import pytest
from pet.assets import load_library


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
