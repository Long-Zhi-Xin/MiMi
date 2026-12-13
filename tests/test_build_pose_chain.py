"""链式姿态带素材链（tools/build_pose_chain.py）：纯函数 + 合成视频跑通整条流水线。

成片的好坏靠预览图人工检查；这里保证结构正确：片段方向、行列顺序、manifest、中间行铺满两个真实行之间，
以及光流变形的方向——方向反了叠影只会更重，不会报错。"""
import io
import json
import shutil
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image
from scipy import ndimage

import tools.build_pose_chain as bpc

requires_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def frame(shape=(40, 40), color=(0.5, 0.5, 0.5)) -> np.ndarray:
    """预乘 RGBA float：整幅不透明的纯色帧"""
    out = np.zeros((*shape, 4), np.float32)
    out[..., :3] = color
    out[..., 3] = 1.0
    return out


def const(value: float) -> np.ndarray:
    return frame((4, 4), (value,) * 3)


def scene(corner_artifact=False) -> np.ndarray:
    """绿底 + 画面中央的棕色方块；方块里嵌一块纯绿“口袋”（爪缝）和一个黄绿色像素（眼睛）"""
    rgb = np.zeros((40, 48, 3), np.float32)
    rgb[..., 1] = 1.0                                     # 纯绿背景
    rgb[8:32, 12:36] = (0.55, 0.35, 0.25)                 # 猫
    rgb[14:18, 20:24] = (0.0, 1.0, 0.0)                   # 被猫围住的纯绿口袋
    rgb[26, 30] = (0.55, 0.80, 0.20)                      # 猫身上的黄绿色像素：不与边缘连通
    if corner_artifact:
        rgb[0, 0] = (0.55, 0.35, 0.25)                    # 帧边缘的压缩噪点：连通域标号 0
    return rgb


def textured_cat(scale=1.0, shift=(0.0, 0.0)) -> np.ndarray:
    """合成“猫”（源帧坐标 500×450，RGB float）：绿底上一块带随机纹理的躯干——配准靠的就是这种结构。
    可整体缩放 scale 倍（绕画面中心）再平移 shift（像素），模拟生成器重画时的大小、位置偏差。"""
    tex = ndimage.gaussian_filter(np.random.default_rng(0).random((500, 450)), 1.5)
    tex = (tex - tex.min()) / (tex.max() - tex.min()) * 0.6 + 0.3
    pm = np.zeros((500, 450, 4), np.float32)
    pm[25:488, 75:375, :3] = tex[25:488, 75:375, None]
    pm[25:488, 75:375, 3] = 1.0
    pm = bpc.place(pm, (225.0, 250.0), scale, (225.0 + shift[0], 250.0 + shift[1]), (500, 450))
    return pm[..., :3] + (1.0 - pm[..., 3:4]) * np.array([0.0, 1.0, 0.0], np.float32)


def keyed(img: np.ndarray) -> np.ndarray:
    """textured_cat 的输出 → 管线里的预乘帧"""
    return bpc.premultiply(bpc.key_green(img))


W, H = 240, 280                 # 流水线测试里合成视频的尺寸


def cat_frame(head_dx: int = 0, head_dy: int = 0) -> np.ndarray:
    """绿底上的“积木猫”（uint8 RGB）：带花纹的宽身体 + 上面的方头。head_dx / head_dy 是头相对正前位置的偏移。
    体侧是横条纹、胸口有几块斑点——躯干块在上下左右都得有唯一的纹理，纯色块或竖条配准不出来。"""
    rgb = np.zeros((H, W, 3), np.uint8)
    rgb[:] = (0, 255, 0)
    rgb[172:272, 40:200] = (200, 200, 200)
    rgb[172:272, 40:70][::16] = (70, 70, 70)               # 左体侧：横条纹
    rgb[172:272, 170:200][8::16] = (70, 70, 70)            # 右体侧：错开半格的横条纹
    rgb[190:196, 90:100] = (90, 90, 90)                    # 胸口的斑点
    rgb[222:228, 140:150] = (90, 90, 90)
    rgb[150:176, 92:148] = (120, 120, 120)
    x0, y0 = 88 + head_dx, 60 + head_dy
    rgb[y0:y0 + 80, x0:x0 + 64] = (150, 150, 150)
    rgb[y0 + 24:y0 + 40, x0 + 14:x0 + 22] = (255, 255, 255)       # 眼睛：定位头用的白点
    rgb[y0 + 24:y0 + 40, x0 + 42:x0 + 50] = (255, 255, 255)
    return rgb


# ---------- 路径与解码 ----------

def test_inside_confines_paths_to_project_root():
    assert bpc.inside("raw/pose_grid/gen2") == (bpc.ROOT / "raw/pose_grid/gen2").resolve()
    with pytest.raises(SystemExit):
        bpc.inside("../outside")


def test_find_accepts_any_listed_extension(tmp_path):
    with pytest.raises(SystemExit):
        bpc.find(tmp_path, "root")
    (tmp_path / "root.jpg").write_bytes(b"")
    assert bpc.find(tmp_path, "root").name == "root.jpg"


@requires_ffmpeg
def test_iter_frames_decodes_raw_video(tmp_path):
    video = tmp_path / "g.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=c=0x00FF00:s=16x12:d=0.5:r=24", "-pix_fmt", "yuv420p", str(video)], check=True)
    assert bpc.video_size(video) == (12, 16)
    frames_ = list(bpc.iter_frames(video, 12))
    assert len(frames_) == 6 and frames_[0].shape == (12, 16, 3)
    assert all(fr[..., 1].mean() > 240 and fr[..., 0].mean() < 20 for fr in frames_)


def test_fit_downscales_to_video_resolution():
    rgb = np.full((20, 20, 3), 0.5, np.float32)
    out = bpc.fit(rgb, (10, 10))
    assert out.shape == (10, 10, 3) and out.mean() == pytest.approx(0.5, abs=5e-3)
    assert bpc.fit(rgb, (20, 20)) is rgb


# ---------- 抠像与配色 ----------

def test_clear_watermark_paints_corner_green():
    rgb = np.ones((100, 100, 3), np.float32)
    bpc.clear_watermark(rgb)
    assert tuple(rgb[95, 90]) == (0.0, 1.0, 0.0) and tuple(rgb[5, 5]) == (1.0, 1.0, 1.0)


def test_clear_watermark_covers_wider_box_than_the_old_pipeline():
    rgb = np.full((100, 80, 3), 0.5, np.float32)
    bpc.clear_watermark(rgb)
    assert tuple(rgb[95, 62]) == (0.0, 1.0, 0.0)          # x=0.775：旧管线的框从 0.84 才开始，漏了水印左半
    assert tuple(rgb[80, 62]) == (0.5, 0.5, 0.5)          # 框以上不动


def test_load_root_returns_float_and_clears_watermark(tmp_path):
    path = tmp_path / "root.png"
    Image.fromarray(np.full((100, 100, 3), 255, np.uint8)).save(path)
    rgb = bpc.load_root(path)
    assert rgb.dtype == np.float32 and rgb.max() == 1.0
    assert tuple(rgb[95, 90]) == (0.0, 1.0, 0.0)


