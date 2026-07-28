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
    S = config.DISPLAY_SCALE
    disp = (round(idle.size[0] * S), round(idle.size[1] * S))  # 屏幕上的实际显示尺寸

    geo = QGuiApplication.primaryScreen().availableGeometry()
    behavior = Behavior(screen=(geo.width(), geo.height()), pet_size=disp,
                        wander=config.WANDER_ENABLED)
    gaze_h = lib.get("gaze_h")
    has_h = bool(gaze_h and gaze_h.h_left and gaze_h.h_right)
    follow = HeadFollow(total_frames=ring.frames, entry_frames=ring.ring_entry,
                        deadzone=config.DEADZONE_PX, idle_timeout=config.IDLE_TIMEOUT_S,
                        entry_fps=ring.fps, down_clamp_deg=config.DOWN_CLAMP_DEG,
                        engage_radius=config.ENGAGE_RADIUS_PX,
                        h_total=gaze_h.frames if has_h else 0,
                        h_left=gaze_h.h_left if has_h else 0,
                        h_right=gaze_h.h_right if has_h else 0,
                        elev_band_deg=config.ELEV_BAND_DEG)
    win = PetWindow(disp, scale=S)

    def place(clip):
        """按脚底锚点摆放窗口（尺寸/锚点均按显示缩放）：切换 clip 时脚底不漂移。"""
        w, h = round(clip.size[0] * S), round(clip.size[1] * S)
        foot = (behavior.pos[0] + disp[0] / 2, behavior.pos[1] + disp[1])
        if (win.width(), win.height()) != (w, h):
            win.resize(w, h)
        win.move_to(foot[0] - clip.anchor[0] * S, foot[1] - clip.anchor[1] * S)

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
            head = (behavior.pos[0] + disp[0] / 2,
                    behavior.pos[1] + disp[1] * config.HEAD_ANCHOR_RATIO)
            frame = follow.tick(dt, head, (mouse.x(), mouse.y()))
            if follow.phase != "off":
                clip_f = gaze_h if follow.band == "h" else ring
                place(clip_f)
                win.show_frame(clip_f.frame_path(frame))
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
