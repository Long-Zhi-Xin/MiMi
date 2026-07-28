"""环形/水平双帧带头眼跟随状态机（纯逻辑，无 Qt）。

环形带帧布局：[0, entry) 入环段（正面平视→最左）；[entry, total) 闭环段（左→上→右→下→回左）。
闭环段第 0 帧 = 注视正左（180°），索引增加沿 左→上→右→下 绕行。
水平带帧布局：[0, h_left) 入场段（正面→最左）；[h_left, h_right] 线性扫视段（最左→最右，无环绕）。
带选择：鼠标相对猫头仰角 |elev| < elev_band_deg 且水平带可用时走水平带，否则环形带（±elev_hyst_deg 滞回）。
两带共享两个姿态：最左（ring loop_pos 0 == h 带 h_left）与最右（ring loop_pos loop/2 == h 带 h_right），
且入场段同为 正面→最左（ring: 0..entry；h: 0..h_left），按比例可互换。
换带不再绕行回正：TRACKING 中滑向最近共同姿态平滑交棒，ENTERING 中入场进度按比例换算直接换带；
换带完成后 band_dwell_s 内抑制再次失配换带，防边界抖动（超时/超半径退出不受影响）。
"""
import math

OFF, ENTERING, TRACKING, EXITING = "off", "entering", "tracking", "exiting"

# 水平带入/退场倍速：真实 gaze_h 入场段 84 帧，原速 24fps 要 3.5 秒太拖沓，按 2 倍速播放
H_ENTRY_SPEED = 2.0


