from pet.head_follow import HeadFollow


def _hf(**kw):
    # 总 60 帧：入环 12（正面→最左）+ 闭环 48（左→上→右→下）
    return HeadFollow(total_frames=60, entry_frames=12, **kw)


def test_mouse_angle_screen_coords():
    assert HeadFollow.mouse_angle((0, 0), (10, 0)) == 0      # 右
    assert HeadFollow.mouse_angle((0, 0), (0, -10)) == 90    # 上（屏幕y向下）
    assert HeadFollow.mouse_angle((0, 0), (-10, 0)) == 180   # 左
    assert HeadFollow.mouse_angle((0, 0), (0, 10)) == 270    # 下


def test_target_loop_pos_quadrants():
    hf = _hf()
    assert hf.target_loop_pos(180) == 0    # 左 = 闭环段起点
    assert hf.target_loop_pos(90) == 12    # 上 = 1/4
    assert hf.target_loop_pos(0) == 24     # 右 = 1/2
    assert hf.target_loop_pos(270) == 36   # 下 = 3/4


def test_enter_then_track():
    hf = _hf()
    hf.tick(0.05, (0, 0), (500, 0))         # 首帧仅记录鼠标位置，不触发
    assert hf.phase == "off"
    hf.tick(0.05, (0, 0), (450, -40))       # 鼠标动了才进入
    assert hf.phase == "entering"
    idx = 0
    for i in range(30):                     # 每次移动鼠标保持"活跃"
        idx = hf.tick(0.05, (0, 0), (500, -i * 5))
    assert hf.phase == "tracking"
    assert idx >= 12                        # 已进入闭环段帧


def test_deadzone_holds_pose():
    hf = _hf()
    for i in range(30):
        hf.tick(0.05, (0, 0), (500, -i * 5))
    pos_before = hf.loop_pos
    hf.tick(0.05, (0, 0), (10, -10))        # 鼠标进入死区（默认半径80）
    assert hf.loop_pos == pos_before


def test_idle_timeout_exits_to_off():
    hf = _hf(idle_timeout=0.2)
    for i in range(30):                     # 先移动进入跟踪
        hf.tick(0.05, (0, 0), (500, -i * 5))
    assert hf.phase == "tracking"
    for _ in range(200):                    # 鼠标保持不动
        hf.tick(0.05, (0, 0), (500, 0))
    assert hf.phase == "off"


def test_mouse_move_during_exit_resumes_tracking():
    hf = _hf(idle_timeout=0.2)
    for i in range(30):
        hf.tick(0.05, (0, 0), (500, -i * 5))
    for _ in range(10):                     # 静止进入退出流程
        hf.tick(0.05, (0, 0), (500, 0))
    assert hf.phase in ("exiting", "off")
    hf.tick(0.05, (0, 0), (200, -300))      # 鼠标又动了
    assert hf.phase in ("tracking", "entering")


def test_stationary_mouse_never_activates():
    hf = _hf()
    for _ in range(100):
        hf.tick(0.05, (0, 0), (500, 0))
    assert hf.phase == "off"
