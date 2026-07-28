"""素材管线：绿幕 mp4 → 抽帧 → 抠绿 → 裁剪对齐 → 缩放 → assets/<name>/ + manifest 登记"""
import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage


def chroma_key(rgb: np.ndarray, threshold: float = 0.30, despill: float = 0.9) -> np.ndarray:
    """RGB uint8 (H,W,3) → RGBA uint8。绿色背景变透明，毛边绿色溢出压回。"""
    f = rgb.astype(np.float32) / 255.0
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    greenness = g - np.maximum(r, b)                      # >0 越绿
    alpha = 1.0 - np.clip(greenness / threshold, 0.0, 1.0)
    g2 = g - np.clip(greenness, 0.0, None) * despill      # despill
    rgba = np.stack([r, g2, b, alpha], axis=-1)
    return np.round(rgba * 255).astype(np.uint8)


def estimate_bg(rgb: np.ndarray, border: int = 12) -> np.ndarray:
    """采样四边 border 像素的中位数颜色作为背景色（float32 0..1，shape (3,)）"""
    strips = np.concatenate([
        rgb[:border].reshape(-1, 3), rgb[-border:].reshape(-1, 3),
        rgb[:, :border].reshape(-1, 3), rgb[:, -border:].reshape(-1, 3)],
        axis=0)
    return (np.median(strips, axis=0) / 255.0).astype(np.float32)


def chroma_key_bg(rgb: np.ndarray, bg: np.ndarray, lo: float = 0.028, hi: float = 0.042,
                  despill: float = 0.9, eps: float = 1e-6,
                  cap_bright: float = 1.45, soft_bright: float = 0.15,
                  cap_dark: float = 0.65, soft_dark: float = 0.10,
                  gate_lo: float = 0.70, gate_hi: float = 0.85,
                  sharpen: int = 3) -> np.ndarray:
    """阴影鲁棒抠图（在真实素材上标定）。实测：地面阴影/高光的色度
    c=f/(r+g+b) 落在“bg 色度 ↔ 中性灰 (1/3,1/3,1/3)”的去饱和直线附近
    （地板比墙面更绿，故直线向更饱和一侧延伸，t 仅在中性端截断）。
    alpha 取三项最大值：
    1) 线距项：色度到该直线的距离 perp，<=lo 全透明，>=hi 全不透明；
    2) 亮白捞回：白毛也是中性色度，但亮度 ratio 远超地面（> cap_bright）；
    3) 暗毛捞回：深色条纹/尾尖为暗中性色（ratio < cap_dark），仅在色度
       靠近中性端（t 过 gate 门控）时生效，避免把偏绿的暗阴影捞成前景。
    最后用 sharpen 次 smoothstep 陡化过渡带，压缩半透明雾状残留。
    仍做绿色溢出抑制（despill）。返回 RGBA uint8。"""
    f = rgb.astype(np.float32) / 255.0
    bg = bg.astype(np.float32)
    chroma = f / (f.sum(axis=-1, keepdims=True) + eps)
    bg_chroma = bg / (bg.sum() + eps)
    d = np.float32(1.0 / 3.0) - bg_chroma                 # 去饱和方向：bg色度→中性灰
    t = ((chroma - bg_chroma) @ d) / ((d ** 2).sum() + eps)
    t_line = np.minimum(t, 1.0)                           # 中性端截断，饱和端延伸
    perp = np.sqrt(((chroma - (bg_chroma + t_line[..., None] * d)) ** 2).sum(axis=-1))
    alpha = np.clip((perp - lo) / (hi - lo), 0.0, 1.0)
    ratio = f.mean(axis=-1) / (bg.mean() + eps)           # 亮度/背景亮度
    alpha = np.maximum(alpha, np.clip((ratio - cap_bright) / soft_bright, 0.0, 1.0))
    gate = np.clip((t - gate_lo) / (gate_hi - gate_lo), 0.0, 1.0)
    alpha = np.maximum(alpha, np.clip((cap_dark - ratio) / soft_dark, 0.0, 1.0) * gate)
    for _ in range(sharpen):                              # smoothstep 陡化过渡带
        alpha = alpha * alpha * (3.0 - 2.0 * alpha)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    greenness = g - np.maximum(r, b)                      # >0 越绿
    g2 = g - np.clip(greenness, 0.0, None) * despill      # despill
    rgba = np.stack([r, g2, b, alpha], axis=-1)
    return np.round(rgba * 255).astype(np.uint8)


