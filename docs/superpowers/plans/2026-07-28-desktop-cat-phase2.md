# 桌面宠物 MiMi 二期实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交付二期四项功能——水平独立转头带、单击摸摸+双击拖拽、开机自启、配置持久化与尺寸档位（含多屏偏移修复）。

**Architecture:** 延续一期分层：纯逻辑模块（head_follow 双带扩展、ClickArbiter 点击判定、autostart、config_store）全部 TDD；Qt 薄壳（window/tray/main）接线后手动验收。摸摸反应素材（pet_react）设计为**可选**：manifest 有则播放、没有则忽略，素材后补零改代码。

**Tech Stack:** 一期同栈（Python 3.11+/PySide6/pytest）。基线：feat/phase-2 分支，68 tests passing。

**范围文档:** docs/superpowers/plans/2026-07-28-desktop-cat-phase2-scope.md

---

## 文件结构（新增/修改）

```
MiMi/
├── config.py               # 改：加 ELEV_BAND_DEG；DISPLAY_SCALE 变为默认值（运行时被 config.json 覆盖）
├── main.py                 # 改：接线拖拽/摸摸/尺寸档/自启/多屏原点
├── config.json             # 运行时生成（已在 .gitignore）
├── pet/
│   ├── head_follow.py      # 改：双带模型（ring + 水平带）
│   ├── click_arbiter.py    # 新：单击/双击/拖拽判定（纯逻辑）
│   ├── autostart.py        # 新：注册表开机自启（winreg 可注入）
│   ├── config_store.py     # 新：config.json 读写
│   ├── window.py           # 改：接入 arbiter 信号、运行时改缩放
│   ├── assets.py           # 改：Clip 增加可选 band 字段
│   └── tray.py             # 改：大小三档/开机自启勾选
└── tests/
    ├── test_head_follow.py # 增双带用例
    ├── test_click_arbiter.py
    ├── test_autostart.py
    ├── test_config_store.py
    └── test_assets.py      # 增 band 字段用例
```

---

### Task 1: gaze_h 水平带标定（数据任务）

**Files:**
- Modify: `assets/manifest.json`, `pet/assets.py`
- Test: `tests/test_assets.py`

gaze_h 素材内容：正面开场 → 头转到最左 → 匀速扫到最右 → 回正面（193 帧，24fps）。双带模型需要知道"最左帧"和"最右帧"的准确索引。

- [ ] **Step 1: 目检标定**

用 Read 工具查看 `assets/gaze_h/frame_XXX.png`（每 10 帧看一张，边界处加密到每 2 帧），确定：
- `h_left`：头转到最左的帧号（之前 ring_entry=8 是猜的，以目检为准）
- `h_right`：头转到最右的帧号
- 要求 h_left < h_right，且两者之间是单调的左→右扫视

- [ ] **Step 2: 写失败测试**

追加到 `tests/test_assets.py`：
```python
def test_clip_optional_band_fields(tmp_path):
    import json
    (tmp_path / "g").mkdir()
    (tmp_path / "manifest.json").write_text(json.dumps({"clips": {
        "g": {"dir": "g", "frames": 100, "fps": 24, "kind": "ring",
              "ring_entry": 8, "facing": "front",
              "size": [300, 400], "anchor": [150, 400],
              "h_left": 20, "h_right": 80}}}), "utf-8")
    from pet.assets import load_library
    clip = load_library(tmp_path)["g"]
    assert clip.h_left == 20 and clip.h_right == 80


def test_clip_band_fields_default_none(tmp_path):
    # 复用已有 _write_manifest（无 band 字段）
    from tests.test_assets import _write_manifest
    _write_manifest(tmp_path)
    from pet.assets import load_library
    clip = load_library(tmp_path)["idle_sit"]
    assert clip.h_left is None and clip.h_right is None
```

- [ ] **Step 3: 运行确认失败** → `pytest tests/test_assets.py -v` FAIL（TypeError/AttributeError）

