"""素材管线：绿幕 mp4 → 抽帧 → 抠绿 → 裁剪对齐 → 缩放 → assets/<name>/ + manifest 登记"""
import numpy as np


def chroma_key(rgb: np.ndarray, threshold: float = 0.30, despill: float = 0.9) -> np.ndarray:
    """RGB uint8 (H,W,3) → RGBA uint8。绿色背景变透明，毛边绿色溢出压回。"""
    f = rgb.astype(np.float32) / 255.0
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    greenness = g - np.maximum(r, b)                      # >0 越绿
    alpha = 1.0 - np.clip(greenness / threshold, 0.0, 1.0)
    g2 = g - np.clip(greenness, 0.0, None) * despill      # despill
    rgba = np.stack([r, g2, b, alpha], axis=-1)
    return np.round(rgba * 255).astype(np.uint8)
