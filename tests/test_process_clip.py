import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from tools.process_clip import chroma_key, union_bbox, crop_frames, scale_frames
from tools.process_clip import estimate_bg, chroma_key_bg
from tools.process_clip import keep_largest_component
from tools.process_clip import align_frames_per_frame
from tools.process_clip import foot_anchor_x
from tools.process_clip import trim_ring_seam
from tools.process_clip import ai_matte_frames
from tools.process_clip import rescue_thin_parts
from tools.process_clip import process

requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
requires_rembg = pytest.mark.skipif(
    importlib.util.find_spec("rembg") is None, reason="rembg not installed")


def test_pure_green_becomes_transparent():
    img = np.zeros((4, 4, 3), np.uint8)
    img[..., 1] = 255
    out = chroma_key(img)
    assert out.shape == (4, 4, 4)
    assert out[..., 3].max() == 0


def test_cat_colors_stay_opaque():
    img = np.full((2, 2, 3), (120, 90, 60), np.uint8)  # 棕色毛
    out = chroma_key(img)
    assert out[..., 3].min() == 255


def test_despill_suppresses_green_cast():
    img = np.full((1, 1, 3), (100, 200, 100), np.uint8)  # 偏绿毛边
    out = chroma_key(img)
    assert out[0, 0, 1] <= max(out[0, 0, 0], out[0, 0, 2]) + 30


def test_edge_pixel_gets_partial_alpha():
    img = np.full((1, 1, 3), (100, 138, 100), np.uint8)  # greenness ≈ 0.149 ≈ threshold/2
    out = chroma_key(img)
    assert 0 < out[0, 0, 3] < 255


# ---------- Feature 1: 自动背景色抠图 ----------

BG = (100, 160, 90)  # 真实素材的暗绿背景


def test_estimate_bg_samples_border_median():
    img = np.full((60, 80, 3), BG, np.uint8)
    img[20:40, 20:60] = (200, 50, 50)  # 中心前景不应影响估计
    bg = estimate_bg(img)
    assert bg.shape == (3,)
    assert np.allclose(bg, np.array(BG, np.float32) / 255.0, atol=0.02)


def test_chroma_key_bg_bg_pixel_transparent():
    img = np.full((2, 2, 3), BG, np.uint8)
    out = chroma_key_bg(img, np.array(BG, np.float32) / 255.0)
    assert out.shape == (2, 2, 4)
    assert out[..., 3].max() == 0


def test_chroma_key_bg_cat_pixel_opaque():
    img = np.full((2, 2, 3), (120, 90, 60), np.uint8)  # 棕色猫毛
    out = chroma_key_bg(img, np.array(BG, np.float32) / 255.0)
    assert out[..., 3].min() == 255


def test_chroma_key_bg_mixed_pixel_partial_alpha():
    # 色度边界像素：75% 背景 + 25% 猫毛，其色度距离落在 lo..hi 之间
    cat = np.array((120, 90, 60), np.float32)
    mix = (0.75 * np.array(BG, np.float32) + 0.25 * cat).astype(np.uint8)
    img = np.full((1, 1, 3), mix, np.uint8)
    out = chroma_key_bg(img, np.array(BG, np.float32) / 255.0)
    assert 0 < out[0, 0, 3] < 255


def test_chroma_key_bg_shadow_on_floor_transparent():
    # 地面阴影：与背景同色度但更暗（bg*0.55）→ 应全透明
    shadow = tuple(round(c * 0.55) for c in BG)  # (55, 88, 50)
    img = np.full((2, 2, 3), shadow, np.uint8)
    out = chroma_key_bg(img, np.array(BG, np.float32) / 255.0)
    assert out[..., 3].max() == 0


def test_chroma_key_bg_highlight_on_floor_transparent():
    # 地面高光：与背景同色度但更亮（bg*1.3，截断到 255）→ 应全透明
    hi = tuple(min(round(c * 1.3), 255) for c in BG)
    img = np.full((2, 2, 3), hi, np.uint8)
    out = chroma_key_bg(img, np.array(BG, np.float32) / 255.0)
    assert out[..., 3].max() == 0


