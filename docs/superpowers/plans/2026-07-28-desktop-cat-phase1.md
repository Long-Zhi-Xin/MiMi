# 桌面宠物 MiMi 一期实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 跑通一期闭环——素材管线脚本 + 透明桌宠窗口 + 环形帧带头眼跟随 + 随机走动/待机，可用开发占位素材直接运行验收。

**Architecture:** 素材侧：`tools/process_clip.py` 把绿幕 mp4 一键转成透明序列帧并登记 `manifest.json`；运行侧：单线程 QTimer 主循环驱动「行为状态机 → 头眼跟随/帧播放器 → 透明窗口绘制」。纯逻辑模块（animator/head_follow/states/assets/管线函数）全部无 Qt 依赖、TDD 覆盖；Qt 层（window/tray/main）薄壳化，手动验收。

**Tech Stack:** Python 3.11+、PySide6、numpy、Pillow、pytest、ffmpeg（系统已装 8.1.2）。

**设计文档:** `docs/superpowers/specs/2026-07-28-desktop-cat-pet-design.md`

**素材说明:** 一期先用 `tools/make_dev_assets.py` 生成的占位素材（`assets_dev/`）跑通程序；用户用即梦生成真素材后，经 `process_clip.py` 处理输出到 `assets/`，程序检测到 `assets/manifest.json` 自动优先使用，代码零改动。

---

## 文件结构

```
MiMi/
├── requirements.txt            # 依赖清单
├── main.py                     # 入口：选素材目录、建窗口、托盘、启动
├── config.py                   # 一期常量（tick、走速、跟随参数）
├── pet/
│   ├── __init__.py
│   ├── assets.py               # Clip 数据类 + manifest 加载（无 Qt）
│   ├── animator.py             # 时间驱动帧播放器 loop/once（无 Qt）
│   ├── head_follow.py          # 环形帧带跟随状态机（无 Qt，纯数学）
│   ├── states.py               # 行为状态机：待机↔漫步（无 Qt）
│   ├── window.py               # 透明置顶窗口（Qt 薄壳）
│   └── tray.py                 # 托盘菜单：暂停/退出（Qt 薄壳）
├── tools/
│   ├── __init__.py
│   ├── process_clip.py         # 素材管线：抽帧→抠绿→裁剪→缩放→登记
│   └── make_dev_assets.py      # 开发占位素材生成器
├── tests/
│   ├── test_process_clip.py
│   ├── test_make_dev_assets.py
│   ├── test_assets.py
│   ├── test_animator.py
│   ├── test_head_follow.py
│   └── test_states.py
├── assets_dev/                 # 占位素材（生成产物，入库方便跑）
└── assets/                     # 真素材（后续产出）
```

**manifest.json 格式（管线与占位生成器共同遵守）：**

```json
{
  "clips": {
    "ring_gaze": {"dir": "ring_gaze", "frames": 60, "fps": 24, "kind": "ring",
                  "ring_entry": 12, "facing": "front", "size": [300, 400], "anchor": [150, 400]},
    "idle_sit":  {"dir": "idle_sit", "frames": 12, "fps": 12, "kind": "loop",
                  "ring_entry": 0, "facing": "front", "size": [300, 400], "anchor": [150, 400]}
  }
}
```

`kind`: `loop` 循环 / `once` 单次 / `ring` 环形帧带（帧号由 head_follow 给出）。`ring_entry`: 入环段帧数（`[0, ring_entry)` 为正面→最左，其余为闭环段）。`anchor`: 脚底中心（画布坐标）。

---

### Task 1: 项目骨架

**Files:**
- Create: `requirements.txt`, `pet/__init__.py`, `tools/__init__.py`, `tests/__init__.py`, `pytest.ini`

- [ ] **Step 1: 写依赖与配置文件**

`requirements.txt`:
```
PySide6>=6.6
numpy>=1.26
Pillow>=10.0
pytest>=8.0
```

`pytest.ini`:
```ini
[pytest]
testpaths = tests
```

`pet/__init__.py`、`tools/__init__.py`、`tests/__init__.py` 均为空文件。

- [ ] **Step 2: 安装依赖并验证 pytest 可运行**

Run: `pip install -r requirements.txt; pytest -q`
Expected: `no tests ran`（退出码 5 属正常，表示还没有测试）

- [ ] **Step 3: Commit**

```bash
git add requirements.txt pytest.ini pet tools tests
git commit -m "chore: 项目骨架与依赖"
```

---

