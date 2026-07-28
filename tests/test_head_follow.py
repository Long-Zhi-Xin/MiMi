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


def test_clamp_angle_bottom_arc():
    hf = _hf()                              # 默认 down_clamp_deg=55
    assert hf.clamp_angle(270) == 215       # 正下方 → 贴到左边界
    assert hf.clamp_angle(250) == 215       # 偏左的低头角 → 左边界
    assert hf.clamp_angle(300) == 325       # 偏右的低头角 → 右边界
    assert hf.clamp_angle(90) == 90         # 正上方不受影响
    assert hf.clamp_angle(180) == 180       # 正左不受影响


def test_clamp_angle_disabled_when_zero():
    hf = _hf(down_clamp_deg=0)
    assert hf.clamp_angle(270) == 270


def test_tracking_clamps_mouse_below_head():
    hf = _hf()
    for i in range(30):                     # 先移动进入跟踪
        hf.tick(0.05, (0, 0), (500, -i * 5))
    assert hf.phase == "tracking"
    idx = 0
    for i in range(60):                     # 鼠标始终在头正下方（保持活跃）
        idx = hf.tick(0.05, (0, 0), (0, 500 + i * 5))
    expected = hf.entry + int(hf.target_loop_pos(215)) % hf.loop
    assert idx == expected                  # 停在 215° 的帧而非 270° 的帧
    assert idx != hf.entry + int(hf.target_loop_pos(270)) % hf.loop


# ---------- 触发半径：只在猫头附近才跟随 ----------


def test_far_moving_mouse_never_engages():
    hf = _hf(engage_radius=320)
    for i in range(50):                     # 鼠标一直在动，但距离≈600px
        hf.tick(0.05, (0, 0), (600, -i * 5))
    assert hf.phase == "off"


def test_mouse_within_radius_engages():
    hf = _hf(engage_radius=320)
    hf.tick(0.05, (0, 0), (200, 0))         # 首帧只记录位置
    hf.tick(0.05, (0, 0), (190, -10))       # 动了且距离 < 320
    assert hf.phase == "entering"


def test_tracking_far_jump_exits_and_stays_out():
    hf = _hf(engage_radius=320)
    for i in range(30):                     # 在半径内进入跟踪
        hf.tick(0.05, (0, 0), (200, -i * 5))
    assert hf.phase == "tracking"
    phases = []
    for i in range(80):                     # 跳到 600px 外且持续移动
        hf.tick(0.05, (0, 0), (600 + i * 3, -(i % 7)))
        phases.append(hf.phase)
    assert phases[0] == "exiting"           # 超出滞回半径立即优雅回正
    assert "tracking" not in phases and "entering" not in phases  # 远处移动不恢复
    assert hf.phase == "off"                # 最终回正完成


def test_return_within_radius_resumes():
    hf = _hf(engage_radius=320)
    for i in range(30):
        hf.tick(0.05, (0, 0), (200, -i * 5))
    assert hf.phase == "tracking"
    hf.tick(0.05, (0, 0), (600, 0))         # 跳远 → 退出
    assert hf.phase == "exiting"
    hf.tick(0.05, (0, 0), (250, -20))       # 回到半径内且在动 → 恢复
    assert hf.phase in ("tracking", "entering")


def test_default_engage_radius_is_effectively_unlimited():
    hf = _hf()                              # 不传 engage_radius → 旧行为
    hf.tick(0.05, (0, 0), (5000, 0))
    hf.tick(0.05, (0, 0), (4900, -100))
    assert hf.phase == "entering"


# ---------- 双带模型：低仰角走水平带，高仰角走环形带 ----------


def _hf2(**kw):
    # ring 60(入环12) + 水平带 clip: h_left=20, h_right=80, 共100帧
    from pet.head_follow import HeadFollow
    return HeadFollow(total_frames=60, entry_frames=12,
                      h_total=100, h_left=20, h_right=80, **kw)


def test_elevation_math():
    from pet.head_follow import HeadFollow
    assert HeadFollow.elevation((0, 0), (100, -100)) == 45.0   # 右上45°
    assert HeadFollow.elevation((0, 0), (100, 0)) == 0.0       # 水平
    assert HeadFollow.elevation((0, 0), (-100, 100)) == -45.0  # 左下45°


def test_low_elevation_uses_h_band():
    hf = _hf2()
    for i in range(60):
        f = hf.tick(0.05, (0, 0), (400 + i * 3, -20))   # 近水平右侧
    assert hf.band == "h"
    assert f > 50            # 目标在带右半（h_left+0.5带宽以上）


def test_high_elevation_uses_ring_band():
    hf = _hf2()
    for i in range(60):
        hf.tick(0.05, (0, 0), (100 + i, -500))          # 高仰角
    assert hf.band == "ring"


def test_band_switch_goes_through_front():
    hf = _hf2()
    for i in range(60):
        hf.tick(0.05, (0, 0), (400 + i, -20))           # 先水平带
    assert hf.band == "h"
    phases = set()
    for i in range(200):
        hf.tick(0.05, (0, 0), (100 + (i % 3), -500))    # 突然高仰角
        phases.add(hf.phase)
    assert hf.band == "ring"
    assert "exiting" in phases                          # 经过退出（回正）再换带


def test_no_h_band_configured_always_ring():
    from pet.head_follow import HeadFollow
    hf = HeadFollow(total_frames=60, entry_frames=12)
    for i in range(60):
        hf.tick(0.05, (0, 0), (400 + i, -10))
    assert hf.band == "ring"


# ---------- 锚点式移动检测：慢速连续移动算“在动”，有界抖动算静止 ----------


def test_slow_continuous_motion_counts_as_moving():
    # 鼠标每 tick 只移 1px（低于单帧 2px 阈值），锚点累积应识别为“在动”→ 进入跟随
    hf = _hf()
    for i in range(40):
        hf.tick(0.05, (0, 0), (400 + i, 0))
    assert hf.phase in ("entering", "tracking")


def test_tiny_jitter_around_point_still_idles():
    # 在锚点 ±1px 抖动（非单调），累积不超阈值 → 视为静止，idle_timeout 后回正到 off
    hf = _hf(idle_timeout=0.3)
    # 先用明确移动进入跟踪
    for i in range(20):
        hf.tick(0.05, (0, 0), (400 + i * 5, -i * 3))
    assert hf.phase in ("tracking", "entering")
    # 然后只在一点附近 ±1px 抖动
    jit = [0, 1, 0, -1, 1, 0, -1, 0]
    for k in range(200):
        hf.tick(0.05, (0, 0), (500 + jit[k % len(jit)], 0 + jit[(k + 3) % len(jit)]))
    assert hf.phase == "off"