def test_chroma_key_bg_white_fur_opaque():
    # 白毛是中性色度，背景是绿色度 → 距离足够大，必须全不透明
    img = np.full((2, 2, 3), (230, 230, 225), np.uint8)
    out = chroma_key_bg(img, np.array(BG, np.float32) / 255.0)
    assert out[..., 3].min() == 255


def test_chroma_key_bg_despill_suppresses_green_cast():
    img = np.full((1, 1, 3), (100, 200, 100), np.uint8)  # 偏绿毛边
    out = chroma_key_bg(img, np.array(BG, np.float32) / 255.0)
    assert out[0, 0, 1] <= max(out[0, 0, 0], out[0, 0, 2]) + 30


# ---------- Feature 2: 最大连通域去水印 ----------


def test_keep_largest_component_removes_watermark_blob():
    img = np.zeros((80, 100, 4), np.uint8)
    img[10:30, 10:30] = (120, 90, 60, 255)   # 猫：20x20
    img[60:63, 80:83] = (240, 240, 240, 255)  # 水印：远处 3x3
    out = keep_largest_component(img)
    assert out[60:63, 80:83, 3].max() == 0                      # 水印被清零
    assert np.array_equal(out[10:30, 10:30], img[10:30, 10:30])  # 猫不变
    assert img[60, 80, 3] == 255                                 # 不修改输入


def test_keep_largest_component_fully_transparent_unchanged():
    img = np.zeros((10, 10, 4), np.uint8)
    out = keep_largest_component(img)
    assert np.array_equal(out, img)


def test_keep_component_at_least_15pct_of_largest():
    # 第二块是最大块的 20%，距离 30px（膨胀够不着）→ 两块都保留
    img = np.zeros((80, 120, 4), np.uint8)
    img[10:30, 10:30] = (120, 90, 60, 255)   # 主体：20x20=400
    img[10:18, 60:70] = (120, 90, 60, 255)   # 碎块：8x10=80=20%，x 方向隔30px
    out = keep_largest_component(img)
    assert out[10:30, 10:30, 3].min() == 255
    assert out[10:18, 60:70, 3].min() == 255


def test_keep_thin_tail_strip_within_dilation_reach():
    # 2px 宽的“尾巴”条，最近点距主体 4px，且面积 < 15%（只能靠膨胀连通保住）
    img = np.zeros((80, 120, 4), np.uint8)
    img[10:40, 10:40] = (120, 90, 60, 255)   # 主体：30x30=900
    img[20:60, 44:46] = (120, 90, 60, 255)   # 尾巴：40x2=80 < 135(15%)，间隙 4px
    out = keep_largest_component(img)
    assert out[20:60, 44:46, 3].min() == 255
    assert out[10:40, 10:40, 3].min() == 255


def _blob(x, y, w=100, h=80):
    fr = np.zeros((h, w, 4), np.uint8)
    fr[y:y + 10, x:x + 10, 3] = 255
    return fr


def test_union_bbox_covers_all_frames():
    l, t, r, b = union_bbox([_blob(10, 10), _blob(60, 40)], margin=0)
    assert (l, t, r, b) == (10, 10, 70, 50)


def test_union_bbox_margin_clamped_to_canvas():
    l, t, r, b = union_bbox([_blob(0, 0)], margin=8)
    assert (l, t) == (0, 0) and r <= 100 and b <= 80


def test_crop_frames():
    out = crop_frames([_blob(10, 10)], (10, 10, 70, 50))
    assert out[0].shape == (40, 60, 4)


def test_scale_frames_keeps_ratio():
    out = scale_frames([np.zeros((80, 60, 4), np.uint8)], target_h=40)
    assert out[0].shape == (40, 30, 4)