- [ ] **Step 4: 实现**

`pet/assets.py`：`Clip` 增加字段 `h_left: int | None = None`、`h_right: int | None = None`（dataclass 尾部，带默认值）；`load_library` 读取 `m.get("h_left")` / `m.get("h_right")` 传入。

手工编辑 `assets/manifest.json` 的 gaze_h 条目，加入 Step 1 标定的 `"h_left": <N>, "h_right": <M>`。

- [ ] **Step 5: 运行确认通过** → 全套 `pytest -q` 70 passed

- [ ] **Step 6: Commit** → `git add -A` `feat(assets): gaze_h 水平带标定与 Clip band 字段`

---

### Task 2: head_follow 双带模型

**Files:**
- Modify: `pet/head_follow.py`, `config.py`
- Test: `tests/test_head_follow.py`

**设计**：鼠标相对猫头的仰角 `elev = degrees(atan2(head_y - mouse_y, |mouse_x - head_x|))`（上正下负）。`|elev| < ELEV_BAND_DEG(=20)` 且水平带可用时用**水平带**，否则用环形带。带间切换必须走"当前带退出到正面 → 新带入场"路径（复用现有 ENTERING/EXITING 机制），加 ±5° 滞回防抖。

水平带跟踪：带内帧 `[h_left, h_right]` 双向映射水平角。定义 `hx = clip((180 - clamp_angle(mouse_angle)) / 360 * 2 + ... ` —— 直接用简单形式：`t = (1 - cos_hor) …` 过于绕，用直白公式：鼠标在头左侧最远 → h_left，正前 → 中点，右侧最远 → h_right，按 `t = 0.5 + 0.5 * tanh(dx / (engage_radius/2))`？**否——保持简单**：`t = 0.5 + clamp(dx / (2 * deadzone * 4), -0.5, 0.5)`，dx = mouse_x - head_x，即以 `4*deadzone`(=320px) 为半程满偏。目标帧 = `h_left + t * (h_right - h_left)`，帧索引以 `track_speed` 等效的帧速缓动逼近（线性带无环绕）。

- [ ] **Step 1: 写失败测试**

追加到 `tests/test_head_follow.py`：
```python
def _hf2(**kw):
    # ring 60(入环12) + 水平带 clip: h_left=20, h_right=80, 共100帧
    from pet.head_follow import HeadFollow
    return HeadFollow(total_frames=60, entry_frames=12,
                      h_total=100, h_left=20, h_right=80, **kw)


def test_elevation_math():
    from pet.head_follow import HeadFollow
    assert HeadFollow.elevation((0, 0), (100, -100)) == 45.0   # 右上45°
    assert HeadFollow.elevation((0, 0), (100, 0)) == 0.0       # 水平
    assert HeadFollow.elevation((0, 0), (-100, 100)) == -45.0  # 左下45°


def test_low_elevation_uses_h_band():
    hf = _hf2()
    for i in range(60):
        f = hf.tick(0.05, (0, 0), (400 + i * 3, -20))   # 近水平右侧
    assert hf.band == "h"
    assert f > 50            # 目标在带右半（h_left+0.5带宽以上）


def test_high_elevation_uses_ring_band():
    hf = _hf2()
    for i in range(60):
        hf.tick(0.05, (0, 0), (100 + i, -500))          # 高仰角
    assert hf.band == "ring"


def test_band_switch_goes_through_front():
    hf = _hf2()
    for i in range(60):
        hf.tick(0.05, (0, 0), (400 + i, -20))           # 先水平带
    assert hf.band == "h"
    phases = set()
    for i in range(200):
        hf.tick(0.05, (0, 0), (100 + (i % 3), -500))    # 突然高仰角
        phases.add(hf.phase)
    assert hf.band == "ring"
    assert "exiting" in phases                          # 经过退出（回正）再换带


def test_no_h_band_configured_always_ring():
    from pet.head_follow import HeadFollow
    hf = HeadFollow(total_frames=60, entry_frames=12)
    for i in range(60):
        hf.tick(0.05, (0, 0), (400 + i, -10))
    assert hf.band == "ring"
```

