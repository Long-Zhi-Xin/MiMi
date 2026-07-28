"""透明置顶无边框窗口：只负责显示当前帧与上报点击，不含行为逻辑。"""
from PySide6.QtCore import Qt, QPoint, Signal
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget


class PetWindow(QWidget):
    clicked = Signal()

    def __init__(self, clip_size, scale: float = 1.0):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(*clip_size)
        self.scale = scale
        self._pixmap = None
        self._cache = {}          # path → QPixmap 帧缓存（已按 scale*DPR 预缩放到物理像素）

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

    def paintEvent(self, _):
        if self._pixmap:
            # 帧缓存已是物理像素并带 DPR 标记，1:1 直出，左上角锚定
            QPainter(self).drawPixmap(0, 0, self._pixmap)

    def mousePressEvent(self, ev):
        if self._pixmap is None:
            return
        img = self._pixmap.toImage()
        if img.width() == 0 or img.height() == 0:
            return
        dpr = self._pixmap.devicePixelRatio()
        px = int(ev.position().x() * dpr)     # 逻辑坐标 → 物理像素坐标
        py = int(ev.position().y() * dpr)
        if 0 <= px < img.width() and 0 <= py < img.height() \
                and img.pixelColor(px, py).alpha() > 16:
            self.clicked.emit()   # 透明区域不响应