### Task 2: 管线·绿幕抠图 chroma_key

**Files:**
- Create: `tools/process_clip.py`
- Test: `tests/test_process_clip.py`

- [ ] **Step 1: 写失败测试**

`tests/test_process_clip.py`:
```python
import numpy as np
from tools.process_clip import chroma_key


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
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_process_clip.py -v`
Expected: FAIL，`ModuleNotFoundError` 或 `ImportError: cannot import name 'chroma_key'`

- [ ] **Step 3: 最小实现**

`tools/process_clip.py`:
```python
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
```

- [ ] **Step 4: 运行确认通过**

Run: `pytest tests/test_process_clip.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add tools/process_clip.py tests/test_process_clip.py
git commit -m "feat(pipeline): 绿幕抠图 chroma_key + despill"
```

---

### Task 3: 管线·包围盒裁剪与缩放

**Files:**
- Modify: `tools/process_clip.py`
- Test: `tests/test_process_clip.py`

- [ ] **Step 1: 追加失败测试**

追加到 `tests/test_process_clip.py`:
```python
from tools.process_clip import union_bbox, crop_frames, scale_frames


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
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_process_clip.py -v`
Expected: 新增 4 个 FAIL（ImportError）

- [ ] **Step 3: 实现**

追加到 `tools/process_clip.py`（顶部补 `from PIL import Image`）:
```python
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
```

- [ ] **Step 4: 运行确认通过**

Run: `pytest tests/test_process_clip.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
git add tools/process_clip.py tests/test_process_clip.py
git commit -m "feat(pipeline): 包围盒裁剪与等比缩放"
```

---

### Task 4: 管线·抽帧、保存、manifest 与 CLI

**Files:**
- Modify: `tools/process_clip.py`
- Test: `tests/test_process_clip.py`

- [ ] **Step 1: 追加端到端失败测试（用 ffmpeg 现做合成绿幕视频）**

追加到 `tests/test_process_clip.py`（顶部补 `import json, subprocess`、`from pathlib import Path`、`from PIL import Image, ImageDraw`）:
```python
from tools.process_clip import process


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


def test_process_end_to_end(tmp_path):
    video = _make_green_video(tmp_path)
    root = tmp_path / "assets"
    process(video, name="walk_left", fps=12, kind="loop", height=60,
            ring_entry=0, facing="left", assets_root=root)
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    m = manifest["clips"]["walk_left"]
    assert m["kind"] == "loop" and m["facing"] == "left"
    assert m["frames"] >= 10 and m["size"][1] == 60
    assert m["anchor"] == [m["size"][0] // 2, m["size"][1]]
    first = np.asarray(Image.open(root / "walk_left" / "frame_000.png"))
    assert first.shape[2] == 4
    assert first[0, 0, 3] < 30          # 角落（原绿幕处）应透明
    assert (root / "walk_left" / f"frame_{m['frames'] - 1:03d}.png").exists()


def test_process_updates_existing_manifest(tmp_path):
    video = _make_green_video(tmp_path)
    root = tmp_path / "assets"
    process(video, "a", 12, "loop", 60, 0, "front", root)
    process(video, "b", 12, "loop", 60, 0, "front", root)
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    assert set(manifest["clips"]) == {"a", "b"}
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_process_clip.py -v`
Expected: 新增 2 个 FAIL（ImportError: process）

- [ ] **Step 3: 实现 process 与 CLI**

追加到 `tools/process_clip.py`（顶部补 `import argparse, json, shutil, subprocess, tempfile` 与 `from pathlib import Path`）:
```python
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
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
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
```

- [ ] **Step 4: 运行确认通过**

Run: `pytest tests/test_process_clip.py -v`
Expected: 9 passed

- [ ] **Step 5: Commit**

```bash
git add tools/process_clip.py tests/test_process_clip.py
git commit -m "feat(pipeline): 抽帧/保存/manifest 登记与 CLI"
```

---

### Task 5: 开发占位素材生成器

**Files:**
- Create: `tools/make_dev_assets.py`
- Test: `tests/test_make_dev_assets.py`

- [ ] **Step 1: 写失败测试**

