"""透明置顶无边框窗口：显示当前帧、上报摸摸/拖拽事件，不含行为逻辑。"""
from PySide6.QtCore import Qt, QPoint, Signal
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from pet.click_arbiter import ClickArbiter


class PetWindow(QWidget):
    pet_clicked = Signal()
    drag_began = Signal()
    drag_moved = Signal(int, int)   # 全局坐标增量 dx, dy
    drag_ended = Signal()

    def __init__(self, clip_size, scale: float = 1.0):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(*clip_size)
        self.scale = scale
        self._pixmap = None
        self._cache = {}          # path → QPixmap 帧缓存（已按 scale*DPR 预缩放到物理像素）
        self.arbiter = ClickArbiter()
        self._drag_last = None
        self._pressed_on_cat = False

    def show_frame(self, path):
        pm = self._cache.get(path)
        if pm is None:
            pm = QPixmap(str(path))
            dpr = self.devicePixelRatioF()
            if pm.height() > 0:
                # HiDPI 像素直出：一次性缩放到物理像素高度，标记 DPR 后
                # 逻辑尺寸 ≈ 窗口尺寸，绘制时不再重采样（避免二次模糊）
                pm = pm.scaledToHeight(round(pm.height() * self.scale * dpr),
                                       Qt.SmoothTransformation)
                pm.setDevicePixelRatio(dpr)
            self._cache[path] = pm
        self._pixmap = pm
        self.update()

    def move_to(self, x: float, y: float):
        self.move(QPoint(round(x), round(y)))

    def set_scale(self, scale: float):
        """运行时切换尺寸档：清空帧缓存，下一帧按新 scale 重建"""
        self.scale = scale
        self._cache.clear()
        self.update()

    def tick_arbiter(self, dt: float):
        """由主循环每帧调用，推进单击延迟判定的时钟"""
        if self.arbiter.tick(dt) == "pet":
            self.pet_clicked.emit()

    def paintEvent(self, _):
        if self._pixmap:
            # 帧缓存已是物理像素并带 DPR 标记，1:1 直出，左上角锚定
            QPainter(self).drawPixmap(0, 0, self._pixmap)

    def _hit(self, ev) -> bool:
        """alpha 命中判定：透明区域不算命中（press/double/release 共用同一门槛）"""
        if self._pixmap is None:
            return False
        img = self._pixmap.toImage()
        if img.width() == 0 or img.height() == 0:
            return False
        dpr = self._pixmap.devicePixelRatio()
        px = int(ev.position().x() * dpr)     # 逻辑坐标 → 物理像素坐标
        py = int(ev.position().y() * dpr)
        return (0 <= px < img.width() and 0 <= py < img.height()
                and img.pixelColor(px, py).alpha() > 16)

    def mousePressEvent(self, ev):
        if self.arbiter.dragging:
            return                # 拖拽中出现的多余 press 不重新武装判定
        if self._hit(ev):
            self._pressed_on_cat = True
            self.arbiter.press()
            self._drag_last = ev.globalPosition()
        else:
            self._pressed_on_cat = False

    def mouseDoubleClickEvent(self, ev):
        if self._hit(ev):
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
        # 按下时未命中猫（透明区），且不在拖拽中 → 不触发判定，避免
        # press-on-cat→拖离→release-on-transparent 误报摸摸
        if self._pressed_on_cat or self.arbiter.dragging:
            if self.arbiter.release() == "drag_end":
                self.drag_ended.emit()
        self._pressed_on_cat = False