def test_key_green_removes_background_but_keeps_greenish_pixels_inside_the_cat():
    alpha = bpc.key_green(scene())[..., 3]
    assert alpha[0, 0] == 0.0                       # 背景
    assert alpha[20, 30] == 1.0                     # 猫
    assert alpha[26, 30] == 1.0                     # 黄绿色眼睛：不与边缘连通，保留
    assert alpha[15, 21] == 0.0                     # 爪缝里的纯绿口袋：按绿度判为背景


def test_key_green_border_noise_does_not_break_keying():
    """帧边缘有非绿噪点时，不能把整只猫都当成背景"""
    alpha = bpc.key_green(scene(corner_artifact=True))[..., 3]
    assert alpha[0, 1] == 0.0 and alpha[20, 30] == 1.0


def edge_scene(bg=(0.0, 1.0, 0.0), fur=(1.0, 1.0, 1.0), cover=0.5, size=(60, 60)) -> np.ndarray:
    """绿底 + 右边一块毛：第 29 列（上下各空 4 像素）是“cover 的毛 + (1−cover) 的背景”——抗锯齿边上的一列像素"""
    bg, fur = np.array(bg, np.float32), np.array(fur, np.float32)
    rgb = np.empty((*size, 3), np.float32)
    rgb[:] = bg
    rgb[4:-4, 30:] = fur
    rgb[4:-4, 29] = cover * fur + (1.0 - cover) * bg
    return rgb


def test_key_green_soft_edge_and_despill():
    rgb = np.zeros((12, 12, 3), np.float32)
    rgb[:, :6] = (0.0, 1.0, 0.0)                    # 左半绿底
    rgb[:, 6:] = (0.5, 0.5, 0.5)                    # 右半灰猫
    rgb[6, 6] = (0.5, 0.58, 0.5)                    # 紧贴背景、略带绿的毛边：绿度 0.08
    rgba = bpc.key_green(rgb)
    assert rgba[6, 6, 3] == pytest.approx(1.0 - (0.08 - 0.06) / (0.86 - 0.06), abs=2e-3)
    assert rgba[6, 6, 1] <= max(rgba[6, 6, 0], rgba[6, 6, 2]) + 1e-6      # 去溢色
    assert rgba[6, 11, 3] == 1.0 and rgba[6, 11, 1] == pytest.approx(0.5)  # 远离背景：不动


def test_key_green_edge_keeps_partial_coverage():
    """毛边是按覆盖率渐变的，不是按阈值硬切：半覆盖的像素拿到的透明度接近它的覆盖率（旧版直接判成背景）"""
    alpha = bpc.key_green(edge_scene(cover=0.5))[..., 3]
    assert alpha[30, 20] == 0.0 and alpha[30, 40] == 1.0
    assert alpha[30, 29] == pytest.approx(0.45, abs=0.05)
    faint = bpc.key_green(edge_scene(cover=0.2))[..., 3]
    assert faint[30, 29] == pytest.approx(0.075, abs=0.05)         # 两成覆盖：淡，但不是 0
    assert 0 < faint[30, 29] < alpha[30, 29] < 1.0


def test_key_green_follows_local_background_level():
    """背景不是纯绿、猫脚下还有更暗的阴影时，刻度跟着局部背景走：阴影是背景（透明），阴影上的半覆盖像素同样拿得到
    接近覆盖率的透明度；用整幅同一个刻度的话阴影会被当成半透明的毛"""
    bg, dark = (12 / 255, 199 / 255, 38 / 255), (5 / 255, 90 / 255, 17 / 255)
    rgb = edge_scene(bg=bg, fur=np.ones(3, np.float32), size=(90, 80))
    rgb[50:72, :29] = dark                            # 左下角一片阴影：紧挨着毛边那一列，上下都留了亮背景
    rgb[56:66, 29] = 0.5 * np.ones(3, np.float32) + 0.5 * np.array(dark, np.float32)
    alpha = bpc.key_green(rgb)[..., 3]
    assert alpha[60, 20] == 0.0 and alpha[60, 26] == 0.0 and alpha[60, 28] < 0.1      # 阴影、阴影紧挨毛的像素
    assert alpha[20, 26] == 0.0 and alpha[20, 28] < 0.1                              # 亮背景紧挨毛的像素
    assert alpha[60, 29] == pytest.approx(0.55, abs=0.08)
    assert alpha[20, 29] == pytest.approx(0.45, abs=0.08)
    assert alpha[60, 40] == 1.0 and alpha[50, 40] == 1.0


def test_key_green_fades_dark_fringe_but_keeps_bright_edges():
    """贴着轮廓的深色细边（接触阴影 / 压缩毛刺：比背景暗、绿度高、外侧紧挨着全透明）透明度减半；同样绿度的亮毛边不动"""
    rgb = edge_scene()
    rgb[20:40, 28] = (0.12, 0.30, 0.13)               # 一像素宽的深色细边：绿度 0.17，亮度不到背景的 40%
    alpha = bpc.key_green(rgb)[..., 3]
    assert alpha[30, 28] == pytest.approx(bpc.FRINGE_FADE * (1.0 - (0.17 - 0.06) / 0.8), abs=0.02)
    assert alpha[10, 29] == pytest.approx(0.45, abs=0.05)          # 细边以外的地方照旧是渐变的毛边
    assert bpc.key_green(edge_scene(cover=0.55, fur=(0.2, 0.18, 0.15)))[30, 29, 3] > 0.4   # 半覆盖的深色毛不在此列
    rgb = edge_scene()
    rgb[20:40, 28] = (0.65, 0.78, 0.65)               # 同样绿度（0.13）的亮毛边
    assert bpc.key_green(rgb)[30, 28, 3] == pytest.approx(1.0 - (0.13 - 0.06) / 0.8, abs=0.05)


def test_key_green_unmixes_edge_colour():
    """半透明像素的颜色要扣掉背景成分：一半深色毛一半背景的像素，颜色就是毛的颜色，而不是被压黑的暗边"""
    fur = np.array([0.20, 0.18, 0.15], np.float32)
    out = bpc.key_green(edge_scene(fur=fur))
    assert out[30, 29, 3] == pytest.approx(0.45, abs=0.05)
    assert out[30, 29, :3] == pytest.approx(fur, abs=0.04)
    assert out[30, 40, :3] == pytest.approx(fur, abs=1e-6)             # 实心像素的颜色不动


def test_key_green_pockets_follow_background_level():
    """口袋按背景绿度的比例判定：背景不是纯绿时，爪缝里同色的纯绿小块照样抠掉"""
    bg = (12 / 255, 199 / 255, 38 / 255)
    rgb = edge_scene(bg=bg, fur=(0.9, 0.9, 0.9))
    rgb[30:36, 40:46] = bg
    alpha = bpc.key_green(rgb)[..., 3]
    assert alpha[33, 43] == 0.0 and alpha[33, 50] == 1.0


