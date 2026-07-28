"""生成开发占位素材（简笔猫），让程序在真素材产出前可运行。用法：python tools/make_dev_assets.py"""
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw

SIZE = (300, 400)
BODY = (125, 105, 85, 255)
HEAD = (145, 125, 100, 255)


def _cat(breathe: float = 0.0, gaze=None, leg: float = 0.0) -> Image.Image:
    img = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([70, 170 - breathe * 6, 230, 390], fill=BODY)      # 身体
    if leg:
        d.rectangle([135 + leg * 25, 340, 165 + leg * 25, 398], fill=BODY)  # 腿摆动示意
    d.ellipse([90, 40, 210, 170], fill=HEAD)                     # 头
    cx, cy = 150.0, 105.0
    if gaze is not None:
        ang, amp = gaze                                          # 视线方向角/幅度
        cx += math.cos(math.radians(ang)) * 35 * amp
        cy -= math.sin(math.radians(ang)) * 35 * amp
    d.ellipse([cx - 12, cy - 12, cx + 12, cy + 12], fill=(25, 25, 25, 255))  # 视线示意点
    return img


def _save(manifest, root: Path, name, frames, fps, kind, ring_entry=0, facing="front"):
    clip_dir = root / name
    clip_dir.mkdir(parents=True, exist_ok=True)
    for i, img in enumerate(frames):
        img.save(clip_dir / f"frame_{i:03d}.png")
    manifest["clips"][name] = {"dir": name, "frames": len(frames), "fps": fps,
                               "kind": kind, "ring_entry": ring_entry, "facing": facing,
                               "size": list(SIZE), "anchor": [SIZE[0] // 2, SIZE[1]]}


def build(root: Path) -> None:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    manifest = {"clips": {}}
    idle = [_cat(breathe=math.sin(i / 12 * 2 * math.pi)) for i in range(12)]
    entry = [_cat(gaze=(180, i / 11)) for i in range(12)]                     # 正面→最左
    loop = [_cat(gaze=(180 - i / 48 * 360, 1.0)) for i in range(48)]          # 左→上→右→下
    walk_l = [_cat(gaze=(180, 1.0), leg=math.sin(i / 8 * 2 * math.pi)) for i in range(8)]
    walk_r = [_cat(gaze=(0, 1.0), leg=math.sin(i / 8 * 2 * math.pi)) for i in range(8)]
    _save(manifest, root, "idle_sit", idle, 12, "loop")
    _save(manifest, root, "ring_gaze", entry + loop, 24, "ring", ring_entry=12)
    _save(manifest, root, "walk_left", walk_l, 12, "loop", facing="left")
    _save(manifest, root, "walk_right", walk_r, 12, "loop", facing="right")
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
    print(f"[ok] 占位素材已生成 → {root}")


if __name__ == "__main__":
    build(Path(__file__).resolve().parent.parent / "assets_dev")