- [ ] **Step 2: 运行确认失败** → FAIL（TypeError: h_total 等）

- [ ] **Step 3: 实现**

`pet/head_follow.py` 扩展（保持既有公共行为不变，全部旧测试必须原样通过）：
```python
# 构造参数追加：h_total=0, h_left=0, h_right=0, elev_band_deg=20.0, elev_hyst_deg=5.0
# self.band = "ring"；水平带可用 = h_right > h_left > 0
# 新静态方法：
@staticmethod
def elevation(head, mouse) -> float:
    dx = abs(mouse[0] - head[0])
    return math.degrees(math.atan2(head[1] - mouse[1], dx if dx else 1e-6))

# tick 中：每次进入 OFF 时根据 elevation 选带（带滞回：
#   band=="h" 时 |elev| > elev_band+hyst 才判给 ring；band=="ring" 时 |elev| < elev_band-hyst 才判给 h）；
# 处于 ENTERING/TRACKING 时若"应选带"≠当前带（按滞回判定）→ phase=EXITING（复用回正路径），
#   退出完成回到 OFF 后按新带重新入场。
# 水平带的 ENTERING：从 h 带"正面帧"= 0 号帧正放 int(entry_pos)（0..h_left），到 h_left 后 TRACKING；
#   TRACKING：t = 0.5 + max(-0.5, min(0.5, (mouse[0]-head[0]) / (8*self.deadzone)))
#   目标带内位置 pos = h_left + t*(h_right-h_left)；线性缓动（每 tick 步长 = track_speed/360*(h_right-h_left)*dt*2，
#   不环绕，abs(diff)<=step 时吸附）；返回帧号 int(pos)。
#   EXITING：先滑回 h_left，再 entry_pos 倒放回 0，到 0 → OFF。
# 鼠标静止超时 / 出触发半径：与 ring 带同规则（统一在 tick 顶部处理，两带共用）。
```
实现时把 ring 逻辑与 h 带逻辑拆成 `_tick_ring` / `_tick_h` 两个私有方法，tick 顶部做公共判定（moved/still/半径/带选择）。

`config.py` 追加：`ELEV_BAND_DEG = 20.0  # 仰角小于此值用水平转头带`。

- [ ] **Step 4: 运行确认通过** → `pytest tests/test_head_follow.py -v` 全部通过（旧 10 + 新 5）；全套 75 passed

- [ ] **Step 5: main.py 接线**

`HeadFollow(...)` 构造处追加：
```python
    gaze_h = lib.get("gaze_h")
    follow = HeadFollow(total_frames=ring.frames, entry_frames=ring.ring_entry,
                        deadzone=config.DEADZONE_PX, idle_timeout=config.IDLE_TIMEOUT_S,
                        engage_radius=config.ENGAGE_RADIUS_PX,
                        down_clamp_deg=config.DOWN_CLAMP_DEG, entry_fps=ring.fps,
                        h_total=gaze_h.frames if gaze_h and gaze_h.h_left else 0,
                        h_left=gaze_h.h_left or 0 if gaze_h else 0,
                        h_right=gaze_h.h_right or 0 if gaze_h else 0)
```
tick() 显示帧改为按带取素材：
```python
            if follow.phase != "off":
                clip_f = gaze_h if follow.band == "h" else ring
                place(clip_f)
                win.show_frame(clip_f.frame_path(frame))
                return
```

- [ ] **Step 6: 冒烟** → `python main.py` 启动 8 秒无输出；**Step 7: Commit** → `feat(pet): 头眼跟随双带模型（环形带+水平带）`

---

### Task 3: ClickArbiter 点击判定（纯逻辑）