`tests/test_make_dev_assets.py`:
```python
import json
from tools.make_dev_assets import build


def test_build_creates_four_clips(tmp_path):
    build(tmp_path)
    manifest = json.loads((tmp_path / "manifest.json").read_text("utf-8"))
    assert set(manifest["clips"]) == {"ring_gaze", "idle_sit", "walk_left", "walk_right"}
    ring = manifest["clips"]["ring_gaze"]
    assert ring["kind"] == "ring" and ring["ring_entry"] == 12 and ring["frames"] == 60
    for name, m in manifest["clips"].items():
        assert (tmp_path / name / f"frame_{m['frames'] - 1:03d}.png").exists()
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_make_dev_assets.py -v`
Expected: FAIL（ModuleNotFoundError）

- [ ] **Step 3: 实现**

`tools/make_dev_assets.py`:
```python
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
```

- [ ] **Step 4: 运行确认通过，并实际生成一份**

Run: `pytest tests/test_make_dev_assets.py -v; python tools/make_dev_assets.py`
Expected: 1 passed；工作区出现 `assets_dev/`（含 4 个子目录 + manifest.json）

- [ ] **Step 5: Commit**

```bash
git add tools/make_dev_assets.py tests/test_make_dev_assets.py assets_dev
git commit -m "feat(assets): 开发占位素材生成器"
```

---

### Task 6: pet/assets.py — manifest 加载

**Files:**
- Create: `pet/assets.py`
- Test: `tests/test_assets.py`

- [ ] **Step 1: 写失败测试**

`tests/test_assets.py`:
```python
import json
from pathlib import Path

import pytest
from pet.assets import load_library


def _write_manifest(root: Path):
    (root / "idle_sit").mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({"clips": {
        "idle_sit": {"dir": "idle_sit", "frames": 3, "fps": 12, "kind": "loop",
                     "ring_entry": 0, "facing": "front",
                     "size": [300, 400], "anchor": [150, 400]}}}), "utf-8")


def test_load_library(tmp_path):
    _write_manifest(tmp_path)
    lib = load_library(tmp_path)
    clip = lib["idle_sit"]
    assert clip.frames == 3 and clip.kind == "loop" and clip.size == (300, 400)
    assert clip.frame_path(2) == tmp_path / "idle_sit" / "frame_002.png"


def test_missing_manifest_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_library(tmp_path)
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_assets.py -v`
Expected: FAIL（ModuleNotFoundError）

- [ ] **Step 3: 实现**

`pet/assets.py`:
```python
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

    def frame_path(self, i: int) -> Path:
        return self.dir / f"frame_{i:03d}.png"


def load_library(assets_root) -> dict:
    assets_root = Path(assets_root)
    data = json.loads((assets_root / "manifest.json").read_text("utf-8"))
    lib = {}
    for name, m in data["clips"].items():
        lib[name] = Clip(name, assets_root / m["dir"], m["frames"], m["fps"], m["kind"],
                         m.get("ring_entry", 0), m.get("facing", "front"),
                         tuple(m["size"]), tuple(m["anchor"]))
    return lib
```

- [ ] **Step 4: 运行确认通过**

Run: `pytest tests/test_assets.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add pet/assets.py tests/test_assets.py
git commit -m "feat(pet): manifest 素材库加载"
```

---

### Task 7: pet/animator.py — 帧播放器

**Files:**
- Create: `pet/animator.py`
- Test: `tests/test_animator.py`

- [ ] **Step 1: 写失败测试**

`tests/test_animator.py`:
```python
from pathlib import Path

from pet.animator import Animator
from pet.assets import Clip


def _clip(kind="loop", frames=4, fps=10):
    return Clip("c", Path("."), frames, fps, kind, 0, "front", (1, 1), (0, 1))


def test_loop_wraps():
    a = Animator(_clip())
    assert a.tick(0.05) == 0     # t=0.5帧
    assert a.tick(0.30) == 3     # t=3.5帧
    assert a.tick(0.10) == 0     # t=4.5帧 → 回卷


def test_once_clamps_and_finishes():
    a = Animator(_clip(kind="once"))
    a.tick(1.0)
    assert a.finished
    assert a.tick(0.1) == 3
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_animator.py -v`
Expected: FAIL（ModuleNotFoundError）

- [ ] **Step 3: 实现**

`pet/animator.py`:
```python
"""时间驱动帧播放器：loop 循环 / once 单次。ring 素材帧号由 head_follow 直接计算，不经此类。"""


class Animator:
    def __init__(self, clip):
        self.clip = clip
        self.t = 0.0
        self.finished = False

    def tick(self, dt: float) -> int:
        self.t += dt
        i = int(self.t * self.clip.fps)
        if self.clip.kind == "loop":
            return i % self.clip.frames
        if i >= self.clip.frames:
            self.finished = True
            i = self.clip.frames - 1
        return i
```

