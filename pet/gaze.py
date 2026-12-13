"""姿态网格头眼跟随（纯逻辑，无 Qt）。

素材是一张「水平角 yaw × 俯仰角 pitch」的姿势网格：
- 结点 k(行, 列)：网格交点上的单帧；
- 水平过渡 h(行, 列区间)：同一行内相邻两个结点之间的连续帧，首尾帧即两侧结点；
- 垂直过渡 v(列, 行区间)：同一列内上下两个结点之间的连续帧。

PoseGrid 把连续的 (yaw, pitch) 映射成若干图层 (片段, 帧号, 权重)：网格线上取对应
过渡片的帧；单元格内部用上下两行的水平过渡帧按俯仰比例混合——行距 2° 左右时叠化出来
仍是清楚的单个头（行距 6° 时眼睛、耳朵是双影，所以素材的行要密）。
素材带垂直过渡片时（旧版素材），越靠近列线、越靠近行间中点，越多的权重交给该列的垂直过渡帧。
权重随姿势连续变化，换片段不会跳变。

GazeTracker 负责手感：鼠标相对头部的方向 → 目标 (yaw, pitch) → 临界阻尼弹簧平滑。
摸摸 / 拖拽开始前，调用方改喂 come_back()：把偏着的头转回正面，再切到首帧是正面姿势的素材。
"""
import math
from dataclasses import dataclass

TRACK, RETURN = "track", "return"      # off 之外的两个阶段


@dataclass(frozen=True)
class Layer:
    clip: str          # 片段 id：k_{行}_{列} / h_{行}_{列区间} / v_{列}_{行区间}
    frame: int
    weight: float