def test_premultiply_and_tint():
    rgba = np.zeros((2, 2, 4), np.float32)
    rgba[..., :3] = (1.0, 0.5, 0.25)
    rgba[..., 3] = 0.5
    pm = bpc.premultiply(rgba)
    assert tuple(pm[0, 0]) == pytest.approx((0.5, 0.25, 0.125, 0.5))
    ones = np.ones(3, np.float32)
    out = bpc.tint(pm, ones, np.array([0.2, 0.0, 0.0], np.float32))
    assert tuple(out[0, 0]) == pytest.approx((0.6, 0.25, 0.125, 0.5))     # 偏移按 alpha 加权
    pm[0, 0, :4] = 0.0
    assert tuple(bpc.tint(pm, ones, ones)[0, 0]) == (0.0, 0.0, 0.0, 0.0)       # 透明像素不被染色


def test_prep_keys_a_green_frame():
    raw = np.zeros((8, 8, 3), np.uint8)
    raw[..., 1] = 255
    raw[2:6, 2:6] = (140, 90, 60)
    out = bpc.prep(raw)
    assert out.shape == (8, 8, 4) and out[0, 0, 3] == 0.0 and out[4, 4, 3] == 1.0


def test_color_match_estimates_white_fur_tint_offset():
    plate = frame((20, 20), (0.80, 0.78, 0.76))
    fr = plate.copy()
    fr[..., 0] += 0.05                             # 这一帧的白毛偏粉
    gain, off = bpc.color_match(fr, plate, y_cut=0)
    assert np.allclose(gain, 1.0) and np.allclose(off, [-0.05, 0.0, 0.0], atol=1e-3)
    fr[..., 1] += 0.5
    assert bpc.color_match(fr, plate, 0)[1][1] == pytest.approx(-0.12)      # 限幅


def test_color_match_falls_back_to_all_body_pixels():
    plate = frame((20, 20), (0.2, 0.2, 0.2))       # 深色猫：没有“白毛”
    fr = plate.copy()
    fr[..., 0] += 0.05
    assert bpc.color_match(fr, plate, y_cut=0)[1] == pytest.approx([-0.05, 0.0, 0.0], abs=1e-3)


def test_fit_color_takes_median_over_frames():
    plate = frame((20, 20), (0.80, 0.78, 0.76))
    frames_ = []
    for d in (0.02, 0.04, 0.30):                   # 一帧白毛明显偏色：中位数不受它影响
        fr = plate.copy()
        fr[..., 0] += d
        frames_.append(fr)
    gain, off = bpc.fit_color(frames_, plate, 0)
    assert np.allclose(gain, 1.0) and off[0] == pytest.approx(-0.04, abs=2e-3)


# ---------- 配准：把躯干对齐到根图 ----------

def test_body_box_sits_inside_the_lower_body():
    stage = bpc.make_stage(textured_cat(), (500, 450))
    x0, y0, x1, y1 = stage.box
    assert (x1 - x0) >= 40 and (y1 - y0) >= 30                  # 够大，纹理才够配准用
    assert (stage.plate[y0 + bpc.PAD_TOP:y1 + bpc.PAD_TOP, x0 + bpc.PAD_X:x1 + bpc.PAD_X, 3] > 0.5).all()
    assert y0 + bpc.PAD_TOP >= stage.y_cut                       # 在颈线以下：不受头部姿势影响


def test_ncc_finds_template_location():
    rng = np.random.default_rng(1)
    img = ndimage.gaussian_filter(rng.random((90, 110)), 2.0)
    tpl = img[30:60, 40:80]
    corr = bpc.ncc(img, tpl)
    assert corr.shape == (61, 71)
    assert np.unravel_index(int(np.argmax(corr)), corr.shape) == (30, 40)


def test_register_recovers_scale_and_shift():
    """放大 3% 又平移过的帧：缩放要估准，按配准结果贴回画布后躯干与根图重合"""
    stage = bpc.make_stage(textured_cat(), (500, 450))
    moved = keyed(textured_cat(scale=1.03, shift=(7.0, -5.0)))
    k, (dx, dy), peak = bpc.register(moved, stage.tpl, stage.box)
    assert k == pytest.approx(1 / 1.03, abs=0.004) and peak > 0.9
    back = stage.place(moved, k, dx, dy)
    y0, y1 = stage.box[1] + bpc.PAD_TOP, stage.box[3] + bpc.PAD_TOP
    x0, x1 = stage.box[0] + bpc.PAD_X, stage.box[2] + bpc.PAD_X
    assert np.abs(back[y0:y1, x0:x1] - stage.plate[y0:y1, x0:x1]).max() < 0.08
    still = bpc.register(keyed(textured_cat()), stage.tpl, stage.box)
    assert still[1] == pytest.approx((0.0, 0.0), abs=0.1)       # 没动过的帧：零平移


def test_register_with_known_scale_only_solves_shift():
    stage = bpc.make_stage(textured_cat(), (500, 450))
    k, (dx, dy), _ = bpc.register(keyed(textured_cat(shift=(-12.0, 9.0))), stage.tpl, stage.box, k=1.0)
    assert k == 1.0 and (dx, dy) == pytest.approx((-12.0, 9.0), abs=0.3)


def test_smooth_shifts_removes_jitter_but_keeps_motion():
    flat = [(3.0, -2.0)] * 9
    assert np.asarray(bpc.smooth_shifts(flat, 1.0)) == pytest.approx(np.asarray(flat), abs=1e-3)
    ramp = [(float(i), 0.0) for i in range(12)]
    assert np.asarray(bpc.smooth_shifts(ramp, 1.0))[3:-3] == pytest.approx(np.asarray(ramp)[3:-3], abs=1e-3)   # 线性运动不被拉平
    noisy = [(10.0 + (1.0 if i % 2 else -1.0), 0.0) for i in range(12)]
    out = bpc.smooth_shifts(noisy, 2.0)
    assert max(abs(x - 10.0) for x, _ in out) < 0.6
    assert bpc.smooth_shifts([(1.0, 1.0)], 1.0) == [(1.0, 1.0)]


def test_place_scales_and_moves_source():
    src = np.zeros((10, 10, 4), np.float32)
    src[3:6, 4:6] = 1.0                            # 下标空间的中心在 (x=4.5, y=4)
    out = bpc.place(src, (4.5, 4.0), 1.0, (7.5, 9.0), (20, 20))
    assert out[9, 7, 3] == pytest.approx(1.0) and out[9, 8, 3] == pytest.approx(1.0)
    assert out[8, 7, 3] == pytest.approx(1.0) and out[10, 7, 3] == pytest.approx(1.0)
    assert out[11, 7, 3] == pytest.approx(0.0) and out[9, 6, 3] == pytest.approx(0.0)
    assert out[9, 9, 3] == pytest.approx(0.0)
    big = bpc.place(src, (4.5, 4.0), 2.0, (10.5, 10.0), (20, 20))[..., 3]
    assert big[10, 10] == pytest.approx(1.0) and big.max() == pytest.approx(1.0)
    ys, xs = np.nonzero(big > 0.5)                  # 放大 2 倍：中心落到 (x=10.5, y=10)，亮块变宽
    assert ys.mean() == pytest.approx(10.0) and xs.mean() == pytest.approx(10.5)
    assert xs.max() - xs.min() > 2 and ys.max() - ys.min() > 3


# ---------- 进度 ----------