- [ ] **Step 4: 运行确认通过**

Run: `pytest tests/test_animator.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add pet/animator.py tests/test_animator.py
git commit -m "feat(pet): loop/once 帧播放器"
```

---

### Task 8: pet/head_follow.py — 环形帧带跟随

**Files:**
- Create: `pet/head_follow.py`
- Test: `tests/test_head_follow.py`

- [ ] **Step 1: 写失败测试**

`tests/test_head_follow.py`:
```python
from pet.head_follow import HeadFollow


def _hf(**kw):
    # 总 60 帧：入环 12（正面→最左）+ 闭环 48（左→上→右→下）
    return HeadFollow(total_frames=60, entry_frames=12, **kw)


def test_mouse_angle_screen_coords():
    assert HeadFollow.mouse_angle((0, 0), (10, 0)) == 0      # 右
    assert HeadFollow.mouse_angle((0, 0), (0, -10)) == 90    # 上（屏幕y向下）
    assert HeadFollow.mouse_angle((0, 0), (-10, 0)) == 180   # 左
    assert HeadFollow.mouse_angle((0, 0), (0, 10)) == 270    # 下


def test_target_loop_pos_quadrants():
    hf = _hf()
    assert hf.target_loop_pos(180) == 0    # 左 = 闭环段起点
    assert hf.target_loop_pos(90) == 12    # 上 = 1/4
    assert hf.target_loop_pos(0) == 24     # 右 = 1/2
    assert hf.target_loop_pos(270) == 36   # 下 = 3/4


def test_enter_then_track():
    hf = _hf()
    hf.tick(0.05, (0, 0), (500, 0))
    assert hf.phase == "entering"
    idx = 0
    for i in range(30):                     # 每次移动鼠标保持"活跃"
        idx = hf.tick(0.05, (0, 0), (500, -i * 5))
    assert hf.phase == "tracking"
    assert idx >= 12                        # 已进入闭环段帧


def test_deadzone_holds_pose():
    hf = _hf()
    for i in range(30):
        hf.tick(0.05, (0, 0), (500, -i * 5))
    pos_before = hf.loop_pos
    hf.tick(0.05, (0, 0), (10, -10))        # 鼠标进入死区（默认半径80）
    assert hf.loop_pos == pos_before


def test_idle_timeout_exits_to_off():
    hf = _hf(idle_timeout=0.2)
    hf.tick(0.05, (0, 0), (500, 0))
    for _ in range(200):                    # 鼠标保持不动
        hf.tick(0.05, (0, 0), (500, 0))
    assert hf.phase == "off"


def test_mouse_move_during_exit_resumes_tracking():
    hf = _hf(idle_timeout=0.2)
    for i in range(30):
        hf.tick(0.05, (0, 0), (500, -i * 5))
    for _ in range(10):                     # 静止进入退出流程
        hf.tick(0.05, (0, 0), (500, 0))
    assert hf.phase in ("exiting", "off")
    hf.tick(0.05, (0, 0), (200, -300))      # 鼠标又动了
    assert hf.phase in ("tracking", "entering")
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_head_follow.py -v`
Expected: FAIL（ModuleNotFoundError）

- [ ] **Step 3: 实现**

