import random

from pet.states import Behavior


def _b(seed=7):
    return Behavior(screen=(1920, 1080), pet_size=(300, 400), rng=random.Random(seed))


def test_starts_idle_at_bottom_center_area():
    b = _b()
    assert b.state == "idle"
    x, y = b.pos
    assert 0 <= x <= 1920 - 300 and y == 1080 - 400


def test_idle_expires_into_walk_with_target_inside_screen():
    b = _b()
    for _ in range(int(120 / 0.05)):        # 最长待机 60s，翻倍推进必然切走
        b.tick(0.05)
        if b.state == "walk":
            break
    assert b.state == "walk"
    tx, ty = b.target
    assert 0 <= tx <= 1920 - 300 and 0 <= ty <= 1080 - 400


def test_walk_moves_towards_target_and_arrives_back_to_idle():
    b = _b()
    while b.state != "walk":
        b.tick(0.05)
    start = b.pos
    b.tick(0.05)
    d0 = abs(b.target[0] - start[0]) + abs(b.target[1] - start[1])
    d1 = abs(b.target[0] - b.pos[0]) + abs(b.target[1] - b.pos[1])
    assert d1 < d0                          # 在靠近目标
    for _ in range(int(600 / 0.05)):
        b.tick(0.05)
        if b.state == "idle":
            break
    assert b.state == "idle"


def test_walk_clip_matches_direction():
    b = _b()
    while b.state != "walk":
        b.tick(0.05)
    expect = "walk_left" if b.target[0] < b.pos[0] else "walk_right"
    assert b.current_clip == expect


def test_idle_uses_idle_clip():
    b = _b()
    assert b.current_clip == "idle_sit"


def test_wander_disabled_stays_idle_forever():
    # 一期定稿：wander=False 时待机计时器永不触发走动，位置纹丝不动
    b = Behavior(screen=(1920, 1080), pet_size=(300, 400),
                 rng=random.Random(7), wander=False)
    start = b.pos
    for _ in range(5000):                   # 5000*0.05s=250s，远超最长待机 60s
        b.tick(0.05)
    assert b.state == "idle"
    assert b.pos == start
    assert b.current_clip == "idle_sit"