**Files:**
- Create: `pet/click_arbiter.py`
- Test: `tests/test_click_arbiter.py`

- [ ] **Step 1: 写失败测试**

`tests/test_click_arbiter.py`：
```python
from pet.click_arbiter import ClickArbiter


def _collect(arb, seq):
    """seq: [(方法名, dt), ...]，返回触发的动作列表"""
    out = []
    for name, dt in seq:
        act = getattr(arb, name)() if name != "tick" else arb.tick(dt)
        if act:
            out.append(act)
    return out


def test_single_click_fires_pet_after_window():
    arb = ClickArbiter(double_window=0.25, cooldown=2.0)
    acts = _collect(arb, [("press", 0), ("release", 0)] + [("tick", 0.05)] * 6)
    assert acts == ["pet"]


def test_double_click_starts_drag_not_pet():
    arb = ClickArbiter(double_window=0.25, cooldown=2.0)
    acts = _collect(arb, [("press", 0), ("release", 0), ("tick", 0.1),
                          ("double", 0)])
    assert acts == ["drag_begin"]
    assert arb.dragging
    assert _collect(arb, [("release", 0)]) == ["drag_end"]
    assert not arb.dragging


def test_pet_cooldown():
    arb = ClickArbiter(double_window=0.25, cooldown=2.0)
    a1 = _collect(arb, [("press", 0), ("release", 0)] + [("tick", 0.05)] * 6)
    a2 = _collect(arb, [("press", 0), ("release", 0)] + [("tick", 0.05)] * 6)
    assert a1 == ["pet"] and a2 == []                    # 冷却中
    a3 = _collect(arb, [("tick", 0.5)] * 4 +             # 再等2秒
                       [("press", 0), ("release", 0)] + [("tick", 0.05)] * 6)
    assert a3 == ["pet"]


def test_click_during_drag_ignored():
    arb = ClickArbiter(double_window=0.25, cooldown=2.0)
    _collect(arb, [("press", 0), ("release", 0), ("double", 0)])
    assert _collect(arb, [("press", 0)]) == []           # 拖拽中press不生成新动作
```

- [ ] **Step 2: 运行确认失败** → ModuleNotFoundError

- [ ] **Step 3: 实现**

`pet/click_arbiter.py`：
```python
"""单击/双击/拖拽判定（纯逻辑，无 Qt）。
单击摸摸需延迟 double_window 确认没有第二击；双击(press,release,press)进入拖拽，
再次 release 结束拖拽。摸摸带冷却。时间由外部 tick(dt) 推进。"""


class ClickArbiter:
    def __init__(self, double_window: float = 0.25, cooldown: float = 2.0):
        self.double_window = double_window
        self.cooldown = cooldown
        self.dragging = False
        self._pending = None      # 单击待确认剩余时间
        self._cool = 0.0

    def press(self):
        return None

    def double(self):
        """Qt mouseDoubleClickEvent 到达：取消待定单击，进入拖拽"""
        self._pending = None
        if not self.dragging:
            self.dragging = True
            return "drag_begin"
        return None

    def release(self):
        if self.dragging:
            self.dragging = False
            return "drag_end"
        if self._pending is None and self._cool <= 0:
            self._pending = self.double_window
        return None

    def tick(self, dt: float):
        self._cool = max(self._cool - dt, 0.0)
        if self._pending is not None:
            self._pending -= dt
            if self._pending <= 0:
                self._pending = None
                self._cool = self.cooldown
                return "pet"
        return None
```

- [ ] **Step 4: 运行确认通过** → 4 passed；全套 79 passed
- [ ] **Step 5: Commit** → `feat(pet): 单击/双击/拖拽判定器`

---

### Task 4: window.py 接入点击/拖拽事件

**Files:**
- Modify: `pet/window.py`

Qt 薄壳，无单测（Task 9 手动验收）。

- [ ] **Step 1: 实现**