def test_progress_projects_frame_onto_first_last_axis():
    first = frame((40, 40), (0.2, 0.2, 0.2))
    first[:10, :10, :3] = 1.0                      # 头在左上
    last = frame((40, 40), (0.2, 0.2, 0.2))
    last[:10, 20:30, :3] = 1.0                     # 头在右上
    y_cut = 15
    assert bpc.progress(first, first, last, y_cut) == 0.0
    assert bpc.progress(last, first, last, y_cut) == 1.0
    assert bpc.progress(0.5 * first + 0.5 * last, first, last, y_cut) == pytest.approx(0.5)
    body_only = first.copy()
    body_only[20:] *= 0.5                          # 只有身体变了：不算进度
    assert bpc.progress(body_only, first, last, y_cut) == pytest.approx(0.0, abs=1e-6)
    assert bpc.progress(2.0 * last - first, first, last, y_cut) == 1.0      # 超出范围夹到 1


def test_progress_ignores_small_misregistration():
    """头已经转到末姿势、但整体错开几像素（生成器重画常见）：模糊后仍应量出接近 1"""
    first = frame((40, 40), (0.2, 0.2, 0.2))
    first[:10, :10, :3] = 1.0
    last = frame((40, 40), (0.2, 0.2, 0.2))
    last[:10, 20:30, :3] = 1.0
    shifted = np.roll(last, 2, axis=1)             # 右移 2px
    assert bpc.progress(shifted, first, last, 15) > 0.85


# ---------- 成片 ----------

def test_finish_unpremultiplies_zeroes_faint_alpha_and_crops():
    pm = np.zeros((20, 20, 4), np.float32)
    pm[4:16, 4:16, 3] = 0.5
    pm[4:16, 4:16, 0] = 0.5                       # 预乘红 0.5 → 非预乘 1.0
    pm[4:16, 4:16, 1] = 0.25
    pm[6, 6, 3] = 5 / 255                         # 近透明像素：清零（毛刺会拦截鼠标点击）
    out = bpc.finish(pm, crop=(2, 2, 18, 18), ext="png")
    assert out.shape == (16, 16, 4) and out.dtype == np.uint8
    assert tuple(int(v) for v in out[6, 6]) == (255, 128, 0, 128)
    assert out[4, 4, 3] == 0
    assert out[..., 3][out[..., 3] > 0].min() >= bpc.ALPHA_FLOOR


def test_finish_drops_far_fragments():
    pm = frame((60, 40))
    pm[30:] = 0.0
    pm[:, 35:] = 0.0                              # 主体 30×35
    pm[44:48, 3:7] = 1.0                          # 远处 4×4 小碎块（水印残留）
    out = bpc.finish(pm, crop=(0, 0, 40, 60), ext="png")
    assert out[10, 10, 3] == 255 and out[46, 5, 3] == 0


def test_finish_bleeds_color_into_transparent_pixels_for_webp():
    pm = np.zeros((20, 20, 4), np.float32)
    pm[5:15, 5:15, 0] = 1.0                       # 不透明红块
    pm[5:15, 5:15, 3] = 1.0
    webp = bpc.finish(pm, crop=(0, 0, 20, 20), ext="webp")
    png = bpc.finish(pm, crop=(0, 0, 20, 20), ext="png")
    assert tuple(int(v) for v in webp[10, 4]) == (255, 0, 0, 0)         # 透明像素带上邻近颜色
    assert tuple(int(v) for v in png[10, 4]) == (0, 0, 0, 0)
    assert tuple(int(v) for v in webp[10, 10]) == (255, 0, 0, 255)      # 不透明像素不变


# ---------- 链：画布、视频分析、取帧 ----------

def test_make_stage_centres_canvas_on_feet():
    stage = bpc.make_stage(cat_frame().astype(np.float32) / 255.0, (H, W))
    w, h = stage.crop[2] - stage.crop[0], stage.crop[3] - stage.crop[1]
    assert abs(stage.anchor[0] * 2 - w) <= 2              # 脚底锚点在水平正中
    assert stage.anchor[1] == h                            # 贴着画布底边
    assert 0 < stage.head[0] < w and 0 < stage.head[1] < h // 2
    assert stage.plate.shape == (*stage.shape, 4) and stage.plate[..., 3].max() == 1.0
    assert 0 <= stage.crop[0] < stage.crop[2] <= stage.shape[1] and 0 <= stage.crop[1] < stage.crop[3] <= stage.shape[0]


def test_clip_at_follows_monotone_envelope():
    clip = bpc.Clip("x", [], 1.0, [], [], [0.0, 0.1, 0.3, 0.25, 0.6, 1.0])
    assert clip.at([0.0, 0.3, 0.26, 0.5, 1.0]) == [0, 2, 2, 4, 5]     # 回摆的那一帧不会被选中
    assert clip.settled() == 5
    assert clip.at(0.9) == 5                                            # 标量也行；没走到的进度由末帧顶住


def test_clip_at_never_repeats_a_frame_when_the_video_stalls():
    """视频中途停了一下：相邻的目标进度落进同一帧，原样输出就是一张重复帧，光标扫过去头卡一下。"""
    clip = bpc.Clip("x", [], 1.0, [], [], [0.0, 0.2, 0.2, 0.2, 0.2, 0.6, 1.0])
    got = clip.at(np.linspace(0.0, 1.0, 6))
    assert got == [0, 1, 3, 4, 5, 6]                                     # 严格递增，重复的那一对摊到前后帧上
    assert clip.at([0.0, 0.2, 0.2]) == [0, 1, 2]
    assert clip.at([0.3, 0.25, 0.4]) == [5, 5, 5]                       # 不是非降的进度：只按包络查，不保证递增


def test_adhesion_measures_mean_colour_gap():
    a = np.zeros((4, 4, 4), np.uint8)
    a[..., 3] = 255
    b = a.copy()
    b[..., :3] = 20
    assert bpc.adhesion(a, a) == 0.0
    assert bpc.adhesion(a, b) == pytest.approx(20.0)
    b[..., 3] = 0
    assert bpc.adhesion(a, b) == 255.0                                  # 没有重叠的不透明像素


def box_frame(top: int, bottom: int, left: int, right: int, shape=(100, 100)) -> np.ndarray:
    """成品 uint8 RGBA：指定外接框（画布坐标）的不透明方块"""
    img = np.zeros((*shape, 4), np.uint8)
    img[top:bottom, left:right, :3] = 120
    img[top:bottom, left:right, 3] = 255
    return img


def test_edge_offsets_are_positive_where_the_frame_sticks_out():
    ref = box_frame(30, 70, 30, 70)
    assert bpc.edge_offsets(ref, ref) == (0, 0, 0, 0)
    assert bpc.edge_offsets(box_frame(20, 70, 30, 70), ref) == (10, 0, 0, 0)      # 头画高了
    assert bpc.edge_offsets(box_frame(30, 80, 30, 70), ref) == (0, 10, 0, 0)      # 身体画低了
    assert bpc.edge_offsets(box_frame(20, 86, 30, 70), ref) == (10, 16, 0, 0)     # 上下同时变高：被拉长了
    assert bpc.edge_offsets(box_frame(26, 74, 26, 74), ref) == (4, 4, 4, 4)       # 整体画大了一圈
    assert bpc.edge_offsets(box_frame(36, 64, 36, 64), ref) == (-6, -6, -6, -6)   # 整体画小了
    faint = ref.copy()
    faint[:30, 30:70, 3] = 100                                                    # 半透明的晕边不算轮廓
    assert bpc.edge_offsets(faint, ref) == (0, 0, 0, 0)
    empty = np.zeros((100, 100, 4), np.uint8)
    assert bpc.edge_offsets(empty, ref) == (0, 0, 0, 0) and bpc.edge_offsets(ref, empty) == (0, 0, 0, 0)