`pet/head_follow.py`:
```python
"""环形帧带头眼跟随状态机（纯逻辑，无 Qt）。

帧布局：[0, entry) 入环段（正面平视→最左）；[entry, total) 闭环段（左→上→右→下→回左）。
闭环段第 0 帧 = 注视正左（180°），索引增加沿 左→上→右→下 绕行。
"""
import math

OFF, ENTERING, TRACKING, EXITING = "off", "entering", "tracking", "exiting"


class HeadFollow:
    def __init__(self, total_frames: int, entry_frames: int,
                 deadzone: float = 80.0, idle_timeout: float = 10.0,
                 track_speed_deg: float = 240.0, entry_fps: float = 24.0):
        self.entry = entry_frames
        self.loop = total_frames - entry_frames
        self.deadzone = deadzone
        self.idle_timeout = idle_timeout
        self.track_speed = track_speed_deg
        self.entry_fps = entry_fps
        self.reset()

    def reset(self):
        self.phase = OFF
        self.entry_pos = 0.0     # 入环段进度 0..entry
        self.loop_pos = 0.0      # 闭环段角位置（帧）
        self.last_mouse = None
        self.still_time = 0.0

    @staticmethod
    def mouse_angle(head, mouse) -> float:
        """屏幕坐标（y向下）下鼠标相对头部的方向角：右=0°，上=90°，左=180°，下=270°"""
        return math.degrees(math.atan2(head[1] - mouse[1], mouse[0] - head[0])) % 360.0

    def target_loop_pos(self, angle: float) -> float:
        return ((180.0 - angle) % 360.0) / 360.0 * self.loop

    def tick(self, dt: float, head, mouse) -> int:
        """推进一帧，返回 ring 素材全局帧号。phase==off 时返回值无意义（调用方切待机动画）。"""
        moved = (self.last_mouse is None
                 or abs(mouse[0] - self.last_mouse[0]) > 2
                 or abs(mouse[1] - self.last_mouse[1]) > 2)
        self.still_time = 0.0 if moved else self.still_time + dt
        self.last_mouse = mouse

        if self.phase == OFF:
            if moved and self.last_mouse is not None:
                self.phase = ENTERING
            return 0
        if self.phase == EXITING and moved:
            self.phase = TRACKING if self.entry_pos >= self.entry else ENTERING
        if self.phase == ENTERING:
            self.entry_pos = min(self.entry_pos + self.entry_fps * dt, self.entry)
            if self.entry_pos >= self.entry:
                self.phase = TRACKING
                self.loop_pos = 0.0
                return self._ring_frame()
            return int(self.entry_pos)
        if self.phase == TRACKING:
            if self.still_time >= self.idle_timeout:
                self.phase = EXITING
                return self._ring_frame()
            if math.hypot(mouse[0] - head[0], mouse[1] - head[1]) >= self.deadzone:
                self._slide_towards(self.target_loop_pos(self.mouse_angle(head, mouse)), dt)
            return self._ring_frame()
        # EXITING：先沿环最短弧滑回最左（loop_pos→0），再倒放入环段回正面
        if self.loop_pos != 0.0:
            self._slide_towards(0.0, dt, snap=0.5)
            return self._ring_frame()
        self.entry_pos = max(self.entry_pos - self.entry_fps * dt, 0.0)
        if self.entry_pos <= 0.0:
            self.phase = OFF
            return 0
        return int(self.entry_pos)

    def _ring_frame(self) -> int:
        return self.entry + int(self.loop_pos) % self.loop

    def _slide_towards(self, target: float, dt: float, snap: float = 0.0):
        """沿环最短弧向 target 滑动，步长由角速度换算；接近时吸附。"""
        diff = (target - self.loop_pos + self.loop / 2) % self.loop - self.loop / 2
        step = self.track_speed / 360.0 * self.loop * dt
        if abs(diff) <= max(step, snap):
            self.loop_pos = target % self.loop
        else:
            self.loop_pos = (self.loop_pos + math.copysign(step, diff)) % self.loop
```

- [ ] **Step 4: 运行确认通过**

Run: `pytest tests/test_head_follow.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add pet/head_follow.py tests/test_head_follow.py
git commit -m "feat(pet): 环形帧带头眼跟随状态机"
```

---

### Task 9: pet/states.py — 行为状态机（待机↔漫步）

**Files:**
- Create: `pet/states.py`
- Test: `tests/test_states.py`

- [ ] **Step 1: 写失败测试**

`tests/test_states.py`:
```python
import random

from pet.states import Behavior


def _b(seed=7):
    return Behavior(screen=(1920, 1080), pet_size=(300, 400), rng=random.Random(seed))


def test_starts_idle_at_bottom_center_area():
    b = _b()
    assert b.state == "idle"
    x, y = b.pos
    assert 0 <= x <= 1920 - 300 and y == 1080 - 400


def test_idle_expires_into_walk_with_target_inside_screen():
    b = _b()
    for _ in range(int(120 / 0.05)):        # 最长待机 60s，翻倍推进必然切走
        b.tick(0.05)
        if b.state == "walk":
            break
    assert b.state == "walk"
    tx, ty = b.target
    assert 0 <= tx <= 1920 - 300 and 0 <= ty <= 1080 - 400


def test_walk_moves_towards_target_and_arrives_back_to_idle():
    b = _b()
    while b.state != "walk":
        b.tick(0.05)
    start = b.pos
    b.tick(0.05)
    d0 = abs(b.target[0] - start[0]) + abs(b.target[1] - start[1])
    d1 = abs(b.target[0] - b.pos[0]) + abs(b.target[1] - b.pos[1])
    assert d1 < d0                          # 在靠近目标
    for _ in range(int(600 / 0.05)):
        b.tick(0.05)
        if b.state == "idle":
            break
    assert b.state == "idle"


def test_walk_clip_matches_direction():
    b = _b()
    while b.state != "walk":
        b.tick(0.05)
    expect = "walk_left" if b.target[0] < b.pos[0] else "walk_right"
    assert b.current_clip == expect


def test_idle_uses_idle_clip():
    b = _b()
    assert b.current_clip == "idle_sit"
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_states.py -v`
Expected: FAIL（ModuleNotFoundError）

