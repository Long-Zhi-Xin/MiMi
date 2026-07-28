# -*- mode: python ; coding: utf-8 -*-
# MiMi 桌面宠物打包配置（onedir + 无控制台）。
# assets/ 不经 datas 打进包内：保持外置（exe 同目录），用户可自行查看/替换素材，
# 发布布局由 build.ps1 负责拷贝 assets 并压 zip。

a = Analysis(
    ['../main.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 运行时仅需 PySide6；素材处理链（numpy/scipy/rembg/onnxruntime/PIL 等）全部排除
    excludes=['numpy', 'PIL', 'scipy', 'rembg', 'onnxruntime', 'cv2',
              'matplotlib', 'tkinter', 'pytest'],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='MiMi',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon='mimi.ico',
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='MiMi',
)
