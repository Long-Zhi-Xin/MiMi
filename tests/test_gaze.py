import random

from pet.gaze import GazeTracker, PoseGrid

YAWS = [-80, -40, 0, 40, 80]
PITCHES = [35, 0, -25]                 # 行 0 最仰 → 行 2 最俯


def _grid(h=16, v=16):
    return PoseGrid(YAWS, PITCHES, [[h] * 4 for _ in PITCHES], [[v, v] for _ in YAWS])


def _only(layers):
    assert len(layers) == 1
    return layers[0]


def _close(a, b, eps=1e-3):
    assert [(l.clip, l.frame) for l in a] == [(l.clip, l.frame) for l in b]
    assert all(abs(x.weight - y.weight) < eps for x, y in zip(a, b))


def test_key_pose_is_exact_single_layer():
    for r, p in enumerate(PITCHES):
        for c, y in enumerate(YAWS):
            layer = _only(_grid().resolve(y, p))
            assert (layer.clip, layer.frame, layer.weight) == (f"k_{r}_{c}", 0, 1.0)


def test_row_line_uses_real_horizontal_frame():
    layer = _only(_grid().resolve(-20, 0))            # 行 1，列区间 1（-40→0）正中
    assert (layer.clip, layer.frame, layer.weight) == ("h_1_1", 8, 1.0)


def test_column_line_between_rows_uses_real_vertical_frame():
    layer = _only(_grid().resolve(0, 17.5))           # 列 2（yaw 0），行区间 0 正中
    assert (layer.clip, layer.frame, layer.weight) == ("v_2_0", 8, 1.0)


def test_cell_interior_blends_two_rows_and_never_key_of_wrong_side():
    layers = _grid().resolve(5, 17.5)
    clips = {l.clip for l in layers}
    assert clips == {"v_2_0", "h_0_2", "h_1_2"}       # 靠列线 yaw 0：垂直真实帧 + 上下两行水平帧
    assert abs(sum(l.weight for l in layers) - 1.0) < 1e-9
    far = _grid().resolve(20, 8)                       # 远离列线：只有水平行
    assert {l.clip for l in far} == {"h_0_2", "h_1_2"}


def test_transition_endpoints_resolve_to_key_names():
    left, right = _grid().resolve(40 - 1e-3, 0), _grid().resolve(40 + 1e-3, 0)
    assert _only(left).clip == _only(right).clip == "k_1_3"
    assert _grid().resolve(35, 0) == [*_grid().resolve(35, 0)] and _only(_grid().resolve(35, 0)).clip == "h_1_2"


def test_weights_always_sum_to_one():
    rng = random.Random(7)
    grid = _grid()
    for _ in range(500):
        layers = grid.resolve(rng.uniform(-120, 120), rng.uniform(-60, 60))
        assert abs(sum(l.weight for l in layers) - 1.0) < 1e-9
        assert all(l.weight > 0 for l in layers)


def test_out_of_range_clamps_to_edge_pose():
    edge = _grid().resolve(80, 35)
    assert _grid().resolve(999, 999) == edge
    assert _grid().resolve(-999, -999) == _grid().resolve(-80, -25)


def test_continuous_across_cell_boundaries():
    grid, odd = _grid(), _grid(h=17)                  # 17 帧：单元格中线不落在取整边界上
    _close(odd.resolve(-20 - 1e-6, 10), odd.resolve(-20 + 1e-6, 10))    # 单元格中线：换“较近列线”
    _close(grid.resolve(20, 1e-6), grid.resolve(20, -1e-6))              # 行线（pitch 0）
    _close(grid.resolve(0 + 1e-6, 12), grid.resolve(0 - 1e-6, 12))       # 列线（yaw 0）
    _close(grid.resolve(40 - 1e-6, -10), grid.resolve(40 + 1e-6, -10))   # 列线（yaw 40）


def test_grid_without_vertical_clips_still_works():
    grid = PoseGrid(YAWS, PITCHES, [[16] * 4 for _ in PITCHES], [[None, None] for _ in YAWS])
    layers = grid.resolve(0, 17.5)
    assert {l.clip for l in layers} == {"k_0_2", "k_1_2"}
    assert abs(sum(l.weight for l in layers) - 1.0) < 1e-9


def test_single_row_grid_never_indexes_second_row():
    grid = PoseGrid([-40, 0, 40], [0], [[12, 12]], [[], [], []])
    assert _only(grid.resolve(20, 5)) == _only(grid.resolve(20, 0))


# ---------- GazeTracker ----------

def _tracker(**kw):
    return GazeTracker(YAWS, PITCHES, **kw)


def test_target_direction_quadrants():
    gt = _tracker()
    assert gt.target((0, 0), (250, 0)) == (45.0, 0.0)            # 正右方 distance 处
    assert gt.target((0, 0), (-250, 0))[0] == -45.0              # 左为负
    assert gt.target((0, 0), (0, -250))[1] == 35.0               # 正上方：夹到最仰行
    assert gt.target((0, 0), (0, 60))[1] < 0                     # 下方：俯视
    assert gt.target((0, 0), (5000, -5000)) == (80.0, 35.0)      # 超范围夹到网格边缘