def test_clearance_measures_room_to_each_canvas_edge():
    assert bpc.clearance(box_frame(30, 70, 20, 90)) == (30, 30, 20, 10)
    assert bpc.clearance(box_frame(0, 100, 0, 100)) == (0, 0, 0, 0)
    speck = box_frame(30, 70, 30, 70)
    speck[5, 50, 3] = 3                                       # 一粒半透明的毛刺也算轮廓：离上边只剩 5px
    assert bpc.clearance(speck)[0] == 5
    assert bpc.clearance(np.zeros((40, 30, 4), np.uint8)) == (40, 40, 30, 30)


def test_review_flags_first_frames_that_registration_cannot_fix():
    """配准只对齐躯干、接缝只管紧挨结点的 4 帧：首帧被画大了 / 画高了，或者耳尖被画幅切掉，只能重生成。"""
    node = box_frame(30, 70, 30, 70)
    good = bpc.Clip("g", [], 1.0, [], [], [], top=40)
    assert bpc.review(node, node, good, seamed=True) == []
    stretched = bpc.review(box_frame(4, 86, 30, 70), node, good, seamed=True)
    assert len(stretched) == 1 and "拉长" in stretched[0] and "上 +26 下 +16" in stretched[0]
    assert "拉长" in bpc.review(box_frame(4, 86, 30, 70), node, good, seamed=False)[0]
    clipped = bpc.review(node, node, bpc.Clip("c", [], 1.0, [], [], [], top=0), seamed=True)
    assert len(clipped) == 1 and "耳尖" in clipped[0] and "切到" in clipped[0]
    assert bpc.review(node, node, bpc.Clip("c", [], 1.0, [], [], [], top=bpc.TOP_CLEAR), seamed=True) == []
    redrawn = node.copy()
    redrawn[..., :3] = 140                                                        # 颜色对不上：首帧没被沿用
    assert any("没被沿用" in note for note in bpc.review(redrawn, node, good, seamed=True))
    assert all("接缝" not in note for note in bpc.review(redrawn, node, good, seamed=False))
    assert len(bpc.review(box_frame(4, 86, 30, 70), node, bpc.Clip("c", [], 1.0, [], [], [], top=0), True)) == 2


def test_describe_reports_backswing():
    good = bpc.Clip("g", [None] * 3, 1.0, [(0.0, 0.0)] * 3, [0.99] * 3, [0.0, 0.5, 1.0])
    bad = bpc.Clip("b", [None] * 4, 1.0, [(0.0, 0.0)] * 4, [0.99] * 4, [0.0, 0.6, 0.4, 1.0])
    assert "回摆" not in bpc.describe(good)
    assert "4 帧" in bpc.describe(bad) and "回摆 0.20" in bpc.describe(bad)


def test_seam_jobs_ramp_from_the_node_and_set_seam_writes_the_node_end():
    node = np.zeros((4, 4, 4), np.uint8)
    frames_ = [np.full((4, 4, 4), 200, np.uint8) for _ in range(16)]
    jobs = bpc.seam_jobs(frames_, node, 4)
    assert all(a is node and b is frames_[j] for j, (a, b, _, _) in enumerate(jobs, 1))
    assert [steps for _, _, steps, _ in jobs] == [(0.2,), (0.4,), (0.6,), (0.8,)]     # 逐帧贴近视频自己的帧
    assert all(solid == 0.0 for _, _, _, solid in jobs)                              # 接缝：透明度照常平均
    assert len(bpc.seam_jobs(frames_[:3], node, 4)) == 2                           # 片段不够长：能接几帧接几帧
    assert bpc.seam_jobs(frames_, node, 0) == []

    target = list(frames_)
    bpc.set_seam(target, False, node, ["m1", "m2", "m3", "m4"])
    assert target[:5] == [node, "m1", "m2", "m3", "m4"] and target[5] is frames_[5]
    target = list(frames_)
    bpc.set_seam(target, True, node, ["m1", "m2"])                                 # 倒着放的片段：结点在最后一帧
    assert target[-3:] == ["m2", "m1", node] and target[0] is frames_[0]


# ---------- 中间行：光流对齐后混合 ----------

def test_shrink_averages_blocks_for_gray_and_rgba():
    img = np.arange(16, dtype=np.float32).reshape(4, 4)
    assert np.array_equal(bpc.shrink(img, 2), [[2.5, 4.5], [10.5, 12.5]])
    rgba = np.zeros((4, 4, 4), np.float32)
    rgba[..., 3] = 1.0
    rgba[0, 0, 0] = 8.0
    out = bpc.shrink(rgba, 2)
    assert out.shape == (2, 2, 4) and out[0, 0, 0] == 2.0 and (out[..., 3] == 1.0).all()
    assert bpc.shrink(np.ones((5, 5), np.float32), 2).shape == (2, 2)        # 除不尽的边丢掉


def test_subdivide_inserts_evenly_spaced_values():
    assert bpc.subdivide([1.0, 0.5, 0.0], [2, 1]) == [1.0, 0.75, 0.5, 0.0]
    assert np.allclose(bpc.subdivide([40.0, 0.0], [4]), [40.0, 30.0, 20.0, 10.0, 0.0])
    assert bpc.subdivide([1.0, 0.0], [1]) == [1.0, 0.0]


def test_subdivs_targets_the_pitch_step():
    assert bpc.subdivs([40.0, 0.0], 2.0) == [20]
    assert bpc.subdivs([30.0, 12.0, 0.0], 2.0) == [9, 6]               # 四舍五入到整格
    assert bpc.subdivs([10.0, 9.0], 2.0) == [1]                        # 不到一格：至少 1


def test_shot_holds_encoded_bytes_and_morph_job_can_encode(tmp_path):
    """中间行成片上千帧：子进程里直接编码，主进程只留字节；数组和 Shot 在流水线里可以混着用。"""
    u8 = textured_u8((20, 30))
    data = bpc.encode(u8, "png")
    assert isinstance(data, bytes) and np.array_equal(bpc.Shot(data).array, u8)
    assert bpc.as_array(u8) is u8 and np.array_equal(bpc.as_array(bpc.Shot(data)), u8)
    assert bpc.shot(bpc.Shot(data), "png").data == data and bpc.shot(data, "png").data == data
    bpc.write_clip(tmp_path / "c", [bpc.Shot(data), u8], "png")
    for i in range(2):
        assert np.array_equal(np.asarray(Image.open(tmp_path / "c" / f"frame_{i:03d}.png").convert("RGBA")), u8)

    pytest.importorskip("skimage")
    a = textured_u8()
    b = np.roll(a, 6, axis=1)
    plain = bpc.morph_job((a, b, (0.0, 0.5, 1.0), 1.0, "png"))
    packed = bpc.morph_job((bpc.shot(a, "png"), bpc.shot(b, "png"), (0.0, 0.5, 1.0), 1.0, "png", True))
    assert all(isinstance(fr, bytes) for fr in packed)
    back = np.asarray(Image.open(io.BytesIO(packed[1])).convert("RGBA"))
    assert np.abs(back.astype(int) - plain[1].astype(int)).max() == 0    # PNG 无损：编码前后是同一帧


