"""素材库：manifest.json 解析为 Clip / Gaze 元数据（不加载像素，Qt 层负责按需读图）"""
import json
from dataclasses import dataclass
from pathlib import Path

from pet.gaze import PoseGrid


@dataclass(frozen=True)
class Clip:
    name: str
    dir: Path
    frames: int
    fps: float
    kind: str            # loop / once / ring / gaze
    ring_entry: int
    facing: str
    size: tuple
    anchor: tuple
    h_left: int | None = None    # 水平带：头到达最左极限的帧
    h_right: int | None = None   # 水平带：头到达最右极限的帧
    ext: str = "png"             # 序列帧格式（webp 需要 Qt 的 WebP 图片插件）

    def frame_path(self, i: int) -> Path:
        return self.dir / f"frame_{i:03d}.{self.ext}"


@dataclass(frozen=True)
class Gaze:
    """姿态网格素材：全部片段共用一张画布（size / anchor），head 是猫头中心（画布坐标）。"""
    dir: Path
    ext: str
    grid: PoseGrid
    counts: dict          # 片段 id → 帧数（k_行_列 / h_行_列区间 / v_列_行区间）
    size: tuple
    anchor: tuple
    head: tuple

    @property
    def clip(self) -> Clip:
        """把网格画布包装成 Clip：摆放逻辑（按 size / anchor 贴地）与普通剪辑一致。"""
        return Clip("gaze", self.dir, 1, 0.0, "gaze", 0, "front", self.size, self.anchor, ext=self.ext)

    def frame_path(self, clip_id: str, i: int) -> Path:
        return self.dir / clip_id / f"frame_{i:03d}.{self.ext}"

    def paths(self):
        """全部帧文件，按使用频率从高到低排（供启动期分批预热，缓存有上限时先装最常用的）：
        结点 → 垂直过渡片（光标正上 / 正下 / 左右同高时都走这里）→ 水平过渡片；
        同类里离网格中心近的行、列优先（中心按实际行列数算，行数为偶数时偏下——低俯仰更常用）。"""
        mid_row, mid_col = len(self.grid.pitches) // 2, len(self.grid.yaws) // 2

        def order(clip_id: str) -> tuple:
            kind, a, b = clip_id.split("_")             # k / h：a 是行、b 是列区间；v：a 是列、b 是行区间
            near = (abs(int(a) - mid_col), abs(int(b) - mid_row)) if kind == "v" else (abs(int(a) - mid_row), abs(int(b) - mid_col))
            return {"k": 0, "v": 1, "h": 2}[kind], *near

        for clip_id in sorted(self.counts, key=order):
            for i in range(self.counts[clip_id]):
                yield self.frame_path(clip_id, i)


def load_manifest(assets_root) -> dict:
    return json.loads((Path(assets_root) / "manifest.json").read_text("utf-8"))


def load_library(assets_root, data: dict = None) -> dict:
    assets_root = Path(assets_root)
    if data is None:
        data = load_manifest(assets_root)
    lib = {}
    for name, m in data["clips"].items():
        lib[name] = Clip(name, assets_root / m["dir"], m["frames"], m["fps"], m["kind"],
                         m.get("ring_entry", 0), m.get("facing", "front"),
                         tuple(m["size"]), tuple(m["anchor"]),
                         m.get("h_left"), m.get("h_right"), m.get("ext", "png"))
    return lib


def load_gaze(assets_root, data: dict = None) -> Gaze | None:
    """读取 manifest 的 "gaze" 段。旧素材库没有这一段时返回 None，调用方回退到环形帧带。"""
    assets_root = Path(assets_root)
    if data is None:
        data = load_manifest(assets_root)
    g = data.get("gaze")
    if not g:
        return None
    counts = g["clips"]
    rows, cols = len(g["pitches"]), len(g["yaws"])
    h_frames = [[counts.get(f"h_{r}_{c}") for c in range(cols - 1)] for r in range(rows)]
    v_frames = [[counts.get(f"v_{c}_{r}") for r in range(rows - 1)] for c in range(cols)]
    size = g["size"]
    return Gaze(assets_root / g["dir"], g.get("ext", "png"),
                PoseGrid(g["yaws"], g["pitches"], h_frames, v_frames), counts,
                tuple(size), tuple(g["anchor"]), tuple(g.get("head", (size[0] / 2, 0))))
