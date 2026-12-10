"""透明置顶无边框窗口：按图层合成显示当前帧、上报摸摸/拖拽事件，不含行为逻辑。"""
from collections import OrderedDict

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QCursor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from pet.click_arbiter import ClickArbiter

HIT_ALPHA = 0.06      # 像素不透明度门槛：低于它不算“点在猫身上”
CACHE_MAX = 240       # 帧缓存上限（帧）：默认尺寸下约 45MB，200% 缩放下约 180MB；超出后最久没用的先丢


class PetWindow(QWidget):
    pet_clicked = Signal()
    drag_began = Signal()
    drag_moved = Signal(int, int)   # 全局坐标增量 dx, dy
    drag_ended = Signal()

    def __init__(self, clip_size, scale: float = 1.0, fade_s: float = 0.2,
                 click_through: bool = True):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(*clip_size)
        self.scale = scale
        self.fade_s = fade_s          # 切换画面来源时的交叉淡化时长（秒）
        self.click_through = click_through
        self._cache = OrderedDict()   # path → QPixmap 帧缓存（已缩放到物理像素，不带 DPR 标记）；LRU
        self._layers = []         # [(QPixmap, weight)]：当前帧的合成图层，权重和≈1
        self._source = None       # 画面来源（片段名 / "gaze"）；变化时从上一帧交叉淡入
        self._prev = None         # 交叉淡化起点 (QPixmap, 总时长)
        self._fade_left = 0.0     # 淡化剩余时间（秒）
        self._hit_img = None      # 命中判定用的 alpha 图（权重最大的图层）
        self._hit_src = None
        self._breath = 1.0        # 呼吸：以脚底为锚的轻微纵向缩放
        self._pressed = False
        self._through = None      # 当前是否整窗鼠标穿透
        self._acc = None          # 合成中间图（物理像素，按需重建）：_acc 累加，_tmp 存单层的缩放结果
        self._tmp = None
        self.arbiter = ClickArbiter()
        self._drag_last = None
        self._pressed_on_cat = False

    def pixmap(self, path) -> QPixmap:
        """取一帧的显示用 QPixmap（缓存）。帧缓存已按 scale*DPR 缩放到物理像素。
        传入的已经是 QPixmap 时原样返回，所以 show_frame / show_blend 两种参数都收。
        缓存有上限：整套网格在高分屏上全缓存要 300MB 以上，超限后最久没用的帧先丢，
        再用到时重新解码（一帧几毫秒到二十几毫秒）。"""
        if isinstance(path, QPixmap):
            return path
        key = str(path)
        pm = self._cache.get(key)
        if pm is not None:
            self._cache.move_to_end(key)
            return pm
        pm = QPixmap(key)
        if pm.height() > 0:
            # HiDPI 像素直出：一次性缩放到物理像素高度，合成全程在物理像素上进行，
            # paintEvent 再按 1/DPR 画回逻辑坐标，绘制时不再重采样（避免二次模糊）
            pm = pm.scaledToHeight(round(pm.height() * self.scale * self.devicePixelRatioF()),
                                   Qt.SmoothTransformation)
        self._cache[key] = pm
        while len(self._cache) > CACHE_MAX:
            self._cache.popitem(last=False)
        return pm

    def preload(self, paths) -> None:
        for path in paths:
            self.pixmap(path)

    def has_cache_room(self) -> bool:
        """帧缓存还没装满。启动期预热装到满就该停：LRU 下再往下装，只会把先装的最常用帧挤出去，
        最后留下的反而是排序末尾那些。"""
        return len(self._cache) < CACHE_MAX

    def show_frame(self, path, clip=None) -> None:
        """显示单帧。clip 是画面来源标识：与上一帧不同（切换片段 / 离开姿态网格）时
        从上一帧交叉淡入，避免两段素材之间的跳变。"""
        pm = self.pixmap(path)
        self._present([(pm, 1.0)], pm, clip)

    def show_blend(self, layers, source: str = "gaze") -> None:
        """按权重叠加多帧（姿态网格插值）：layers 为 [(QPixmap, weight)]。"""
        main = max(layers, key=lambda layer: layer[1])[0]
        self._present(layers, main, source)

    def set_breath(self, sy: float) -> None:
        self._breath = sy

    def set_scale(self, scale: float) -> None:
        """运行时切换尺寸档：清空帧缓存与淡化状态，下一帧按新 scale 重建"""
        self.scale = scale
        self._cache.clear()
        self._layers, self._prev, self._source = [], None, None
        self.update()

    def advance(self, dt: float) -> None:
        """由主循环每帧调用：推进交叉淡化时钟"""
        if self._prev is not None:
            self._fade_left -= dt
            if self._fade_left <= 0:
                self._prev = None

    def move_to(self, x: float, y: float) -> None:
        self.move(QPoint(round(x), round(y)))

    def tick_arbiter(self, dt: float) -> None:
        """由主循环每帧调用，推进单击延迟判定的时钟"""
        if self.arbiter.tick(dt) == "pet":
            self.pet_clicked.emit()

    def refresh_passthrough(self, allow: bool = True) -> None:
        """透明区域鼠标穿透：光标不在猫身上时整窗对鼠标透明，点击落到下层窗口。
        分层窗口对 alpha=0 的像素本来就穿透，这里补的是毛边与半透明雾状残留；
        按住 / 拖拽期间（_pressed）始终保持可交互，否则按住后拖出轮廓就收不到事件。"""
        if not self.click_through:
            return
        on_pet = (allow and (self._pressed
                             or self._alpha_at(self.mapFromGlobal(QCursor.pos())) > HIT_ALPHA))
        self.set_input_transparent(not on_pet)

    def set_input_transparent(self, want: bool) -> None:
        """整窗对鼠标透明 / 恢复可交互。边沿触发：状态不变时不碰窗口标志。"""
        if want == self._through:
            return
        handle = self.windowHandle()
        if handle is None:           # 还没 show()：没有原生窗口，留给下一次 tick
            return
        handle.setFlag(Qt.WindowType.WindowTransparentForInput, want)
        self._through = want
        self.update()                # 改窗口标志后重绘，命中区域才会立即跟上

    def _present(self, layers, hit, source) -> None:
        if self._layers and self._source != source and self.fade_s > 0:
            self._prev = (self._snapshot(), self.fade_s)
            self._fade_left = self.fade_s
        self._source = source
        self._layers = layers
        if hit is not self._hit_src:
            self._hit_src = hit
            self._hit_img = hit.toImage()
        self.update()

    def _snapshot(self) -> QPixmap:
        """把当前显示内容合成为一张图，作为交叉淡化的起点（含尚未淡完的上一张，切换不跳变）。"""
        terms = list(self._layers)
        if self._prev is not None:
            t = 1.0 - self._fade_left / self._prev[1]
            terms = [(self._prev[0], 1.0 - t)] + [(pm, weight * t) for pm, weight in self._layers]
        if len(terms) == 1:
            return terms[0][0]
        return QPixmap.fromImage(self._compose(terms))

    def _compose(self, terms) -> QImage:
        """Σ weight·layer：预乘像素的精确加权和，返回物理像素图（画布取最后一层的尺寸）。

        不能直接逐层 setOpacity 叠画：SourceOver 会让后画的层盖住先画的（两层各 0.5 的
        不透明帧叠出来颜色偏向后画的一层）；Plus 模式对带透明度的图元也只保证颜色通道
        相加，alpha 按“覆盖”合成（同样两层叠出来 alpha 只有 0.75，猫身会透出桌面）。
        所以每层先在中间图里按权重缩放，再以不透明度 1 相加。
        """
        w0, h0 = terms[-1][0].width(), terms[-1][0].height()
        if self._acc is None or (self._acc.width(), self._acc.height()) != (w0, h0):
            self._acc = QImage(w0, h0, QImage.Format.Format_ARGB32_Premultiplied)
            self._tmp = QImage(w0, h0, QImage.Format.Format_ARGB32_Premultiplied)
        acc, tmp = self._acc, self._tmp
        acc.fill(Qt.GlobalColor.transparent)
        pa = QPainter(acc)
        pa.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for pm, weight in terms:
            tmp.fill(Qt.GlobalColor.transparent)
            pt = QPainter(tmp)
            pt.setOpacity(weight)
            pt.drawPixmap((w0 - pm.width()) // 2, h0 - pm.height(), pm)   # 脚底锚点对齐
            pt.end()
            pa.drawImage(0, 0, tmp)
        pa.end()
        return acc

    def paintEvent(self, _):
        if not self._layers:
            return
        p = QPainter(self)
        p.scale(1.0 / self.devicePixelRatioF(), 1.0 / self.devicePixelRatioF())   # 之后按物理像素绘制
        t = 1.0                                 # 新画面在交叉淡化中的占比
        terms = list(self._layers)
        if self._prev is not None:
            t = 1.0 - self._fade_left / self._prev[1]
            terms = [(self._prev[0], 1.0 - t)] + [(pm, weight * t) for pm, weight in self._layers]
        if len(terms) > 1:
            img = self._compose(terms)
            self._anchor(p, img.height())
            p.drawImage(0, 0, img)
        else:
            self._anchor(p, terms[0][0].height())
            p.setOpacity(terms[0][1])
            p.drawPixmap(0, 0, terms[0][0])

    def _anchor(self, p: QPainter, height: int) -> None:
        """呼吸：以脚底为锚的轻微纵向缩放（height 为画面物理像素高度）"""
        if abs(self._breath - 1.0) > 1e-4:
            p.translate(0, height)
            p.scale(1.0, self._breath)
            p.translate(0, -height)

    def _alpha_at(self, pos) -> float:
        """窗口局部坐标处主图层的不透明度（窗外为 0）"""
        img = self._hit_img
        if img is None or not self.rect().contains(pos):
            return 0.0
        dpr = self.devicePixelRatioF()
        px, py = int(pos.x() * dpr), int(pos.y() * dpr)   # 逻辑坐标 → 物理像素坐标
        if not (0 <= px < img.width() and 0 <= py < img.height()):
            return 0.0
        return ((img.pixel(px, py) >> 24) & 0xFF) / 255.0   # ARGB32 的原生值：高 8 位是 alpha

    def _hit(self, ev) -> bool:
        """alpha 命中判定：透明区域不算命中（press/double/release 共用同一门槛）"""
        return self._alpha_at(ev.position().toPoint()) > HIT_ALPHA

    def mousePressEvent(self, ev):
        if self.arbiter.dragging:
            return                # 拖拽中出现的多余 press 不重新武装判定
        if self._hit(ev):
            self._pressed = True
            self._pressed_on_cat = True
            self.arbiter.press()
            self._drag_last = ev.globalPosition()
        else:
            self._pressed_on_cat = False

    def mouseDoubleClickEvent(self, ev):
        if self._hit(ev):
            self._pressed = True
            if self.arbiter.double() == "drag_begin":
                self.drag_began.emit()
            self._drag_last = ev.globalPosition()

    def mouseMoveEvent(self, ev):
        # 按键按住期间 Qt 保证投递 move 事件，无需 setMouseTracking
        if self.arbiter.dragging and self._drag_last is not None:
            cur = ev.globalPosition().toPoint()
            last = self._drag_last.toPoint()
            self.drag_moved.emit(cur.x() - last.x(), cur.y() - last.y())
            self._drag_last = ev.globalPosition()

    def mouseReleaseEvent(self, ev):
        self._pressed = False
        # 按下时未命中猫（透明区），且不在拖拽中 → 不触发判定，避免
        # press-on-cat→拖离→release-on-transparent 误报摸摸
        if self._pressed_on_cat or self.arbiter.dragging:
            if self.arbiter.release() == "drag_end":
                self.drag_ended.emit()
        self._pressed_on_cat = False