- [ ] **Step 3: 实现**

`pet/states.py`:
```python
"""一期行为状态机：idle（含头眼跟随窗口期）↔ walk（随机目标点）。纯逻辑，无 Qt。"""
import math
import random

IDLE_RANGE = (10.0, 60.0)     # 待机时长随机区间（秒）
WALK_SPEED = 120.0            # px/s
ARRIVE_EPS = 6.0


class Behavior:
    def __init__(self, screen, pet_size, rng=None):
        self.screen = screen
        self.pet_size = pet_size
        self.rng = rng or random.Random()
        self.pos = ((screen[0] - pet_size[0]) / 2, float(screen[1] - pet_size[1]))
        self.target = self.pos
        self.state = "idle"
        self.current_clip = "idle_sit"
        self._idle_left = self.rng.uniform(*IDLE_RANGE)

    def _rand_point(self):
        return (self.rng.uniform(0, self.screen[0] - self.pet_size[0]),
                self.rng.uniform(0, self.screen[1] - self.pet_size[1]))

    def tick(self, dt: float):
        if self.state == "idle":
            self._idle_left -= dt
            if self._idle_left <= 0:
                self.state = "walk"
                self.target = self._rand_point()
                self.current_clip = ("walk_left" if self.target[0] < self.pos[0]
                                     else "walk_right")
            return
        dx, dy = self.target[0] - self.pos[0], self.target[1] - self.pos[1]
        dist = math.hypot(dx, dy)
        step = WALK_SPEED * dt
        if dist <= max(step, ARRIVE_EPS):
            self.pos = self.target
            self.state = "idle"
            self.current_clip = "idle_sit"
            self._idle_left = self.rng.uniform(*IDLE_RANGE)
        else:
            self.pos = (self.pos[0] + dx / dist * step, self.pos[1] + dy / dist * step)
```

- [ ] **Step 4: 运行确认通过**

Run: `pytest tests/test_states.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add pet/states.py tests/test_states.py
git commit -m "feat(pet): idle/walk 行为状态机"
```

---

### Task 10: config.py + pet/window.py — 透明窗口（Qt 薄壳）

**Files:**
- Create: `config.py`, `pet/window.py`

Qt 薄壳不写单测（无逻辑分支，Task 12 手动验收覆盖）。

- [ ] **Step 1: 写 config.py**

`config.py`:
```python
"""一期运行参数（二期引入 config.json 后此处只留默认值）"""
TICK_MS = 33                 # ~30fps
HEAD_ANCHOR_RATIO = 0.28     # 头部中心 ≈ 窗口顶部往下 28%（跟随原点/死区圆心）
DEADZONE_PX = 80
IDLE_TIMEOUT_S = 10.0
```

- [ ] **Step 2: 写透明窗口**

`pet/window.py`:
```python
"""透明置顶无边框窗口：只负责显示当前帧与上报点击，不含行为逻辑。"""
from PySide6.QtCore import Qt, QPoint, Signal
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget


class PetWindow(QWidget):
    clicked = Signal()

    def __init__(self, clip_size):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(*clip_size)
        self._pixmap = None
        self._cache = {}          # path → QPixmap 帧缓存

    def show_frame(self, path):
        pm = self._cache.get(path)
        if pm is None:
            pm = QPixmap(str(path))
            self._cache[path] = pm
        self._pixmap = pm
        self.update()

    def move_to(self, x: float, y: float):
        self.move(QPoint(round(x), round(y)))

    def paintEvent(self, _):
        if self._pixmap:
            p = QPainter(self)
            p.drawPixmap(0, 0, self._pixmap.scaled(
                self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def mousePressEvent(self, ev):
        if self._pixmap is None:
            return
        img = self._pixmap.toImage()
        sx = img.width() / max(self.width(), 1)
        sy = img.height() / max(self.height(), 1)
        px = int(ev.position().x() * sx)
        py = int(ev.position().y() * sy)
        if 0 <= px < img.width() and 0 <= py < img.height() \
                and img.pixelColor(px, py).alpha() > 16:
            self.clicked.emit()   # 透明区域不响应
```