def test_scale_frames_sharpens_alpha_fringe():
    # 缩放后的半透明边缘应被锐化：中低 alpha 压低、中高 alpha 抬升，极值不变
    fr = np.zeros((8, 8, 4), np.uint8)
    fr[:2, :, 3] = 64
    fr[2:4, :, 3] = 192
    fr[4:6, :, 3] = 255
    out = scale_frames([fr], target_h=8)[0]     # 同尺寸，只看锐化效果
    assert out[0, 0, 3] < 64
    assert out[2, 0, 3] > 192
    assert out[4, 0, 3] == 255
    assert out[7, 0, 3] == 0


def test_union_bbox_margin_clamped_both_sides():
    l, t, r, b = union_bbox([_blob(90, 70)], margin=8)  # blob spans to x=99, y=79
    assert (r, b) == (100, 80)


# ---------- Feature 3: 逐帧锚点对齐 ----------


def test_align_frames_per_frame_removes_traversal():
    frames = [_blob(10, 30), _blob(60, 30)]  # 同尺寸方块，x 位移不同
    out, anchor_x = align_frames_per_frame(frames, margin=4)
    assert out[0].shape == out[1].shape
    assert np.array_equal(out[0][..., 3], out[1][..., 3])  # 位置一致，横移被消除
    H, W = out[0].shape[:2]
    ys, xs = np.nonzero(out[0][..., 3] > 8)
    assert abs(xs.mean() - anchor_x) <= 1                  # 脚部质心落在返回锚点上
    assert ys.max() == H - 1 - 4                           # 贴底（保留 margin）


def _body_with_tail(tail_side: str) -> np.ndarray:
    """合成帧：身体方块贴近底部（脚），细尾巴条在上半部偏一侧。"""
    fr = np.zeros((100, 120, 4), np.uint8)
    fr[60:91, 45:66, 3] = 255                # 身体：底部方块，脚在 45..65
    if tail_side == "right":
        fr[30:37, 70:111, 3] = 255           # 尾巴甩右
    else:
        fr[30:37, 10:41, 3] = 255            # 尾巴甩左
    return fr


def test_foot_anchor_x_uses_bottom_strip_not_canvas_center():
    fr = _body_with_tail("right")            # 尾巴把 bbox 拉向右侧
    ax = foot_anchor_x([fr])
    assert abs(ax - 55) <= 1                 # 脚部（身体底边）质心 x=55
    assert ax != fr.shape[1] // 2            # 而不是画布中心 60


def test_foot_anchor_x_pools_pixels_over_all_frames():
    fr1 = np.zeros((50, 100, 4), np.uint8)
    fr1[45:, 10:21, 3] = 255                 # 脚 x=10..20
    fr2 = np.zeros((50, 100, 4), np.uint8)
    fr2[45:, 30:41, 3] = 255                 # 脚 x=30..40
    assert abs(foot_anchor_x([fr1, fr2]) - 25) <= 1


def test_foot_anchor_x_fallback_center_when_empty():
    fr = np.zeros((50, 100, 4), np.uint8)
    fr[0:5, 0:5, 3] = 255                    # 只有顶部像素，底条为空
    assert foot_anchor_x([fr]) == 50