def ai_matte_frames(rgb_frames: list, model: str = "u2net") -> list:
    """rembg AI 抠图逐帧兜底：输入 RGB uint8 帧列表，输出 RGBA uint8 帧列表。
    惰性导入 rembg（未安装时模块仍可导入）；session 只建一次，逐帧复用。"""
    from rembg import new_session, remove  # 惰性导入，避免硬依赖
    session = new_session(model)
    out = []
    for rgb in rgb_frames:
        img = Image.fromarray(rgb, "RGB")
        rgba = remove(img, session=session, only_mask=False)
        out.append(np.asarray(rgba.convert("RGBA"), np.uint8).copy())
    return out


def rescue_thin_parts(frames_rgb: list, mattes: list, bg: np.ndarray,
                      threshold: float = 0.12, dilate: int = 10,
                      opaque_thresh: int = 128, propagate_thresh: int = 64) -> list:
    """AI 抠图细部找回：u2net 会整段漏掉蓬松细尾巴（RGB 里有尾巴、alpha 没有），
    且可能连续漏几十帧，时域邻帧填补救不回。对策（实验对比 alpha_matting /
    isnet / 多种色键后的胜者）：在"全片 AI 不透明掩膜并集膨胀 dilate 次"的
    猫区内，用绿度色键（chroma_key，thr=0.12 实测阴影泄漏最小）把 AI 漏掉的
    非绿像素捞回：alpha = max(ai_alpha, key_alpha * zone)。区外的地面阴影
    不受影响；区内阴影仍偏绿、被色键排除。rembg 在透明处把 RGB 清零，故
    被捞回像素的 RGB 取色键输出（原帧 despill 后）。背景不够绿（绿度 <
    threshold，色键无法分辨前景）时原样返回。返回新列表，不修改输入。

    实测 u2net 可能全片漏检整段尾巴（idle_sit 里 AI 右缘比色键短 ~120px，
    任意帧尾尖都不在并集 zone 内，膨胀 10 次的 ~10px 够不着）。对策：把
    初始 zone 沿“色键实心前景 (key_alpha>=propagate_thresh) 全片并集”做
    形态学传播（迭代 zone 膨胀的不动点），与主体相连的尾巴整段并入 zone；
    阴影偏绿、alpha 低于门槛不参与传播，与主体不相连的碎块也传不到。"""
    if float(bg[1] - max(bg[0], bg[2])) < threshold:
        return [m.copy() for m in mattes]
    union, solid = None, None
    keyed_frames = []
    for rgb, m in zip(frames_rgb, mattes):
        keyed = chroma_key(rgb, threshold=threshold)
        keyed_frames.append(keyed)
        opq = m[..., 3] >= opaque_thresh
        union = opq if union is None else (union | opq)
        s = keyed[..., 3] >= propagate_thresh
        solid = s if solid is None else (solid | s)
    zone = ndimage.binary_dilation(union, iterations=dilate)
    zone = ndimage.binary_propagation(zone, mask=zone | solid)  # 沿尾巴传播到尾尖
    out = []
    for keyed, matte in zip(keyed_frames, mattes):
        rescue_a = np.where(zone, keyed[..., 3], 0)
        fr = matte.copy()
        take = rescue_a > matte[..., 3]           # 仅被捞回处换 RGB（AI 透明处 RGB 已被清零）
        fr[take] = keyed[take]
        out.append(fr)
    return out


def keep_largest_component(rgba: np.ndarray, alpha_thresh: int = 8, dilate: int = 5,
                           keep_ratio: float = 0.15, connect_thresh: int = 1) -> np.ndarray:
    """去水印：保留主体（猫）连通域，清零远处小碎块（如水印文字）。
    实测：rembg 对细尾巴/运动模糊给出断开或仅靠极软 alpha 相连的碎块，
    直接取最大连通域会把尾巴整段删掉。对策：
    1) 连通性在“软掩膜(alpha>connect_thresh) 膨胀 dilate 次”上判定，
       让几乎相接/软连接的尾巴并入主体；输出 alpha 不膨胀、不修改。
    2) 碎块硬像素数(alpha>alpha_thresh) ≥ 最大块的 keep_ratio 也保留
       （极端断开兜底；水印文字远小于此比例）。无不透明像素时原样返回。"""
    hard = rgba[..., 3] > alpha_thresh
    if not hard.any():
        return rgba.copy()
    conn = ndimage.binary_dilation(rgba[..., 3] > connect_thresh, iterations=dilate)
    labels, n = ndimage.label(conn)
    counts = np.bincount(labels[hard].ravel(), minlength=n + 1)  # 按硬像素计碎块大小
    counts[0] = 0
    keep = counts >= max(counts.max() * keep_ratio, 1)
    out = rgba.copy()
    out[..., 3] = np.where(keep[labels], rgba[..., 3], 0)
    return out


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


