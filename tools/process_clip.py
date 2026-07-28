"""素材管线：绿幕 mp4 → 抽帧 → 抠绿 → 裁剪对齐 → 缩放 → assets/<name>/ + manifest 登记"""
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