def test_align_frames_per_frame_tail_flip_keeps_body_fixed():
    # 尾巴左右甩动会改变 bbox 中心，但身体（脚部质心）不应位移
    frames = [_body_with_tail("right"), _body_with_tail("left")]
    out, anchor_x = align_frames_per_frame(frames)
    assert out[0].shape == out[1].shape
    H = out[0].shape[0]
    assert np.array_equal(out[0][H // 2:, :, 3], out[1][H // 2:, :, 3])  # 下半部（身体）逐像素一致
    for fr in out:                           # 每帧脚部质心都落在返回锚点上
        strip = fr[int(H * 0.82):, :, 3] > 64
        assert abs(np.nonzero(strip)[1].mean() - anchor_x) <= 1


@requires_ffmpeg
def test_process_per_frame_anchor_stabilizes_centroid(tmp_path):
    video = _make_green_video(tmp_path)  # 椭圆逐帧右移
    root = tmp_path / "assets"
    process(video, name="walk_pf", fps=12, kind="loop", height=60,
            ring_entry=0, facing="left", assets_root=root, anchor_mode="per-frame")
    paths = sorted((root / "walk_pf").glob("frame_*.png"))
    frames = [np.asarray(Image.open(p)) for p in paths]
    assert len({f.shape for f in frames}) == 1             # 尺寸统一
    cxs = [np.nonzero(f[..., 3] > 8)[1].mean() for f in frames]
    assert max(cxs) - min(cxs) <= 2                        # 质心 x 基本不动


def _make_green_video(tmp: Path) -> Path:
    src = tmp / "src"
    src.mkdir()
    for i in range(12):
        img = Image.new("RGB", (160, 120), (0, 255, 0))
        d = ImageDraw.Draw(img)
        d.ellipse([40 + i, 30, 100 + i, 90], fill=(120, 90, 60))
        img.save(src / f"{i:03d}.png")
    video = tmp / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "12",
                    "-i", str(src / "%03d.png"), "-pix_fmt", "yuv420p", str(video)],
                   check=True)
    return video


# ---------- Feature 4: rembg AI 抠图兜底 ----------


@requires_rembg
def test_ai_matte_frames_returns_rgba_with_subject():
    img = Image.new("RGB", (160, 120), (0, 255, 0))
    ImageDraw.Draw(img).ellipse([40, 30, 120, 90], fill=(120, 90, 60))
    out = ai_matte_frames([np.asarray(img)])
    assert len(out) == 1
    fr = out[0]
    assert fr.shape == (120, 160, 4) and fr.dtype == np.uint8
    assert (fr[..., 3] > 200).any()      # 有不透明主体
    assert (fr[..., 3] < 30).any()       # 背景被抠掉


# ---------- Feature 5: AI 抠图细尾巴找回 ----------

GREEN = (28, 171, 44)      # 实拍绿幕背景色
FUR = (120, 90, 60)        # 棕色猫毛
SHADOW = (60, 65, 58)      # 地面暗阴影：近中性色（绿度低，色键会误判为前景，只能靠 zone 拦住）


def _rescue_fixture():
    """合成场景：主体 30x30；细尾巴条 2px 宽紧贴主体（zone 内）；
    阴影块在右下角远处（zone 外）。AI matte 只给了主体，丢了尾巴。"""
    rgb = np.full((80, 120, 3), GREEN, np.uint8)
    rgb[20:50, 40:70] = FUR              # 主体
    rgb[30:44, 36:38] = FUR              # 细尾巴：主体左侧 2px 宽，间隙 2px
    rgb[70:78, 100:118] = SHADOW         # 阴影：距主体 > dilate，zone 外
    matte = np.zeros((80, 120, 4), np.uint8)
    matte[20:50, 40:70] = (*FUR, 255)    # AI 只抄到主体，尾巴漏掉
    bg = np.array(GREEN, np.float32) / 255.0
    return rgb, matte, bg


def test_rescue_thin_parts_restores_missing_tail_strip():
    rgb, matte, bg = _rescue_fixture()
    out = rescue_thin_parts([rgb], [matte], bg)[0]
    assert out[30:44, 36:38, 3].min() == 255            # 尾巴被捞回
    assert np.array_equal(out[30:44, 36:38, :3], np.broadcast_to(FUR, (14, 2, 3)))
    assert np.array_equal(out[20:50, 40:70], matte[20:50, 40:70])  # 主体不变
    assert matte[30, 36, 3] == 0                        # 不修改输入


