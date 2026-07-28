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
    missing = {"ring_gaze", "idle_sit", "walk_left", "walk_right"} - lib.keys()
    if missing:
        sys.exit(f"素材缺少剪辑 {sorted(missing)}，请用 tools/process_clip.py 补齐")
    if not (lib["ring_gaze"].frames > lib["ring_gaze"].ring_entry > 0):
        sys.exit("ring_gaze 素材缺少有效入环段：处理时请传 --ring-entry <入环段帧数>")
    ring, idle = lib["ring_gaze"], lib["idle_sit"]

    geo = QGuiApplication.primaryScreen().availableGeometry()
    behavior = Behavior(screen=(geo.width(), geo.height()), pet_size=idle.size)
    follow = HeadFollow(total_frames=ring.frames, entry_frames=ring.ring_entry,
                        deadzone=config.DEADZONE_PX, idle_timeout=config.IDLE_TIMEOUT_S,
                        entry_fps=ring.fps)
    win = PetWindow(idle.size)

    def place(clip):
        """按脚底锚点摆放窗口：不同 clip 尺寸切换时脚底位置不漂移。"""
        foot = (behavior.pos[0] + idle.size[0] / 2, behavior.pos[1] + idle.size[1])
        if (win.width(), win.height()) != clip.size:
            win.resize(*clip.size)
        win.move_to(foot[0] - clip.anchor[0], foot[1] - clip.anchor[1])

    win.clicked.connect(lambda: print("[pet] 被点了一下（二期接摸摸反应）"))
    place(idle)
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

        if behavior.state == "idle":
            mouse = QCursor.pos()
            head = (behavior.pos[0] + idle.size[0] / 2,
                    behavior.pos[1] + idle.size[1] * config.HEAD_ANCHOR_RATIO)
            frame = follow.tick(dt, head, (mouse.x(), mouse.y()))
            if follow.phase != "off":
                place(ring)
                win.show_frame(ring.frame_path(frame))
                return
        else:
            follow.reset()

        if state["clip"] != behavior.current_clip:
            state["clip"] = behavior.current_clip
            state["animator"] = Animator(lib[behavior.current_clip])
        place(lib[state["clip"]])
        win.show_frame(lib[state["clip"]].frame_path(state["animator"].tick(dt)))

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(config.TICK_MS)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
