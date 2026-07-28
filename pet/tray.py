"""系统托盘：暂停/大小/开机自启/退出。"""
from PySide6.QtGui import QAction, QActionGroup, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

SIZES = {"小": 0.30, "中": 0.40, "大": 0.55}


def make_tray(parent, icon_path, on_toggle_pause, on_set_scale,
              current_scale, on_toggle_autostart, autostart_on) -> QSystemTrayIcon:
    tray = QSystemTrayIcon(QIcon(str(icon_path)), parent)
    menu = QMenu(parent)
    pause = QAction("暂停", menu, checkable=True)
    pause.toggled.connect(on_toggle_pause)
    menu.addAction(pause)

    size_menu = menu.addMenu("大小")
    group = QActionGroup(size_menu)
    for label, s in SIZES.items():
        a = QAction(label, size_menu, checkable=True)
        a.setChecked(abs(s - current_scale) < 0.01)
        a.triggered.connect(lambda _, v=s: on_set_scale(v))
        group.addAction(a)
        size_menu.addAction(a)

    auto = QAction("开机自启", menu, checkable=True)
    auto.setChecked(autostart_on)

    def _toggle_autostart(checked):
        try:
            on_toggle_autostart(checked)
        except OSError as e:             # 注册表写失败：回滚勾选，blockSignals 防重入
            print(f"[tray] 开机自启设置失败：{e}")
            auto.blockSignals(True)
            auto.setChecked(not checked)
            auto.blockSignals(False)

    auto.toggled.connect(_toggle_autostart)
    menu.addAction(auto)

    menu.addSeparator()
    quit_ = QAction("退出", menu)
    quit_.triggered.connect(QApplication.instance().quit)
    menu.addAction(quit_)
    tray.setContextMenu(menu)
    tray.setToolTip("MiMi 桌面宠物")
    tray.show()
    return tray
