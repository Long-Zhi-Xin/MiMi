"""链式姿态带素材链：根图 + “首帧接上一段真实帧”的视频 → 透明序列帧 + manifest 登记。

关键做法（都是实测得出的）：
1. 没有关键姿势图。视频从不精确复现另一张单独生成的图（头的位置、大小、耳朵形状都对不上），
   拿它当每段视频的终点只能靠交叉淡化硬接，结点附近就是重影。这里每个网格结点都是某段视频里的
   真实帧，下一段视频以它为首帧——模型只需要“从这一帧自然动起来”。
2. 不锁身。转头时模型会带动肩颈一起动，把身体换回根图会在脖子上留一道台阶；这里整只猫取自视频帧，
   只把躯干配准到根图上，猫不会在画面里滑动。
3. 结点处按光流变形接缝。生成器不会逐像素沿用给它的首帧——每段视频都把猫重画了一遍（色差几 /255，
   脸型、耳朵大小跟着变；垂直链的首帧离根图 10.8/255）。紧挨结点的片段，前几帧从结点变形到视频自己的帧：
   直接接上去光标跨过结点时整只猫会跳一下，交叉淡化则是双重曝光。变形出来的这几帧会发虚，
   清晰度对齐到视频自己那一帧（结点可能是比视频帧锐得多的根图，不能当目标）。
4. 视频转到哪里，网格就到哪里：按“本段首帧 → 末帧”的进度等间隔取帧，不要求停在指定角度。
5. 行与行之间用光流对齐后混合，合成中间行（默认开）：两行只差一点俯仰，直接交叉淡化会叠出两只耳朵；
   先把两帧按光流推到中间位置再混合，中间帧是清楚的单个头，接近真实过渡帧。不用多生成视频。
   每个真实行区间按 --pitch-step 等分成若干格（默认约 2° 一行），同一对上下帧的各个中间行一次算完，
   光流只算一遍。行要密是因为运行时把相邻两行叠化显示，而两帧的毛发细节在像素级并不相关：
   行距 6° 时叠化出来眼睛、耳朵是双影；行距 2° 时和真实行分不出差别。
   混合时轮廓往两帧的交集靠（见 blend）：上下两行遮挡关系变了的位置（远侧耳朵在一行露出、在另一行被挡住），
   从区间正中起以露出得少的那一帧为准；透明度直接平均到正中还是半透明的重影。
   混合出来的帧比来源糊（实测只剩真实帧的 55%），所以每一帧的清晰度都对齐到两个来源帧的平均，
   不然光标上下移动时猫头一清楚一糊。
   局限：合不出“逐渐露出来”的过程。耳朵在哪两行之间隐没，紧挨露出那一行的头三个中间行里它还是半透明的
   （那一行独有的轮廓在这几行里约 65% → 35% → 20%），之后就完全不见，靠近另一行时也不会冒回来；真实行越密淡得越快。
   行差得大的格子（脸型都变了）靠光流也对不齐，想更准就多生成几行真实行（--rows 给更多分数）。
6. 入库前逐段查三样（review）：首帧色差、首帧轮廓、耳尖离画面上边。生成器大约每六段里有一段把猫竖向拉长约 9%
   （高度 ×1.09、宽度不变），有的耳尖被画面上边切平；配准只做整体缩放、接缝只管紧挨结点的 4 帧，这些都救不回来，
   只能换备选。成品的轮廓到画布四边也量一遍：抬头再侧转时耳尖比根图的头顶还高 40px，留白不够就被切平。

输入（默认 raw/pose_grid/gen3/）：
    root.png                根图：平视正前，网格中心结点
    col_up.mp4              首帧 = 根图，头从平视抬到最高。中间列的垂直链，各行在中间列的结点都取自它
    row_<i>_r.mp4 / _l.mp4  首帧 = 第 i 行在 col_up 里的那一帧（--export-first 导出），头转向画面右 / 左侧
    idle_loop.mp4 / pet_react.mp4   可选：首帧 = 根图的待机 / 摸摸视频
输出：
    gaze/<片段>/frame_NNN.webp   k_行_列 结点 / h_行_列区间 水平过渡
    idle_v2/ pet_react_v2/
    manifest.json 的 "gaze" 段

行按 col_up 的进度分数指定（--rows，自上而下，最后一个是 0 = 根图）；偏航、俯仰的标称角度只是
给光标映射用的刻度（--pitches / --yaw-max），不参与取帧。
"""
import argparse
import importlib.util
import io
import json
import multiprocessing
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.signal import fftconvolve

try:
    from tools.process_clip import keep_largest_component
except ImportError:                      # 直接作为脚本运行（python tools/build_pose_chain.py）
    from process_clip import keep_largest_component

ROOT = Path(__file__).resolve().parent.parent

FPS = 24                                 # 生成视频的帧率
H_FRAMES = 32                            # 每个列区间（水平过渡片）输出的帧数（含两端结点）：行线上的转头是逐帧取的，
                                         # 帧少了头一格一格跳（16 帧时每帧 2.5°）；一段行扫描里本来就有 70 多帧可用
PITCH_STEP = 2.0                         # 相邻两行的目标俯仰间隔（度）：每个真实行区间按它等分（见 subdivs）
SCAN_NODES = 3                           # 每段行扫描给出的结点数：中间 → 半程 → 尽头
# 第三批（gen3）：13 行真实行，上一批每两行正中再插一行。--rows 是各行在抬头视频里的进度分数，--pitches 是
# 目测的名义俯仰角（只给光标映射当刻度）。两批的行对得上：进度 1/.875/.75/.625/.5/.25/0 = 80/67.5/55/42.5/30/12/0°
DEFAULT_ROWS = (1.0, 0.9375, 0.875, 0.8125, 0.75, 0.6875, 0.625, 0.5625, 0.5, 0.375, 0.25, 0.125, 0.0)
DEFAULT_PITCHES = (80.0, 73.75, 67.5, 61.25, 55.0, 48.75, 42.5, 36.25, 30.0, 21.0, 12.0, 6.0, 0.0)
WATERMARK = (0.76, 0.92)                 # 生成器水印（右下角“Z AI生成”）的范围：框内一律当背景
GREEN_MIN = 0.12                         # 绿度超过它的连通域才算背景 / 口袋
SOFT_LO = 0.06                           # 绿度不高于它的像素完全不透明（收紧毛边，压掉压缩噪声）
BG_ZERO = 0.86                           # 绿度达到局部背景的这么多即全透明：背景自己有 ±2% 的起伏，留出余量
EDGE_BAND = 3                            # 离背景边界多少像素以内才可能是半透明（两侧都是）
POCKET_RATIO = 0.65                      # 连通域平均绿度 ≥ 背景绿度的这个比例 → 纯绿背景（爪缝里不与边缘连通的小块）
FRINGE_ALPHA, FRINGE_GAP = 0.45, 0.45    # 贴轮廓的深色细边：透明度高于它、却比四周最低的像素还高出这么多（见 key_green）
FRINGE_DARK = 0.60                       # ……且亮度不到亮背景的这么多：半覆盖的深色毛（≥ 2/3）不受影响
FRINGE_FADE = 0.5                        # ……处理办法：透明度乘以它
UNMIX_FLOOR = 0.25                       # 去底色时覆盖率的下限：再低只会放大噪声
ALPHA_FLOOR = 6                          # 近透明像素清零：alpha 1~5 的毛刺仍会拦截鼠标点击
PAD_X, PAD_TOP, PAD_BOTTOM = 60, 80, 30  # 视频帧贴到画布时四周留的空白
BODY_CUT = 0.50                          # 颈线 = 根图猫高的 50%：其下只用于配准 / 配色，其上才算头部区域
SIDE_MARGIN, TOP_MARGIN = 56, 64         # 成品画布在猫左右 / 上方留的空白：转开的头、耳朵会伸出身体轮廓
                                         # （上方 64：抬头再侧转时耳尖比根图的头顶还高 40px，再多留 24px 余量；成品贴边会报警）
BOTTOM_MARGIN = 16                       # 爪子触地带到画布底边
# 配准（见 register）：躯干块取猫高的 60% ~ 86%（离地），左右各让开 28px 轮廓；四周留 40px 搜平移
PATCH_TOP, PATCH_BOTTOM, PATCH_INSET, PATCH_MARGIN, PATCH_BLUR = 0.60, 0.14, 28, 40, 2.5
SCALE_RANGE = (0.94, 1.06)               # 缩放搜索范围（源帧 → 根图）
SHIFT_SMOOTH = 2.0                       # 逐帧平移量沿时间的高斯平滑（源帧），压掉配准抖动
SETTLED = 0.97                           # 进度到达末帧的 97% 就算“转到位”
ADHESION_WARN = 8.0                      # 首帧与行结点的平均色差（1/255）超过它：这段的首帧没被沿用
EDGE_WARN = 12                           # 首帧轮廓相对结点偏出这么多像素：生成器把猫画大了 / 画高了（实测拉长的 ≥ 25，正常的 ≤ 8）
TOP_CLEAR = 8                            # 耳尖离画面上边不足这么多像素：算被画幅切到（压缩晕边还要再吃掉一两像素）
SEAM_FRAMES = 4                          # 紧挨结点的片段，前几帧从结点光流变形到视频自己的帧（见 seam_jobs）
PROGRESS_BLUR = 8.0                      # 量进度前先把画面模糊掉的像素数（源帧坐标），见 _coarse
FLOW = dict(attachment=15.0, tightness=0.3, num_warp=10, num_iter=10, prefilter=True)   # TV-L1 光流参数
FLOW_SCALE = 2                           # 光流在缩小 2 倍的图上算再放大：精度不变，快 5 倍（见 _flow）
SHARP_SIGMA = 1.2                        # 清晰度对齐的模糊半径（像素）：重采样糊掉的就是一两个像素（见 match_sharpness）
WEBP_OPTS = dict(quality=80, alpha_quality=100, method=4, use_sharp_yuv=True)   # 80：比 90 小三成，1:1 看 39dB，显示尺寸下分不出