def test_inactive_until_mouse_moves_nearby():
    gt = _tracker()
    assert gt.tick(0.05, (0, 0), (300, -300)) is None            # 未移动过鼠标不触发
    assert gt.tick(0.05, (0, 0), (305, -305)) is not None


def test_converges_to_target_without_overshoot():
    gt = _tracker(noise_amp=0.0)
    gt.tick(0.05, (0, 0), (300, -300))
    for _ in range(60):                                           # 光标停在右上方
        pose = gt.tick(1 / 60, (600, -400), (600, -400))
    assert pose is not None
    assert abs(pose[0] - gt.target((600, -400), (600, -400))[0]) < 0.5
    assert abs(pose[1] - gt.target((600, -400), (600, -400))[1]) < 0.5


def test_responsive_within_a_quarter_second():
    gt = _tracker(noise_amp=0.0)
    gt.tick(0.05, (0, 0), (500, -200))                             # 首帧只记录光标位置
    pose = None
    for i in range(15):                                            # 持续移动，共 0.25 s
        pose = gt.tick(1 / 60, (0, 0), (503 + 3 * i, -200))
    assert pose[0] > 0.8 * gt.target((0, 0), (545, -200))[0]       # 大角度转头已完成八成


def test_stationary_mouse_then_returns_to_center_and_off():
    gt = _tracker(idle_timeout=0.2, noise_amp=0.0)
    gt.tick(0.05, (0, 0), (500, -100))
    for i in range(30):
        gt.tick(1 / 60, (0, 0), (500 + i, -100))
    assert gt.phase == "track"
    pose = (0, 0)
    for _ in range(400):                                           # 光标静止
        pose = gt.tick(1 / 60, (0, 0), (529, -100))
    assert gt.phase == "off" and pose is None


def test_far_mouse_returns_and_move_resumes():
    gt = _tracker(noise_amp=0.0)
    gt.tick(0.05, (0, 0), (500, -100))
    for i in range(30):
        gt.tick(1 / 60, (0, 0), (500 + i, -100))
    assert gt.phase == "track"
    for _ in range(20):
        gt.tick(1 / 60, (0, 0), (5000, -100))                      # 超出 1.25 倍半径
    assert gt.phase == "return"
    gt.tick(1 / 60, (0, 0), (5000, -110))                          # 半径外移动不重新触发
    assert gt.phase == "return"
    gt.reset()                                                     # 拖拽 / 摸摸时外部调用
    assert gt.phase == "off" and gt.tick(1 / 60, (0, 0), (300, -300)) is None


def _tracking(gt):
    gt.tick(0.05, (0, 0), (500, -100))
    for i in range(30):
        gt.tick(1 / 60, (0, 0), (500 + i, -100))
    assert gt.phase == "track"


def test_come_back_turns_head_to_front_quickly_then_off():
    """摸摸 / 拖拽开始前：偏着的头转回正面，不过零；离正面不到 2° 就算到位，不等弹簧真正收敛"""
    gt = _tracker(noise_amp=0.0)
    _tracking(gt)
    assert abs(gt.yaw) + abs(gt.pitch) > 60                          # 头偏着 60° 以上
    poses = []
    for _ in range(60):
        pose = gt.come_back(1 / 60)
        if pose is None:
            break
        poses.append(pose)
    assert gt.phase == "off" and gt.yaw == gt.pitch == 0.0
    assert len(poses) <= 23                                          # 约 0.35 秒到位（自然回正要 1 秒以上）
    assert all(a[0] >= b[0] >= 0.0 and a[1] >= b[1] >= 0.0 for a, b in zip(poses, poses[1:]))
    last = abs(poses[-1][0]) + abs(poses[-1][1])
    assert gt.face_eps <= last < 1.3 * gt.face_eps                  # 最后显示的那帧再走一步就到位：离正面只比阈值远一点
    assert gt.tick(1 / 60, (0, 0), (300, -300)) is None              # 之后和 reset() 一样：先看到鼠标移动才重新跟随
    assert gt.tick(1 / 60, (0, 0), (305, -300)) is not None


def test_come_back_is_noop_when_head_is_already_front():
    gt = _tracker()
    assert gt.come_back(1 / 60) is None and gt.phase == "off"


def test_noise_is_bounded_and_small():
    gt = _tracker(noise_amp=1.2)
    gt.tick(0.05, (0, 0), (500, -100))
    poses = [gt.tick(1 / 60, (0, 0), (505 if i % 2 == 0 else 495, -100)) for i in range(600)]
    assert all(abs(p[0]) <= 80 + 1.2 and abs(p[1]) <= 35 + 1.2 for p in poses)
