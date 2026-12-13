<div align="center">

# 🐱 MiMi 桌面宠物

**一只会盯着你鼠标看的狸花白小猫，常驻你的 Windows 桌面。**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![PySide6](https://img.shields.io/badge/GUI-PySide6-green.svg)](https://www.qt.io/)
[![Tests](https://img.shields.io/badge/tests-pytest-brightgreen.svg)](tests/)

</div>

---

## ✨ 项目简介

MiMi 是一个基于 **PySide6 (Qt6)** 的 Windows 桌面宠物应用。屏幕底部坐着一只小猫，它会**实时、平滑地用头和眼睛跟随你的鼠标**——无论鼠标在屏幕的哪个方向，小猫都会自然地望向那里。

它的头眼跟随不依赖实时骨骼动画或物理模拟，而是**「姿态网格 + 方向角映射」**：离线准备一张「水平角 × 俯仰角」的转头姿势网格，运行时把鼠标相对猫头的方向换算成 `(yaw, pitch)`，在网格里查出相邻的几帧按权重合成。响应快慢由一根弹簧决定，所以没有固定的“入环”过程。

网格素材是一条链：一段从正前抬头到最高的视频当中间列，再从这一列上的几个真实帧出发，各向左、向右转头作为各行。**每段视频的首帧就是上一段的真实帧**，片段之间本来就对得上，不要求生成模型精确停在哪个姿势上；行与行之间再用光流对齐混合补出中间行（行距约 2°，鼠标停在两行之间看到的也是清楚的单个头），结点处也用光流变形接缝。

> 旧版的「环形扫视帧带」方案仍保留在代码和素材里，素材库没有姿态网格（`manifest.json` 无 `gaze` 段）时自动回退。

> 🖼️ 效果图占位：欢迎在 `assets/` 截一张小猫跟随鼠标的动图替换此处。
> ![demo](assets/idle_v2/frame_000.webp)

---

## 🎯 功能特性

- 👀 **全向头眼跟随**：鼠标移动时，小猫的头和眼睛实时转向鼠标方向；弹簧平滑，跟手但不生硬。
- 🧩 **姿态网格**：39 行俯仰 × 5 列水平（偏航 ±75°、俯仰 0~80°，行距约 2°）。其中 13 行和中间列是视频里的真实转头帧，其余 26 行由相邻两行光流对齐混合得到；结点处用光流变形接缝，跨过去不跳变。
- 🔁 **无跳变切换**：待机 ↔ 跟随 ↔ 摸摸之间交叉淡化，几段素材共用同一张画布和脚底锚点；切换前后总是同一个姿势（开始跟随时头从正面起步，摸摸 / 拖拽前头先转回正面），不会出现两个头叠在一起的画面。
- 🖱️ **不挡操作**：光标不在猫身上时，点击和拖拽直接落到下层窗口；只有猫的轮廓内才算点中它。
- 🐾 **摸摸互动**：单击小猫，它会眯眼蹭你（需 `pet_react_v2` / `pet_react` 素材在库；缺失时仅控制台提示）。
- ✊ **拖拽摆放**：双击并按住，把小猫拎到屏幕任意位置，透明区域不算命中。
- 🧘 **走/坐状态**：随机移动 + 待机呼吸循环动画（默认关闭移动，见配置）。
- 🔍 **三档尺寸**：小 / 中 / 大，托盘一键切换，脚底位置保持不变。
- 🚀 **开机自启**：托盘勾选，自动写入 Windows 注册表。
- 🖥️ **HiDPI / 多显示器适配**：Windows 显示缩放下不模糊，多屏主屏原点正确处理。
- 🎬 **可替换素材**：动画是外置序列帧（WebP / PNG），可用素材管线换成自己的形象。
- 🧪 **架构清晰**：纯逻辑层与 Qt 渲染层分离，核心算法可单元测试。

---

## 🧰 技术栈

| 用途 | 技术 |
|---|---|
| GUI 框架 | [PySide6](https://www.qt.io/) (Qt for Python) ≥ 6.6 |
| 语言 | Python ≥ 3.10（PEP 604 联合类型语法） |
| 素材处理 | [NumPy](https://numpy.org/)、[SciPy](https://scipy.org/)、[Pillow](https://python-pillow.org/)、[scikit-image](https://scikit-image.org/)（光流） |
| AI 抠图（可选） | [rembg](https://github.com/danielgatis/rembg) + [onnxruntime](https://onnxruntime.ai/) |
| 视频抽帧 | [ffmpeg](https://ffmpeg.org/)（外部命令） |
| 测试 | [pytest](https://pytest.org/) |
| 打包 | [PyInstaller](https://pyinstaller.org/) |

> 素材处理依赖（numpy/scipy/Pillow/scikit-image/rembg/onnxruntime）**仅在生成素材时需要**；打包后的程序运行时只需 PySide6。

---

## 📦 安装与运行

### 方式一：从源码运行（推荐开发者）

**前置要求**：Windows 10/11、Python 3.10+。仓库已自带真实素材与占位素材，开箱即用。

```bash
# 1. 克隆
git clone https://github.com/Long-Zhi-Xin/MiMi.git
cd MiMi

# 2. 创建并激活虚拟环境
python -m venv .venv
.venv\Scripts\activate          # Windows PowerShell

# 3. 安装依赖
pip install -r requirements.txt

# 4. 运行
python main.py
```

启动后小猫会出现在主屏底部居中。把鼠标移到它附近，它会盯着你看。

<details>
<summary><b>💡 提示：素材回退机制</b></summary>

程序启动时按 `assets/manifest.json` → `assets_dev/manifest.json` 的顺序查找：

- 命中 `assets/` → 使用真实小猫素材（狸花白田园猫）；
- 否则回退到 `assets_dev/` 的简笔猫占位素材（由 `tools/make_dev_assets.py` 生成）；
- 两者都没有 → 提示运行 `python tools/make_dev_assets.py`。

因此普通用户克隆后**无需跑素材管线**即可直接运行。

</details>

### 方式二：下载打包版（普通用户）

前往 [Releases](../../releases) 下载 `MiMi-桌面宠物-win64.zip`，解压后双击 **`MiMi.exe`** 即可。请保持 `assets/` 文件夹与 `MiMi.exe` 在同一目录。

---

## 🎮 使用方法

| 操作 | 效果 |
|---|---|
| 移动鼠标 | 头眼跟随鼠标（小猫在屏幕底部时覆盖整屏）；光标静止 4 秒后回正 |
| **单击** 小猫 | 摸摸它，眯眼蹭你（需摸摸素材） |
| **双击并按住拖动** | 把小猫拎到任意位置 |
| 光标不在猫身上 | 点击、拖拽直接穿到下层窗口，小猫不挡操作 |
| 托盘 **右键** → 暂停 | 停止所有动画 |
| 托盘 → 大小 | 切换 小 / 中 / 大 三档 |
| 托盘 → 开机自启 | 开机自动启动 |
| 托盘 → 退出 | 关闭程序 |

---

## 📁 项目结构

```
MiMi/
├── main.py              # 入口：装配模块、主循环、事件编排
├── config.py            # 启动期参数与算法阈值（默认值）
├── requirements.txt     # Python 依赖
├── pytest.ini
├── pet/                 # 应用主包
│   ├── assets.py        #   Clip / Gaze 数据类 + manifest 解析（惰性）
│   ├── animator.py      #   时间驱动帧播放器（loop/once）
│   ├── states.py        #   行为状态机 idle↔walk（纯逻辑）
│   ├── gaze.py          #   姿态网格头眼跟随：PoseGrid 插值 + GazeTracker 弹簧（核心算法）
│   ├── head_follow.py   #   旧版环形帧带跟随（回退方案，纯逻辑）
│   ├── click_arbiter.py #   单击/双击/拖拽判定（纯逻辑）
│   ├── window.py        #   透明置顶窗口 + 图层合成 + 交叉淡化 + alpha 命中 + 鼠标穿透
│   ├── tray.py          #   系统托盘菜单
│   ├── config_store.py  #   config.json 原子读写
│   └── autostart.py     #   开机自启（Windows 注册表）
├── tools/               # 素材管线
│   ├── build_pose_chain.py  # 姿态网格：首帧相接的转头视频 → 抠像 / 配准 / 取帧 / 合成中间行 → 序列帧 + manifest
│   ├── process_clip.py     # 旧版：绿幕 mp4 → 抠图 → 对齐 → 缩放 → 入库
│   └── make_dev_assets.py  # 生成简笔猫占位素材
├── tests/               # pytest 单元测试
├── packaging/           # PyInstaller 打包配置与脚本
│   ├── MiMi.spec
│   └── build.ps1
├── assets/              # 真实小猫素材（序列帧 + manifest.json）
│   ├── gaze/            #   姿态网格片段（k_结点 / h_水平过渡）
│   └── idle_v2/ …       #   与网格同画布的待机、摸摸；旧版剪辑也保留在这里
├── assets_dev/          # 占位素材（简笔猫）
└── docs/                # 文档
    ├── 项目架构与模块说明.md   # 模块/API/配置详解
    └── 素材制作指南.md        # 姿态网格与旧版素材的生成与处理
```

> 深入了解各模块职责、关键 API、数据结构与配置项，请阅读 [`docs/项目架构与模块说明.md`](docs/项目架构与模块说明.md)。

---

## ⚙️ 配置

### 运行时设置（`config.json`）

由托盘操作自动持久化，普通用户无需手改。当前字段：

| 字段 | 说明 |
|---|---|
| `display_scale` | 当前尺寸档（`0.30` / `0.40` / `0.55`，对应小/中/大） |

删除 `config.json` 即恢复默认值。

### 启动期参数（`config.py`）

调整跟随手感与渲染行为，需改代码后重启。常用项：

| 参数 | 默认 | 说明 |
|---|---|---|
| `TICK_MS` | 16 | 主循环周期（≈60fps） |
| `GAZE_DISTANCE_RATIO` | 0.32 | 猫到屏幕的虚拟距离 = 主屏高度 × 此值：光标在屏幕顶端正中时约仰头 68°，越小转得越猛 |
| `GAZE_OMEGA` | 16.0 | 跟随弹簧刚度：越大越“跟手”（16 ≈ 0.25s 完成八成） |
| `GAZE_REST_OMEGA` | 6.0 | 光标静止后的回正速度，比跟随慢 |
| `STILL_HOLD_S` | 4.0 | 光标静止多久后回正 |
| `GAZE_ENGAGE_RATIO` | 0.62 | 鼠标进入「主屏对角线 × 此值」的半径才触发跟随（小猫在屏幕底部时就是整屏） |
| `FADE_S` | 0.1 | 待机 / 跟随 / 摸摸之间切换的交叉淡化时长 |
| `FADE_MOVE_DEG` | 12.0 | 交叉淡化提前走完的幅度：开始跟随后头一转开这么多度，旧的待机画面就不再保留，不会和转过去的头叠在一起 |
| `CLICK_THROUGH` | True | 光标不在猫身上时整窗鼠标穿透 |
| `DISPLAY_SCALE` | 0.40 | 默认显示缩放 |
| `WANDER_ENABLED` | False | 是否随机走动（默认关闭，原地待机） |

旧版环形帧带的参数（`ENGAGE_RADIUS_PX`、`DEADZONE_PX`、`IDLE_TIMEOUT_S`、`DOWN_CLAMP_DEG` 等）只在回退到旧素材时生效。

完整参数表与算法阈值见 [`docs/项目架构与模块说明.md`](docs/项目架构与模块说明.md#四配置说明)。

---

## 🎬 自定义素材

### 换一套姿态网格（推荐）

1. 准备一张正前平视的**根图**，再生成 **29 段视频**（纯绿幕、镜头固定、只动头、每段只给首帧）：1 段从根图抬头到最高，13 行各向左、向右转头，再加待机、摸摸各 1 段。每段的首帧取上一段的真实帧——生成规范、提示词模板与验收方法见 [`docs/素材制作指南.md`](docs/素材制作指南.md)；
2. 按约定文件名放进 `raw/pose_grid/gen3/`，分两步跑素材链：

   ```bash
   python tools/build_pose_chain.py --export-first    # 分析抬头那段，导出各行转头视频的首帧
   # ……用导出的首帧生成 26 段转头视频（每段出 2~3 条备选）……
   python tools/build_pose_chain.py                   # 抠像 → 配准 → 取帧 → 接缝 → 合成中间行 → 入库（20 核机器实测约 40 分钟）
   ```

3. 处理结果写进 `assets/gaze/`、`assets/idle_v2/`、`assets/pet_react_v2/` 并在 `manifest.json` 登记 `gaze` 段，重新 `python main.py` 即生效。先看 `raw/pose_grid/gen3/preview_*.png` 确认再入库。日志里每段视频一行；`[warn]` 有三种——首帧色差偏大、首帧里猫的大小或位置变了（生成器偶尔把猫竖向拉长约 9%）、耳尖被画面上边切到——带 `[warn]` 的建议换备选重生成那一段。最后一行另报成品的轮廓离画布四条边有多近，贴边会单独提醒。

### 只换单段动画（旧版链路）

想换成你自己的猫咪形象？素材由 `tools/process_clip.py` 从绿幕视频离线生成：

1. 用 AI 视频工具（如即梦）生成纯绿色背景的猫咪动画（规范见 [`docs/素材制作指南.md`](docs/素材制作指南.md)）；
2. 用素材管线处理成透明序列帧：

   ```bash
   python tools/process_clip.py raw/your_clip.mp4 --name idle_sit \
       --kind loop --fps 12 --key ai --out assets
   ```

3. 处理完成后元数据自动写入 `assets/manifest.json`，重新 `python main.py` 即生效。

支持的抠图方式：`--key bg`（色度，快）、`--key ai`（rembg，质量最好）、`--key legacy`（纯绿）。

> 序列帧格式由 `manifest.json` 里每个剪辑的 `ext` 决定（`webp` 或 `png`）。姿态网格默认输出 WebP（体积约为 PNG 的十分之一），依赖 PySide6 自带的 Qt WebP 图片插件；打包时注意别把它排除掉。

---

## 🏗️ 打包发布

```powershell
cd packaging
.\build.ps1
# 产出：dist/MiMi/（exe + _internal + assets + 使用说明.txt）
#      dist/MiMi-桌面宠物-win64.zip
```

打包配置仅保留 PySide6 运行时，排除素材处理链以缩小体积；`assets/` 保持外置便于替换。

---

## 🧪 测试

核心逻辑模块（姿态网格跟随、旧版环形跟随、状态机、点击判定、帧播放、素材解析、素材链、配置、自启）均有单元测试，纯逻辑层不依赖 Qt。窗口的图层合成与命中判定在 offscreen 平台下测试，不需要真实屏幕。

```bash
pytest            # 运行 tests/ 下全部用例
```

---

## 🤝 贡献

欢迎各种形式的贡献！请先阅读：

- [贡献指南](CONTRIBUTING.md) —— 开发环境、编码约定、提交流程
- [行为准则](CODE_OF_CONDUCT.md)
- [架构与模块说明](docs/项目架构与模块说明.md) —— 改代码前必读

快速上手：克隆 → `pip install -r requirements.txt` → `python main.py`。提 PR 前确保 `pytest` 通过，并按 [PR 模板](.github/PULL_REQUEST_TEMPLATE.md) 填写说明。

---

## 📄 许可证

本项目基于 [**MIT License**](LICENSE) 开源，欢迎自由使用、修改和分发。

仓库内 `assets/` 与 `assets_dev/` 中的素材图像（源自真实猫咪照片的 AI 生成内容）随项目以相同 MIT 条款一并提供。

---

## 🙏 致谢

- [PySide6 / Qt](https://www.qt.io/) —— 强大的跨平台 GUI 框架
- [rembg](https://github.com/danielgatis/rembg) 与 [onnxruntime](https://onnxruntime.ai/) —— AI 抠图
- [NumPy](https://numpy.org/) / [SciPy](https://scipy.org/) / [Pillow](https://python-pillow.org/) —— 图像处理基石
- 所有愿意给小猫一个桌面归宿的用户与贡献者 ❤️

---

<div align="center">

**如果 MiMi 让你会心一笑，欢迎给个 ⭐ Star！**

</div>
