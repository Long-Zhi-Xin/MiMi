"""系统托盘：暂停/恢复、退出。一期最小集。"""
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon


def make_tray(parent, icon_path, on_toggle_pause) -> QSystemTrayIcon:
    tray = QSystemTrayIcon(QIcon(str(icon_path)), parent)
    menu = QMenu(parent)
    pause = QAction("暂停", menu, checkable=True)
    pause.toggled.connect(on_toggle_pause)
    quit_ = QAction("退出", menu)
    quit_.triggered.connect(QApplication.instance().quit)
    menu.addAction(pause)
    menu.addSeparator()
    menu.addAction(quit_)
    tray.setContextMenu(menu)
    tray.setToolTip("MiMi 桌面宠物")
    tray.show()
    return tray
