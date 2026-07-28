"""开机自启：HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run。
注册表访问抽象为 reg 对象（set/get/delete），便于测试注入。"""
import sys
from pathlib import Path

APP_NAME = "MiMiDesktopPet"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class WinReg:
    """真实注册表实现（仅 Windows）"""

    def set(self, name, value):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    def get(self, name):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                return winreg.QueryValueEx(k, name)[0]
        except OSError:
            return None

    def delete(self, name):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, name)
        except OSError:
            pass


def enable(reg, entry_script) -> None:
    if getattr(sys, "frozen", False):
        # 冻结（PyInstaller）时 exe 自身即入口，直接写 exe 路径
        reg.set(APP_NAME, f'"{Path(sys.executable).resolve()}"')
        return
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = pyw if pyw.exists() else Path(sys.executable)
    reg.set(APP_NAME, f'"{exe}" "{Path(entry_script).resolve()}"')


def disable(reg) -> None:
    reg.delete(APP_NAME)


def is_enabled(reg) -> bool:
    return reg.get(APP_NAME) is not None