# ---------- 路径与解码 ----------

def inside(rel: str) -> Path:
    """把命令行给的相对路径限定在项目目录内，拒绝越界读写。"""
    p = (ROOT / rel).resolve()
    if not p.is_relative_to(ROOT):
        raise SystemExit(f"路径必须在项目目录内：{rel}")
    return p


def find(gen: Path, stem: str, exts=("png", "jpg", "jpeg", "webp")) -> Path:
    for ext in exts:
        if (gen / f"{stem}.{ext}").exists():
            return gen / f"{stem}.{ext}"
    raise SystemExit(f"缺少 {stem}.*（{gen}）")


def video_size(video: Path) -> tuple:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "csv=p=0", str(video)],
                         check=True, capture_output=True, text=True).stdout.strip()
    w, h = out.split(",")[:2]
    return int(h), int(w)


def iter_frames(video: Path, fps: int):
    """ffmpeg 解码成原始 RGB 流，逐帧产出 uint8 (H, W, 3)：不落盘，也不走 PNG 编解码。"""
    h, w = video_size(video)
    proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"fps={fps}",
                             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    n = w * h * 3
    try:
        while True:
            buf = proc.stdout.read(n)
            if len(buf) < n:
                break
            yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        proc.stdout.close()
        proc.wait()


def fit(rgb: np.ndarray, size: tuple) -> np.ndarray:
    """缩放到指定 (高, 宽)：根图分辨率高于视频，先统一到视频尺寸再进入同一条流水线。"""
    if rgb.shape[:2] == size:
        return rgb
    img = Image.fromarray(np.round(rgb * 255).astype(np.uint8)).resize((size[1], size[0]), Image.LANCZOS)
    return np.asarray(img, dtype=np.float32) / 255.0


# ---------- 抠像与配色 ----------

def key_green(rgb: np.ndarray) -> np.ndarray:
    """绿幕抠像：RGB float → RGBA float（0..1）。
    透明度就是毛的覆盖率：绿度（g − max(r, b)）在毛（≈0）和背景之间线性变化——不高于 SOFT_LO 全不透明，
    到局部背景的 BG_ZERO 倍全透明。背景的绿度按“局部”算：猫脚下的软阴影是更暗的绿，生成器给的背景也不是
    纯绿（第三批是 (12,199,38)，还随时间漂到 (25,191,46)），整幅用同一个刻度，阴影会被当成半透明
    （实测阴影绿度 0.26~0.37，亮处 0.6）。这里取周围 7 像素内纯背景块的最大平均绿度。
    只有紧挨背景边界的带内（两侧各 EDGE_BAND 像素）才可能是半透明：带外的背景一律透明，猫一律不透明。
    旧版只在这条带上给软边，而带内能有的绿度上限又低于判为背景的门槛（GREEN_MIN），透明度只剩 0.78 以上，
    等于按阈值硬切——边缘是像素级的锯齿，整只猫还被多啃掉一圈（约 1 像素，深色毛处更多）。
    被猫围住的小块纯绿（爪缝里的口袋）按连通域平均绿度判为背景；猫内部的绿调像素（黄绿色眼睛）
    绿度远低于背景、不与边缘连通，不会被抠掉。
    贴着轮廓的深色细边（接触处的阴影、压缩毛刺：一两像素宽，比背景暗得多，透明度却很高，外侧紧挨着全透明
    的背景——透明度比四周最低处高出 FRINGE_GAP 以上，正常的柔边是逐像素渐变的）透明度减半；只处理深色的，
    白毛和半覆盖的深色毛不受影响。这些像素同时也是深色毛的抗锯齿，整个清掉就成了锯齿硬边，减半还当过渡用。
    颜色：半透明像素按估计的覆盖率扣掉背景成分（去底色），带内再去溢色。只压 g 的旧做法会让深色虎斑的
    毛边黑一圈（50% 的深色毛压完只剩 57% 的亮度）。"""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    greenness = g - np.maximum(r, b)                       # >0 越绿
    h, w = greenness.shape
    labels, n = ndimage.label(greenness > GREEN_MIN, structure=np.ones((3, 3), bool))
    border = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    border = border[border > 0]          # 标号 0 = 非绿像素；帧边缘偶有压缩造成的非绿点，不能算背景
    edge_bg = np.isin(labels, border)
    counts = np.bincount(labels.ravel(), minlength=n + 1)
    sums = np.bincount(labels.ravel(), weights=greenness.ravel(), minlength=n + 1)
    mean = sums / np.maximum(counts, 1)
    # 背景色 / 绿度：取画面上边和左右两条窄带（右下角的水印已涂成纯绿，不取下边），只算够绿的像素
    strip = np.concatenate([rgb[:8].reshape(-1, 3), rgb[:, :4][:int(0.9 * h)].reshape(-1, 3),
                            rgb[:, -4:][:int(0.9 * h)].reshape(-1, 3)])
    strip_g = strip[:, 1] - np.maximum(strip[:, 0], strip[:, 2])
    if len(border):
        clean = strip_g > POCKET_RATIO * float(np.median(mean[border]))
    else:
        clean = np.zeros(len(strip), bool)
    if int(clean.sum()) >= 64:
        plate, ref = strip[clean].mean(axis=0), float(strip_g[clean].mean())
    else:                                # 四边几乎没有背景（猫贴到了边上）：按纯绿算
        plate, ref = np.array([0.0, 1.0, 0.0], np.float32), 1.0
    unit = plate / max(ref, 1e-3)        # 单位绿度的背景色：阴影里的背景按局部绿度等比变暗
    pockets = (counts > 0) & (mean > POCKET_RATIO * ref)
    pockets[0] = pockets[border] = False                   # 口袋 = 被猫围住的；与边缘连通的那一大块本来就是背景
    pocket = pockets[labels]
    bg = edge_bg | pocket

    half = shrink(bg.astype(np.float32), 2)                # 每 2×2 块里背景的占比
    level = np.where(half > 0.5,                           # 背景过半的块：块内背景像素的平均绿度
                     shrink(np.where(bg, greenness, 0.0).astype(np.float32), 2) / np.maximum(half, 1e-6), 0.0)
    rr, cc = np.indices((h, w), np.float32)
    eb = ndimage.map_coordinates(ndimage.maximum_filter(level, size=7),     # 周围 7 像素内最高的那一块
                                 ((rr + 0.5) / 2 - 0.5, (cc + 0.5) / 2 - 0.5), order=1, mode="nearest")

    hi = BG_ZERO * eb
    soft = np.where(hi - SOFT_LO > 0.08,
                    1.0 - np.clip((greenness - SOFT_LO) / np.maximum(hi - SOFT_LO, 1e-6), 0.0, 1.0), 1.0)
    zone = (ndimage.binary_dilation(bg, iterations=EDGE_BAND)
            & ~ndimage.binary_erosion(bg, iterations=EDGE_BAND, border_value=1))
    alpha = np.where(zone, soft, np.where(bg, 0.0, 1.0))
    alpha[pocket] = 0.0
    luma = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
    dark = luma < FRINGE_DARK * float(plate @ np.array([0.299, 0.587, 0.114], np.float32))
    # 不能整个清零：这些像素同时也是深色毛的抗锯齿，清掉就成了锯齿硬边。减半——还当过渡用，但不至于实心地显示成一条暗线
    cliff = alpha - ndimage.minimum_filter(alpha, size=3, mode="nearest")
    thin = (alpha > FRINGE_ALPHA) & (alpha < 0.98) & dark & (cliff > FRINGE_GAP)
    alpha = np.where(thin, alpha * FRINGE_FADE, alpha)

    cover = 1.0 - np.clip(greenness / np.maximum(eb, 1e-3), 0.0, 1.0)       # 这一点里毛占多少
    unmixed = (rgb - (1.0 - cover[..., None]) * (eb[..., None] * unit)) / np.maximum(cover, UNMIX_FLOOR)[..., None]
    colour = np.where((alpha < 0.98)[..., None], unmixed, rgb)             # 只有半透明像素才去底色
    np.clip(colour, 0.0, 1.0, out=colour)
    spill = zone & (colour[..., 1] > np.maximum(colour[..., 0], colour[..., 2]))
    colour[..., 1][spill] = np.maximum(colour[..., 0], colour[..., 2])[spill]
    out = np.empty((h, w, 4), np.float32)
    out[..., :3], out[..., 3] = colour, alpha
    return out


def premultiply(rgba: np.ndarray) -> np.ndarray:
    """转预乘 alpha：重采样与合成时透明像素的颜色不会渗进毛边。"""
    out = rgba.copy()
    out[..., :3] *= rgba[..., 3:4]
    return out


