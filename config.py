"""一期运行参数（二期引入 config.json 后此处只留默认值）"""
TICK_MS = 33                 # ~30fps
HEAD_ANCHOR_RATIO = 0.28     # 头部中心 ≈ 窗口顶部往下 28%（跟随原点/死区圆心）
DEADZONE_PX = 80
IDLE_TIMEOUT_S = 10.0
DOWN_CLAMP_DEG = 55.0        # 环带低头限制：正下方±55°内夹到边界（低头姿态不自然）
DISPLAY_SCALE = 0.55         # 显示缩放：素材500px高 → 屏幕上约275px
