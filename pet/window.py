"""透明置顶无边框窗口：按图层合成显示当前帧、上报摸摸/拖拽事件，不含行为逻辑。"""
import sys
from collections import OrderedDict

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QCursor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from pet.click_arbiter import ClickArbiter

HIT_ALPHA = 0.06      # 像素不透明度门槛：低于它不算“点在猫身上”
CACHE_MAX = 240       # 帧缓存上限（帧）：默认尺寸下约 45MB，200% 缩放下约 180MB；超出后最久没用的先丢
GWL_EXSTYLE = -20     # Get/SetWindowLong 的索引：窗口扩展样式
WS_EX_TRANSPARENT = 0x00000020   # 扩展样式：鼠标事件穿过整窗，落到下层窗口

_user32 = None        # ctypes 绑定的 user32（仅 Windows，首次切换鼠标穿透时才绑定）


def set_click_through(hwnd: int, on: bool) -> bool:
    """Windows：给原生窗口加上 / 去掉 WS_EX_TRANSPARENT，其余扩展样式原样保留。
    返回 False 表示当前平台用不了（调用方退回 Qt 的窗口标志）。

    不用 QWindow.setFlag(WindowTransparentForInput)：Qt 6.12 的 Windows 平台层拿到新标志后会把原生
    样式整份重写，而重写出的那份里没有 WS_EX_LAYERED（逐像素透明）和 WS_EX_TOPMOST（置顶）——
    抹掉再补回去的间隙里窗口的透明通道丢了，鼠标进出猫身时闪一帧黑底。"""
    global _user32
    if sys.platform != "win32":
        return False
    if _user32 is None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]        # 样式是 32 位，64 位系统上也不用 Ptr 版本
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
        _user32 = user32
    style = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (style | WS_EX_TRANSPARENT) if on else (style & ~WS_EX_TRANSPARENT))
    return True


class PetWindow(QWidget):
    pet_clicked = Signal()
    drag_began = Signal()
    drag_moved = Signal(int, int)   # 全局坐标增量 dx, dy
    drag_ended = Signal()

    def __init__(self, clip_size, scale: float = 1.0, fade_s: float = 0.2,
                 fade_move: float = 0.0, click_through: bool = True):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(*clip_size)
        self.scale = scale
        self.fade_s = fade_s          # 切换画面来源时的交叉淡化时长（秒）
        self.fade_move = fade_move    # 新画面自切换以来转开这么多度，淡化就提前走完（度）；0 = 只按时间
        self.click_through = click_through
        self._cache = OrderedDict()   # path → QPixmap 帧缓存（已缩放到物理像素，不带 DPR 标记）；LRU
        self._layers = []         # [(QPixmap, weight)]：当前帧的合成图层，权重和≈1
        self._source = None       # 画面来源（片段名 / "gaze"）；变化时从上一帧交叉淡入
        self._prev = None         # 交叉淡化起点 (QPixmap, 总时长)
        self._fade_left = 0.0     # 淡化剩余时间（秒）
        self._moved = 0.0         # 本次淡化中新画面转开的最远幅度（度）：只增不减，头转回来也不让旧画面再冒出来
        self._hit_img = None      # 命中判定用的 alpha 图（权重最大的图层）
        self._hit_src = None
        self._breath = 1.0        # 呼吸：以脚底为锚的轻微纵向缩放
        self._breath_drawn = 1.0  # 上次重绘时的呼吸比例：变了才需要重绘
        self._fade_drawn = False  # 上次重绘时画面里还有没淡完的旧画面：淡化结束后得再画一次把它去掉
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

    def show_blend(self, layers, source: str = "gaze", moved: float = 0.0) -> None:
        """按权重叠加多帧（姿态网格插值）：layers 为 [(QPixmap, weight)]。
        moved 是新画面相对切换那一刻转开的幅度（度），见 _progress。"""
        main = max(layers, key=lambda layer: layer[1])[0]
        self._present(layers, main, source, moved)

    def set_breath(self, sy: float) -> None:
        self._breath = sy

    def set_scale(self, scale: float) -> None:
        """运行时切换尺寸档：清空帧缓存与淡化状态，下一帧按新 scale 重建"""
        self.scale = scale
        self._cache.clear()
        self._layers, self._prev, self._source = [], None, None
        self._moved = 0.0
        self._breath_drawn, self._fade_drawn = self._breath, False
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
        """整窗对鼠标透明 / 恢复可交互。边沿触发：状态不变时不碰窗口。"""
        if want == self._through:
            return
        handle = self.windowHandle()
        if handle is None:           # 还没 show()：没有原生窗口，留给下一次 tick
            return
        if not set_click_through(int(handle.winId()), want):
            handle.setFlag(Qt.WindowType.WindowTransparentForInput, want)   # 非 Windows：退回 Qt 的标志位
            self.update()                # Qt 重设窗口样式可能打断画面，补一次重绘；只翻样式位时画面原样保留
        self._through = want

    def _present(self, layers, hit, source, moved: float = 0.0) -> None:
        still = (not self._fade_drawn and self._prev is None and self._source == source
                 and self._breath == self._breath_drawn and self._same_layers(layers))
        if self._layers and self._source != source and self.fade_s > 0:
            self._prev = (self._snapshot(), self.fade_s)
            self._fade_left = self.fade_s
            self._moved = 0.0
        self._source = source
        self._layers = layers
        self._moved = max(self._moved, moved)
        if self._prev is not None and self._progress() >= 1.0:
            self._prev = None            # 新画面已经转开够远：旧画面不再有贡献，淡化到此为止
        if hit is not self._hit_src:
            self._hit_src = hit
            self._hit_img = hit.toImage()
        if not still:
            # 屏上的内容不会变就不重绘：待机动画 12fps、主循环 60tick/s，不拦的话五帧里有四帧画的是
            # 和上一帧一样的东西（实测待机每秒重绘 63 次）。淡化没走完时每一帧都在变，照常重绘。
            self.update()
            self._breath_drawn, self._fade_drawn = self._breath, self._prev is not None

    def _same_layers(self, layers) -> bool:
        """和当前这组是同一批帧对象、同样的权重（帧缓存命中时拿到的就是同一个对象）。"""
        return (len(layers) == len(self._layers)
                and all(new is old and w_new == w_old
                        for (new, w_new), (old, w_old) in zip(layers, self._layers)))

    def _progress(self) -> float:
        """新画面在交叉淡化中的占比 0..1：时间进度和幅度进度取靠后的那个。
        只按时间淡化的话，待机切到跟随时头一上来就在转：fade_s 这段时间里屏幕上是“正面的半透明
        旧头 + 正在转开的头”叠在一起（实测连着 6 帧双重曝光）。跟着转开的幅度走，头转开 fade_move
        度之前旧画面就淡完了，两张头始终基本重合；头几乎不转时仍按 fade_s 淡完。"""
        t = 1.0 - self._fade_left / self._prev[1]
        if self.fade_move > 0.0:
            t = max(t, self._moved / self.fade_move)
        return min(t, 1.0)

    def _terms(self) -> list:
        """当前要合成的加权图层：淡化没走完时把起点那张并进来（权重 = 1 − 进度）。"""
        terms = list(self._layers)
        if self._prev is not None:
            t = self._progress()
            terms = [(self._prev[0], 1.0 - t)] + [(pm, weight * t) for pm, weight in self._layers]
        return terms

    def _snapshot(self) -> QPixmap:
        """把当前显示内容合成为一张图，作为交叉淡化的起点（含尚未淡完的上一张，切换不跳变）。"""
        terms = self._terms()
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
        terms = self._terms()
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
