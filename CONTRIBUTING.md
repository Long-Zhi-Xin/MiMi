# 贡献指南

首先，感谢你愿意为 **MiMi 桌面宠物** 贡献力量！无论是修 Bug、加功能、优化交互，还是改进文档与素材，都非常欢迎。

参与前请先阅读 [行为准则](CODE_OF_CONDUCT.md)，本项目要求所有贡献者遵守其约定。

---

## 0. 先聊聊

- 想提问题：先到 **Discussions** 或翻一遍已有 Issue，避免重复。
- 想做大改动（新行为、新素材类型、重构核心算法）：请**先开 Issue / Discussion 说明设计思路**，达成一致后再动手，避免返工。
- 小修小补（错别字、阈值微调、文档补充）：直接提 PR 即可。

---

## 1. 开发环境准备

### 系统要求

- **Windows 10/11**（核心功能基于 Windows，开机自启依赖注册表；头眼跟随等纯逻辑模块在任意平台可测试）
- **Python 3.10+**（代码使用了 PEP 604 联合类型语法 `int | None`）
- **[ffmpeg](https://ffmpeg.org/)**（仅当你要跑素材管线时需要，需在 PATH 中）

### 搭建步骤

```bash
# 1. 克隆仓库
git clone https://github.com/Long-Zhi-Xin/MiMi.git
cd MiMi

# 2. 创建虚拟环境（推荐）
python -m venv .venv
.venv\Scripts\activate          # Windows PowerShell

# 3. 安装依赖（含运行 + 测试 + 素材管线）
pip install -r requirements.txt
```

> `requirements.txt` 中 `rembg` / `onnxruntime` 仅 AI 抠图（`--key ai`）需要，体积较大。若只做逻辑/UI 开发，可先跳过，色度抠图（`--key bg`）仍可用。

仓库已自带两套素材，开箱即用：

- `assets/` —— 真实小猫素材（狸花白田园猫），程序优先使用；
- `assets_dev/` —— 简笔猫占位素材，`assets/manifest.json` 缺失时自动回退。

所以**直接运行即可，无需先跑素材管线**：

```bash
python main.py
```

---

## 2. 项目结构速览

```
main.py              # 入口：装配各模块、主循环、事件编排
config.py            # 运行参数（一期默认值，config.json 持久化运行时设置）
pet/                 # 应用主包
  assets.py          # Clip / Gaze 数据类 + manifest 解析（惰性，不加载像素）
  animator.py        # 时间驱动帧播放器（loop / once）
  states.py          # 行为状态机 idle↔walk（纯逻辑）
  gaze.py            # 姿态网格头眼跟随：PoseGrid 插值 + GazeTracker 弹簧（纯逻辑，核心算法）
  head_follow.py     # 旧版环形帧带跟随状态机（纯逻辑，回退方案）
  click_arbiter.py   # 单击/双击/拖拽判定（纯逻辑）
  window.py          # 透明置顶窗口 + 图层合成 + 交叉淡化 + alpha 命中 + 鼠标穿透
  tray.py            # 系统托盘菜单
  config_store.py    # config.json 原子读写
  autostart.py       # 开机自启（Windows 注册表）
tools/               # 素材管线
  build_pose_chain.py # 姿态网格：首帧相接的转头视频 → 抠像/配准/取帧/光流合成中间行 → 入库
  process_clip.py    # 旧版单段动画：绿幕 mp4 → 抽帧 → 抠图 → 对齐 → 缩放 → 入库
  make_dev_assets.py # 生成占位素材
tests/               # pytest 单元测试（pet 各模块 + 工具）
packaging/           # PyInstaller 打包配置与脚本
docs/                # 设计文档与素材指南
```

> 详细模块职责、关键 API 与配置项见 [`docs/项目架构与模块说明.md`](docs/项目架构与模块说明.md)。

---

## 3. 编码约定

请让你的代码**读起来像周边已有代码**。本项目有几条不成文的约定：

### 架构边界：纯逻辑 vs Qt

- **行为 / 算法逻辑（`states.py`、`head_follow.py`、`click_arbiter.py`、`animator.py`、`assets.py`、`gaze.py`）刻意不依赖 Qt**，只接收/返回基本数据类型（坐标、帧号）。这是为了：① 可单元测试；② 可移植。
- 新写逻辑请遵循同样边界：**不要在纯逻辑模块里 import PySide6**。
- Qt 相关（窗口、绘制、事件、托盘）集中在 `window.py` / `tray.py` / `main.py`。

### 命名与注释

- 标识符用英文；注释用中文，且**解释「为什么」而非「做什么」**——本项目注释密度偏高，多用来记录踩坑结论与设计权衡（如死区、滞回、锚点选择），请保持这一风格。
- 模块顶部 docstring 一句话点明职责与边界。

### 配置

- 运行时用户可改的设置（如显示缩放）走 `config.json` + `ConfigStore`；
- 启动期参数、算法阈值走 `config.py` 的常量，并在注释里写明单位与实测取值理由。
- **不要**把 `config.json`（运行时文件）提交进仓库，它已在 `.gitignore` 中。

### 帧带与坐标空间约定

改动 `head_follow.py` 前务必先读其模块 docstring 的「环形/水平双帧带帧布局」说明，理解入环段、闭环段、共同姿态、换带交棒等概念，否则极易破坏连续性。`main.py` 顶部也有「坐标空间约定」（ORIGIN + 局部坐标 + 全局坐标）。

---

## 4. 测试

本项目对纯逻辑模块有较完整的单元测试，改动逻辑后请务必跑：

```bash
pytest            # 运行 tests/ 下全部用例
pytest -q         # 安静模式
pytest tests/test_head_follow.py -v   # 单个模块
```

- **新增/修改了逻辑** → 请同步补 / 改对应测试，保证覆盖。
- 提 PR 前，**本地 `pytest` 应全部通过**。

手动验证方面，改动交互或渲染后建议抽查：

- 启动正常、小猫落在屏幕底部居中；
- 鼠标靠近时头眼跟随平滑、离开后优雅回正；
- 单击摸摸（`pet_react` 在库时）、双击按住拖拽、托盘各菜单项；
- 光标在猫身内外来回滑动时窗口不闪黑（鼠标穿透开关），开始跟随、头偏着时单击 / 拖拽都不出现两个头叠在一起的画面（切换前后是同一个姿势）；
- Windows 显示缩放（如 150%）下不模糊（HiDPI 像素直出）。

---

## 5. 素材相关贡献

- 想新增 / 替换一段动画，请阅读 [`docs/素材制作指南.md`](docs/素材制作指南.md)，了解绿幕生成规范与 `tools/process_clip.py` 的参数。
- 素材处理流程较重（AI 抠图约 0.8 秒/帧），提交素材帧时注意体积；如非必要，不要把 `raw/` 原始视频提交进仓库（已在 `.gitignore`）。
- 每段素材入库后会在 `assets/manifest.json` 登记元数据，提交素材请连同 manifest 变更一起。

---

## 6. 提交 Pull Request

1. 从 `main` 拉分支：`git checkout -b feat/你的功能` 或 `fix/问题描述`。
2. 保持**一个 PR 聚焦一件事**，避免把无关改动混在一起。
3. commit message 用简洁的祈使句，例如：`修复环带换带时的姿态跳变`、`新增托盘退出快捷键`。
4. 提交前自查：
   - `pytest` 通过；
   - 没有误提交 `config.json`、`__pycache__/`、`raw/`、`build/`、`dist/` 等；
   - 改动与 PR 主题一致。
5. 按模板填写 PR 描述，说明**做了什么、为什么、怎么测的**。
6. 维护者 review 后可能要求调整，请耐心配合。

---

## 7. 报告安全 / 隐私问题

本项目不收集任何用户数据。若你发现潜在安全问题，请**不要**在公开 Issue 中讨论，直接私信联系维护者。

---

再次感谢你的贡献！🐱