`PetWindow` 变更：
- 信号改为：`pet_clicked = Signal()`、`drag_began = Signal()`、`drag_moved = Signal(int, int)`（全局坐标增量）、`drag_ended = Signal()`
- 构造持有 `self.arbiter = ClickArbiter()`；`self._drag_last = None`
- `mousePressEvent`：仍先做 alpha 命中判定（透明区 return）；命中则 `self.arbiter.press()`，记录 `self._drag_last = ev.globalPosition()`
- `mouseDoubleClickEvent`：alpha 命中后 `act = self.arbiter.double()`；`act == "drag_begin"` → emit drag_began
- `mouseMoveEvent`：`self.arbiter.dragging` 时计算与 `_drag_last` 的整数增量 emit `drag_moved(dx, dy)` 并更新 `_drag_last`
- `mouseReleaseEvent`：`act = self.arbiter.release()`；`"drag_end"` → emit drag_ended
- 新方法 `tick_arbiter(dt)`：`act = self.arbiter.tick(dt)`；`"pet"` → emit pet_clicked（由 main 的主循环每帧调用，保证延迟判定走同一时钟）
- 新方法 `set_scale(scale)`：更新 self.scale 并清空 `self._cache`（尺寸档切换用）

- [ ] **Step 2: 冒烟** → `python -c "from pet.window import PetWindow; print('ok')"`；全套 pytest 不回归
- [ ] **Step 3: Commit** → `feat(pet): 窗口接入摸摸/拖拽事件与运行时缩放`

---

### Task 5: autostart.py 开机自启

**Files:**
- Create: `pet/autostart.py`
- Test: `tests/test_autostart.py`

- [ ] **Step 1: 写失败测试**

`tests/test_autostart.py`：
```python
from pet import autostart


class FakeReg:
    def __init__(self):
        self.values = {}

    def set(self, name, value):
        self.values[name] = value

    def get(self, name):
        return self.values.get(name)

    def delete(self, name):
        self.values.pop(name, None)


def test_enable_writes_command(tmp_path):
    reg = FakeReg()
    autostart.enable(reg, entry_script=tmp_path / "main.py")
    cmd = reg.get(autostart.APP_NAME)
    assert "pythonw" in cmd.lower() and "main.py" in cmd


def test_is_enabled_roundtrip(tmp_path):
    reg = FakeReg()
    assert not autostart.is_enabled(reg)
    autostart.enable(reg, entry_script=tmp_path / "main.py")
    assert autostart.is_enabled(reg)
    autostart.disable(reg)
    assert not autostart.is_enabled(reg)
```

- [ ] **Step 2: 运行确认失败** → ImportError

- [ ] **Step 3: 实现**

`pet/autostart.py`：
```python
"""开机自启：HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run。
注册表访问抽象为 reg 对象（set/get/delete），便于测试注入。"""
import sys
from pathlib import Path

APP_NAME = "MiMiDesktopPet"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class WinReg:
    """真实注册表实现（仅 Windows）"""

    def set(self, name, value):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    def get(self, name):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                return winreg.QueryValueEx(k, name)[0]
        except OSError:
            return None

    def delete(self, name):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, name)
        except OSError:
            pass


def enable(reg, entry_script) -> None:
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = pyw if pyw.exists() else Path(sys.executable)
    reg.set(APP_NAME, f'"{exe}" "{Path(entry_script).resolve()}"')


def disable(reg) -> None:
    reg.delete(APP_NAME)


def is_enabled(reg) -> bool:
    return reg.get(APP_NAME) is not None
```

- [ ] **Step 4: 运行确认通过** → 2 passed；全套 81 passed
- [ ] **Step 5: Commit** → `feat(pet): 开机自启模块`

---

### Task 6: config_store.py 配置持久化

**Files:**
- Create: `pet/config_store.py`
- Test: `tests/test_config_store.py`

- [ ] **Step 1: 写失败测试**

