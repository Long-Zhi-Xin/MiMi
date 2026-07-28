from pathlib import Path

from pet.animator import Animator
from pet.assets import Clip


def _clip(kind="loop", frames=4, fps=10):
    return Clip("c", Path("."), frames, fps, kind, 0, "front", (1, 1), (0, 1))


def test_loop_wraps():
    a = Animator(_clip())
    assert a.tick(0.05) == 0     # t=0.5帧
    assert a.tick(0.30) == 3     # t=3.5帧
    assert a.tick(0.10) == 0     # t=4.5帧 → 回卷


def test_once_clamps_and_finishes():
    a = Animator(_clip(kind="once"))
    a.tick(1.0)
    assert a.finished
    assert a.tick(0.1) == 3
