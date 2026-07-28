"""环形帧带头眼跟随状态机（纯逻辑，无 Qt）。

帧布局：[0, entry) 入环段（正面平视→最左）；[entry, total) 闭环段（左→上→右→下→回左）。
闭环段第 0 帧 = 注视正左（180°），索引增加沿 左→上→右→下 绕行。
"""
import math

OFF, ENTERING, TRACKING, EXITING = "off", "entering", "tracking", "exiting"


class HeadFollow:
    def __init__(self, total_frames: int, entry_frames: int,
                 deadzone: float = 80.0, idle_timeout: float = 10.0,
                 track_speed_deg: float = 240.0, entry_fps: float = 24.0,
                 down_clamp_deg: float = 55.0, engage_radius: float = 10000.0):
        assert total_frames > entry_frames > 0, "需要 total_frames > entry_frames > 0"
        self.entry = entry_frames
        self.loop = total_frames - entry_frames
        self.deadzone = deadzone
        self.idle_timeout = idle_timeout
        self.track_speed = track_speed_deg
        self.entry_fps = entry_fps
        self.down_clamp = down_clamp_deg
        self.engage_radius = engage_radius   # 鼠标进入头部周围此半径才触发跟随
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

    def clamp_angle(self, angle: float) -> float:
        """把正下方（270°）±down_clamp 弧段内的角度夹到最近的边界，避免不自然的低头。"""
        if self.down_clamp <= 0:
            return angle
        lo, hi = 270.0 - self.down_clamp, 270.0 + self.down_clamp
        if lo < angle < hi:
            return lo if angle <= 270.0 else hi
        return angle

    def tick(self, dt: float, head, mouse) -> int:
        """推进一帧，返回 ring 素材全局帧号。phase==off 时返回值无意义（调用方切待机动画）。"""
        moved = (self.last_mouse is not None
                 and (abs(mouse[0] - self.last_mouse[0]) > 2
                      or abs(mouse[1] - self.last_mouse[1]) > 2))
        self.still_time = 0.0 if moved else self.still_time + dt
        self.last_mouse = mouse
        dist = math.hypot(mouse[0] - head[0], mouse[1] - head[1])

        if self.phase == OFF:
            if moved and dist <= self.engage_radius:
                self.phase = ENTERING
            return 0
        if self.phase in (ENTERING, TRACKING) and dist > self.engage_radius * 1.25:
            self.phase = EXITING             # 滞回：超出 1.25 倍半径才优雅回正，避免边界抖动
        if self.phase == EXITING and moved and dist <= self.engage_radius:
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