def test_to_premultiplied():
    out = bpc.to_premultiplied(np.array([[[128, 200, 255, 128]]], np.uint8))
    assert out[0, 0, 3] == pytest.approx(128 / 255)
    assert out[0, 0, 1] == pytest.approx(200 / 255 * 128 / 255, abs=1e-6)


def test_warp_moves_content_along_the_flow():
    pm = np.zeros((16, 32, 4), np.float32)
    pm[4:12, 8:16] = 1.0
    f = np.zeros((2, 16, 32), np.float32)
    f[1] = 6.0                                            # 每个像素的流：向右 6 像素
    out = bpc._warp(pm, f, 1.0)
    centre = lambda a: float(np.nonzero(a[..., 3] > 0.5)[1].mean())
    assert centre(out) == pytest.approx(centre(pm) + 6.0, abs=0.01)
    assert np.array_equal(bpc._warp(pm, f, 0.0), pm)


def test_blend_averages_for_seams_and_intersects_silhouettes_for_midrows():
    """一帧有毛、另一帧是背景：接缝（solid=0）平均成半透明；中间行（solid=1）取交集，以露出得少的那帧为准。"""
    a, b = frame((8, 8), (1.0, 0.0, 0.0)), frame((8, 8), (0.0, 0.0, 1.0))
    a[:4, :4] = 0.0                                         # a 缺左上角，b 缺右下角
    b[4:, 4:] = 0.0
    seam = bpc.blend(a, b, 0.5)
    assert np.allclose(seam[:4, :4, 3], 0.5) and np.allclose(seam[4:, 4:, 3], 0.5)      # 直接平均 → 半透明的重影
    mid = bpc.blend(a, b, 0.5, 1.0)
    assert (mid[:4, :4, 3] == 0).all() and (mid[4:, 4:, 3] == 0).all()                 # 取交集 → 那两块不出现
    both = np.ones((8, 8), bool)
    both[:4, :4] = both[4:, 4:] = False
    assert (mid[..., 3][both] == 1).all()
    assert np.allclose(mid[..., 0][both], 0.5) and np.allclose(mid[..., 2][both], 0.5)  # 颜色照旧是平均
    for s, own in ((0.0, a), (1.0, b)):                    # 两端就是原帧（透明的那帧 0^0 = 1，不起作用）
        assert np.allclose(bpc.blend(a, b, s, 1.0), own, atol=1e-6)


def test_blend_fades_disputed_parts_out_before_the_midrow():
    """垂直过渡片里，只在一帧里有的部分（另一帧的远侧耳朵）从那一端向中间渐隐，到中间已经没有：
    每一步都取交集的话它会在真实行旁边一步冒出来（实测 0.29 → 0.99）。"""
    a, b = frame((4, 4), (1.0, 0.0, 0.0)), frame((4, 4), (0.0, 0.0, 1.0))
    a[0, 0] = 0.0                                           # 左上角只有 b 有
    steps = np.linspace(0.5, 1.0, 16)                       # 中间行 → 真实行，和片段的帧数一样
    alphas = np.array([bpc.blend(a, b, s, 1.0)[0, 0, 3] for s in steps])
    assert alphas[0] == 0 and alphas[-1] == pytest.approx(1.0)
    assert (np.diff(alphas) > 0).all()                      # 一路渐显，不回退
    assert 1.0 - alphas[-2] < 0.06                          # 紧挨真实行那一帧已经差不多全在，不是一步跳出来
    assert alphas[3] < 0.25                                 # 离中间行 1/5 处已经基本不见：停在这附近是实心的


def shifted_squares() -> tuple:
    """两帧里同一个方块右移 32px：深色方块和白底对比明显，内部再放两块亮纹理给光流跟踪"""
    a, b = np.zeros((160, 200, 4), np.uint8), np.zeros((160, 200, 4), np.uint8)
    for img, x0 in ((a, 40), (b, 72)):
        img[50:110, x0:x0 + 60] = (40, 40, 40, 255)
        img[62:70, x0 + 8:x0 + 16] = (230, 230, 230, 255)
        img[90:98, x0 + 40:x0 + 48] = (230, 230, 230, 255)
    return a, b


def test_flow_points_from_source_towards_target():
    pytest.importorskip("skimage")
    a, b = shifted_squares()
    f = bpc._flow(bpc.to_premultiplied(a), bpc.to_premultiplied(b))
    assert f.shape == (2, 160, 200)
    overlap = np.zeros((160, 200), bool)
    overlap[55:60, 78:94] = True                          # 两帧方块重叠处的一条纯色带
    assert np.median(f[1][overlap]) == pytest.approx(32.0, abs=1.5)     # 方向反了会是 -32
    assert abs(np.median(f[0][overlap])) < 1.0


def test_morph_all_says_so_when_scikit_image_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "skimage", None)      # 相当于没装
    blank = np.zeros((4, 4, 4), np.uint8)
    assert bpc.morph_all([], "png") == []                  # 没有任务就不需要光流
    with pytest.raises(SystemExit, match="scikit-image"):
        bpc.morph_all([(blank, blank, (0.5,), 0.0)], "png")


def test_morph_job_puts_features_halfway():
    pytest.importorskip("skimage")
    a, b = shifted_squares()
    out = bpc.morph_job((a, b, (0.0, 0.5, 1.0), 0.0, "png"))
    centre = lambda img: float(np.nonzero(img[..., 3] > 128)[1].mean())
    assert abs(centre(out[1]) - (centre(a) + centre(b)) / 2) < 1.5      # 方向反了会落到方块两端之外
    assert abs(centre(out[0]) - centre(a)) < 0.5 and abs(centre(out[2]) - centre(b)) < 0.5


def textured_u8(shape=(60, 60)) -> np.ndarray:
    """上半幅不透明、带纹理的成片帧（uint8 RGBA），下半幅透明。纹理的粗细接近成片里的毛发（周期几个像素）。"""
    tex = ndimage.gaussian_filter(np.random.default_rng(3).random(shape), 1.2)
    tex = (tex - tex.min()) / (tex.max() - tex.min())
    u8 = np.zeros((*shape, 4), np.uint8)
    top = shape[0] // 2
    u8[:top, :, :3] = (tex[:top][..., None] * 180 + 40).astype(np.uint8)
    u8[:top, :, 3] = 255
    return u8