def color_match(frame: np.ndarray, plate: np.ndarray, y_cut: int) -> tuple:
    """估计把 frame 白毛色调贴到根图的逐通道偏移，返回 (gain 恒为 1, offset)，各 (3,)。
    各段视频里白毛的色偏（偏粉、偏绿）不一样，直接混合会看出色差。做法：取颈线以下两者都不透明的
    “白毛”像素（亮且低饱和），用通道均值之差作为偏移，只校正色调、不动对比度——逐像素回归在这里
    行不通，毛发纹理与根图相关性很低，回归斜率会被拖到 0.6 左右。偏移限幅 ±0.12。"""
    both = (frame[..., 3] > 0.99) & (plate[..., 3] > 0.99)
    both[:y_cut] = False

    def white(pm: np.ndarray) -> np.ndarray:
        rgb = pm[..., :3]
        top, low = rgb.max(axis=-1), rgb.min(axis=-1)
        return both & (top > 0.60) & (top - low < 0.16)

    sel = white(frame) | white(plate)
    if int(sel.sum()) < 500:                   # 白毛太少（异常素材）：退回全部身体像素
        sel = both
    off = np.clip(plate[..., :3][sel].mean(axis=0) - frame[..., :3][sel].mean(axis=0),
                  -0.12, 0.12).astype(np.float32)
    return np.ones(3, np.float32), off


def tint(frame: np.ndarray, gain: np.ndarray, off: np.ndarray) -> np.ndarray:
    """把 color_match 的变换作用到预乘帧上（预乘色 = gain * 原色 + offset * alpha）。"""
    out = frame.copy()
    out[..., :3] = np.clip(frame[..., :3] * gain + frame[..., 3:4] * off, 0.0, 1.0)
    return out


def fit_color(frames: list, plate: np.ndarray, y_cut: int) -> tuple:
    """一段视频共用一套颜色变换：取各帧估计值的中位数，避免逐帧校正带来闪烁。"""
    fits = [color_match(pm, plate, y_cut) for pm in frames]
    return (np.ones(3, np.float32),
            np.median([f[1] for f in fits], axis=0).astype(np.float32))


# ---------- 配准：把每一帧的躯干对齐到根图 ----------

def place(src: np.ndarray, src_center: tuple, k: float, dst_center: tuple, shape: tuple) -> np.ndarray:
    """把 src 以相似变换（缩放 k，src_center 落到 dst_center）重采样到 shape 画布。
    两个中心都是 (x, y)；数组轴是 (行, 列)，所以偏移要按 [y, x] 给。"""
    mat = np.array([[1.0 / k, 0, 0], [0, 1.0 / k, 0], [0, 0, 1]], np.float32)
    off = np.array([src_center[1] - dst_center[1] / k,
                    src_center[0] - dst_center[0] / k, 0], np.float32)
    return ndimage.affine_transform(src, mat, offset=off, output_shape=(*shape, 4),
                                    order=1, mode="constant", cval=0.0)


def body_box(plate: np.ndarray, y_cut: int) -> tuple:
    """配准用的躯干块（源帧坐标 (x0, y0, x1, y1)）：颈线以下、爪子和尾巴以上，左右让开轮廓边缘。
    这一段（前腿、胸口、体侧）不随头部姿势变化，是各帧里最可靠的对齐依据。"""
    solid = plate[..., 3] > 0.5
    rows = np.flatnonzero(solid.any(axis=1))
    h = rows[-1] - rows[0] + 1
    y0, y1 = int(rows[0] + round(PATCH_TOP * h)), int(rows[-1] - round(PATCH_BOTTOM * h))
    assert y0 >= y_cut, "躯干块必须在颈线以下"
    xs = np.flatnonzero(solid[y0:y1].any(axis=0))
    return (int(xs[0]) + PATCH_INSET - PAD_X, y0 - PAD_TOP,
            int(xs[-1]) + 1 - PATCH_INSET - PAD_X, y1 - PAD_TOP)


def body_patch(pm: np.ndarray, box: tuple) -> np.ndarray:
    """躯干块的匹配用灰度（预乘 RGB 均值，轻微模糊）：压掉毛发细节，留下腿、胸口、体侧的结构边缘。"""
    x0, y0, x1, y1 = box
    return ndimage.gaussian_filter(pm[y0:y1, x0:x1, :3].mean(axis=-1), PATCH_BLUR)


def ncc(img: np.ndarray, tpl: np.ndarray) -> np.ndarray:
    """归一化互相关（FFT 实现）：tpl 在 img 每个位置上的匹配分，形状 = 可放位置数。"""
    img, tpl = img.astype(np.float64), tpl.astype(np.float64)
    th, tw = tpl.shape
    n = th * tw
    t = tpl - tpl.mean()
    num = fftconvolve(img, t[::-1, ::-1], mode="valid")            # t 已零均值：等价于 Σ(img-ī)(t-t̄)
    ones = np.ones((th, tw))
    s1 = fftconvolve(img, ones, mode="valid")                      # 窗口内 img 之和
    s2 = fftconvolve(img * img, ones, mode="valid")                # 窗口内 img² 之和
    return num / np.sqrt(np.maximum(s2 - s1 * s1 / n, 1e-9) * (t * t).sum())


def _subpixel(arr: np.ndarray, i: int) -> float:
    """峰值附近的抛物线插值：亚像素修正量（在边界上为 0）"""
    if not 0 < i < len(arr) - 1:
        return 0.0
    den = arr[i - 1] - 2.0 * arr[i] + arr[i + 1]
    return float((arr[i - 1] - arr[i + 1]) / 2.0 / den) if den < 0 else 0.0


def register(pm: np.ndarray, tpl: np.ndarray, box: tuple, k: float = None) -> tuple:
    """把源帧的躯干块配准到根图的模板 tpl（取自根图的同一块）。
    返回 (k, (dx, dy), 峰值)：k 是源帧 → 根图的缩放；(dx, dy) 是源帧内容相对根图多出来的
    平移（根图像素，配准时减掉）；峰值是归一化互相关的最大值，太小说明没对上。
    给了 k 就只求平移（一段视频里缩放不变，用几帧估一次即可）。"""
    x0, y0, x1, y1 = box
    th, tw = tpl.shape
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    out_h, out_w = th + 2 * PATCH_MARGIN, tw + 2 * PATCH_MARGIN
    gray = pm[..., :3].mean(axis=-1)

    def score(scale: float) -> np.ndarray:
        """源帧按 scale 重采样到根图尺度（窗口 = 躯干块四周各留 PATCH_MARGIN），与模板做互相关。
        注意这里是对 2 维灰度图做变换：矩阵和偏移必须是 2 维的（3×3 会被当成齐次矩阵，偏移被忽略）。"""
        mat = np.array([[1.0 / scale, 0], [0, 1.0 / scale]], np.float32)
        off = (cy - out_h / 2.0 / scale, cx - out_w / 2.0 / scale)      # 轴序 (行, 列)
        win = ndimage.affine_transform(gray, mat, offset=off, output_shape=(out_h, out_w),
                                       order=1, mode="constant", cval=0.0)
        return ncc(ndimage.gaussian_filter(win, PATCH_BLUR), tpl)

    if k is None:
        coarse = np.arange(SCALE_RANGE[0], SCALE_RANGE[1] + 1e-6, 0.01)
        best = float(coarse[int(np.argmax([score(s).max() for s in coarse]))])
        fine = best + np.arange(-0.01, 0.0101, 0.0025)
        k = float(fine[int(np.argmax([score(s).max() for s in fine]))])
    corr = score(k)
    py, px = np.unravel_index(int(np.argmax(corr)), corr.shape)
    dx = px - PATCH_MARGIN + _subpixel(corr[py, :], px)
    dy = py - PATCH_MARGIN + _subpixel(corr[:, px], py)
    return k, (float(dx), float(dy)), float(corr[py, px])


def smooth_shifts(shifts: list, sigma: float) -> list:
    """逐帧平移量沿时间平滑：配准本身有零点几像素的抖动，别让它变成头部的细颤。"""
    if sigma <= 0 or len(shifts) < 3:
        return shifts
    arr = np.asarray(shifts, np.float64)
    return np.stack([ndimage.gaussian_filter1d(arr[:, 0], sigma, mode="nearest"),
                     ndimage.gaussian_filter1d(arr[:, 1], sigma, mode="nearest")], axis=1).tolist()


# ---------- 进度与取帧 ----------

