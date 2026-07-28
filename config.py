"""一期运行参数（二期引入 config.json 后此处只留默认值）"""
TICK_MS = 33                 # ~30fps
HEAD_ANCHOR_RATIO = 0.28     # 头部中心 ≈ 窗口顶部往下 28%（跟随原点/死区圆心）
DEADZONE_PX = 80
ENGAGE_RADIUS_PX = 640       # 鼠标进入猫头周围此半径才触发跟随（显示像素；退出为 1.25 倍≈800px）
IDLE_TIMEOUT_S = 10.0
DOWN_CLAMP_DEG = 55.0        # 环带低头限制：正下方±55°内夹到边界（低头姿态不自然）
ELEV_BAND_DEG = 20.0         # 仰角小于此值用水平转头带（仅 H_BAND_ENABLED 时生效）
H_BAND_ENABLED = False       # 最终结论：切换优化后用户仍评估为卡顿，永久关闭；只用环形带（代码/测试保留）
BAND_DWELL_S = 0.8           # 换带完成后的防抖时长：期间抑制仰角失配触发的再换带
DISPLAY_SCALE = 0.40         # 显示缩放：素材500px高 → 屏幕上约200px
WANDER_ENABLED = False       # 一期定稿：小猫原地不动（二期吃喝行为会重新引入移动）