def test_match_sharpness_restores_detail_lost_to_blurring():
    sharp = textured_u8()
    blurred = sharp.copy()
    blurred[..., :3] = np.stack([ndimage.gaussian_filter(sharp[..., c], 0.8) for c in range(3)], -1).round().astype(np.uint8)
    assert bpc.detail(blurred) < 0.7 * bpc.detail(sharp)
    out = bpc.match_sharpness(blurred, bpc.detail(sharp))                # 偏糊：锐化回去
    assert abs(bpc.detail(out) - bpc.detail(sharp)) < 0.1 * bpc.detail(sharp)
    softer = bpc.match_sharpness(sharp, bpc.detail(blurred))             # 偏锐：往模糊里掺
    assert abs(bpc.detail(softer) - bpc.detail(blurred)) < 0.05 * bpc.detail(blurred)
    assert bpc.match_sharpness(sharp, bpc.detail(sharp)) is sharp        # 已经差不多：原样返回
    flat = np.full((60, 60, 4), 255, np.uint8)
    assert bpc.match_sharpness(flat, 5.0) is flat                        # 纯色块调不动：原样返回


def test_morph_job_levels_synthetic_frames_with_their_sources():
    pytest.importorskip("skimage")
    a = textured_u8()
    b = np.roll(a, 6, axis=1)                                           # 同一只“猫”横移 6px
    da, db = bpc.detail(a), bpc.detail(b)
    out = bpc.morph_job((a, b, (0.0, 0.5, 1.0), 1.0, "png"))
    target = (da + db) / 2.0
    assert abs(bpc.detail(out[1]) - target) < 0.10 * target             # 合成中间行：向两帧看齐
    plain = bpc.finish(bpc.blend(bpc.to_premultiplied(a), bpc.to_premultiplied(b), 0.5, 0.0), (0, 0, 60, 60), "png")
    assert bpc.detail(plain) < 0.8 * target                             # 不对齐的话，两帧直接平均就是糊的
    seam = bpc.morph_job((a, b, (0.2,), 0.0, "png"))[0]                 # 接缝也对齐：目标是视频自己那一帧的清晰度
    goal = db                                                            # 目标是视频自己那一帧的清晰度，不看结点那一头
    assert abs(bpc.detail(seam) - goal) < 0.10 * goal
    assert bpc.match_sharpness(a, db * 0.5, soften=False) is a           # 接缝只锐化不模糊：已经比目标锐的原样返回
    assert np.abs(out[0].astype(int) - a).max() <= 1 and np.abs(out[2].astype(int) - b).max() <= 1   # 两端仍是原帧


# ---------- 整条流水线 ----------

def write_video(path, frames) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                    "-r", "24", "-i", "-", "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p", str(path)],
                   input=b"".join(fr.tobytes() for fr in frames), check=True)


def make_library(gen, n: int = 24, raise_px: int = 40) -> None:
    """合成一套链式素材（2 行）：根图 + 垂直链（头抬 raise_px 像素）+ 每行左右各一段行扫描（头横移 48px）。
    行扫描的首帧比链上对应那一帧低 2px：生成器不会逐像素沿用给它的首帧。"""
    gen.mkdir(parents=True)
    Image.fromarray(cat_frame()).save(gen / "root.png")
    write_video(gen / "col_up.mp4", [cat_frame(0, -round(raise_px * i / (n - 1))) for i in range(n)])
    for i, dy in ((0, -raise_px), (1, 0)):
        for side, span in (("r", 48), ("l", -48)):
            write_video(gen / f"row_{i}_{side}.mp4",
                        [cat_frame(round(span * t / (n - 1)), dy + 2) for t in range(n)])


def average_morph(jobs, ext, encode: bool = True, **_):
    """morph_all 的替身：不配准、直接按比例混合（输入可能是编码好的 Shot，和真的 morph_job 一样先解码）。
    光流本身另测，这里只看网格结构。返回类型和真的 morph_all 一致：encode 为真（合成中间行）时是编码好的
    字节，为假（接缝）时是 uint8 帧。"""
    out = []
    for a, b, steps, _ in jobs:
        a, b = bpc.as_array(a), bpc.as_array(b)
        frames = [np.rint(a.astype(np.float32) * (1.0 - s) + b.astype(np.float32) * s).astype(np.uint8)
                  for s in steps]
        out.append([bpc.encode(fr, ext) for fr in frames] if encode else frames)
    return out


def eyes(img: np.ndarray) -> tuple:
    """两只眼睛白点的平均 (x, y)。"""
    ys, xs = np.nonzero((img[..., :3] > 235).all(axis=-1) & (img[..., 3] > 200))
    return float(xs.mean()), float(ys.mean())


def top(img: np.ndarray) -> int:
    """颈线以上最上面的不透明行（头的顶边）。"""
    return int(np.nonzero(img[:150, :, 3] > 0)[0].min())


@requires_ffmpeg
def test_build_writes_full_grid_from_chained_clips(tmp_path, monkeypatch, capsys):
    gen, out = tmp_path / "gen", tmp_path / "assets"
    make_library(gen)
    out.mkdir()
    stale = out / "gaze" / "k_9_9"
    stale.mkdir(parents=True)
    (stale / "frame_000.png").write_bytes(b"stale")       # 上一版素材留下的片段
    monkeypatch.setattr(bpc, "morph_all", average_morph)
    bpc.build(gen, out, rows=[1.0, 0.0], pitch_labels=[40.0, 0.0], yaw_max=60.0, ext="png", idle_fps=12,
              pitch_step=10.0)

    g = json.loads((out / "manifest.json").read_text("utf-8"))["gaze"]
    rows = 5                                               # 40° 的真实行区间按 10° 分成 4 格
    assert g["yaws"] == [-60.0, -30.0, 0.0, 30.0, 60.0]
    assert g["pitches"] == pytest.approx([40.0, 30.0, 20.0, 10.0, 0.0])
    assert len(g["clips"]) == rows * 5 + rows * 4 and g["ext"] == "png"
    assert not any(cid.startswith("v_") for cid in g["clips"])           # 行够密了，不再要垂直过渡片
    assert all(g["clips"][f"k_{r}_{c}"] == 1 for r in range(rows) for c in range(5))
    assert all(g["clips"][f"h_{r}_{c}"] == bpc.H_FRAMES for r in range(rows) for c in range(4))     # 水平过渡：逐帧取，帧数多
    assert all((out / "gaze" / cid / f"frame_{i:03d}.png").exists()
               for cid, n in g["clips"].items() for i in range(n))
    assert not stale.exists()

    def load(cid, i=0):
        return np.asarray(Image.open(out / "gaze" / cid / f"frame_{i:03d}.png").convert("RGBA"), np.int16)

    def same(x, y):
        return float(np.abs(x - y).mean()) < 4.0

    last = bpc.H_FRAMES - 1
    for r in range(rows):                                  # 左侧扫描从中间转向左，切片后方向是 左 → 右
        assert same(load(f"h_{r}_0", 0), load(f"k_{r}_0")) and same(load(f"h_{r}_0", last), load(f"k_{r}_1"))
        assert same(load(f"h_{r}_3", 0), load(f"k_{r}_3")) and same(load(f"h_{r}_3", last), load(f"k_{r}_4"))
    for r in (0, rows - 1):                                # 真实行：紧挨中间列的片段从行结点起步，不是从视频首帧
        assert np.array_equal(load(f"h_{r}_2", 0), load(f"k_{r}_2"))
        assert np.array_equal(load(f"h_{r}_1", last), load(f"k_{r}_2"))
    for r in (0, rows - 1):                                # 真实行从左到右，头越来越靠右，半程结点在正中
        xs = [eyes(load(f"k_{r}_{c}"))[0] for c in range(5)]
        assert xs == sorted(xs) and abs(xs[1] - (xs[0] + xs[2]) / 2) < 3
    for c in (1, 3):                                       # 中间行自上而下越来越靠下行。替身是线性混合：
        xs = np.nonzero(load(f"k_0_{c}")[20:40, :, 3] > 250)[1]                # 上行的头比下行高 40px，最上面一截只有上行有，
        tops = [float(load(f"k_{r}_{c}")[30, xs.min():xs.max() + 1, 3].mean()) for r in range(rows - 1)]
        assert tops == pytest.approx([255, 191, 128, 64], abs=2)              # 那里的不透明度就是 1 − s
    tops = [top(load(f"k_{r}_2")) for r in range(rows)]   # 中间列自上而下；最下面一格从根图接缝过来，只保证越来越低
    assert tops == sorted(set(tops))
    log = capsys.readouterr().out
    assert "首帧与行结点色差" in log and "首帧轮廓 上" in log
    assert "轮廓离画布边" in log and "[warn]" not in log      # 合成素材的首帧只比重画低 2px，头顶也还在画布里


