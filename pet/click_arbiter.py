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
