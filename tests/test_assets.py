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
