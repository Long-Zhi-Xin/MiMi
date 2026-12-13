"""MiMi 桌面宠物入口。真素材（assets/）优先，否则用占位素材（assets_dev/）。

头眼跟随有两套，按素材库自动选择：
- 姿态网格（manifest 有 "gaze" 段）：pet.gaze.PoseGrid + GazeTracker。连续的 (yaw, pitch)
  在「水平角 × 俯仰角」网格里插值出真实转头帧，响应快慢由弹簧决定，没有固定入环段；
- 环形帧带（旧素材）：pet.head_follow.HeadFollow，作为回退保留。

坐标空间约定（统一用全局屏幕坐标喂跟随逻辑）：
- Behavior 保持主屏可用区的局部坐标 0..w/0..h（一期行为逻辑不动）；
- ORIGIN = 主屏可用区左上角全局坐标（多屏时非 (0,0)）；
- 窗口摆放 place() 与猫头坐标 = ORIGIN + 局部值；鼠标 = QCursor.pos() 原生全局值。
"""
import math
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QTimer
from PySide6.QtGui import QCursor, QGuiApplication, QImageReader
from PySide6.QtWidgets import QApplication

import config
from pet import autostart
from pet.animator import Animator
from pet.assets import load_gaze, load_library, load_manifest
from pet.config_store import ConfigStore
from pet.gaze import GazeTracker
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


def readable(ext: str) -> bool:
    """当前 Qt 能否解码这种序列帧格式（WebP 依赖 PySide6 自带的图片插件）。"""
    return any(bytes(fmt).decode() == ext for fmt in QImageReader.supportedImageFormats())