- [ ] **Step 3: 冒烟验证可导入**

Run: `python -c "import config; from pet.window import PetWindow; print('ok')"`
Expected: 输出 `ok`

- [ ] **Step 4: Commit**

```bash
git add config.py pet/window.py
git commit -m "feat(pet): 透明置顶窗口与像素级点击判定"
```

---

### Task 11: pet/tray.py + main.py — 托盘与主循环组装

**Files:**
- Create: `pet/tray.py`, `main.py`

- [ ] **Step 1: 写托盘**

`pet/tray.py`:
```python
"""系统托盘：暂停/恢复、退出。一期最小集。"""
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon


def make_tray(parent, icon_path, on_toggle_pause) -> QSystemTrayIcon:
    tray = QSystemTrayIcon(QIcon(str(icon_path)), parent)
    menu = QMenu()
    pause = QAction("暂停", menu, checkable=True)
    pause.toggled.connect(on_toggle_pause)
    quit_ = QAction("退出", menu)
    quit_.triggered.connect(QApplication.instance().quit)
    menu.addAction(pause)
    menu.addSeparator()
    menu.addAction(quit_)
    tray.setContextMenu(menu)
    tray.setToolTip("MiMi 桌面宠物")
    tray.show()
    return tray
```

- [ ] **Step 2: 写入口**

`main.py`:
```python
"""MiMi 桌面宠物入口。真素材（assets/）优先，否则用占位素材（assets_dev/）。"""
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication

import config
from pet.animator import Animator
from pet.assets import load_library
from pet.head_follow import HeadFollow
from pet.states import Behavior
from pet.tray import make_tray
from pet.window import PetWindow

ROOT = Path(__file__).resolve().parent


def pick_assets_root() -> Path:
    real, dev = ROOT / "assets", ROOT / "assets_dev"
    if (real / "manifest.json").exists():
        return real
    if (dev / "manifest.json").exists():
        return dev
    sys.exit("未找到素材：请先运行 python tools/make_dev_assets.py 生成占位素材")


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    lib = load_library(pick_assets_root())
    ring, idle = lib["ring_gaze"], lib["idle_sit"]

    geo = QGuiApplication.primaryScreen().availableGeometry()
    behavior = Behavior(screen=(geo.width(), geo.height()), pet_size=idle.size)
    follow = HeadFollow(total_frames=ring.frames, entry_frames=ring.ring_entry,
                        deadzone=config.DEADZONE_PX, idle_timeout=config.IDLE_TIMEOUT_S)
    win = PetWindow(idle.size)
    win.clicked.connect(lambda: print("[pet] 被点了一下（二期接摸摸反应）"))
    win.move_to(*behavior.pos)
    win.show()

    state = {"paused": False, "animator": Animator(idle), "clip": "idle_sit"}

    def on_pause(checked):
        state["paused"] = checked

    tray = make_tray(win, ring.frame_path(0), on_pause)  # noqa: F841  防止被回收

    def tick():
        if state["paused"]:
            return
        dt = config.TICK_MS / 1000.0
        behavior.tick(dt)
        win.move_to(*behavior.pos)

        if behavior.state == "idle":
            mouse = QCursor.pos()
            head = (behavior.pos[0] + idle.size[0] / 2,
                    behavior.pos[1] + idle.size[1] * config.HEAD_ANCHOR_RATIO)
            frame = follow.tick(dt, head, (mouse.x(), mouse.y()))
            if follow.phase != "off":
                win.show_frame(ring.frame_path(frame))
                return
        else:
            follow.reset()

        if state["clip"] != behavior.current_clip:
            state["clip"] = behavior.current_clip
            state["animator"] = Animator(lib[behavior.current_clip])
        win.show_frame(lib[state["clip"]].frame_path(state["animator"].tick(dt)))

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(config.TICK_MS)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
```

- [ ] **Step 3: 全量测试 + 冒烟启动**

Run: `pytest -q`
Expected: 全部 passed（约 25 个）

Run: `python main.py`（观察 5 秒后手动关闭）
Expected: 屏幕出现占位猫窗口，无报错输出

- [ ] **Step 4: Commit**

```bash
git add pet/tray.py main.py
git commit -m "feat: 主循环组装（跟随/待机/漫步/托盘）"
```

---

### Task 12: 一期手动验收（占位素材）

