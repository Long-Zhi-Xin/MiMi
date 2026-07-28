from pet.click_arbiter import ClickArbiter


def _collect(arb, seq):
    """seq: [(方法名, dt), ...]，返回触发的动作列表"""
    out = []
    for name, dt in seq:
        act = getattr(arb, name)() if name != "tick" else arb.tick(dt)
        if act:
            out.append(act)
    return out


def test_single_click_fires_pet_after_window():
    arb = ClickArbiter(double_window=0.25, cooldown=2.0)
    acts = _collect(arb, [("press", 0), ("release", 0)] + [("tick", 0.05)] * 6)
    assert acts == ["pet"]


def test_double_click_starts_drag_not_pet():
    arb = ClickArbiter(double_window=0.25, cooldown=2.0)
    acts = _collect(arb, [("press", 0), ("release", 0), ("tick", 0.1),
                          ("double", 0)])
    assert acts == ["drag_begin"]
    assert arb.dragging
    assert _collect(arb, [("release", 0)]) == ["drag_end"]
    assert not arb.dragging


def test_pet_cooldown():
    arb = ClickArbiter(double_window=0.25, cooldown=2.0)
    a1 = _collect(arb, [("press", 0), ("release", 0)] + [("tick", 0.05)] * 6)
    a2 = _collect(arb, [("press", 0), ("release", 0)] + [("tick", 0.05)] * 6)
    assert a1 == ["pet"] and a2 == []                    # 冷却中
    a3 = _collect(arb, [("tick", 0.5)] * 4 +             # 再等2秒
                       [("press", 0), ("release", 0)] + [("tick", 0.05)] * 6)
    assert a3 == ["pet"]


def test_click_during_drag_ignored():
    arb = ClickArbiter(double_window=0.25, cooldown=2.0)
    _collect(arb, [("press", 0), ("release", 0), ("double", 0)])
    assert _collect(arb, [("press", 0)]) == []           # 拖拽中press不生成新动作
