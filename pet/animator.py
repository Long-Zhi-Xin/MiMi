"""时间驱动帧播放器：loop 循环 / once 单次。ring 素材帧号由 head_follow 直接计算，不经此类。"""


class Animator:
    def __init__(self, clip):
        self.clip = clip
        self.t = 0.0
        self.finished = False

    def tick(self, dt: float) -> int:
        self.t += dt
        i = int(self.t * self.clip.fps)
        if self.clip.kind == "loop":
            return i % self.clip.frames
        if i >= self.clip.frames:
            self.finished = True
            i = self.clip.frames - 1
        return i
