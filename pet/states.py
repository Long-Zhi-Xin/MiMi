"""一期行为状态机：idle（含头眼跟随窗口期）↔ walk（随机目标点）。纯逻辑，无 Qt。"""
import math
import random

IDLE_RANGE = (10.0, 60.0)     # 待机时长随机区间（秒）
WALK_SPEED = 120.0            # px/s
ARRIVE_EPS = 6.0


class Behavior:
    def __init__(self, screen, pet_size, rng=None, wander: bool = True):
        self.screen = screen
        self.pet_size = pet_size
        self.rng = rng or random.Random()
        self.wander = wander          # False=原地不动（一期定稿；二期吃喝行为重新引入移动）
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
            if not self.wander:
                return                # 原地模式：待机计时器不走，永不切入 walk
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