def shrink(img: np.ndarray, factor: int) -> np.ndarray:
    """factor × factor 块平均（灰度图或带通道的图都行；边缘除不尽的部分丢掉）。"""
    h, w = (img.shape[0] // factor) * factor, (img.shape[1] // factor) * factor
    return img[:h, :w].reshape((h // factor, factor, w // factor, factor, *img.shape[2:])).mean(axis=(1, 3))


def _coarse(pm: np.ndarray) -> np.ndarray:
    """量进度用的粗尺度画面：4×4 块平均再模糊（等效 σ=PROGRESS_BLUR 原像素）。"""
    return ndimage.gaussian_filter(shrink(pm, 4), (PROGRESS_BLUR / 4, PROGRESS_BLUR / 4, 0))


def _project(f: np.ndarray, a: np.ndarray, c: np.ndarray, y_cut: int) -> float:
    """粗尺度画面之间的进度投影（progress 的核心）。analyse 逐帧只留一份粗尺度画面，直接调它。"""
    d = c - a
    w = ((a[..., 3] > 0.5) | (c[..., 3] > 0.5))[..., None].astype(np.float32)
    w[max(y_cut // 4, 0):] = 0.0
    den = float((d * d * w).sum())
    if den < 1e-9:
        return 0.0
    return float(np.clip(((f - a) * d * w).sum() / den, 0.0, 1.0))


def progress(frame: np.ndarray, first: np.ndarray, last: np.ndarray, y_cut: int) -> float:
    """帧在「首姿势 → 末姿势」之间的进度 0..1：把帧投影到 (末 - 首) 方向（最小二乘），
    只统计颈线以上、首末姿势有不透明像素的区域；身体在三者里几乎相同，不贡献进度。

    三者必须先配准到同一坐标，而且要先模糊：逐像素投影对几像素的残差非常敏感——有的视频里
    整只猫大了 1~3%、下移 20px，躯干配准后头部仍有残差，不模糊时姿势明明到位了却只量出 0.67。"""
    return _project(_coarse(frame), _coarse(first), _coarse(last), y_cut)


# ---------- 成片 ----------

def to_u8(pm: np.ndarray) -> np.ndarray:
    """预乘 RGBA float → 非预乘 uint8（不裁剪、不清理）。"""
    a = pm[..., 3:4]
    rgb = np.where(a > 1e-4, pm[..., :3] / np.maximum(a, 1e-4), 0.0)
    return np.round(np.concatenate([rgb, a], axis=-1) * 255).astype(np.uint8)


def finish(pm: np.ndarray, crop: tuple, ext: str) -> np.ndarray:
    """预乘 RGBA float → 非预乘 uint8：去远处碎块、近透明像素清零、裁剪；
    WebP 有损编码前把颜色向透明区外扩，避免色度下采样在毛边拉出脏色。"""
    u8 = to_u8(pm)
    u8 = keep_largest_component(u8)
    u8[..., 3] = np.where(u8[..., 3] < ALPHA_FLOOR, 0, u8[..., 3])
    u8 = u8[crop[1]:crop[3], crop[0]:crop[2]]
    if ext == "webp":
        solid = u8[..., 3] > 200
        if solid.any():
            _, (iy, ix) = ndimage.distance_transform_edt(~solid, return_indices=True)
            u8 = u8.copy()
            u8[..., :3] = u8[iy, ix, :3]
    return u8


class Shot:
    """编码好的一帧成片（WebP / PNG 字节）。解码后一帧 1.1MB，几千帧放不进内存；
    合成出来的中间行在子进程里直接编码，主进程只留字节（约 20KB），写预览时才解码。"""
    __slots__ = ("data",)

    def __init__(self, data: bytes):
        self.data = data

    @property
    def array(self) -> np.ndarray:
        return np.asarray(Image.open(io.BytesIO(self.data)).convert("RGBA"))


def encode(frame: np.ndarray, ext: str) -> bytes:
    """成片帧（uint8 非预乘 RGBA）→ 编码后的字节。"""
    buf = io.BytesIO()
    Image.fromarray(frame, "RGBA").save(buf, "WEBP" if ext == "webp" else "PNG",
                                        **(WEBP_OPTS if ext == "webp" else {}))
    return buf.getvalue()


def shot(frame, ext: str) -> Shot:
    """数组和 Shot 都收：数组先编码（ext）。"""
    if isinstance(frame, Shot):
        return frame
    return Shot(frame if isinstance(frame, bytes) else encode(frame, ext))


def as_array(frame) -> np.ndarray:
    return frame.array if isinstance(frame, Shot) else frame


def write_clip(clip_dir: Path, frames: list, ext: str) -> None:
    """写出一段片段（整目录重建，只碰本脚本自己产出的片段目录）。"""
    if clip_dir.exists():
        shutil.rmtree(clip_dir)
    clip_dir.mkdir(parents=True)
    for i, fr in enumerate(frames):
        if isinstance(fr, Shot):                   # 已经编码过：原样落盘
            (clip_dir / f"frame_{i:03d}.{ext}").write_bytes(fr.data)
            continue
        img = Image.fromarray(fr, "RGBA")
        if ext == "webp":
            img.save(clip_dir / f"frame_{i:03d}.webp", "WEBP", **WEBP_OPTS)
        else:
            img.save(clip_dir / f"frame_{i:03d}.png", "PNG")


def contact_sheet(frames: list, cols: int, path: Path, tile_w: int = 220, block: int = None) -> None:
    """预览图：若干帧等比缩小后铺在灰底上，方便入库前肉眼检查。frames 里可以混着 Shot。
    按 cols 一行排下来；给了 block 就每 block 行算一组、各组左右并排（几十行的网格不至于排成一条细长图）。"""
    frames = [as_array(fr) for fr in frames]
    if not frames:
        return
    h, w = frames[0].shape[:2]
    tw = tile_w
    th = max(round(h * tw / w), 1)
    cols = max(cols, 1)
    per = cols * block if block else len(frames)           # 每组最多几个格子
    groups = (len(frames) + per - 1) // per
    rows = (min(len(frames), per) + cols - 1) // cols
    gap = 6
    sheet = Image.new("RGB", (groups * cols * tw + (groups - 1) * gap, rows * th), (154, 154, 154))
    for i, fr in enumerate(frames):
        g, k = divmod(i, per)
        tile = Image.fromarray(fr, "RGBA").resize((tw, th), Image.LANCZOS)
        sheet.paste(tile, (g * (cols * tw + gap) + (k % cols) * tw, (k // cols) * th), tile)
    sheet.save(path)


# ---------- 链：根图、视频分析、取帧 ----------

def clear_watermark(rgb: np.ndarray) -> None:
    """右下角水印框涂成纯绿（就地修改），抠像时随背景一起去掉。"""
    h, w = rgb.shape[:2]
    rgb[int(h * WATERMARK[1]):, int(w * WATERMARK[0]):] = (0.0, 1.0, 0.0)


def load_root(path: Path) -> np.ndarray:
    """根图 → float RGB 0..1（已清水印）。"""
    rgb = np.asarray(Image.open(path).convert("RGB"), dtype=np.float32) / 255.0
    clear_watermark(rgb)
    return rgb


def prep(raw: np.ndarray) -> np.ndarray:
    """视频原始帧 → 清水印 → 抠绿 → 预乘 RGBA float。"""
    rgb = raw.astype(np.float32) / 255.0
    clear_watermark(rgb)
    return premultiply(key_green(rgb))


@dataclass
class Stage:
    """根图铺好的画布与配准模板：所有帧都对齐到它。
    crop 是成品画布在画布里的位置，脚底锚点落在成品画布的水平正中。"""
    plate: np.ndarray
    shape: tuple
    box: tuple
    tpl: np.ndarray
    y_cut: int
    crop: tuple
    anchor: tuple          # 脚底锚点（成品画布坐标）
    head: tuple            # 猫头中心（成品画布坐标）

    def place(self, pm: np.ndarray, k: float, dx: float, dy: float, rows: int = None) -> np.ndarray:
        """源帧（视频分辨率）→ 画布：躯干按配准结果对齐到根图。rows 给定时只输出前 rows 行（量进度用）。"""
        cx, cy = (self.box[0] + self.box[2]) / 2.0, (self.box[1] + self.box[3]) / 2.0
        return place(pm, (cx, cy), k, (PAD_X + cx - dx, PAD_TOP + cy - dy),
                     (rows, self.shape[1]) if rows else self.shape)


def make_stage(root: np.ndarray, size: tuple) -> Stage:
    """root：已缩到视频尺寸的根图 RGB；size：视频 (高, 宽)。"""
    keyed = premultiply(key_green(root))
    vh, vw = size
    shape = (vh + PAD_TOP + PAD_BOTTOM, vw + 2 * PAD_X)
    plate = place(keyed, (vw / 2, vh / 2), 1.0, (PAD_X + vw / 2, PAD_TOP + vh / 2), shape)
    solid = plate[..., 3] > 0.5
    rows = np.flatnonzero(solid.any(axis=1))
    cols = np.flatnonzero(solid.any(axis=0))
    height = rows[-1] - rows[0] + 1
    y_cut = int(rows[0] + round(BODY_CUT * height))
    box = body_box(plate, y_cut)
    tpl = body_patch(keyed, box)
    # 脚底锚点 = 爪子触地带（底部 8%）的中心；画布以它为水平中心，左右各留够转开的头的位置
    foot = solid.copy()
    foot[:int(rows[-1] - round(0.08 * height))] = False
    foot_x = float(np.nonzero(foot)[1].mean())
    half = int(np.ceil(max(foot_x - cols[0], cols[-1] + 1 - foot_x) + SIDE_MARGIN))
    half = min(half, int(foot_x), shape[1] - int(foot_x) - 1)
    x0, x1 = int(foot_x) - half, int(foot_x) + half
    y0, y1 = max(int(rows[0]) - TOP_MARGIN, 0), int(rows[-1]) + 1 + BOTTOM_MARGIN
    crop = (x0, y0, x1, y1)
    # 头心 = 猫身上段 1/3（头和耳朵）的不透明区质心：只用来量光标方向，偏一点无妨
    top = plate[..., 3].copy()
    top[int(rows[0] + height / 3):] = 0.0
    hy, hx = ndimage.center_of_mass(top)
    return Stage(plate, shape, box, tpl, y_cut, crop,
                 (round(foot_x - x0), y1 - y0), (round(float(hx) - x0), round(float(hy) - y0)))


def _spaced(want: np.ndarray, n: int) -> np.ndarray:
    """非降的帧号 → 严格递增：各位置尽量少挪，且都落在 0..n-1 里（want 的个数不超过 n）。
    按进度取帧时，相邻两个目标常落进同一帧（视频在这里停了一下），原样输出就是一张重复帧：
    光标扫过去时头卡一下、再跨一大步（实测最下面一行 127 步里有 11 步是重复的）。
    做法：令 y_k = want_k - k，对 y 做保序回归（相邻的违反对合并取均值），拟合值单调不减；
    加回 k 就是严格递增的帧号，而且总偏移最小——重复的那一对被摊到前后两帧上，不再有原地不动的。"""
    k = np.arange(len(want))
    y = np.clip(want - k, 0, n - len(want))        # 第 k 个位置只能取 k .. n-1-(len-1-k)
    means, counts = [], []
    for yi in y:
        v, w = float(yi), 1
        while means and means[-1] > v:             # 前一个池的均值更大：违反对，合并
            m, c = means.pop(), counts.pop()
            v, w = (m * c + v * w) / (c + w), c + w
        means.append(v)
        counts.append(w)
    return np.rint(np.repeat(means, counts)).astype(np.int64) + k


@dataclass
class Clip:
    """一段视频：原帧 + 逐帧分析。prog 是各帧在「首帧 → 末帧」之间的进度（0..1）；
    top 是猫离画面上边最近时有几像素（只看上面 1/4 画面，猫不在那里就是 1/4 画高）。"""
    name: str
    raws: list
    k: float
    shifts: list
    peaks: list
    prog: list
    top: int = TOP_CLEAR

    def at(self, values) -> list:
        """每个目标进度 → 帧号。进度先取单调包络：停顿、回摆不会倒放；视频没走到的进度由最接近的帧顶住。
        给的是一串非降的进度（取帧都是这样）时，帧号还保证严格递增（见 _spaced）。"""
        env = np.maximum.accumulate(np.asarray(self.prog, np.float64))
        v = np.asarray(values, np.float64)
        idx = np.searchsorted(env, np.atleast_1d(v), side="left")
        if len(idx) > 1 and len(idx) <= len(env) and np.all(np.diff(np.atleast_1d(v)) >= 0):
            idx = _spaced(idx, len(env))
        idx = np.clip(idx, 0, len(env) - 1)
        return int(idx[0]) if np.ndim(values) == 0 else idx.tolist()

    def settled(self) -> int:
        """首个“转到位”的帧号。"""
        return self.at([SETTLED])[0]


def analyse(name: str, video: Path, stage: Stage, fps: int = FPS) -> Clip:
    """解码一遍：整段共用一个缩放（抽 3 帧全搜索取中位数），再逐帧求平移、量进度。
    预乘后一帧 6MB 多，所以内存里只留原帧，取帧时再抠像。"""
    raws = list(iter_frames(video, fps))
    picks = sorted({0, len(raws) // 2, len(raws) - 1})
    k = float(np.median([register(prep(raws[n]), stage.tpl, stage.box)[0] for n in picks]))
    shifts, peaks, coarse = [], [], []
    top = len(raws[0]) // 4                                    # 只看上面 1/4 画面：耳尖在那里；没有猫就算 1/4 画高
    for raw in raws:
        pm = prep(raw)
        _, (dx, dy), peak = register(pm, stage.tpl, stage.box, k)
        shifts.append((dx, dy))
        peaks.append(peak)
        coarse.append(_coarse(stage.place(pm, k, dx, dy, stage.y_cut + 1)))
        clear = (pm[:top, :, 3] > 0.5).any(axis=1)             # 第一个不透明行 = 猫离画面上边几像素；全空时 argmax 会误报成 0
        if clear.any():
            top = min(top, int(np.argmax(clear)))
    shifts = smooth_shifts(shifts, SHIFT_SMOOTH)
    prog = [_project(c, coarse[0], coarse[-1], stage.y_cut) for c in coarse]
    return Clip(name, raws, k, shifts, peaks, prog, top)


def materialize(clip: Clip, indices, stage: Stage, ext: str) -> list:
    """取这些帧：抠像、按配准贴到画布、整段同一套白毛校色，裁成成品画布（uint8 非预乘）。"""
    moved = [stage.place(prep(clip.raws[n]), clip.k, *clip.shifts[n]) for n in indices]
    gain, off = fit_color(moved, stage.plate, stage.y_cut)
    return [finish(tint(pm, gain, off), stage.crop, ext) for pm in moved]


def save_first(clip: Clip, index: int, path: Path) -> None:
    """把一帧原样（只清水印）存成 PNG，作为下一段视频的首帧。"""
    rgb = clip.raws[index].astype(np.float32) / 255.0
    clear_watermark(rgb)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray((rgb * 255).round().astype(np.uint8)).save(path)


def adhesion(frame, node) -> float:
    """两帧在都不透明处的平均色差（1/255）：一段视频的首帧和它拿去当首帧的那一帧差多少。"""
    both = (frame[..., 3] > 200) & (node[..., 3] > 200)
    if not both.any():
        return 255.0
    return float(np.abs(frame[..., :3].astype(np.float32) - node[..., :3].astype(np.float32))[both].mean())


def edge_offsets(frame: np.ndarray, ref: np.ndarray) -> tuple:
    """两帧（成品 uint8 RGBA，同一画布）各取不透明度过半的区域的外接框，返回 frame 相对 ref 的四边偏差
    (上, 下, 左, 右)，像素；正数 = frame 的猫在这条边上更靠外（更大）。生成器不逐像素沿用首帧，
    差几像素是常态；上下同时多出二三十像素，是它把猫拉长了（实测高度 ×1.09）。"""
    def box(img: np.ndarray) -> tuple:
        ys, xs = np.nonzero(img[..., 3] > 127)
        return int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max())

    if not ((frame[..., 3] > 127).any() and (ref[..., 3] > 127).any()):
        return 0, 0, 0, 0
    (t0, b0, l0, r0), (t1, b1, l1, r1) = box(frame), box(ref)
    return t1 - t0, b0 - b1, l1 - l0, r0 - r1


def clearance(frame: np.ndarray) -> tuple:
    """成品帧（uint8 RGBA）的轮廓到画布四条边各剩几像素 (上, 下, 左, 右)；全透明帧按画布大小算。
    0 = 猫贴到了边上，被切平了（抬头再侧转时耳尖伸出画布上方是常见的）。"""
    solid = frame[..., 3] > 0
    rows, cols = np.flatnonzero(solid.any(axis=1)), np.flatnonzero(solid.any(axis=0))
    if len(rows) == 0 or len(cols) == 0:
        h, w = frame.shape[:2]
        return h, h, w, w
    return (int(rows[0]), int(frame.shape[0] - 1 - rows[-1]), int(cols[0]), int(frame.shape[1] - 1 - cols[-1]))


def review(frame: np.ndarray, ref: np.ndarray, clip: Clip, seamed: bool) -> list:
    """一段视频入库前要提醒的事（空列表 = 没问题）。frame 是它的首帧成品，ref 是它拿去当首帧的那一帧。
    这些都是配准、接缝救不回来的：配准只对齐躯干，接缝只管紧挨结点的 4 帧。
    seamed：行扫描（结点旁有接缝）还是待机 / 摸摸（整段原样入库，首帧对不上就是和别的片段接不上）。"""
    notes = []
    gap = adhesion(frame, ref)
    if gap > ADHESION_WARN:
        notes.append(f"首帧色差 {gap:.0f}/255，没被沿用"
                     + ("，中间列旁用光流变形接上；脸型都变了的话建议重生成这段" if seamed else "，接回别的片段时会跳一下，建议重生成这段"))
    edge = edge_offsets(frame, ref)
    if max(map(abs, edge)) > EDGE_WARN:
        notes.append(f"首帧里猫的大小或位置变了（轮廓 上 {edge[0]:+d} 下 {edge[1]:+d} 左 {edge[2]:+d} 右 {edge[3]:+d} 像素），"
                     "头会跟着跳；上下同时多出二三十像素是生成器把猫拉长了，建议重生成这段")
    if clip.top < TOP_CLEAR:
        notes.append(f"耳尖离画面上边只剩 {clip.top} 像素，被画幅切到了，建议重生成这段")
    return notes


def tighten(room: list, frames) -> None:
    """room (上, 下, 左, 右)：逐帧取这些帧的轮廓到画布四条边最近剩几像素（见 clearance）。"""
    for frame in frames:
        for k, v in enumerate(clearance(frame)):
            room[k] = min(room[k], v)


def seam_jobs(frames: list, node: np.ndarray, count: int) -> list:
    """接缝用的变形任务（morph_job 的参数，不含 ext）。
    frames 是紧挨某个结点的片段、从结点那一端数起：第 0 帧换成结点，第 1..count 帧是从结点变形到
    视频自己的第 j 帧（比例 j/(count+1)）。生成器不会逐像素沿用给它的首帧——每段视频都把猫重画了一遍
    （色差几 /255，脸型、耳朵大小跟着变），直接接上去，光标跨过结点时整只猫会跳一下；
    交叉淡化则是双重曝光（两组眼睛、三只耳朵），所以要按光流变形。
    solid=0：透明度照常平均（见 blend）。"""
    return [(node, frames[j], (j / (count + 1),), 0.0) for j in range(1, min(count, len(frames) - 1) + 1)]


def set_seam(target: list, flip: bool, node: np.ndarray, morphed: list) -> None:
    """把接缝结果写回片段：结点端是 target 的第 0 帧（flip 时是最后一帧）。"""
    for j, frame in enumerate([node, *morphed]):
        target[len(target) - 1 - j if flip else j] = frame


def describe(clip: Clip) -> str:
    """一行摘要：帧数、进度、缩放、平移范围、配准峰值。"""
    prog = np.asarray(clip.prog, np.float64)
    back = float(np.max(np.maximum.accumulate(prog) - prog))          # 相对单调包络的最大回摆
    xs, ys = [s[0] for s in clip.shifts], [s[1] for s in clip.shifts]
    return (f"{len(clip.raws)} 帧，进度 {clip.prog[0]:.2f}→{clip.prog[-1]:.2f}（第 {clip.settled()} 帧到位"
            f"{f'，回摆 {back:.2f}' if back > 0.02 else ''}），缩放 {clip.k:.4f}，"
            f"平移 x {min(xs):+.1f}..{max(xs):+.1f} / y {min(ys):+.1f}..{max(ys):+.1f}，"
            f"匹配峰值 ≥{min(clip.peaks):.2f}")


# ---------- 中间行：光流对齐后混合 ----------

def to_premultiplied(u8: np.ndarray) -> np.ndarray:
    """成品帧（uint8 非预乘）→ 预乘 float，便于重采样与加权求和。"""
    a = u8.astype(np.float32) / 255.0
    a[..., :3] *= a[..., 3:4]
    return a


def _lum(pm: np.ndarray) -> np.ndarray:
    """光流用的灰度图：预乘色铺在白底上，毛与背景的轮廓也成了可匹配的边缘。
    底色要离毛的亮度远。这只猫的虎斑毛亮度接近中灰，铺在中灰底上轮廓几乎没有对比度，光流跟着头的大轮廓走、
    跟不上耳尖这类小特征（取交集后中间行里就没了）。实测改成白底：30 对结点在中间位置两半的差异
    6.9 → 5.9 /255，中间列合成的中间行离真实过渡帧 3.80 → 3.64（黑底 3.62，和白底打平）。"""
    rgb = pm[..., :3] + (1.0 - pm[..., 3:4])
    return rgb @ np.array([0.299, 0.587, 0.114], np.float32)


def _warp(pm: np.ndarray, f: np.ndarray, s: float) -> np.ndarray:
    """把 pm 沿光流推进比例 s，即反向采样 pm(r − s·f)。
    skimage 的 optical_flow_tvl1(A, B) 给的是 A 的像素在 B 里的“去向”（前向流），
    反向采样时系数必须取负：取正号等于把两张图往相反方向拉，叠影反而更重。"""
    rr, cc = np.indices(pm.shape[:2], np.float32)
    coords = (rr - s * f[0], cc - s * f[1])
    return np.stack([ndimage.map_coordinates(pm[..., c], coords, order=1, mode="constant", cval=0.0)
                     for c in range(4)], axis=-1)


def _flow(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """A → B 的前向光流（A 的像素在 B 里的去向），全分辨率坐标。
    在缩小 FLOW_SCALE 倍的图上算，再双线性放大。实测与全分辨率等价：中间列合成的中间行离真实过渡帧
    3.64 对 3.66 /255，而一次光流从 5 秒降到 1 秒。"""
    from skimage.registration import optical_flow_tvl1     # 惰性导入：只导出首帧（--export-first）时用不到 scikit-image
    la, lb = _lum(a), _lum(b)
    f = optical_flow_tvl1(shrink(la, FLOW_SCALE), shrink(lb, FLOW_SCALE), **FLOW) * float(FLOW_SCALE)
    rr, cc = np.indices(la.shape, np.float32)
    coords = ((rr + 0.5) / FLOW_SCALE - 0.5, (cc + 0.5) / FLOW_SCALE - 0.5)      # 块中心对齐
    return np.stack([ndimage.map_coordinates(c, coords, order=1, mode="nearest") for c in f])


def blend(wa: np.ndarray, wb: np.ndarray, s: float, solid: float = 0.0) -> np.ndarray:
    """推到中间位置的两帧按 (1−s, s) 混合（预乘 RGBA float）。solid=1 时颜色是两帧非预乘颜色的
    加权平均（透明的那一帧不参与），所以只变轮廓、不变颜色。
    solid=0：透明度照常加权平均。接缝用这个——同一个姿势被生成器画了两遍，差的只是毛边位置的一两像素，
    平均出来是柔边；取交集会在结点旁突然削掉一圈。
    solid=1：中间帧取交集，透明度 = aA^(1−s)·aB^s；往两端过渡回平均，力度 = [4s(1−s)]²。
    合成中间行用这个——上下两行是两个姿势，一帧有毛、另一帧是背景的地方是遮挡关系变了（猫转头时
    远侧耳朵在一行露出、在另一行被挡住），正中间取平均是半透明的重影，取交集则以露出得少的那一帧为准，
    是实心的。但不能每一帧都取交集：耳朵会在真实行旁边一步消失（旧版垂直过渡片实测透明度 0.29 → 0.99），
    所以靠近真实行的那半格里让它照常渐隐（紧挨露出耳朵那一行的头三个中间行里它还是半透明的，
    约 65% → 35% → 20%），到正中已经不见，另一头也不会冒回来；力度沿 s 平滑变化，不会跳。"""
    if solid == 0.0:
        return wa * (1.0 - s) + wb * s
    aa, bb = wa[..., 3:4], wb[..., 3:4]
    w = np.concatenate([aa > 1e-4, bb > 1e-4], -1).astype(np.float32) * np.array([1.0 - s, s], np.float32)
    tot = w.sum(-1, keepdims=True)
    colour = ((wa[..., :3] / np.maximum(aa, 1e-4)) * w[..., :1]
              + (wb[..., :3] / np.maximum(bb, 1e-4)) * w[..., 1:2]) / np.maximum(tot, 1.0)
    t = solid * (4.0 * s * (1.0 - s)) ** 2                     # 交集的力度：两端 0，正中 1
    alpha = (1.0 - t) * (aa * (1.0 - s) + bb * s) + t * aa ** (1.0 - s) * bb ** s
    out = np.concatenate([colour * alpha, alpha], -1)
    out[tot[..., 0] <= 0.0] = 0.0                          # 两帧都透明
    return out


def detail(u8: np.ndarray) -> float:
    """清晰度：上半身不透明像素亮度的拉普拉斯能量（×1e4）。只量身体内部（往里收两圈），轮廓的软硬不算。
    合成帧是两帧对齐后混合、再按光流重采样的，实测只有来源真实帧的 55%。"""
    solid = ndimage.binary_erosion(u8[..., 3] > 250, iterations=2)
    solid[u8.shape[0] // 2:] = False
    if solid.sum() < 200:
        return 0.0
    lum = u8[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    return float((ndimage.laplace(lum)[solid] ** 2).mean() * 1e4 / 255.0 ** 2)


def match_sharpness(u8: np.ndarray, target: float, soften: bool = True) -> np.ndarray:
    """把一帧的清晰度（detail）调到 target：偏糊就做非锐化掩模，偏锐就往模糊里掺一点（soften=False 时不掺）。
    两帧混合出来的帧都比来源糊——重采样了一次，两遍画的毛发细节又平均掉了——对齐之后整张网格软硬一致；
    不然光标上下移动时猫头一清楚一糊，跨过结点时还会看到一张发虚的脸。
    在预乘空间里四个通道一起调，毛边不会出色晕。调不动的（纯色块）原样返回。"""
    cur = detail(u8)
    if target <= 0.0 or cur <= 0.0 or abs(cur - target) <= 0.04 * target:
        return u8
    if cur > target and not soften:
        return u8
    pm = to_premultiplied(u8)
    soft = np.stack([ndimage.gaussian_filter(pm[..., c], SHARP_SIGMA) for c in range(4)], axis=-1)

    def render(amount: float) -> np.ndarray:
        out = np.clip(pm + amount * (pm - soft), 0.0, 1.0)          # amount < 0 就是往模糊里掺
        out[..., :3] = np.minimum(out[..., :3], out[..., 3:4])      # 预乘色不能比透明度大
        return to_u8(out)

    lo, hi = -0.8, 1.6                                             # 二分：清晰度随 amount 单调上升
    for _ in range(10):
        mid = (lo + hi) / 2.0
        lo, hi = (mid, hi) if detail(render(mid)) < target else (lo, mid)
    return render((lo + hi) / 2.0)


def morph_job(job):
    """(a, b, steps, solid, ext[, encode]) → 中间帧列表（与输入同尺寸）。
    M_s ≈ (1−s)·A(r − s·f_AB) + s·B(r − (1−s)·f_BA)：两帧各推到中间位置后再混合，
    对应的毛发、五官已经对齐，混合出来是清楚的单个头；s=0、1 就是原帧。
    同一对帧要合成几个中间行时把各行的 s 一起放进 steps：光流只算一遍。
    a、b 是成片帧（uint8 非预乘）或 Shot；encode 为真时返回编码后的字节，否则返回 uint8 帧。
    solid：轮廓是否取交集（合成中间行 1.0，接缝 0.0，见 blend）。
    中间帧的清晰度向来源看齐（match_sharpness），两端仍是原帧，行线上不跳：
    - 合成中间行：目标按 s 在两帧的清晰度之间插值。实测不对齐的话只剩真实帧的 55%，光标上下移动时猫头一清楚一糊。
    - 接缝：目标是视频自己那一帧的清晰度，只锐化不模糊。接缝是结点和视频自己那一帧的混合，两遍画的毛发
      细节对不上，平均出来发虚——紧挨中间列的那几帧原本是整张网格里最糊的。不能拿结点那一头当目标：
      最下面一行的结点是根图，比视频帧锐好几倍，按位置插值会把接缝帧锐化到旁边真实帧的两三倍。
    进程池的入口，所以参数打包成一个元组。"""
    a_u8, b_u8, steps, solid, ext = job[:5]
    a_u8, b_u8 = as_array(a_u8), as_array(b_u8)
    a, b = to_premultiplied(a_u8), to_premultiplied(b_u8)
    da, db = detail(a_u8), detail(b_u8)
    fab, fba = _flow(a, b), _flow(b, a)
    h, w = a.shape[:2]

    def target(s: float) -> float:                 # 两端（s=0、1）就是原帧，不对齐
        if s <= 0.0 or s >= 1.0:
            return 0.0
        return (1.0 - s) * da + s * db if solid else db

    out = [match_sharpness(finish(blend(_warp(a, fab, s), _warp(b, fba, 1.0 - s), s, solid), (0, 0, w, h), ext),
                           target(s), soften=bool(solid))
           for s in steps]
    return [encode(fr, ext) for fr in out] if len(job) > 5 and job[5] else out


def morph_all(jobs, ext: str, encode: bool = True, workers: int = None) -> list:
    """并行算 morph_job：一次光流约 1 秒且是单线程，全量上千对按 CPU 物理核数分给多个进程。
    encode：结果在子进程里编码成字节（中间行成片上千帧，主进程只留字节）；接缝那几十帧要回写进数组，传 False。"""
    if not jobs:
        return []
    if importlib.util.find_spec("skimage") is None:       # 缺依赖时别让人去读进程池里的堆栈
        raise SystemExit("接缝和合成中间行要用 scikit-image 算光流，请先安装：pip install scikit-image")
    jobs = [(*job, ext, encode) for job in jobs]
    workers = workers or max(1, (os.cpu_count() or 2) // 2)     # 每个进程自带一份 numpy/scipy，别开满
    with multiprocessing.Pool(min(workers, len(jobs))) as pool:
        out = []
        for n, res in enumerate(pool.imap(morph_job, jobs), 1):   # 一对一对地取：任务重，别攒成大块
            out.append(res)
            if len(jobs) >= 50 and (n % 50 == 0 or n == len(jobs)):
                print(f"     {n}/{len(jobs)}", flush=True)
        return out


def subdivide(values, subs) -> list:
    """相邻两个值之间插入等分的中间值：([1, 0], [4]) → [1, .75, .5, .25, 0]。subs 是每个区间的格数。"""
    out = [values[0]]
    for a, b, n in zip(values, values[1:], subs):
        out += list(np.linspace(a, b, n + 1)[1:])
    return out


def subdivs(pitch_labels, pitch_step: float) -> list:
    """每个真实行区间分成几格：让相邻两行相差 pitch_step 度左右（四舍五入，至少 1 格）。"""
    return [max(1, round((hi - lo) / pitch_step)) for hi, lo in zip(pitch_labels, pitch_labels[1:])]


def build(gen: Path, out: Path, rows, pitch_labels, yaw_max: float, ext: str, idle_fps: int,
          midrows: bool = True, export_first: bool = False, preview_only: bool = False,
          pitch_step: float = PITCH_STEP, workers: int = None) -> None:
    """rows：各行（视频扫出来的真实行）在垂直链里的进度分数，自上而下，最后一个是 0（根图）；
    pitch_labels：这些行的标称俯仰角，顺序同 rows，最后一个是 0。
    midrows：在相邻两行之间合成中间行，行距 pitch_step 度左右。export_first：只分析垂直链并导出各行首帧
    （生成行扫描之前用）；preview_only：只写预览图，不动 out/。workers：算光流的进程数。"""
    rows = [float(v) for v in rows]
    pitch_labels = [float(v) for v in pitch_labels]
    if len(rows) < 2 or rows[-1] != 0.0 or any(a <= b for a, b in zip(rows, rows[1:])):
        raise SystemExit("--rows 需要 2 个以上的递减分数，最后一个是 0")
    if len(pitch_labels) != len(rows) or pitch_labels[-1] != 0.0 or any(a <= b for a, b in zip(pitch_labels, pitch_labels[1:])):
        raise SystemExit("--pitches 需要 --rows 同样多的递减角度，最后一个是 0")
    col_up = gen / "col_up.mp4"
    if not col_up.exists():
        raise SystemExit(f"缺少垂直链视频：{col_up}")
    n_rows = len(rows)
    has = {side: all((gen / f"row_{i}_{side}.mp4").exists() for i in range(n_rows)) for side in "rl"}

    size = video_size(col_up)
    stage = make_stage(fit(load_root(find(gen, "root")), size), size)
    chain = analyse("col_up", col_up, stage)
    node = chain.at(rows)                                   # 各行的中心结点在垂直链里的帧号
    size_out = (stage.crop[2] - stage.crop[0], stage.crop[3] - stage.crop[1])
    print(f"[ok] col_up: {describe(chain)}")
    print(f"[ok] 画布 {size_out}，锚点 {stage.anchor}，头心 {stage.head}，颈线 y={stage.y_cut}，"
          f"躯干块 {stage.box}；各行中心结点在垂直链的第 {node} 帧")
    if export_first:
        for i, n in enumerate(node[:-1]):
            path = gen / "first" / f"row_{i}.png"
            save_first(chain, n, path)
            print(f"     第 {i} 行首帧（进度 {rows[i]:.2f}）→ {path}")
        print(f"     最下一行（进度 0）直接用根图 {find(gen, 'root').name} 作首帧")
        if not preview_only:
            return
    if not (has["r"] or has["l"]):
        raise SystemExit("没有任何行扫描视频（row_<行号>_r / _l.mp4）")
    for side in "rl":
        if not has[side] and any((gen / f"row_{i}_{side}.mp4").exists() for i in range(n_rows)):
            raise SystemExit(f"{side} 侧的行扫描视频不齐全：每一行都要有，或者都不生成")

    subs = subdivs(pitch_labels, pitch_step) if midrows else [1] * (n_rows - 1)   # 每个真实行区间分成几格
    fine = subdivide(rows, subs)                           # 细分行（真实行 + 中间行）的进度分数，自上而下
    pitches = subdivide(pitch_labels, subs)
    n_fine = len(fine)
    real = [sum(subs[:i]) for i in range(n_rows)]          # 各真实行在细分行里的行号
    cols = 1 + 2 * has["r"] + 2 * has["l"]              # 中间列 + 每侧两个结点列
    c0 = 2 if has["l"] else 0                              # 中间列的列号
    step = H_FRAMES - 1                                    # 一段行扫描里结点到结点的帧数

    # 中间列的结点全部取自垂直链：每个细分行的中心结点都是真实帧
    chain_idx = sorted(set(chain.at(fine[:-1])))
    chain_frames = dict(zip(chain_idx, materialize(chain, chain_idx, stage, ext)))
    root_frame = finish(stage.plate, stage.crop, ext)
    room = list(clearance(root_frame))                 # 所有成品帧的轮廓到画布四条边最近剩几像素 (上, 下, 左, 右)
    tighten(room, chain_frames.values())

    row_nodes = [[None] * cols for _ in range(n_rows)]     # 真实行：各行各列的结点帧
    row_h = [[None] * (cols - 1) for _ in range(n_rows)]   # 真实行：各列区间的 H_FRAMES 帧（左 → 右）
    seams = []                                           # (从结点数起的帧, 要写回的片段, 是否倒着放, 结点)
    for i in range(n_rows):
        row_nodes[i][c0] = root_frame if i == n_rows - 1 else chain_frames[chain.at([rows[i]])[0]]
    for i in range(n_rows):
        for side in "rl":
            if not has[side]:
                continue
            scan = analyse(f"row_{i}_{side}", gen / f"row_{i}_{side}.mp4", stage)
            frames = materialize(scan, scan.at(np.linspace(0.0, 1.0, step * (SCAN_NODES - 1) + 1)), stage, ext)
            tighten(room, frames)
            node = row_nodes[i][c0]
            gap = adhesion(frames[0], node)
            edge = edge_offsets(frames[0], node)
            print(f"[ok] row_{i}_{side}: {describe(scan)}，首帧与行结点色差 {gap:.1f}/255，"
                  f"首帧轮廓 上 {edge[0]:+d} 下 {edge[1]:+d} 左 {edge[2]:+d} 右 {edge[3]:+d}，耳尖离画面上边 ≥{scan.top}px"
                  + "".join(f"  [warn] {note}" for note in review(frames[0], node, scan, seamed=True)))
            # 行扫描从中间转向 side；片段方向一律 左 → 右，所以左侧的扫描要倒过来切
            spans = ((c0, 0), (c0 + 1, step)) if side == "r" else ((c0 - 1, 0), (c0 - 2, step))
            for c, start in spans:
                part = frames[start:start + step + 1]     # 这一段的第 0 帧在中间列
                row_h[i][c] = part if side == "r" else part[::-1]
                if c in (c0, c0 - 1):                     # 紧挨中间列的那一段：稍后从行结点变形接过去
                    seams.append((part, row_h[i][c], side == "l", row_nodes[i][c0]))
            near, far = frames[step], frames[-1]
            row_nodes[i][c0 + (1 if side == "r" else -1)] = near
            row_nodes[i][c0 + (2 if side == "r" else -2)] = far

    fine_nodes = [[None] * cols for _ in range(n_fine)]
    fine_h = [[None] * (cols - 1) for _ in range(n_fine)]
    for i in range(n_rows):
        fine_nodes[real[i]], fine_h[real[i]] = row_nodes[i], row_h[i]
    # 中间列最下面几行的结点取自垂直链，而垂直链的开头是被生成器重画过的根图（实测色差 10.8/255，
    # 耳朵大小、脸型都不同）：同样接缝，否则光标刚抬起一点，猫脸就换了一副样子
    chain_side = [root_frame] + [chain_frames[chain.at([fine[r]])[0]]
                                  for r in range(n_fine - 2, real[-2], -1)]      # 自下而上：根图 → 最下面一格的各中间行
    seams.append((chain_side, chain_side, False, root_frame))
    if seams:
        jobs = [job for f, _, _, n in seams for job in seam_jobs(f, n, SEAM_FRAMES)]
        print(f"[..] 接缝：{len(jobs)} 帧用光流变形从结点过渡到视频自己的帧")
        results = iter(morph_all(jobs, ext, encode=False, workers=workers))
        for frames, target, flip, node in seams:
            set_seam(target, flip, node, [next(results)[0] for _ in seam_jobs(frames, node, SEAM_FRAMES)])

    # 真实行的帧此后只做两件事：给中间行当输入、原样写盘。都换成编码好的字节，主进程里不留上 GB 的数组
    row_nodes = [[shot(fr, ext) if fr is not None else None for fr in row] for row in row_nodes]
    row_h = [[[shot(fr, ext) for fr in span] if span else None for span in row] for row in row_h]

    # 中间行：结点 = 上下两行同一列的结点对齐混合，水平过渡 = 上下两行同一位置的两帧对齐混合。
    # 都是两个姿势之间的合成，轮廓取交集（solid=1）：半透明的耳朵只留在紧挨露出那一行的头两三个中间行里。
    # 同一对上下帧的各个中间行放进同一个任务：光流只算一遍。
    plan, jobs = [], []
    for i in range(n_rows - 1 if midrows else 0):
        levels = list(range(real[i] + 1, real[i + 1]))        # 这一格的中间行（自上而下）
        if not levels:
            continue
        shares = tuple(l / subs[i] for l in range(1, subs[i]))   # 各自在「上行 → 下行」里的位置
        for r in levels:
            centre = (chain_side[n_fine - 1 - r] if i == n_rows - 2      # 最下面一格：接缝用过的那几帧
                      else chain_frames[chain.at([fine[r]])[0]])
            fine_nodes[r][c0] = shot(centre, ext)              # 中间列：垂直链的真实帧
            fine_h[r] = [[None] * H_FRAMES for _ in range(cols - 1)]
        for c in range(cols):
            if c != c0:
                plan.append(("node", levels, c))
                jobs.append((row_nodes[i][c], row_nodes[i + 1][c], shares, 1.0))
        for c in range(cols - 1):
            for j in range(1, H_FRAMES - 1):
                plan.append(("h", levels, c, j))
                jobs.append((row_h[i][c][j], row_h[i + 1][c][j], shares, 1.0))
    if jobs:
        print(f"[..] 合成中间行：{len(jobs)} 对帧各算一次双向光流，共 {sum(len(j[2]) for j in jobs)} 帧")
        for key, frames in zip(plan, morph_all(jobs, ext, workers=workers)):
            for r, fr in zip(key[1], frames):                 # 同一对上下帧的各个中间行（子进程里已编码成字节）
                fr = shot(fr, ext)
                tighten(room, [fr.array])
                if key[0] == "node":
                    fine_nodes[r][key[2]] = fr
                else:
                    fine_h[r][key[2]][key[3]] = fr
    for r in range(n_fine):                                   # 中间行的水平过渡，两端接上这一行的结点
        if r not in real:
            for c in range(cols - 1):
                fine_h[r][c][0], fine_h[r][c][-1] = fine_nodes[r][c], fine_nodes[r][c + 1]

    clips = {}
    for r in range(n_fine):
        for c in range(cols):
            clips[f"k_{r}_{c}"] = [fine_nodes[r][c]]
            if c < cols - 1:
                clips[f"h_{r}_{c}"] = fine_h[r][c]

    loops = {}
    for name, clip_name, kind in (("idle_loop", "idle_v2", "loop"), ("pet_react", "pet_react_v2", "once")):
        video = gen / f"{name}.mp4"
        if not video.exists():
            print(f"[skip] 未找到 {video.name}，保留原有剪辑")
            continue
        clip = analyse(name, video, stage, idle_fps)
        frames = materialize(clip, range(len(clip.raws)), stage, ext)
        loops[clip_name] = (frames, kind)
        tighten(room, frames)
        edge = edge_offsets(frames[0], root_frame)
        print(f"[ok] {name}: {len(clip.raws)} 帧 @ {idle_fps}fps，缩放 {clip.k:.4f}，"
              f"匹配峰值 ≥{min(clip.peaks):.2f}，首帧与根图色差 {adhesion(frames[0], root_frame):.1f}/255，"
              f"首帧轮廓 上 {edge[0]:+d} 下 {edge[1]:+d} 左 {edge[2]:+d} 右 {edge[3]:+d}，耳尖离画面上边 ≥{clip.top}px"
              + "".join(f"  [warn] {note}" for note in review(frames[0], root_frame, clip, seamed=False)))

    # ---------- 预览与写出 ----------
    yaws = [y * yaw_max for y in ((-1.0, -0.5) if has["l"] else ()) + (0.0,) + ((0.5, 1.0) if has["r"] else ())]
    pitches = [float(p) for p in pitches]
    contact_sheet([fine_nodes[r][c] for r in range(n_fine) for c in range(cols)],
                  cols, gen / "preview_nodes.png", tile_w=100, block=10)
    contact_sheet([fine_h[r][c][H_FRAMES // 2] for r in range(n_fine) for c in range(cols - 1)],
                  max(cols - 1, 1), gen / "preview_scan.png", tile_w=100, block=10)
    contact_sheet([chain_frames[n] for n in chain_idx[::4]] + [root_frame], 9,
                  gen / "preview_chain.png", tile_w=150)
    contact_sheet([fr for frames, _ in loops.values() for fr in frames[::6]], 9,
                  gen / "preview_loops.png", tile_w=150)
    if preview_only:
        print(f"[ok] 仅预览：{len(clips)} 个片段，{len(loops)} 段循环 → {gen / 'preview_*.png'}")
        return

    gaze_dir = out / "gaze"
    for cid, frames in sorted(clips.items()):
        write_clip(gaze_dir / cid, frames, ext)
    for stale in sorted(p for p in gaze_dir.iterdir() if p.is_dir() and p.name not in clips):
        shutil.rmtree(stale)                               # 上一版素材的片段，manifest 里不再引用
    for clip_name, (frames, _) in loops.items():
        write_clip(out / clip_name, frames, ext)

    mpath = out / "manifest.json"
    manifest = json.loads(mpath.read_text("utf-8")) if mpath.exists() else {"clips": {}}
    manifest["gaze"] = {"dir": "gaze", "ext": ext, "yaws": yaws, "pitches": pitches,
                        "size": list(size_out), "anchor": list(stage.anchor), "head": list(stage.head),
                        "clips": {cid: len(frames) for cid, frames in clips.items()}}
    for clip_name, (frames, kind) in loops.items():
        manifest["clips"][clip_name] = {"dir": clip_name, "frames": len(frames), "fps": idle_fps,
                                        "kind": kind, "ring_entry": 0, "facing": "front",
                                        "size": list(size_out), "anchor": list(stage.anchor), "ext": ext}
    tmp = mpath.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(mpath)
    sides = "上下左右"
    print(f"[ok] 轮廓离画布边：" + "，".join(f"{s} ≥{r}px" for s, r in zip(sides, room))
          + ("" if min(room) > 0 else
             "  [warn] 有帧贴到了画布边上，被切平了（" + "、".join(s for s, r in zip(sides, room) if r == 0)
             + "）：把 SIDE_MARGIN / TOP_MARGIN 调大再跑一遍"))
    print(f"[ok] 网格 {n_fine} 行 × {cols} 列（{n_rows} 行真实行 + {n_fine - n_rows} 行中间行），"
          f"{len(clips)} 个片段，循环剪辑 {list(loops)} → {out}")


def main():
    p = argparse.ArgumentParser(description="链式姿态带素材链：根图 + 首帧接上一段真实帧的视频 → 透明序列帧")
    p.add_argument("--gen", default="raw/pose_grid/gen3", help="生成素材目录（root.* / col_up / row_* / idle_loop / pet_react）")
    p.add_argument("--out", default="assets", help="素材库根目录（项目内）")
    p.add_argument("--rows", default=",".join(str(r) for r in DEFAULT_ROWS),
                   help="各行（视频扫出来的行）在垂直链里的进度分数，自上而下，最后一个是 0（默认 13 行）")
    p.add_argument("--pitches", default=",".join(str(v) for v in DEFAULT_PITCHES),
                   help="各真实行的标称俯仰角（度），顺序同 --rows，最后一个是 0；中间行取相邻两行的中点")
    p.add_argument("--yaw-max", type=float, default=75.0, help="行扫描尽头那一点的标称偏航角（度）")
    p.add_argument("--format", choices=["webp", "png"], default="webp", help="序列帧格式（Qt 需带 WebP 插件）")
    p.add_argument("--idle-fps", type=int, default=12, help="待机 / 摸摸视频的抽帧帧率")
    p.add_argument("--pitch-step", type=float, default=PITCH_STEP,
                   help="相邻两行的目标俯仰间隔（度）：每个真实行区间按它等分成若干中间行（默认 2）")
    p.add_argument("--workers", type=int, default=None, help="算光流的进程数（默认 CPU 核数的一半）")
    p.add_argument("--no-midrows", dest="midrows", action="store_false",
                   help="不合成中间行（只有真实行、素材最小，但鼠标停在两行之间时看到的是双影）")
    p.add_argument("--export-first", action="store_true", help="只分析垂直链，导出各行行扫描的首帧")
    p.add_argument("--preview-only", action="store_true", help="只写预览图，不动素材库")
    a = p.parse_args()
    build(inside(a.gen), inside(a.out), [float(v) for v in a.rows.split(",")],
          [float(v) for v in a.pitches.split(",")], a.yaw_max,
          a.format, a.idle_fps, a.midrows, a.export_first, a.preview_only, a.pitch_step, a.workers)


if __name__ == "__main__":
    main()
