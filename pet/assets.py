"""素材库：manifest.json 解析为 Clip 元数据（不加载像素，Qt 层负责按需读图）"""
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Clip:
    name: str
    dir: Path
    frames: int
    fps: float
    kind: str            # loop / once / ring
    ring_entry: int
    facing: str
    size: tuple
    anchor: tuple
    h_left: int | None = None    # 水平带：头到达最左极限的帧
    h_right: int | None = None   # 水平带：头到达最右极限的帧

    def frame_path(self, i: int) -> Path:
        return self.dir / f"frame_{i:03d}.png"


def load_library(assets_root) -> dict:
    assets_root = Path(assets_root)
    data = json.loads((assets_root / "manifest.json").read_text("utf-8"))
    lib = {}
    for name, m in data["clips"].items():
        lib[name] = Clip(name, assets_root / m["dir"], m["frames"], m["fps"], m["kind"],
                         m.get("ring_entry", 0), m.get("facing", "front"),
                         tuple(m["size"]), tuple(m["anchor"]),
                         m.get("h_left"), m.get("h_right"))
    return lib
