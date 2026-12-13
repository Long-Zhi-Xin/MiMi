"""PetWindow 合成与命中判定（offscreen 平台，不需要真实屏幕）"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")     # 必须在创建 QGuiApplication 之前

from PySide6.QtCore import QPoint, Qt                       # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication                 # noqa: E402

import pet.window as window_mod                             # noqa: E402
from pet.window import HIT_ALPHA, PetWindow                 # noqa: E402

SIZE = (40, 60)            # 逻辑尺寸；scale=1、DPR=1 时等于帧的物理像素
HOLE = (0, 0, 20, 30)      # “挖空帧”左上角透明的矩形


@pytest.fixture(scope="module")
def app():
    # 必须是 QApplication：只有 QGuiApplication 时创建 QWidget 会直接 qFatal
    return QGuiApplication.instance() or QApplication(["pytest"])


def write_frame(path, rgb, hole=None) -> str:
    """纯色不透明帧；hole=(x0, y0, x1, y1) 区域挖空"""
    img = QImage(SIZE[0], SIZE[1], QImage.Format.Format_ARGB32)
    img.fill(QColor(*rgb))
    if hole is not None:
        p = QPainter(img)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        p.fillRect(*hole, Qt.GlobalColor.transparent)
        p.end()
    img.save(str(path))
    return str(path)


def render(win) -> QImage:
    """走 paintEvent 把窗口画到图上"""
    img = QImage(win.width(), win.height(), QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    win.render(img)
    return img


def rgba(img, x, y):
    c = img.pixelColor(x, y)
    return (c.red(), c.green(), c.blue(), c.alpha())


def close(actual, expected, tol=2):
    """逐通道比较（8 位量化的舍入差 ≤2）"""
    return all(abs(a - e) <= tol for a, e in zip(actual, expected))


@pytest.fixture
def frames(tmp_path):
    return {"red": write_frame(tmp_path / "red.png", (255, 0, 0)),
            "blue": write_frame(tmp_path / "blue.png", (0, 0, 255)),
            "green": write_frame(tmp_path / "green.png", (0, 255, 0), hole=HOLE)}


@pytest.fixture
def win(app, frames):
    w = PetWindow(SIZE, scale=1.0, fade_s=0.0, click_through=False)
    w.frames = {name: w.pixmap(path) for name, path in frames.items()}
    return w


def test_single_frame_is_drawn_opaque(win):
    win.show_frame(win.frames["red"], "a")
    assert rgba(render(win), 10, 30) == (255, 0, 0, 255)


def test_blend_is_exact_weighted_sum(win):
    """两层各 0.5：颜色取正中，alpha 必须仍是 1（逐层 setOpacity 叠画会得到偏蓝 + alpha 0.75）"""
    win.show_blend([(win.frames["red"], 0.5), (win.frames["blue"], 0.5)])
    r, g, b, a = rgba(render(win), 10, 30)
    assert (r, g, b) in ((127, 0, 127), (128, 0, 128)) and a >= 253


def test_blend_of_three_layers(win):
    win.show_blend([(win.frames["red"], 0.25), (win.frames["green"], 0.375),
                    (win.frames["blue"], 0.375)])
    assert close(rgba(render(win), 30, 40), (64, 96, 96, 255))      # 三层都覆盖
    assert close(rgba(render(win), 10, 10), (102, 0, 153, 158))     # 绿帧挖空处：只剩红 0.25 + 蓝 0.375


def test_blend_fades_the_part_only_one_layer_covers(win):
    win.show_blend([(win.frames["red"], 0.5), (win.frames["green"], 0.5)])
    assert close(rgba(render(win), 10, 10), (255, 0, 0, 128))       # 挖空处只剩红帧的一半
    assert close(rgba(render(win), 30, 10), (128, 128, 0, 255))


def test_same_source_does_not_restart_fade(app, frames):
    w = PetWindow(SIZE, fade_s=0.2, click_through=False)
    pm = {name: w.pixmap(path) for name, path in frames.items()}
    w.show_frame(pm["red"], "idle")
    w.show_blend([(pm["red"], 0.5), (pm["blue"], 0.5)])        # idle → gaze：开始淡化
    w.advance(0.1)                                             # 走到一半
    w.show_blend([(pm["red"], 0.25), (pm["blue"], 0.75)])      # 同一来源内继续动，不重新淡化
    w.advance(0.05)                                            # 新画面占比 0.75
    r, _, b, a = rgba(render(w), 10, 30)
    assert close((r, b, a), (112, 143, 255), tol=3)


def test_cross_fade_goes_from_old_to_new(app, frames):
    w = PetWindow(SIZE, fade_s=0.2, click_through=False)
    pm = {name: w.pixmap(path) for name, path in frames.items()}
    w.show_frame(pm["red"], "idle")
    w.show_frame(pm["blue"], "pet")
    assert rgba(render(w), 10, 30) == (255, 0, 0, 255)         # 起点：仍是旧画面
    w.advance(0.1)
    assert close(rgba(render(w), 10, 30), (128, 0, 128, 255))  # 正中：红蓝各半，不透明
    w.advance(0.2)
    assert rgba(render(w), 10, 30) == (0, 0, 255, 255)
    assert w._prev is None


def test_switching_mid_fade_keeps_what_was_on_screen(app, frames):
    w = PetWindow(SIZE, fade_s=0.2, click_through=False)
    pm = {name: w.pixmap(path) for name, path in frames.items()}
    w.show_frame(pm["red"], "idle")
    w.show_frame(pm["blue"], "pet")
    w.advance(0.1)
    w.show_frame(pm["green"], "gaze")                           # 淡化中途再切一次
    assert close(rgba(render(w), 30, 40), (128, 0, 128, 255), tol=3)   # 画面不变：红蓝各半


def count_updates(w):
    """只数 Python 这边发起的重绘请求（render() 直接走 paintEvent，不经过 update）。"""
    calls = []
    w.update = lambda: calls.append(1)
    return calls


def test_unchanged_picture_is_not_repainted(app, frames):
    """屏上内容不会变就不重绘：待机动画 12fps、主循环 60tick/s，不拦的话五帧里有四帧是白画的"""
    w = PetWindow(SIZE, fade_s=0.0, click_through=False)         # 不淡化：只看“内容变没变”这一条
    calls = count_updates(w)
    w.show_frame(w.pixmap(frames["red"]), "idle")
    w.show_frame(w.pixmap(frames["red"]), "idle")                # 同一帧：不重绘
    assert len(calls) == 1
    w.show_frame(w.pixmap(frames["blue"]), "idle")               # 换帧：重绘
    assert len(calls) == 2
    w.set_breath(0.99)
    w.show_frame(w.pixmap(frames["blue"]), "idle")               # 呼吸变了：重绘
    assert len(calls) == 3
    blend = [(w.pixmap(frames["red"]), 0.5), (w.pixmap(frames["blue"]), 0.5)]
    w.show_blend(blend, "gaze")
    w.show_blend(list(blend), "gaze")                            # 同一批帧、同样的权重：不重绘
    assert len(calls) == 4
    w.show_blend([(w.pixmap(frames["red"]), 0.6), (w.pixmap(frames["blue"]), 0.4)], "gaze")   # 权重变了
    assert len(calls) == 5


def test_fade_end_repaints_to_drop_the_last_of_old_picture(app, frames):
    """淡化走完的那一 tick 要再画一次：上一次画的里面还留着一点旧画面，不重绘就会一直停在屏上"""
    w = PetWindow(SIZE, fade_s=0.2, click_through=False)
    calls = count_updates(w)
    w.show_frame(w.pixmap(frames["red"]), "idle")
    w.show_frame(w.pixmap(frames["blue"]), "pet")
    assert rgba(render(w), 10, 30) == (255, 0, 0, 255)           # 淡化刚起步：屏上还是旧画面
    w.advance(0.2)                                               # 淡化走完，这一 tick 没有新帧
    w.show_frame(w.pixmap(frames["blue"]), "pet")                # 和上次是同一帧，但屏上还是旧画面
    assert len(calls) == 3
    assert rgba(render(w), 10, 30) == (0, 0, 255, 255)
    w.show_frame(w.pixmap(frames["blue"]), "pet")
    assert len(calls) == 3


def test_fade_skips_ahead_when_new_picture_turns_away(app, frames):
    """新画面转开时淡化提前走完：待机 → 跟随的头一上来就在转，只按时间淡化会是两个头叠着"""
    w = PetWindow(SIZE, fade_s=0.2, fade_move=10.0, click_through=False)
    pm = {name: w.pixmap(path) for name, path in frames.items()}
    w.show_frame(pm["red"], "idle")
    w.show_blend([(pm["blue"], 1.0)], "gaze")                  # 刚切换：头还没转，画面不变
    assert rgba(render(w), 10, 30) == (255, 0, 0, 255)
    w.show_blend([(pm["blue"], 1.0)], "gaze", moved=5.0)       # 转开一半：时钟没走也走到一半
    assert close(rgba(render(w), 10, 30), (128, 0, 128, 255))
    w.show_blend([(pm["blue"], 1.0)], "gaze", moved=10.0)      # 转够幅度：旧画面全部让出
    assert rgba(render(w), 10, 30) == (0, 0, 255, 255) and w._prev is None
    w.show_blend([(pm["blue"], 1.0)], "gaze", moved=0.0)       # 头又转回来：旧画面不再冒出来
    assert rgba(render(w), 10, 30) == (0, 0, 255, 255)


def test_fade_still_follows_time_when_picture_barely_moves(app, frames):
    """头几乎不转（幅度进度落后于时间）：仍按 fade_s 淡完"""
    w = PetWindow(SIZE, fade_s=0.2, fade_move=10.0, click_through=False)
    pm = {name: w.pixmap(path) for name, path in frames.items()}
    w.show_frame(pm["red"], "idle")
    w.show_blend([(pm["blue"], 1.0)], "gaze", moved=1.0)       # 幅度进度只有 0.1
    assert close(rgba(render(w), 10, 30), (230, 0, 25, 255), tol=3)
    w.advance(0.15)                                            # 时间进度 0.75 领先
    assert close(rgba(render(w), 10, 30), (64, 0, 191, 255), tol=3)


def test_breath_scales_from_feet(win):
    win.set_breath(0.9)
    win.show_frame(win.frames["red"])
    img = render(win)
    assert rgba(img, 10, 5) == (0, 0, 0, 0)                     # 头顶缩上去
    assert rgba(img, 10, SIZE[1] - 1) == (255, 0, 0, 255)       # 脚底不动
    win.set_breath(1.0)


def test_hit_follows_frame_alpha(win):
    win.show_frame(win.frames["green"])
    assert win._alpha_at(QPoint(10, 10)) == 0.0                 # 挖空处不算命中
    assert win._alpha_at(QPoint(30, 10)) == 1.0
    assert win._alpha_at(QPoint(SIZE[0] + 5, 10)) == 0.0        # 窗外


def test_passthrough_follows_cursor_and_press(app, frames, monkeypatch):
    cursor = QPoint(10, 10)
    monkeypatch.setattr(window_mod, "QCursor", type("Cursor", (), {"pos": staticmethod(lambda: cursor)}))
    seen = []                                                  # 只记状态变化
    w = PetWindow(SIZE, click_through=True)
    w.set_input_transparent = lambda want: (None if seen and seen[-1] == want else seen.append(want))
    w.show_frame(w.pixmap(frames["green"]))
    w.move(0, 0)
    w.refresh_passthrough()                                     # 光标在挖空处：穿透
    assert seen == [True]
    cursor = QPoint(30, 10)
    w.refresh_passthrough()                                     # 光标移到猫身上：可交互
    assert seen == [True, False]
    w._pressed = True
    cursor = QPoint(10, 10)
    w.refresh_passthrough()                                     # 按住期间即使移出也不穿透
    assert seen == [True, False]
    w._pressed = False
    w.refresh_passthrough(allow=False)                          # 行走等场景强制不穿透
    assert seen == [True, False, True]
    w.refresh_passthrough()
    assert seen == [True, False, True]


class FakeUser32:
    """记录式的 user32：只认 GetWindowLongW / SetWindowLongW，存一份扩展样式。"""

    def __init__(self, style):
        self.style = style
        self.calls = []

    def GetWindowLongW(self, hwnd, index):
        return self.style

    def SetWindowLongW(self, hwnd, index, value):
        self.calls.append((hwnd, index, value))
        self.style = value
        return self.style


def test_click_through_only_touches_the_transparent_bit(monkeypatch):
    """只翻 WS_EX_TRANSPARENT，分层（WS_EX_LAYERED）和置顶（WS_EX_TOPMOST）原样保留：
    走 QWindow.setFlag 的话 Qt 会把这两位抹掉再补回去，透明窗口在间隙里闪一帧黑底"""
    monkeypatch.setattr(window_mod.sys, "platform", "win32")
    fake = FakeUser32(0x80088)                 # WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TOPMOST
    monkeypatch.setattr(window_mod, "_user32", fake)
    assert window_mod.set_click_through(4321, True)
    assert fake.style == 0x800A8 and fake.calls == [(4321, window_mod.GWL_EXSTYLE, 0x800A8)]
    assert window_mod.set_click_through(4321, False)
    assert fake.style == 0x80088


def test_click_through_is_unavailable_off_windows(monkeypatch):
    monkeypatch.setattr(window_mod.sys, "platform", "darwin")
    assert not window_mod.set_click_through(4321, True)


def test_input_transparent_is_edge_triggered(app, frames, monkeypatch):
    handle = type("Handle", (), {"winId": lambda self: 4321,
                                 "setFlag": lambda self, flag, on: self.calls.append(on)})()
    handle.calls = []
    native = []
    monkeypatch.setattr(window_mod, "set_click_through", lambda hwnd, on: native.append((hwnd, on)) or True)
    w = PetWindow(SIZE, click_through=True)
    w.windowHandle = lambda: handle
    w.set_input_transparent(True)
    w.set_input_transparent(True)                               # 状态不变：不重复设置
    w.set_input_transparent(False)
    assert native == [(4321, True), (4321, False)] and w._through is False
    assert handle.calls == []                                   # 原生样式改得动：不碰 Qt 的窗口标志


def test_input_transparent_falls_back_to_qt_flag_without_native_support(app, frames, monkeypatch):
    """非 Windows：退回 Qt 的 WindowTransparentForInput"""
    flags = []
    handle = type("Handle", (), {"winId": lambda self: 4321,
                                 "setFlag": lambda self, flag, on: flags.append((flag, on))})()
    monkeypatch.setattr(window_mod, "set_click_through", lambda hwnd, on: False)
    w = PetWindow(SIZE, click_through=True)
    w.windowHandle = lambda: handle
    w.set_input_transparent(True)
    w.set_input_transparent(True)                               # 状态不变：不重复设置
    w.set_input_transparent(False)
    transparent = Qt.WindowType.WindowTransparentForInput
    assert flags == [(transparent, True), (transparent, False)] and w._through is False


def test_set_scale_rebuilds_frames_and_clears_fade(app, frames):
    w = PetWindow(SIZE, scale=1.0, fade_s=0.2, click_through=False)
    w.show_frame(w.pixmap(frames["red"]), "idle")
    w.show_frame(w.pixmap(frames["blue"]), "pet")
    w.set_scale(2.0)
    assert w._prev is None and w._layers == [] and w._cache == {}
    assert w.pixmap(frames["red"]).size().height() == SIZE[1] * 2


def test_hidpi_hit_test_maps_logical_to_physical(tmp_path):
    """DPR=2：命中判定要把逻辑坐标换成帧的物理像素坐标（子进程：DPR 在应用启动时定死）"""
    frame = write_frame(tmp_path / "f.png", (255, 0, 0), hole=(20, 0, 40, 60))   # 逻辑坐标：右半透明
    script = f"""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QPoint
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication
from pet.window import PetWindow
QApplication(["t"])
w = PetWindow({SIZE}, scale=1.0, click_through=False)
assert w.devicePixelRatioF() == 2.0, w.devicePixelRatioF()
w.show_frame(w.pixmap(r"{frame}"))
print(w._alpha_at(QPoint(10, 10)), w._alpha_at(QPoint(30, 10)), w.pixmap(r"{frame}").size().width())
"""
    env = {**os.environ, "QT_SCALE_FACTOR": "2", "QT_QPA_PLATFORM": "offscreen"}
    out = subprocess.run([sys.executable, "-c", script], cwd=Path(window_mod.__file__).parents[1],
                         env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["1.0", "0.0", "80"]     # 左半命中、右半（透明）不命中、帧宽 80px


def test_frame_cache_is_bounded_and_evicts_least_recently_used(app, tmp_path, monkeypatch):
    monkeypatch.setattr(window_mod, "CACHE_MAX", 3)
    w = PetWindow(SIZE, click_through=False)
    files = [write_frame(tmp_path / f"f{i}.png", (10 + i * 10, 0, 0)) for i in range(5)]
    for path in files:
        w.pixmap(path)
    assert len(w._cache) == 3 and str(files[0]) not in w._cache      # 最久没用的先丢
    w.pixmap(files[3])                                                # 再用一次：算最近使用
    w.pixmap(files[0])                                                # 超限：这回丢 f2
    assert str(files[2]) not in w._cache and str(files[3]) in w._cache
    assert len(w._cache) == 3


def test_cache_room_closes_exactly_when_full(app, tmp_path, monkeypatch):
    monkeypatch.setattr(window_mod, "CACHE_MAX", 2)
    w = PetWindow(SIZE, click_through=False)
    assert w.has_cache_room()
    for i in range(2):
        w.pixmap(write_frame(tmp_path / f"f{i}.png", (10, 0, 0)))
        if i == 0:
            assert w.has_cache_room()                   # 还差一帧才满
    assert not w.has_cache_room()                       # 再装就得挤掉已有的帧：预热该停了


def test_hit_alpha_threshold_is_low_but_nonzero():
    assert 0 < HIT_ALPHA < 0.25