@requires_ffmpeg
def test_build_warns_when_the_cat_touches_the_canvas_edge(tmp_path, monkeypatch, capsys):
    """抬头再侧转时耳尖会比根图的头顶高出一截（本批实测 40px）：画布上方的留白不够，耳尖就被切平。"""
    gen, out = tmp_path / "gen", tmp_path / "assets"
    monkeypatch.setattr(bpc, "morph_all", average_morph)
    monkeypatch.setattr(bpc, "TOP_MARGIN", 20)             # 合成素材的头顶离画面上边只有 60px：留白调小，画布顶边才落在画面里
    # 带中间行：中间行是子进程里编码好的字节，量贴边之前要先解码（第一版在这里崩过，测试替身当时没拦住）
    args = dict(rows=[1.0, 0.0], pitch_labels=[30.0, 0.0], yaw_max=60.0, ext="png", idle_fps=12, pitch_step=10.0)
    make_library(gen, raise_px=10)                           # 头顶比根图高 10px，离画布上边还有 10px
    bpc.build(gen, out, **args)
    log = capsys.readouterr().out
    assert "轮廓离画布边：上 ≥" in log and "上 ≥0px" not in log and "[warn]" not in log
    make_library(tmp_path / "gen2", raise_px=30)             # 头顶高出画布上边 10px
    shutil.rmtree(out)
    bpc.build(tmp_path / "gen2", out, **args)
    log = capsys.readouterr().out
    assert "[warn] 有帧贴到了画布边上" in log and "（上）" in log


@requires_ffmpeg
def test_build_runs_end_to_end_with_the_real_optical_flow(tmp_path, monkeypatch, capsys):
    pytest.importorskip("skimage")
    """不用替身、用真的 morph_all 跑完整条管线。替身的返回类型和真函数不一致时（字节 / 数组），
    用替身的测试全绿也说明不了真跑得通：带贴边检查的第一版就是这样，58 个测试全过，
    真素材把 1488 对帧算完才在量贴边时崩掉。"""
    gen, out = tmp_path / "gen", tmp_path / "assets"
    make_library(gen, n=6)
    monkeypatch.setattr(bpc, "H_FRAMES", 3)                # 每个列区间 3 帧：只看路径通不通，不看出图
    bpc.build(gen, out, rows=[1.0, 0.0], pitch_labels=[40.0, 0.0], yaw_max=60.0, ext="webp", idle_fps=12,
              pitch_step=20.0)
    g = json.loads((out / "manifest.json").read_text("utf-8"))["gaze"]
    assert len(g["pitches"]) == 3 and all(n == 3 for cid, n in g["clips"].items() if cid.startswith("h_"))
    assert all((out / "gaze" / cid / "frame_000.webp").exists() for cid in g["clips"])
    log = capsys.readouterr().out
    assert "轮廓离画布边：上 ≥" in log and "上 ≥0px" not in log and "[warn]" not in log


@requires_ffmpeg
def test_analyse_reports_how_close_the_cat_gets_to_the_top_edge(tmp_path):
    """生成器会把猫画高、拉长（实测高度 ×1.09），耳尖就被画面上边切掉，成品上是平切缺口。"""
    gen = tmp_path / "gen"
    make_library(gen)
    stage = bpc.make_stage(bpc.fit(bpc.load_root(gen / "root.png"), (H, W)), (H, W))
    assert bpc.analyse("col_up", gen / "col_up.mp4", stage).top == pytest.approx(20, abs=2)     # 抬到最高时头顶离上边 20px
    assert bpc.analyse("row_1_r", gen / "row_1_r.mp4", stage).top == pytest.approx(62, abs=2)   # 平视 60px，首帧重画低了 2px


@requires_ffmpeg
def test_build_without_midrows_and_export_first(tmp_path, monkeypatch):
    gen, out = tmp_path / "gen", tmp_path / "assets"
    make_library(gen)
    monkeypatch.setattr(bpc, "morph_all", average_morph)   # 接缝仍要变形：用替身，只看结构（光流另测）
    bpc.build(gen, out, rows=[1.0, 0.0], pitch_labels=[40.0, 0.0], yaw_max=60.0, ext="png", idle_fps=12,
              midrows=False, export_first=True)
    first = np.asarray(Image.open(gen / "first" / "row_0.png").convert("RGB"), np.int16)
    assert np.abs(first - cat_frame(0, -40)).mean() < 6 and not out.exists()      # 只导出首帧，不动素材库
    bpc.build(gen, out, rows=[1.0, 0.0], pitch_labels=[40.0, 0.0], yaw_max=60.0, ext="png", idle_fps=12,
              midrows=False)
    g = json.loads((out / "manifest.json").read_text("utf-8"))["gaze"]
    assert len(g["clips"]) == 2 * 5 + 2 * 4 and not any(cid.startswith("v_") for cid in g["clips"])
    assert g["pitches"] == [40.0, 0.0]


@requires_ffmpeg
def test_build_rejects_incomplete_input(tmp_path):
    gen, out = tmp_path / "gen", tmp_path / "assets"
    make_library(gen)
    (gen / "row_1_l.mp4").unlink()
    args = dict(yaw_max=60.0, ext="png", idle_fps=12)
    with pytest.raises(SystemExit, match="不齐全"):
        bpc.build(gen, out, [1.0, 0.0], [40.0, 0.0], **args)
    with pytest.raises(SystemExit, match="递减分数"):
        bpc.build(gen, out, [1.0, 0.5], [40.0, 20.0], **args)
    with pytest.raises(SystemExit, match="递减角度"):
        bpc.build(gen, out, [1.0, 0.0], [0.0, 40.0], **args)
    (gen / "col_up.mp4").unlink()
    with pytest.raises(SystemExit, match="缺少垂直链"):
        bpc.build(gen, tmp_path / "x", [1.0, 0.0], [40.0, 0.0], **args)