`tests/test_config_store.py`：
```python
from pet.config_store import ConfigStore


def test_defaults_when_missing(tmp_path):
    cs = ConfigStore(tmp_path / "config.json", defaults={"display_scale": 0.40})
    assert cs.get("display_scale") == 0.40


def test_set_persists(tmp_path):
    p = tmp_path / "config.json"
    cs = ConfigStore(p, defaults={"display_scale": 0.40})
    cs.set("display_scale", 0.55)
    cs2 = ConfigStore(p, defaults={"display_scale": 0.40})
    assert cs2.get("display_scale") == 0.55


def test_corrupt_file_falls_back(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{oops", "utf-8")
    cs = ConfigStore(p, defaults={"a": 1})
    assert cs.get("a") == 1
```

- [ ] **Step 2: 运行确认失败** → ImportError

- [ ] **Step 3: 实现**

`pet/config_store.py`：
```python
"""config.json 读写：缺失/损坏回退默认值；set 即时原子落盘。"""
import json
from pathlib import Path


class ConfigStore:
    def __init__(self, path, defaults: dict):
        self.path = Path(path)
        self.data = dict(defaults)
        try:
            self.data.update(json.loads(self.path.read_text("utf-8")))
        except (OSError, ValueError):
            pass

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)
```

- [ ] **Step 4: 运行确认通过** → 3 passed；全套 84 passed
- [ ] **Step 5: Commit** → `feat(pet): config.json 配置持久化`

---

### Task 7: tray 扩展与 main.py 总接线

**Files:**
- Modify: `pet/tray.py`, `main.py`

- [ ] **Step 1: tray.py 重写**

```python
"""系统托盘：暂停/大小/开机自启/退出。"""
from PySide6.QtGui import QAction, QActionGroup, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

SIZES = {"小": 0.30, "中": 0.40, "大": 0.55}


def make_tray(parent, icon_path, on_toggle_pause, on_set_scale,
              current_scale, on_toggle_autostart, autostart_on) -> QSystemTrayIcon:
    tray = QSystemTrayIcon(QIcon(str(icon_path)), parent)
    menu = QMenu(parent)
    pause = QAction("暂停", menu, checkable=True)
    pause.toggled.connect(on_toggle_pause)
    menu.addAction(pause)

    size_menu = menu.addMenu("大小")
    group = QActionGroup(size_menu)
    for label, s in SIZES.items():
        a = QAction(label, size_menu, checkable=True)
        a.setChecked(abs(s - current_scale) < 0.01)
        a.triggered.connect(lambda _, v=s: on_set_scale(v))
        group.addAction(a)
        size_menu.addAction(a)

    auto = QAction("开机自启", menu, checkable=True)
    auto.setChecked(autostart_on)
    auto.toggled.connect(on_toggle_autostart)
    menu.addAction(auto)

    menu.addSeparator()
    quit_ = QAction("退出", menu)
    quit_.triggered.connect(QApplication.instance().quit)
    menu.addAction(quit_)
    tray.setContextMenu(menu)
    tray.setToolTip("MiMi 桌面宠物")
    tray.show()
    return tray
```

- [ ] **Step 2: main.py 改造（关键差异，实施者按此整合）**