def _smoothstep(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


def _locate(values, x) -> tuple:
    """x 落在升序序列 values[i]..values[i+1] 之间：返回 (i, 比例)，两端夹紧。"""
    if x <= values[0]:
        return 0, 0.0
    if x >= values[-1]:
        return len(values) - 2, 1.0
    i = next(j for j in range(len(values) - 1) if values[j + 1] > x)
    return i, (x - values[i]) / (values[i + 1] - values[i])


def _clamp(x: float, lo: float, hi: float) -> float:
    return min(max(x, lo), hi)


class PoseGrid:
    def __init__(self, yaws, pitches, h_frames, v_frames, col_blend: float = 0.35):
        """yaws 升序（左→右为正）；pitches 降序（第 0 行最仰，最后一行最俯）。
        h_frames[r][c] = 第 r 行第 c 个列区间（列 c→c+1）的过渡帧数；
        v_frames[c][r] = 第 c 列第 r 个行区间（行 r→r+1）的过渡帧数。None 表示该过渡片缺失。"""
        assert len(yaws) >= 2 and len(pitches) >= 1, "网格至少需要 2 列 1 行"
        assert len(h_frames) == len(pitches) and all(len(row) == len(yaws) - 1 for row in h_frames)
        assert len(v_frames) == len(yaws)
        self.yaws, self.pitches = [float(v) for v in yaws], [float(v) for v in pitches]
        self.h_frames, self.v_frames = h_frames, v_frames
        self.col_blend = col_blend

    def _h_frame(self, row: int, ci: int, u: float) -> tuple:
        """行线上的帧：列线处取结点，列间取水平过渡片对应帧。
        过渡片首尾帧就是结点，落到端点时统一返回结点名，
        这样跨列线时左右两侧解析出完全相同的图层。"""
        if u <= 0.0:
            return f"k_{row}_{ci}", 0
        if u >= 1.0:
            return f"k_{row}_{ci + 1}", 0
        n = self.h_frames[row][ci]
        idx = round(u * (n - 1))
        if idx <= 0:
            return f"k_{row}_{ci}", 0
        if idx >= n - 1:
            return f"k_{row}_{ci + 1}", 0
        return f"h_{row}_{ci}", idx

    def _v_frame(self, col: int, ri: int, v: float, n: int) -> tuple:
        """列线上的帧：行线处取结点，行间取垂直过渡片对应帧（端点同上）。"""
        idx = round(v * (n - 1))
        if idx <= 0:
            return f"k_{ri}_{col}", 0
        if idx >= n - 1:
            return f"k_{ri + 1}_{col}", 0
        return f"v_{col}_{ri}", idx

    def resolve(self, yaw: float, pitch: float) -> list:
        """(yaw, pitch) → 图层列表（权重和为 1，按权重从大到小无关的稳定顺序）。"""
        ci, u = _locate(self.yaws, yaw)
        ri, v = _locate([-p for p in self.pitches], -pitch)     # 俯仰降序 → 取反成升序
        col = ci if u <= 0.5 else ci + 1          # 较近的列线
        dist = u if u <= 0.5 else 1.0 - u         # 到列线的距离（列间距记为 1）
        k = _smoothstep(dist / self.col_blend)    # 水平行权重：列线处 0，离线 col_blend 后 1
        s = _smoothstep(v)                        # 上行 → 下行
        vcount = self.v_frames[col][ri] if ri < len(self.pitches) - 1 else None
        if vcount is None:
            k = 1.0                               # 该列没有垂直过渡片：只能用水平行混合
        ghost = 4.0 * s * (1.0 - s)               # 行间混合的重影程度：行线处 0，行间中点 1
        w_v = (1.0 - k) * ghost
        total = k + w_v
        if total < 1e-9:                          # 同时落在列线与行线上：就是结点
            return [Layer(f"k_{ri if s <= 0.5 else ri + 1}_{col}", 0, 1.0)]
        layers = []
        if w_v > 1e-6:
            clip, idx = self._v_frame(col, ri, v, vcount)
            layers.append(Layer(clip, idx, w_v / total))
        for row, w in ((ri, 1.0 - s), (ri + 1, s)):
            weight = w * k / total
            if weight > 1e-6:                   # 只保留有实际贡献的图层
                clip, idx = self._h_frame(row, ci, u)
                layers.append(Layer(clip, idx, weight))
        return layers


class GazeTracker:
    """鼠标方向 → 目标 (yaw, pitch) → 弹簧平滑。

    坐标：head/mouse 为屏幕坐标（y 向下）；yaw 向右为正，pitch 向上为正。
    把头部看成站在屏幕平面后方 distance 像素处望向光标：正右方 distance 处恰为 45°，
    越远越接近正侧面；正上方随高度增大而仰头，超出素材俯仰范围时夹到边缘姿势。
    """

    def __init__(self, yaws, pitches, distance: float = 250.0, engage_radius: float = 640.0,
                 idle_timeout: float = 4.0, omega: float = 16.0, zeta: float = 1.0,
                 rest_omega: float = 6.0, noise_amp: float = 0.0, settle_eps: float = 0.25,
                 face_eps: float = 2.0):
        self.yaw_range = (float(yaws[0]), float(yaws[-1]))
        self.pitch_range = (float(pitches[-1]), float(pitches[0]))
        self.distance = distance
        self.engage_radius = engage_radius   # 鼠标进入头部周围此半径才触发跟随
        self.idle_timeout = idle_timeout     # 鼠标静止多久后回正
        self.omega, self.zeta = omega, zeta
        self.rest_omega = rest_omega
        self.noise_amp = noise_amp           # 跟随中叠加的微动幅度（度）；默认 0，原因见 config.GAZE_NOISE_DEG
        self.settle_eps = settle_eps
        self.face_eps = face_eps             # 转回正面（come_back）时，离正面不到这么多度就算到位
        self.reset()

    def reset(self):
        self.phase = "off"
        self.yaw = self.pitch = 0.0
        self.v_yaw = self.v_pitch = 0.0
        self.last_mouse = None               # 移动检测锚点：仅记录发生移动时的位置
        self.still_time = 0.0
        self.t = 0.0

    def target(self, head, mouse) -> tuple:
        """光标方向对应的目标姿势（已夹到素材角度范围）。"""
        dx = mouse[0] - head[0]
        dy = head[1] - mouse[1]              # 屏幕 y 向下，取反得“向上为正”
        yaw = math.degrees(math.atan2(dx, self.distance))
        pitch = math.degrees(math.atan2(dy, math.hypot(dx, self.distance)))
        return (_clamp(yaw, *self.yaw_range), _clamp(pitch, *self.pitch_range))

    def _noise(self, axis: int) -> float:
        """两个不同频率正弦叠加的确定性微动（无随机源，便于测试）。"""
        a, b = (1.9, 0.83) if axis == 0 else (1.3, 0.71)
        p, q = (0.7, 3.1) if axis == 0 else (2.1, 5.0)
        return self.noise_amp * (0.6 * math.sin(a * self.t + p) + 0.4 * math.sin(b * self.t + q))

    def _step(self, dt: float, ty: float, tp: float, omega: float):
        """半隐式欧拉积分阻尼弹簧；大 dt 拆成不超过 1/240 s 的子步保证稳定。"""
        n = max(1, math.ceil(dt * 240))
        h = dt / n
        for _ in range(n):
            a_yaw = omega * omega * (ty - self.yaw) - 2 * self.zeta * omega * self.v_yaw
            a_pitch = omega * omega * (tp - self.pitch) - 2 * self.zeta * omega * self.v_pitch
            self.v_yaw += a_yaw * h
            self.v_pitch += a_pitch * h
            self.yaw += self.v_yaw * h
            self.pitch += self.v_pitch * h

    def tick(self, dt: float, head, mouse):
        """推进一帧，返回显示用 (yaw, pitch)；不跟随时返回 None（调用方播待机动画）。"""
        moved = (self.last_mouse is not None
                 and (abs(mouse[0] - self.last_mouse[0]) > 2
                      or abs(mouse[1] - self.last_mouse[1]) > 2))
        self.still_time = 0.0 if moved else self.still_time + dt
        if self.last_mouse is None or moved:
            self.last_mouse = mouse
        dist = math.hypot(mouse[0] - head[0], mouse[1] - head[1])
        self.t += dt
        if self.phase == "off":
            if not (moved and dist <= self.engage_radius):
                return None
            self.phase = TRACK
        elif self.phase == TRACK:
            if dist > self.engage_radius * 1.25 or self.still_time >= self.idle_timeout:
                self.phase = RETURN          # 滞回退出：超半径 1.25 倍或光标静止才回正
        if self.phase == TRACK:
            ty, tp = self.target(head, mouse)
            self._step(dt, ty, tp, self.omega)
            return (self.yaw + self._noise(0), self.pitch + self._noise(1))
        self._step(dt, 0.0, 0.0, self.rest_omega)
        if abs(self.yaw) + abs(self.pitch) < self.settle_eps:
            self.yaw = self.pitch = self.v_yaw = self.v_pitch = 0.0
            self.phase = "off"
            return None
        return (self.yaw, self.pitch)

    def come_back(self, dt: float):
        """摸摸 / 拖拽开始前把头转回正面（这期间调用方不再喂 tick，返回值拿去显示）。
        弹簧和跟随一样快：像被碰了一下转过来看，偏 20° 左右时约 0.25 秒。离正面不到 face_eps 度就算到位并
        回到 off（等同于 reset）：切到正面素材时要交叉淡化，差这几度的两张头是叠在一起显示的，2° 以内看不出双影；
        等弹簧真正收敛则要多花一倍时间。返回显示用 (yaw, pitch)，到位返回 None。"""
        if self.phase == "off":
            return None
        self.phase = RETURN
        self._step(dt, 0.0, 0.0, self.omega)
        if abs(self.yaw) + abs(self.pitch) < self.face_eps:
            self.reset()
            return None
        return (self.yaw, self.pitch)