def test_rescue_thin_parts_ignores_shadow_outside_zone():
    rgb, matte, bg = _rescue_fixture()
    out = rescue_thin_parts([rgb], [matte], bg)[0]
    assert out[70:78, 100:118, 3].max() == 0            # zone 外阴影不被捞回
    assert out[0, 0, 3] == 0                            # 纯绿背景仍透明


def test_rescue_thin_parts_uses_union_zone_across_frames():
    # 尾巴区域只在第 1 帧的 matte 里不透明 → 并集 zone 覆盖到第 2 帧，
    # 第 2 帧 AI 全漏的尾巴也能被捞回（连续漏检多帧的核心场景）
    rgb, matte, bg = _rescue_fixture()
    matte_good = matte.copy()
    matte_good[30:44, 30:38] = (*FUR, 255)              # 第 1 帧 AI 自己抄到了长尾巴
    rgb2 = np.full((80, 120, 3), GREEN, np.uint8)
    rgb2[20:50, 40:70] = FUR
    rgb2[30:44, 30:38] = FUR                            # 长尾巴 8px，超出单帧 matte 膨胀范围
    out = rescue_thin_parts([rgb, rgb2], [matte_good, matte], bg)
    assert out[1][30:44, 30:38, 3].min() == 255         # 靠并集 zone 捞回整段尾巴


def test_rescue_thin_parts_propagates_zone_along_tail_beyond_dilation():
    # u2net 全片漏检整段尾巴：尾尖远超初始 zone（膨胀 10）的范围，
    # 靠沿色键实心前景的形态学传播把 zone 延伸到尾尖才能捞回
    rgb, matte, bg = _rescue_fixture()
    rgb[30:44, 5:38] = FUR                              # 长尾巴到 x=5，超出 zone 边界 x=30 达 25px
    out = rescue_thin_parts([rgb], [matte], bg)[0]
    assert out[30:44, 5:20, 3].min() == 255             # 初始 zone 外 15px+ 的尾段也被捞回
    assert out[70:78, 100:118, 3].max() == 0            # 不相连的阴影传不到，仍透明


def test_rescue_thin_parts_noop_when_bg_not_green():
    rgb = np.full((40, 40, 3), (90, 90, 95), np.uint8)  # 灰色背景，色键失效
    matte = np.zeros((40, 40, 4), np.uint8)
    matte[10:30, 10:30] = (*FUR, 255)
    bg = np.array((90, 90, 95), np.float32) / 255.0
    out = rescue_thin_parts([rgb], [matte], bg)[0]
    assert np.array_equal(out, matte)


@requires_ffmpeg
def test_process_end_to_end(tmp_path):
    video = _make_green_video(tmp_path)
    root = tmp_path / "assets"
    process(video, name="walk_left", fps=12, kind="loop", height=60,
            ring_entry=0, facing="left", assets_root=root)
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    m = manifest["clips"]["walk_left"]
    assert m["kind"] == "loop" and m["facing"] == "left"
    assert m["frames"] >= 10 and m["size"][1] == 60
    assert m["anchor"][1] == m["size"][1]              # 锚点 y 仍在脚底
    assert 0 <= m["anchor"][0] < m["size"][0]          # 锚点 x = 脚部质心（不再强制画布中心）
    first = np.asarray(Image.open(root / "walk_left" / "frame_000.png"))
    assert first.shape[2] == 4
    assert first[0, 0, 3] < 30          # 角落（原绿幕处）应透明
    assert (root / "walk_left" / f"frame_{m['frames'] - 1:03d}.png").exists()


# ---------- Feature 6: ring 缝合自动裁剪 ----------


def _ring_frames(entry: int, loop_patterns: list) -> list:
    """每个 pattern 值生成一帧：40x40 画布上放置 x=pattern*2 处的方块。"""
    frames = []
    for v in [f"e{i}" for i in range(entry)] + loop_patterns:
        fr = np.zeros((40, 40, 4), np.uint8)
        if isinstance(v, str):               # 入环帧：独特图案（顶部横条）
            fr[0:4, :, :] = 255
            fr[0:4, int(v[1:]) * 3:(int(v[1:]) + 1) * 3, 0] = 128
        else:
            fr[20:32, v * 2:v * 2 + 8] = 255
        frames.append(fr)
    return frames