def create(tray: bool = True):
    """建好窗口、行为与跟随逻辑并连好信号。事件循环由 main() 起——这里不起，
    自动化冒烟测试可以自己逐帧调返回的 tick。"""
    assets_root = pick_assets_root()
    data = load_manifest(assets_root)
    lib = load_library(assets_root, data)
    gaze = load_gaze(assets_root, data)
    idle = lib.get("idle_v2") or lib.get("idle_sit")        # 与基准图同源的待机优先
    pet_react = lib.get("pet_react_v2") or lib.get("pet_react")
    clip_of = {**lib, "idle_sit": idle}                     # 待机固定用上面选中的那一段
    if idle is None:
        sys.exit("素材缺少 idle_sit 剪辑，请用 tools/process_clip.py 补齐")
    missing = {"walk_left", "walk_right"} - lib.keys()
    if missing:
        sys.exit(f"素材缺少剪辑 {sorted(missing)}，请用 tools/process_clip.py 补齐")
    ring = None
    if gaze is not None and not readable(gaze.ext):
        sys.exit(f"当前 Qt 读不了 .{gaze.ext} 姿态网格素材：缺少对应的图片插件")
    if gaze is None:
        ring = lib.get("ring_gaze")
        if ring is None or not (ring.frames > ring.ring_entry > 0):
            sys.exit("ring_gaze 素材缺失或缺少入环段：处理时请传 --ring-entry <入环段帧数>")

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

    if gaze is not None:
        # 距离和触发半径都按屏幕尺寸算：宠物在屏幕底部，光标的活动范围就是整块屏幕
        follow = GazeTracker(gaze.grid.yaws, gaze.grid.pitches,
                             distance=config.GAZE_DISTANCE_RATIO * geo.height(),
                             engage_radius=config.GAZE_ENGAGE_RATIO * math.hypot(geo.width(), geo.height()),
                             idle_timeout=config.STILL_HOLD_S,
                             omega=config.GAZE_OMEGA, rest_omega=config.GAZE_REST_OMEGA,
                             noise_amp=config.GAZE_NOISE_DEG)
    else:
        gaze_h = lib.get("gaze_h")
        has_h = bool(config.H_BAND_ENABLED and gaze_h and gaze_h.h_left and gaze_h.h_right)
        follow = HeadFollow(total_frames=ring.frames, entry_frames=ring.ring_entry,
                            deadzone=config.DEADZONE_PX, idle_timeout=config.IDLE_TIMEOUT_S,
                            entry_fps=ring.fps, down_clamp_deg=config.DOWN_CLAMP_DEG,
                            engage_radius=config.ENGAGE_RADIUS_PX,
                            h_total=gaze_h.frames if has_h else 0,
                            h_left=gaze_h.h_left if has_h else 0,
                            h_right=gaze_h.h_right if has_h else 0,
                            elev_band_deg=config.ELEV_BAND_DEG,
                            band_dwell_s=config.BAND_DWELL_S)
    win = PetWindow(ui["disp"], scale=ui["S"], fade_s=config.FADE_S, fade_move=config.FADE_MOVE_DEG,
                    click_through=config.CLICK_THROUGH)
    warm = iter(gaze.paths() if gaze else ())               # 网格帧分批预热

    def place(clip):
        """按脚底锚点摆放窗口（尺寸/锚点均按显示缩放，坐标加 ORIGIN）：切 clip 脚底不漂移。"""
        S, disp = ui["S"], ui["disp"]
        w, h = round(clip.size[0] * S), round(clip.size[1] * S)
        foot = (ORIGIN[0] + behavior.pos[0] + disp[0] / 2,
                ORIGIN[1] + behavior.pos[1] + disp[1])
        if (win.width(), win.height()) != (w, h):
            win.resize(w, h)
        win.move_to(foot[0] - clip.anchor[0] * S, foot[1] - clip.anchor[1] * S)

    def head_point():
        """猫头中心的屏幕坐标：姿态网格用素材标注的头心；环形帧带沿用窗口高度比例。"""
        disp = ui["disp"]
        x, y = ORIGIN[0] + behavior.pos[0], ORIGIN[1] + behavior.pos[1]
        if gaze is not None:
            return (x + gaze.head[0] * ui["S"], y + gaze.head[1] * ui["S"])
        return (x + disp[0] / 2, y + disp[1] * config.HEAD_ANCHOR_RATIO)

    state = {"paused": False, "animator": Animator(idle), "clip": "idle_sit",
             "pet_animator": None, "dragging": False, "pet_hint_shown": False, "breath_t": 0.0,
             "pending": None}            # 摸摸 / 拖拽已经开始但头还偏着：等它转回正面再切素材，见 face_front_then

    def face_front_then(action: str) -> bool:
        """摸摸 / 拖拽用的素材首帧都是正面姿势，而跟随的头可能正偏着：直接切过去，交叉淡化的是
        “偏着的头”和“正面的头”，两个头叠在一起（实测连着 8 帧）。所以头还偏着时先把它转回正面
        （用的是真实转头帧），到位再执行动作。返回 True 表示现在就能开始（本来就正着，或没有姿态网格）。"""
        if gaze is None:
            follow.reset()               # 环形帧带：没有能单独转回正面的帧，照旧直接切
            return True
        if follow.phase == "off":
            return True
        state["pending"] = action
        return False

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
        win.set_breath(1.0)              # 摸摸优先于跟随；pet_react 首尾都是基准姿势
        if face_front_then("pet"):
            state["pet_animator"] = Animator(pet_react)

    win.pet_clicked.connect(on_pet_clicked)

    # ---------- 拖拽（双击按住） ----------

    def on_drag_began():
        state["dragging"] = True
        win.set_breath(1.0)
        face_front_then("drag")          # 头偏着的话先转回正面，这期间窗口照常跟手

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

    if tray:
        reg = autostart.WinReg()

        def on_toggle_autostart(checked):
            # 注册表写失败时抛 OSError，由 tray 侧包装器回滚勾选状态
            if checked:
                autostart.enable(reg, ROOT / "main.py")
            else:
                autostart.disable(reg)

        make_tray(win, idle.frame_path(0), lambda checked: state.__setitem__("paused", checked),
                  on_set_scale, current_scale=ui["S"],
                  on_toggle_autostart=on_toggle_autostart, autostart_on=autostart.is_enabled(reg))

    # ---------- 主循环 ----------

    def show_gaze(pose):
        """显示一个跟随姿势：帧取自姿态网格。"""
        place(gaze.clip)
        # moved = 姿势离网格中心多远：跟随总是从中心结点起步，它就是新画面相对切换那一刻转开的幅度
        win.show_blend([(win.pixmap(gaze.frame_path(l.clip, l.frame)), l.weight)
                        for l in gaze.grid.resolve(*pose)], moved=math.hypot(*pose))

    def track(dt):
        """头眼跟随：显示了一帧跟随画面返回 True，否则 False（调用方播待机 / 行走）。"""
        mouse = QCursor.pos()            # 全局坐标；head 同为全局（ORIGIN+局部）
        head = head_point()
        if gaze is None:                 # 环形帧带回退
            frame = follow.tick(dt, head, (mouse.x(), mouse.y()))
            if follow.phase == "off":
                return False
            clip = lib["gaze_h"] if (follow.band == "h" and "gaze_h" in lib) else ring
            place(clip)
            win.show_frame(clip.frame_path(frame), clip.name)
            return True
        pose = follow.tick(dt, head, (mouse.x(), mouse.y()))
        if pose is None:
            return False
        state["breath_t"] += dt          # 网格姿势是静帧：加一点呼吸缩放，别让它像定格
        win.set_breath(1.0 + config.BREATH_AMP
                       * math.sin(2 * math.pi * config.BREATH_HZ * state["breath_t"]))
        show_gaze(pose)
        return True

    def show_current_clip(dt):
        if state["clip"] != behavior.current_clip:
            state["clip"] = behavior.current_clip
            state["animator"] = Animator(clip_of[state["clip"]])
        clip = clip_of[state["clip"]]
        place(clip)
        win.show_frame(clip.frame_path(state["animator"].tick(dt)), clip.name)

    def tick():
        if state["paused"]:
            return
        dt = config.TICK_MS / 1000.0
        win.advance(dt)                  # 交叉淡化时钟
        win.tick_arbiter(dt)             # 推进单击延迟判定（先于行为逻辑）
        deadline = time.perf_counter() + config.PRELOAD_BUDGET_MS / 1000.0   # 预热别把这一帧的预算吃光
        for _ in range(config.PRELOAD_PER_TICK):
            if not win.has_cache_room():            # 缓存装满就停：再预热只会把最常用的帧挤出去
                break
            path = next(warm, None)
            if path is None:
                break
            win.pixmap(path)
            if time.perf_counter() > deadline:      # 至少解一帧；超了预算的留给下一个 tick
                break

        if state["pending"] is not None:
            # 摸摸 / 拖拽已经开始，头还在转回正面：这一帧只画它（窗口照常跟手，摆放都在 show_gaze 里）
            pose = follow.come_back(dt)
            if pose is not None:
                show_gaze(pose)
                win.refresh_passthrough()
                return
            action, state["pending"] = state["pending"], None      # 到位：下面照常切到摸摸 / 拖拽的素材
            if action == "pet":
                state["pet_animator"] = Animator(pet_react)

        if state["dragging"]:
            # 拖拽中：冻结待机首帧，跳过跟随与摸摸，但每 tick 仍摆放让窗口跟手
            place(idle)
            win.show_frame(idle.frame_path(0), "idle")
        elif state["pet_animator"] is not None:
            pa = state["pet_animator"]   # 摸摸动画优先于跟随
            frame = pa.tick(dt)
            if pa.finished:
                state["pet_animator"] = None     # 播完落回下方待机分支
            else:
                place(pet_react)
                win.show_frame(pet_react.frame_path(frame), pet_react.name)
        if not state["dragging"] and state["pet_animator"] is None:
            behavior.tick(dt)
            if not (behavior.state == "idle" and track(dt)):
                if behavior.state != "idle":
                    follow.reset()
                    win.set_breath(1.0)
                show_current_clip(dt)
        win.refresh_passthrough()

    return SimpleNamespace(tick=tick, win=win, behavior=behavior, follow=follow, gaze=gaze,
                           idle=idle, state=state, ui=ui, head_point=head_point,
                           set_scale=on_set_scale)


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    pet = create()
    pet.win.show()
    timer = QTimer()
    timer.timeout.connect(pet.tick)
    timer.start(config.TICK_MS)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
