import json
from tools.make_dev_assets import build


def test_build_creates_four_clips(tmp_path):
    build(tmp_path)
    manifest = json.loads((tmp_path / "manifest.json").read_text("utf-8"))
    assert set(manifest["clips"]) == {"ring_gaze", "idle_sit", "walk_left", "walk_right"}
    ring = manifest["clips"]["ring_gaze"]
    assert ring["kind"] == "ring" and ring["ring_entry"] == 12 and ring["frames"] == 60
    for name, m in manifest["clips"].items():
        assert (tmp_path / name / f"frame_{m['frames'] - 1:03d}.png").exists()
        assert set(m) == {"dir", "frames", "fps", "kind", "ring_entry", "facing", "size", "anchor"}
