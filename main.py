"""MiMi 桌面宠物入口。真素材（assets/）优先，否则用占位素材（assets_dev/）。

坐标空间约定（统一用全局屏幕坐标喂 HeadFollow）：
- Behavior 保持主屏可用区的局部坐标 0..w/0..h（一期行为逻辑不动）；
- ORIGIN = 主屏可用区左上角全局坐标（多屏时非 (0,0)）；
- 窗口摆放 place() 与猫头坐标 = ORIGIN + 局部值；鼠标 = QCursor.pos() 原生全局值。
"""
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication

import config
from pet import autostart
from pet.animator import Animator
from pet.assets import load_library
from pet.config_store import ConfigStore
from pet.head_follow import HeadFollow
from pet.states import Behavior
from pet.tray import make_tray
from pet.window import PetWindow

# 冻结（PyInstaller）时 config.json / assets/ 放在 exe 同目录
ROOT = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent)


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
        sys.exit("ring_gaze 素材缺少入环段：处理时请传 --ring-entry <入环段帧数>")
    ring, idle = lib["ring_gaze"], lib["idle_sit"]
    pet_react = lib.get("pet_react")     # 可选素材：没有则单击仅控制台提示

    store = ConfigStore(ROOT / "config.json",
                        defaults={"display_scale": config.DISPLAY_SCALE})
    # 尺寸档运行时可切换：S/disp 放 dict 里，闭包内改动对 place/tick 立即可见
    ui = {"S": store.get("display_scale")}
    ui["disp"] = (round(idle.size[0] * ui["S"]), round(idle.size[1] * ui["S"]))

    geo = QGuiApplication.primaryScreen().availableGeometry()
    ORIGIN = (geo.x(), geo.y())          # 多屏时主屏可用区原点非 (0,0)
    # behavior.pet_size 固定为启动档尺寸：wander 关闭时只影响初始落点，可接受；
    # 拖拽夹紧一律用当前 ui["disp"]，不依赖它。
    behavior = Behavior(screen=(geo.width(), geo.height()), pet_size=ui["disp"],
                        wander=config.WANDER_ENABLED)
    gaze_h = lib.get("gaze_h")
    has_h = bool(config.H_BAND_ENABLED
                 and gaze_h and gaze_h.h_left and gaze_h.h_right)
    follow = HeadFollow(total_frames=ring.frames, entry_frames=ring.ring_entry,
                        deadzone=config.DEADZONE_PX, idle_timeout=config.IDLE_TIMEOUT_S,
                        entry_fps=ring.fps, down_clamp_deg=config.DOWN_CLAMP_DEG,
                        engage_radius=config.ENGAGE_RADIUS_PX,
                        h_total=gaze_h.frames if has_h else 0,
                        h_left=gaze_h.h_left if has_h else 0,
                        h_right=gaze_h.h_right if has_h else 0,
                        elev_band_deg=config.ELEV_BAND_DEG,
                        band_dwell_s=config.BAND_DWELL_S)
    win = PetWindow(ui["disp"], scale=ui["S"])

    def place(clip):
        """按脚底锚点摆放窗口（尺寸/锚点均按显示缩放，坐标加 ORIGIN）：切 clip 脚底不漂移。"""
        S, disp = ui["S"], ui["disp"]
        w, h = round(clip.size[0] * S), round(clip.size[1] * S)
        foot = (ORIGIN[0] + behavior.pos[0] + disp[0] / 2,
                ORIGIN[1] + behavior.pos[1] + disp[1])
        if (win.width(), win.height()) != (w, h):
            win.resize(w, h)
        win.move_to(foot[0] - clip.anchor[0] * S, foot[1] - clip.anchor[1] * S)

    state = {"paused": False, "animator": Animator(idle), "clip": "idle_sit",
             "pet_animator": None, "dragging": False, "pet_hint_shown": False}

    # ---------- 摸摸（单击） ----------

    def on_pet_clicked():
        if state["dragging"] or state["pet_animator"] is not None:
            return                       # 拖拽/播放中不重入
        if pet_react is None:
            if not state["pet_hint_shown"]:
                state["pet_hint_shown"] = True
                print("[pet] 摸摸反应素材未入库（见素材制作指南），单击暂无动画")
            return
        if behavior.state != "idle":
            return
        follow.reset()                   # 摸摸优先于跟随；pet_react 从正面姿势起播，回正即可
        state["pet_animator"] = Animator(pet_react)

    win.pet_clicked.connect(on_pet_clicked)

    # ---------- 拖拽（双击按住） ----------

    def on_drag_began():
        state["dragging"] = True
        follow.reset()

    def on_drag_moved(dx, dy):
        disp = ui["disp"]
        x = min(max(behavior.pos[0] + dx, 0), geo.width() - disp[0])
        y = min(max(behavior.pos[1] + dy, 0), geo.height() - disp[1])
        behavior.pos = (x, y)

    def on_drag_ended():
        state["dragging"] = False

    win.drag_began.connect(on_drag_began)
    win.drag_moved.connect(on_drag_moved)
    win.drag_ended.connect(on_drag_ended)

    place(idle)
    win.show()

    # ---------- 托盘 ----------

    def on_pause(checked):
        state["paused"] = checked

    def on_set_scale(v):
        old = ui["disp"]
        new = (round(idle.size[0] * v), round(idle.size[1] * v))
        # 保持脚底位置不变：pos 是窗口左上角，脚底 = pos + (w/2, h)
        x, y = behavior.pos
        x += (old[0] - new[0]) / 2
        y += old[1] - new[1]
        x = max(0.0, min(x, geo.width() - new[0]))
        y = max(0.0, min(y, geo.height() - new[1]))
        behavior.pos = (x, y)
        ui["S"], ui["disp"] = v, new
        store.set("display_scale", v)
        win.set_scale(v)                 # 清帧缓存，下一 tick 按新档重建

    reg = autostart.WinReg()

    def on_toggle_autostart(checked):
        # 注册表写失败时抛 OSError，由 tray 侧包装器回滚勾选状态
        if checked:
            autostart.enable(reg, ROOT / "main.py")
        else:
            autostart.disable(reg)

    tray = make_tray(win, ring.frame_path(0), on_pause, on_set_scale,  # noqa: F841
                     current_scale=ui["S"],
                     on_toggle_autostart=on_toggle_autostart,
                     autostart_on=autostart.is_enabled(reg))

    def tick():
        if state["paused"]:
            return
        dt = config.TICK_MS / 1000.0
        win.tick_arbiter(dt)             # 推进单击延迟判定（先于行为逻辑）

        if state["dragging"]:
            # 拖拽中：冻结待机首帧，跳过跟随与摸摸，但每 tick 仍摆放让窗口跟手
            place(idle)
            win.show_frame(idle.frame_path(0))
            return

        pa = state["pet_animator"]
        if pa is not None:               # 摸摸动画优先于跟随
            frame = pa.tick(dt)
            if pa.finished:
                state["pet_animator"] = None   # 落回下方 idle 分支
            else:
                place(pet_react)
                win.show_frame(pet_react.frame_path(frame))
                return

        behavior.tick(dt)

        if behavior.state == "idle" and state["pet_animator"] is None:
            mouse = QCursor.pos()        # 全局坐标；head 同为全局（ORIGIN+局部）
            disp = ui["disp"]
            head = (ORIGIN[0] + behavior.pos[0] + disp[0] / 2,
                    ORIGIN[1] + behavior.pos[1] + disp[1] * config.HEAD_ANCHOR_RATIO)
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
