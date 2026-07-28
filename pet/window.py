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
        self._cache = {}          # path → QPixmap 帧缓存（已按 scale 预缩放）

    def show_frame(self, path):
        pm = self._cache.get(path)
        if pm is None:
            pm = QPixmap(str(path))
            if self.scale != 1.0 and pm.height() > 0:
                pm = pm.scaledToHeight(round(pm.height() * self.scale),
                                       Qt.SmoothTransformation)
            self._cache[path] = pm
        self._pixmap = pm
        self.update()

    def move_to(self, x: float, y: float):
        self.move(QPoint(round(x), round(y)))

    def paintEvent(self, _):
        if self._pixmap:
            p = QPainter(self)
            p.drawPixmap(0, 0, self._pixmap.scaled(
                self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def mousePressEvent(self, ev):
        if self._pixmap is None:
            return
        img = self._pixmap.toImage()
        if img.width() == 0 or img.height() == 0:
            return
        s = min(self.width() / img.width(), self.height() / img.height())
        if s <= 0:
            return
        px = int(ev.position().x() / s)
        py = int(ev.position().y() / s)
        if 0 <= px < img.width() and 0 <= py < img.height() \
                and img.pixelColor(px, py).alpha() > 16:
            self.clicked.emit()   # 透明区域不响应