1. 启动时：`store = ConfigStore(ROOT / "config.json", defaults={"display_scale": config.DISPLAY_SCALE})`；`S = store.get("display_scale")`
2. 多屏原点：`ORIGIN = (geo.x(), geo.y())`；`place()` 的 move_to 坐标与 head 计算全部加 ORIGIN 偏移（Behavior 继续用 0..w 局部坐标）
3. 摸摸：`pet_react = lib.get("pet_react")`（可选素材）。`win.pet_clicked` → 若 pet_react 存在且当前 idle：`mode["pet_animator"] = Animator(pet_react)`；tick 中 pet_animator 非空时优先播放（place+show_frame 后 return），finished 后清空回 idle；素材不存在 → print 提示一次
4. 拖拽：`win.drag_began` → `mode["dragging"]=True`、`follow.reset()`；`win.drag_moved(dx,dy)` → `behavior.pos = (clamp(x+dx), clamp(y+dy))`（clamp 进 geo 可用区局部坐标）；`win.drag_ended` → `mode["dragging"]=False`。tick 中 dragging 时冻结当前帧（place+show 当前 idle 帧 0），跳过跟随
5. 每帧调用 `win.tick_arbiter(dt)`
6. 尺寸档：`on_set_scale(v)` → `store.set("display_scale", v)`；`win.set_scale(v)`；更新闭包里的 S 与 disp 相关量（把 S、disp 放进 dict 便于闭包内改）
7. 自启：`reg = autostart.WinReg()`；托盘回调 enable/disable；初始勾选 `autostart.is_enabled(reg)`
8. HeadFollow 构造含 Task 2 的双带参数

- [ ] **Step 3: 验证** → `pytest -q` 84 passed 不回归；`python main.py` 冒烟 8 秒
- [ ] **Step 4: Commit** → `feat: 二期总接线（拖拽/摸摸/尺寸档/自启/多屏原点）`

---

### Task 8: 摸摸素材提示词入指南（pet_react 后补路径）

**Files:**
- Modify: `docs/素材制作指南.md`

- [ ] **Step 1: 指南追加二期素材节**

在"第 1 步：4 段视频"之后追加：
```markdown
## 二期素材：pet_react（摸摸反应，可后补）

**视频（图生视频）** —— 首帧＝尾帧＝图 A，时长 3~4s：
    镜头完全固定不动，纯绿色背景保持不变。猫端正坐姿，被人轻抚头顶般眯起眼睛，
    头轻轻向上蹭两下，表情舒服享受，动作轻柔幅度小，最后回到端正坐姿，写实风格。

**处理命令**：
    python tools/process_clip.py raw/pet_react.mp4 --name pet_react --kind once --fps 24 --key ai --skip-head 2 --out assets

处理入库后程序自动启用单击摸摸反应，无需改代码；未入库时单击无反应（控制台提示）。
```

- [ ] **Step 2: Commit** → `docs: 二期 pet_react 素材提示词与接入说明`

---

### Task 9: 二期手动验收

- [ ] **Step 1: 自动化部分**：全套 pytest；启动 30 秒资源测量（内存 < 300MB、CPU < 5%）
- [ ] **Step 2: 用户验收清单**
1. 鼠标在猫平视高度左右移动 → 水平小幅转头（不再"看过头"）；移到高处 → 平滑换环形带（经回正过渡）
2. 双击按住拖动猫到任意位置，松手原地坐下；拖拽期间不播跟随
3. 单击猫（有 pet_react 素材时）播放蹭头；无素材时控制台提示；2 秒冷却
4. 托盘：大小三档切换立即生效且重启保留；开机自启勾选 → 注册表出现 MiMiDesktopPet 项（`reg query HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 验证），取消后消失
5. 一期回归：触发半径、回正、首帧无绿、尾巴完整、清晰度
- [ ] **Step 3: 修复问题各自成 commit，最后** `chore: 二期验收通过`

---

## 自审记录

1. **范围覆盖**：水平带 ✅ T1/T2；摸摸+拖拽 ✅ T3/T4/T7/T8；自启 ✅ T5/T7；配置持久化+尺寸档 ✅ T6/T7；多屏偏移 ✅ T7；验收 ✅ T9。已裁撤项未出现。
2. **占位符扫描**：无 TBD；main.py 改造以差异清单形式给出（实施者整合），关键代码均有。
3. **一致性**：Clip.h_left/h_right（T1）↔ HeadFollow h_left/h_right（T2）↔ main 接线（T2 Step5/T7）；ClickArbiter 动作字符串 "pet"/"drag_begin"/"drag_end"（T3）↔ window 信号（T4）↔ main 槽（T7）；ConfigStore 键 "display_scale"（T6/T7）。
