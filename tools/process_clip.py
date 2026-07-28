"""素材管线：绿幕 mp4 → 抽帧 → 抠绿 → 裁剪对齐 → 缩放 → assets/<name>/ + manifest 登记"""
import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image


def chroma_key(rgb: np.ndarray, threshold: float = 0.30, despill: float = 0.9) -> np.ndarray:
    """RGB uint8 (H,W,3) → RGBA uint8。绿色背景变透明，毛边绿色溢出压回。"""
    f = rgb.astype(np.float32) / 255.0
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    greenness = g - np.maximum(r, b)                      # >0 越绿
    alpha = 1.0 - np.clip(greenness / threshold, 0.0, 1.0)
    g2 = g - np.clip(greenness, 0.0, None) * despill      # despill
    rgba = np.stack([r, g2, b, alpha], axis=-1)
    return np.round(rgba * 255).astype(np.uint8)


def union_bbox(frames: list, alpha_thresh: int = 8, margin: int = 8) -> tuple:
    """全部帧不透明像素并集的包围盒 (left, top, right, bottom)，带边距并夹在画布内。"""
    mask = None
    for fr in frames:
        m = fr[..., 3] > alpha_thresh
        mask = m if mask is None else (mask | m)
    if mask is None:
        raise ValueError("frames 为空，抽帧可能失败")
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        raise ValueError("所有帧全透明，请检查抠图阈值或素材背景色")
    h, w = mask.shape
    return (max(int(xs.min()) - margin, 0), max(int(ys.min()) - margin, 0),
            min(int(xs.max()) + 1 + margin, w), min(int(ys.max()) + 1 + margin, h))


def crop_frames(frames: list, bbox: tuple) -> list:
    l, t, r, b = bbox
    return [fr[t:b, l:r] for fr in frames]


def scale_frames(frames: list, target_h: int) -> list:
    out = []
    for fr in frames:
        img = Image.fromarray(fr, "RGBA")
        w = max(round(img.width * target_h / img.height), 1)
        out.append(np.asarray(img.resize((w, target_h), Image.LANCZOS)))
    return out


def extract_frames(video: Path, fps: int, out_dir: Path) -> list:
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
                    "-vf", f"fps={fps}", str(out_dir / "raw_%04d.png")], check=True)
    return sorted(out_dir.glob("raw_*.png"))


def process(video, name: str, fps: int, kind: str, height: int,
            ring_entry: int, facing: str, assets_root) -> None:
    video, assets_root = Path(video), Path(assets_root)
    with tempfile.TemporaryDirectory() as td:
        paths = extract_frames(video, fps, Path(td))
        frames = [chroma_key(np.asarray(Image.open(p).convert("RGB"))) for p in paths]
    frames = crop_frames(frames, union_bbox(frames))
    frames = scale_frames(frames, height)
    clip_dir = assets_root / name
    if clip_dir.exists():
        shutil.rmtree(clip_dir)
    clip_dir.mkdir(parents=True)
    for i, fr in enumerate(frames):
        Image.fromarray(fr, "RGBA").save(clip_dir / f"frame_{i:03d}.png")
    h, w = frames[0].shape[:2]
    mpath = assets_root / "manifest.json"
    manifest = json.loads(mpath.read_text("utf-8")) if mpath.exists() else {"clips": {}}
    manifest["clips"][name] = {"dir": name, "frames": len(frames), "fps": fps,
                               "kind": kind, "ring_entry": ring_entry, "facing": facing,
                               "size": [w, h], "anchor": [w // 2, h]}
    tmp = mpath.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(mpath)
    print(f"[ok] {name}: {len(frames)} 帧 → {clip_dir}")


def main():
    p = argparse.ArgumentParser(description="绿幕视频 → 透明序列帧素材")
    p.add_argument("video")
    p.add_argument("--name", required=True, help="剪辑名，如 ring_gaze / idle_sit / walk_left")
    p.add_argument("--fps", type=int, default=12)
    p.add_argument("--kind", choices=["loop", "once", "ring"], default="loop")
    p.add_argument("--height", type=int, default=500, help="输出高度像素")
    p.add_argument("--ring-entry", type=int, default=0, help="ring 素材的入环段帧数")
    p.add_argument("--facing", choices=["front", "left", "right"], default="front")
    p.add_argument("--out", default="assets", help="素材库根目录")
    a = p.parse_args()
    process(a.video, a.name, a.fps, a.kind, a.height, a.ring_entry, a.facing, a.out)


if __name__ == "__main__":
    main()