def test_trim_ring_seam_cuts_before_best_match():
    # 环 16 帧：0..11 正常巡回，最后 4 帧是早期帧的重复，其中 loop[14]==loop[0]
    patterns = list(range(12)) + [10, 11, 0, 1]
    frames = _ring_frames(3, patterns)
    out = trim_ring_seam(frames, ring_entry=3)
    assert len(out) == 3 + 14                            # 环止于 loop[14] 之前
    assert np.array_equal(out[-1], frames[3 + 13])       # 最后一帧是 loop[13]
    assert np.array_equal(out[:3], frames[:3])           # 入环段不动


def test_trim_ring_seam_guards_min_loop_length():
    # 环仅 8 帧，最佳匹配在 loop[6]，裁到那会让环长 <8 → 不裁
    patterns = [0, 1, 2, 3, 4, 5, 0, 6]
    frames = _ring_frames(2, patterns)
    out = trim_ring_seam(frames, ring_entry=2)
    assert len(out) == len(frames)


def test_trim_ring_seam_search_tail_limits_range():
    # 完全重复出现在倒数第 5 帧，但 search_tail=3 只看最后 3 帧 → 选不到它
    patterns = list(range(20)) + [0, 17, 18, 19, 5]
    frames = _ring_frames(0, patterns)
    out = trim_ring_seam(frames, ring_entry=0, search_tail=3)
    assert len(frames) - len(out) <= 3


def test_trim_ring_seam_noop_when_natural_end_is_best_match():
    # 最佳匹配就是自然末帧（尾部没有更早的重复帧）→ 裁尾无益，不裁
    patterns = list(range(15)) + [0]
    frames = _ring_frames(2, patterns)
    out = trim_ring_seam(frames, ring_entry=2)
    assert len(out) == len(frames)


def test_trim_ring_seam_opt_in_process_default_off(tmp_path, monkeypatch):
    # Task: 环缝裁剪改为可选（默认关）。用打桩记录 process 是否调用 trim_ring_seam
    import tools.process_clip as pc
    calls = []
    monkeypatch.setattr(pc, "trim_ring_seam",
                        lambda frames, entry, **kw: (calls.append(entry), list(frames))[1])
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    video = _make_green_video(tmp_path)
    process(video, "r", 12, "ring", 60, 2, "front", tmp_path / "off")
    assert calls == []                                   # 默认不裁缝合
    process(video, "r", 12, "ring", 60, 2, "front", tmp_path / "on", trim_seam=True)
    assert calls == [2]                                  # 显式开启才裁


# ---------- Feature 7: --skip-head 丢弃片头异常帧 ----------


@requires_ffmpeg
def test_process_skip_head_drops_first_frames(tmp_path):
    # AI 生成视频片头常有绿色闪罩，skip_head=N 应恰好少 N 帧入库
    video = _make_green_video(tmp_path)
    process(video, "c", 12, "loop", 60, 0, "front", tmp_path / "a0")
    process(video, "c", 12, "loop", 60, 0, "front", tmp_path / "a2", skip_head=2)
    m0 = json.loads((tmp_path / "a0" / "manifest.json").read_text("utf-8"))["clips"]["c"]
    m2 = json.loads((tmp_path / "a2" / "manifest.json").read_text("utf-8"))["clips"]["c"]
    assert m2["frames"] == m0["frames"] - 2


@requires_ffmpeg
def test_process_updates_existing_manifest(tmp_path):
    video = _make_green_video(tmp_path)
    root = tmp_path / "assets"
    process(video, "a", 12, "loop", 60, 0, "front", root)
    process(video, "b", 12, "loop", 60, 0, "front", root)
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    assert set(manifest["clips"]) == {"a", "b"}
