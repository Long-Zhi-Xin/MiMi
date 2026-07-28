import sys

from pet import autostart


class FakeReg:
    def __init__(self):
        self.values = {}

    def set(self, name, value):
        self.values[name] = value

    def get(self, name):
        return self.values.get(name)

    def delete(self, name):
        self.values.pop(name, None)


def test_enable_writes_command(tmp_path):
    reg = FakeReg()
    autostart.enable(reg, entry_script=tmp_path / "main.py")
    cmd = reg.get(autostart.APP_NAME)
    assert "pythonw" in cmd.lower() and "main.py" in cmd


def test_enable_frozen_writes_exe_only(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    exe = tmp_path / "MiMi.exe"
    monkeypatch.setattr(sys, "executable", str(exe))
    reg = FakeReg()
    autostart.enable(reg, entry_script=tmp_path / "main.py")
    cmd = reg.get(autostart.APP_NAME)
    assert cmd == f'"{exe.resolve()}"'
    assert "main.py" not in cmd and "python" not in cmd.lower()


def test_is_enabled_roundtrip(tmp_path):
    reg = FakeReg()
    assert not autostart.is_enabled(reg)
    autostart.enable(reg, entry_script=tmp_path / "main.py")
    assert autostart.is_enabled(reg)
    autostart.disable(reg)
    assert not autostart.is_enabled(reg)