class HeadFollow:
    def __init__(self, total_frames: int, entry_frames: int,
                 deadzone: float = 80.0, idle_timeout: float = 10.0,
                 track_speed_deg: float = 240.0, entry_fps: float = 24.0,
                 down_clamp_deg: float = 55.0, engage_radius: float = 10000.0,
                 h_total: int = 0, h_left: int = 0, h_right: int = 0,
                 elev_band_deg: float = 20.0, elev_hyst_deg: float = 5.0,
                 band_dwell_s: float = 0.8):
        assert total_frames > entry_frames > 0, "需要 total_frames > entry_frames > 0"
        self.entry = entry_frames
        self.loop = total_frames - entry_frames
        self.deadzone = deadzone
        self.idle_timeout = idle_timeout
        self.track_speed = track_speed_deg
        self.entry_fps = entry_fps
        self.down_clamp = down_clamp_deg
        self.engage_radius = engage_radius   # 鼠标进入头部周围此半径才触发跟随
        self.h_total, self.h_left, self.h_right = h_total, h_left, h_right
        self.has_h = h_right > h_left > 0    # 水平带可用性
        if self.has_h:
            assert h_total > h_right, "需要 h_total > h_right"
        self.elev_band = elev_band_deg
        self.elev_hyst = elev_hyst_deg
        self.band_dwell = band_dwell_s   # 换带完成后的防抖时长
        self.reset()

    def reset(self):
        self.phase = OFF
        self.band = "ring"       # 当前带："ring" / "h"（调用方据此选素材）
        self.entry_pos = 0.0     # 入场段进度（ring: 0..entry；h: 0..h_left）
        self.loop_pos = 0.0      # 环形带闭环段角位置（帧）
        self.h_pos = 0.0         # 水平带扫视段位置（帧，h_left..h_right）
        self.last_mouse = None   # 移动检测锚点：慢速移动可跨 tick 累积到阈值
        self.still_time = 0.0
        self._switch_target = None   # TRACKING 换带交棒目标共同姿态：None / "left" / "right"
        self._dwell_left = 0.0       # 换带后防抖剩余时间：>0 时抑制失配触发的再换带

    @staticmethod
    def mouse_angle(head, mouse) -> float:
        """屏幕坐标（y向下）下鼠标相对头部的方向角：右=0°，上=90°，左=180°，下=270°"""
        return math.degrees(math.atan2(head[1] - mouse[1], mouse[0] - head[0])) % 360.0

    @staticmethod
    def elevation(head, mouse) -> float:
        """鼠标相对头部的仰角（度）：上正下负，与左右方向无关"""
        dx = abs(mouse[0] - head[0])
        return math.degrees(math.atan2(head[1] - mouse[1], dx if dx else 1e-6))

    def target_loop_pos(self, angle: float) -> float:
        return ((180.0 - angle) % 360.0) / 360.0 * self.loop

    def clamp_angle(self, angle: float) -> float:
        """把正下方（270°）±down_clamp 弧段内的角度夹到最近的边界，避免不自然的低头。"""
        if self.down_clamp <= 0:
            return angle
        lo, hi = 270.0 - self.down_clamp, 270.0 + self.down_clamp
        if lo < angle < hi:
            return lo if angle <= 270.0 else hi
        return angle

    def _pick_band(self, head, mouse) -> str:
        """按仰角选带，±elev_hyst 滞回：跨过阈值一段才切换，防边界抖动。"""
        if not self.has_h:
            return "ring"
        e = abs(self.elevation(head, mouse))
        if self.band == "h":
            return "ring" if e > self.elev_band + self.elev_hyst else "h"
        return "h" if e < self.elev_band - self.elev_hyst else "ring"

    def tick(self, dt: float, head, mouse) -> int:
        """推进一帧，返回当前带素材的全局帧号（band 属性指明用哪套素材）。
        phase==off 时返回值无意义（调用方切待机动画）。"""
        moved = (self.last_mouse is not None
                 and (abs(mouse[0] - self.last_mouse[0]) > 2
                      or abs(mouse[1] - self.last_mouse[1]) > 2))
        self.still_time = 0.0 if moved else self.still_time + dt
        if self.last_mouse is None or moved:
            self.last_mouse = mouse          # 仅在检测到移动时更新锚点
        dist = math.hypot(mouse[0] - head[0], mouse[1] - head[1])
        if self._dwell_left > 0.0:
            self._dwell_left = max(0.0, self._dwell_left - dt)

        if self.phase == OFF:
            self.band = self._pick_band(head, mouse)   # 待机时持续评估入场带
            if moved and dist <= self.engage_radius:
                self.phase = ENTERING
            return 0
        if self.phase in (ENTERING, TRACKING):
            if dist > self.engage_radius * 1.25:
                self.phase = EXITING         # 滞回：超出 1.25 倍半径才优雅回正，避免边界抖动
                self._switch_target = None
            else:
                want = self._pick_band(head, mouse)
                if want == self.band:
                    self._switch_target = None   # 失配自行消解（鼠标回来了）：取消交棒
                elif self._dwell_left <= 0.0:
                    if self.phase == ENTERING:
                        self._swap_entry(want)   # 入场段按比例换算，直接换带
                    elif self._switch_target is None:
                        self._switch_target = self._nearest_shared_pose()
        if self.phase == EXITING and moved and dist <= self.engage_radius:
            # 恢复不再要求带匹配：先回到跟踪，带不符时下一 tick 经共同姿态交棒纠正
            done = self.entry_pos >= (self.h_left if self.band == "h" else self.entry)
            self.phase = TRACKING if done else ENTERING
        if self.band == "h":
            return self._tick_h(dt, head, mouse, dist)
        return self._tick_ring(dt, head, mouse, dist)

    # ---------- 换带：经共同姿态平滑交棒 ----------

    def _nearest_shared_pose(self) -> str:
        """选距当前位置最近的共同姿态：left=最左（ring 0 / h_left），right=最右（ring loop/2 / h_right）。"""
        if self.band == "ring":
            half = self.loop / 2.0
            d_left = abs((0.0 - self.loop_pos + half) % self.loop - half)
            d_right = abs((half - self.loop_pos + half) % self.loop - half)
        else:
            d_left = abs(self.h_pos - self.h_left)
            d_right = abs(self.h_right - self.h_pos)
        return "left" if d_left <= d_right else "right"

    def _swap_entry(self, new_band: str):
        """ENTERING 中换带：两带入场段同为 正面→最左，进度按段长比例换算，无需回正。"""
        old_len = self.h_left if self.band == "h" else self.entry
        new_len = self.h_left if new_band == "h" else self.entry
        self.entry_pos = self.entry_pos * new_len / old_len
        self.band = new_band
        self._dwell_left = self.band_dwell

    def _finish_switch(self):
        """已到达共同姿态：换带并设对应位置，保持 TRACKING（下一 tick 在新带滑向实时目标）。"""
        left = self._switch_target == "left"
        if self.band == "ring":
            self.band = "h"
            self.h_pos = float(self.h_left if left else self.h_right)
            self.entry_pos = float(self.h_left)   # 新带入场段视为已走完，之后退出可正确倒放
        else:
            self.band = "ring"
            self.loop_pos = 0.0 if left else self.loop / 2.0
            self.entry_pos = float(self.entry)
        self._switch_target = None
        self._dwell_left = self.band_dwell

    # ---------- 环形带 ----------

    def _tick_ring(self, dt: float, head, mouse, dist: float) -> int:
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
                self._switch_target = None
                return self._ring_frame()
            if self._switch_target is not None:
                tgt = 0.0 if self._switch_target == "left" else self.loop / 2.0
                self._slide_towards(tgt, dt, snap=0.5)
                if self.loop_pos == tgt:
                    self._finish_switch()
                    return int(self.h_pos)   # 交棒帧：水平带共同姿态帧
                return self._ring_frame()
            if dist >= self.deadzone:
                self._slide_towards(self.target_loop_pos(self.clamp_angle(self.mouse_angle(head, mouse))), dt)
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

    # ---------- 水平带 ----------

    def _tick_h(self, dt: float, head, mouse, dist: float) -> int:
        if self.phase == ENTERING:
            self.entry_pos = min(self.entry_pos + self.entry_fps * H_ENTRY_SPEED * dt, self.h_left)
            if self.entry_pos >= self.h_left:
                self.phase = TRACKING
                self.h_pos = float(self.h_left)
                return int(self.h_pos)
            return int(self.entry_pos)
        if self.phase == TRACKING:
            if self.still_time >= self.idle_timeout:
                self.phase = EXITING
                self._switch_target = None
                return int(self.h_pos)
            if self._switch_target is not None:
                tgt = float(self.h_left if self._switch_target == "left" else self.h_right)
                self._slide_h(tgt, dt, snap=0.5)
                if self.h_pos == tgt:
                    self._finish_switch()
                    return self._ring_frame()   # 交棒帧：环形带共同姿态帧
                return int(self.h_pos)
            if dist >= self.deadzone:
                # 左侧最远 → h_left，正前 → 中点，右侧最远 → h_right；8*deadzone 半程满偏
                t = 0.5 + max(-0.5, min(0.5, (mouse[0] - head[0]) / (8 * self.deadzone)))
                self._slide_h(self.h_left + t * (self.h_right - self.h_left), dt)
            return int(self.h_pos)
        # EXITING：先滑回最左（h_left），再倒放入场段回正面
        if self.h_pos > self.h_left:
            self._slide_h(float(self.h_left), dt, snap=0.5)
            return int(self.h_pos)
        self.entry_pos = max(self.entry_pos - self.entry_fps * H_ENTRY_SPEED * dt, 0.0)
        if self.entry_pos <= 0.0:
            self.phase = OFF
            return 0
        return int(self.entry_pos)

    def _slide_h(self, target: float, dt: float, snap: float = 0.0):
        """线性带内向 target 滑动（无环绕），步长与环带角速度等效；接近时吸附。"""
        step = self.track_speed / 360.0 * (self.h_right - self.h_left) * dt * 2
        diff = target - self.h_pos
        if abs(diff) <= max(step, snap):
            self.h_pos = target
        else:
            self.h_pos += math.copysign(step, diff)
