# Text2Game

将任意文本转换为可玩游戏的系统。LLM 分析文本内容，提取世界观、角色、事件，自动生成可交互的游戏体验。

## 架构

```
输入文本 → [分块分析] → [智能合并] → [游戏生成] → 可玩输出
              ↓              ↓              ↓
           LLM逐块提取    LLM去重整理    Godot项目 / Twine HTML
           世界观/角色     角色/关系/     (.gd+.tscn)  (.twee→.html)
           /事件/冲突     事件时间线
```

| 模块 | 职责 |
|------|------|
| `pi_mode/analyze.py` | 文本分块、LLM分析、缓存、合并 |
| `pi_mode/story_state.py` | 状态契约：状态变量声明/校验/归一、条件表达式 |
| `pi_mode/audio.py` | 音频内容包计划（mrt-toolkit `plan.json` + 运行时 `cues.json`） |
| `pi_mode/design.py` | 设计中间层：主角/POV、动词集、资源、秘密、可改变点、机制 |
| `pi_mode/qa.py` | 质量闸门与自动试玩（悬空 flag / 结局可达性 / 换词分支） |
| `pi_mode/assets.py` | 素材清单（背景/立绘需求、命名约定、生成 prompt、降级） |
| `pi_mode/generators/twine.py` | Twine/Chapbook 交互式故事生成（真实状态 + 结局路由） |
| `pi_mode/generators/visual_novel.py` | Godot 视觉小说项目生成（数据驱动结局 / 条件回响 / 音频层） |
| `pi_mode/generate.py` | 游戏生成统一入口 |
| `pi_mode/media/` | 媒体骨架：计划 / 归一 / 降级（默认 dry-run，复用 assets/audio） |
| `pi_mode/compile_twee.py` | .twee 编译为自包含 HTML（支持链接 setter 与 `[if]` 条件） |

LLM 接口为 OpenAI 兼容 API，默认连接 LM Studio (`localhost:1234`)，配置见 `.env`。

### 状态与分支

选择不再只是计数器：每个选择的后果写入**先声明后使用**的状态变量
（`flags` / `stats` / `relations`），后结章节可按条件插入回响行，结局由
`trigger` + `priority` 数据驱动。设计与路线见 **[改进方案](docs/IMPROVEMENTS.md)**。

### 音频（可选）

生成时会产出 `audio/plan.json`（[mrt-toolkit](https://github.com/boltomli/mrt-toolkit)
批量计划）与 `data/audio.json`（运行时映射）。没有音频文件时游戏静默运行，
不报错；生成步骤见 `audio/README.md`。

### 媒体骨架（可选）

在素材清单（`assets/manifest.json`）与音频计划之上，提供"先计划、后生产"的媒体管线：
背景 / 立绘 / 动态背景 / CG / BGM。默认 `dry-run`：只出计划，不发起生成、不产生费用。
缺任何素材都自动降级（视频 → 图片 → 色块，立绘 → 剪影，无 BGM → 静音），游戏永远可玩。
探测到 `pi_mode.assets` / `pi_mode.audio` / `vn_templates` 时自动复用或让路，不覆盖。

```bash
uv run python -m pi_mode.generate -a analysis.json -t visual_novel -n my_vn --with-media-plan
uv run python -m pi_mode.media generated_games/my_vn plan      # → assets/MEDIA_PLAN.md
```

详见 **[媒体骨架](docs/MEDIA_SKELETON.md)**。

## 测试

```bash
python test_system.py                 # 环境与基础组件
python test_shared_and_generators.py  # 共享模块与生成器
python test_vn_generator.py           # 视觉小说三阶段流程
python test_improvements.py           # 状态契约 / Twine setter / 音频 / QA / 设计层
python test_media_skeleton.py         # 媒体骨架：契约 / 闸门 / 依赖 / 降级
```

## 文档

- **[快速开始](QUICKSTART.md)** — 三种使用方式的详细步骤
- **[架构设计](ARCHITECTURE.md)** — 系统组件、数据流、技术栈详解
- **[改进方案](docs/IMPROVEMENTS.md)** — 现状评估、状态契约、改进路线、音频方案
- **[提示词](PROMPTS.md)** — LLM 提示词模板说明
- **[Pi Mode](pi_mode/README.md)** — Python 脚本模式详解
- **[媒体骨架](docs/MEDIA_SKELETON.md)** — 背景/立绘/视频/音乐的计划与降级契约

## 项目结构

```
├── web_server.py            # Web 服务器
├── web/index.html           # Web 前端
├── pi_mode/                 # 核心引擎
│   ├── analyze.py           # 文本分析
│   ├── generate.py          # 生成入口
│   ├── compile_twee.py      # Twee→HTML 编译
│   ├── story_state.py       # 状态契约（flags/stats/relations + 条件）
│   ├── audio.py             # 音频内容包计划（mrt-toolkit）
│   ├── assets.py            # 素材清单（需求 / 命名约定 / prompt）
│   ├── media/               # 媒体骨架（计划/归一/降级，复用上面两者）
│   └── generators/          # 游戏生成器
├── docs/IMPROVEMENTS.md     # 改进方案（游戏设计重点）
├── godot_project/           # Godot 桌面应用
├── prompts/                 # LLM 提示词模板
├── examples/                # 示例文本
├── .env                     # LLM 配置
└── generated_games/         # 生成结果（自动创建）
```