**Files:** 无新增，验收 + 修补

- [ ] **Step 1: 按清单手动验收**

运行 `python main.py`，逐项检查：
1. 猫待机时移动鼠标：视线点在 0.5s 内滑向鼠标方向；鼠标划过屏幕对角时视线沿环划过中间方向
2. 鼠标静止 10 秒：视线滑回最左→倒放回正面，进入待机呼吸
3. 鼠标移到猫头附近（死区内）：姿态保持不抖
4. 等待最长 60 秒：猫开始移动，向左走用 walk_left、向右走用 walk_right，到达后坐下
5. 点击猫身体：控制台打印"被点了一下"；点击窗口透明角落：无打印
6. 托盘：暂停后画面定格，恢复后继续；退出干净无残留进程
7. 任务管理器：内存 < 300MB，空闲 CPU < 5%

- [ ] **Step 2: 修复发现的问题并回归**

每修一个问题：补/改对应模块测试 → `pytest -q` 全绿 → 单独 commit（`fix: <问题>`）。

- [ ] **Step 3: 收尾 Commit**

```bash
git add -A
git commit -m "chore: 一期验收通过（占位素材）"
```

---

### Task 13: 真素材接入说明（交付给用户的操作文档）

**Files:**
- Create: `docs/素材制作指南.md`

- [ ] **Step 1: 写指南**

`docs/素材制作指南.md`:
```markdown
# 即梦素材制作与接入指南（一期 4 段）

## 通用生成规范
- 图生视频，参考图用 raw/ 中的真猫照片（正脸参考 frames/face_05.jpg）
- 提示词必须包含：纯绿色背景(#00FF00)、镜头完全固定、猫全身入画、无其他物体
- 每段生成 2~3 个备选，挑姿态最稳、无乱动的

## 一期 4 段素材

| 名称 | 内容 | 生成要点 |
|---|---|---|
| ring_gaze | 正对镜头坐姿，正面平视开场→头转到最左→匀速画一整圈（左→上→右→下→回左），8~10s | 首帧=正面坐姿照片；尾帧=头向左；提示词强调"缓慢、匀速、只动头和视线" |
| idle_sit | 正对镜头坐姿轻微呼吸、偶尔甩尾，5s | 首尾帧用同一张正面坐姿照片（无缝循环） |
| walk_left | 侧面向左走，3~5s | 首尾帧用同一张向左迈步照片 |
| walk_right | 侧面向右走，3~5s | 不可用 walk_left 镜像（脸部花纹不对称），单独生成 |

## 处理命令（在项目根目录执行）
    python tools/process_clip.py 下载的视频.mp4 --name ring_gaze --kind ring --fps 24 --ring-entry <入环段帧数>
    python tools/process_clip.py 下载的视频.mp4 --name idle_sit --kind loop --fps 12
    python tools/process_clip.py 下载的视频.mp4 --name walk_left --kind loop --fps 12 --facing left
    python tools/process_clip.py 下载的视频.mp4 --name walk_right --kind loop --fps 12 --facing right

ring-entry 的确定方法：处理完打开 assets/ring_gaze/ 逐帧看，"头到达最左"是第几帧就填几。

处理完成后直接 `python main.py`——程序检测到 assets/manifest.json 会自动用真素材。
```

- [ ] **Step 2: Commit**

```bash
git add docs/素材制作指南.md
git commit -m "docs: 即梦素材制作与接入指南"
```

---

## 自审记录

1. **规格覆盖**（一期范围）：管线脚本 ✅ Task 2-4；环形帧带跟随（入环/最短弧/死区/回正）✅ Task 8；透明窗口/置顶/alpha 点击 ✅ Task 10；随机走动待机 ✅ Task 9；托盘暂停退出 ✅ Task 11；验收标准 1/2/6 ✅ Task 12；真素材接入 ✅ Task 13。二期项（需求值、摸摸反应、食盆水盆、睡觉）与三期项不在本计划，另出计划。
2. **占位符扫描**：无 TBD/TODO；所有代码步骤均含完整代码与预期输出。
3. **类型一致性**：`Clip` 字段与 manifest 键一致（Task 4/5 写入 ↔ Task 6 读取）；`HeadFollow.tick(dt, head, mouse)` 签名 Task 8/11 一致；`Behavior.current_clip`/`pos`/`state` 命名 Task 9/11 一致；`ring_entry`（manifest）→ `entry_frames`（构造参数）在 Task 11 显式映射。