def foot_anchor_x(frames: list, alpha_thresh: int = 64, bottom_frac: float = 0.18) -> int:
    """脚部质心锚点 x：全部帧底部 bottom_frac 行内不透明像素的平均 x
    （像素池化统计）。尾巴救回后画布带不对称尾部边距且各剪辑不同，
    画布中心对齐会让身体在剪辑切换时闪跳；脚部质心才是身体的稳定
    参照。底条无像素时回退画布中心 w//2。"""
    h, w = frames[0].shape[:2]
    top = h - max(int(round(h * bottom_frac)), 1)
    xs = np.concatenate([np.nonzero(fr[top:, :, 3] >= alpha_thresh)[1] for fr in frames])
    return int(round(xs.mean())) if len(xs) else w // 2


def align_frames_per_frame(frames: list, alpha_thresh: int = 8, margin: int = 8,
                           bottom_frac: float = 0.18) -> tuple:
    """逐帧裁剪各自 bbox 后，以“脚部质心”（各帧自己底条不透明像素的
    平均 x）对齐到统一画布：bbox 中心会随尾巴甩动而漂移（行走拖影），
    脚部质心才稳。底条行数按统一画布高 H 计（而非各帧裁剪高），
    与入库后在统一画布上的测量一致，否则裁剪高度波动会引入几像素
    对齐抖动。画布宽 = 各帧相对脚部质心的左伸/右伸最大值之和；
    每帧贴到脚部质心落在 x=max_left 处、贴底。
    返回 (同尺寸 RGBA 帧列表, 公共脚部锚点 x=max_left)。"""
    cropped = [crop_frames([fr], union_bbox([fr], alpha_thresh, margin))[0] for fr in frames]
    H = max(c.shape[0] for c in cropped)
    rows = max(int(round(H * bottom_frac)), 1)
    feet = []
    for c in cropped:
        xs = np.nonzero(c[max(c.shape[0] - rows, 0):, :, 3] >= 64)[1]
        feet.append(int(round(xs.mean())) if len(xs) else c.shape[1] // 2)
    max_left = max(feet)
    max_right = max(c.shape[1] - f for c, f in zip(cropped, feet))
    W = max_left + max_right
    out = []
    for c, f in zip(cropped, feet):
        h, w = c.shape[:2]
        canvas = np.zeros((H, W, 4), np.uint8)
        x, y = max_left - f, H - h
        canvas[y:y + h, x:x + w] = c
        out.append(canvas)
    return out, max_left


def scale_frames(frames: list, target_h: int, sharpen: int = 1) -> list:
    """LANCZOS 缩放会在轮廓外扩散出半透明边缘，缩放后对 alpha 做
    sharpen 次 smoothstep 锐化，压缩雾状边（极值 0/255 不变）。
    实测 2 次会把蓬松尾巴的中 alpha 压没（幽灵尾），故默认 1 次。"""
    out = []
    for fr in frames:
        img = Image.fromarray(fr, "RGBA")
        w = max(round(img.width * target_h / img.height), 1)
        arr = np.asarray(img.resize((w, target_h), Image.LANCZOS)).copy()
        a = arr[..., 3].astype(np.float32) / 255.0
        for _ in range(sharpen):
            a = a * a * (3.0 - 2.0 * a)
        arr[..., 3] = np.round(a * 255).astype(np.uint8)
        out.append(arr)
    return out


def trim_ring_seam(frames: list, ring_entry: int, search_tail: int = 30,
                   min_loop: int = 8) -> list:
    """ring 缝合裁剪：AI 生成视频结尾回不到起始姿态，环 wrap 时可见跳变。
    在环尾 search_tail 帧内找与 loop[0] 最相似的帧 k（RGBA 缩到 ~64px 高
    后平均绝对差最小），裁掉 k 及其后所有帧——环恰好在最佳匹配帧之前
    结束，wrap 回 loop[0] 即无缝。保底：裁后环长需 ≥ min_loop，候选为空
    时原样返回。"""
    loop = frames[ring_entry:]
    n = len(loop)
    lo = max(n - search_tail, min_loop)
    if lo >= n:
        return list(frames)

    def small(fr):
        img = Image.fromarray(fr, "RGBA")
        w = max(round(img.width * 64 / img.height), 1)
        return np.asarray(img.resize((w, 64)), np.float32)

    ref = small(loop[0])
    best_k = min(range(lo, n), key=lambda k: np.abs(small(loop[k]) - ref).mean())
    if best_k >= n - 1:
        return list(frames)          # 最佳匹配即自然末帧，裁尾无益（尾部无真实重复帧）
    return list(frames[:ring_entry + best_k])


def extract_frames(video: Path, fps: int, out_dir: Path) -> list:
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
                    "-vf", f"fps={fps}", str(out_dir / "raw_%04d.png")], check=True)
    return sorted(out_dir.glob("raw_*.png"))


def process(video, name: str, fps: int, kind: str, height: int,
            ring_entry: int, facing: str, assets_root,
            anchor_mode: str = "union", key_mode: str = "bg",
            skip_head: int = 0, trim_seam: bool = False) -> None:
    video, assets_root = Path(video), Path(assets_root)
    with tempfile.TemporaryDirectory() as td:
        paths = extract_frames(video, fps, Path(td))
        rgbs = [np.asarray(Image.open(p).convert("RGB")) for p in paths]
    # AI 生成视频片头常有绿色闪罩（实测 ring_gaze 前 2 帧身体区
    # mean(g-max(r,b)) 比稳态高 ~12），直接丢弃片头 skip_head 帧。
    # 注意：ring 素材的 --ring-entry 需相应减去 skip_head。
    rgbs = rgbs[skip_head:]
    if key_mode == "ai":
        # AI 抠图兜底：不依赖背景色估计，走 rembg 逐帧分割；
        # 再用全片并集区内的绿度色键把 AI 漏掉的细尾巴捞回
        frames = ai_matte_frames(rgbs)
        bg = np.median(np.stack([estimate_bg(rgb) for rgb in rgbs]), axis=0)
        frames = rescue_thin_parts(rgbs, frames, bg)
    elif key_mode == "legacy":
        frames = [chroma_key(rgb) for rgb in rgbs]
    else:
        # 真实素材背景亮度会随时间漂移，逐帧估计背景色
        frames = [chroma_key_bg(rgb, estimate_bg(rgb)) for rgb in rgbs]
    frames = [keep_largest_component(fr) for fr in frames]
    if anchor_mode == "per-frame":
        frames, anchor_x = align_frames_per_frame(frames)
        src_h = frames[0].shape[0]
        frames = scale_frames(frames, height)
        anchor_x = round(anchor_x * height / src_h)   # 公共脚部锚点随缩放换算
    else:
        frames = crop_frames(frames, union_bbox(frames))
        frames = scale_frames(frames, height)
        anchor_x = None                               # ring 裁剪后再算，避免去尾帧污染池化统计
    if kind == "ring" and trim_seam:
        # 实测裁缝对真素材反而加重 wrap 顿挫，改为 --trim-seam 显式开启
        before = len(frames)
        frames = trim_ring_seam(frames, ring_entry)
        print(f"[ok] ring 缝合裁剪: 去尾 {before - len(frames)} 帧, 环长 {len(frames) - ring_entry}")
    if anchor_x is None:
        # 坐姿剪辑（union 模式）用 0.10 窄条（纯爪部触地带）：实测 0.18 条带
        # 会被贴地扫动的尾巴污染（idle_sit 逐帧质心漂 ±14px），而 0.10 条带
        # 全帧稳定 ±0.8px，且 idle↔ring 按此锚点叠加残差接近 0（闪跳消除）。
        anchor_x = foot_anchor_x(frames, bottom_frac=0.10)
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
                               "size": [w, h], "anchor": [anchor_x, h]}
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
    p.add_argument("--anchor", choices=["union", "per-frame"], default="union",
                   help="裁剪对齐方式：union=并集包围盒，per-frame=逐帧脚底锚点")
    p.add_argument("--key", choices=["bg", "legacy", "ai"], default="bg",
                   help="抠图方式：bg=自动背景色，legacy=纯绿 greenness，ai=rembg 逐帧兜底")
    p.add_argument("--skip-head", type=int, default=0,
                   help="丢弃片头 N 帧（AI 生成视频首帧绿闪）；ring 的 --ring-entry 需同步减 N")
    p.add_argument("--trim-seam", action="store_true",
                   help="ring 环缝自动裁尾（实测可能加重顿挫，默认关）")
    p.add_argument("--out", default="assets", help="素材库根目录")
    a = p.parse_args()
    process(a.video, a.name, a.fps, a.kind, a.height, a.ring_entry, a.facing, a.out,
            anchor_mode=a.anchor, key_mode=a.key, skip_head=a.skip_head,
            trim_seam=a.trim_seam)


if __name__ == "__main__":
    main()
