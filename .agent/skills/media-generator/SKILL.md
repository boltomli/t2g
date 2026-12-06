---
name: media-generator
description: "Plan and safely produce visual-novel media (backgrounds, portraits, animated backgrounds, CG, BGM/stingers) for a Text2Game generated project. Use when the user asks for 生图/配图/背景图/立绘/插图/动态背景/CG/配乐/背景音乐/BGM/素材, when a generated VN looks plain and needs art or audio, or when deciding 'which assets are worth making' before spending money on generation."
---

# Media Generator

给已生成的视觉小说项目补素材。**默认 dry-run，先出计划给人看，确认后才生成。**

## Quick Start

```bash
# 0) 生成项目时带上媒体计划（只出计划，不生产）
uv run python -m pi_mode.generate -a analysis.json -t visual_novel -n my_vn --with-media-plan

# 1) 出任务表 + 人读报告（零成本）
uv run python -m pi_mode.media generated_games/my_vn plan
#    没有 media_plan.json 时可从 story.json 派生一个最小计划（仅验证管线）
uv run python -m pi_mode.media generated_games/my_vn plan --from-story

# 2) 看任务/报告/外部能力探测
uv run python -m pi_mode.media generated_games/my_vn status

# 3) dry-run：只打印调用与参数，不产生文件
uv run python -m pi_mode.media generated_games/my_vn generate --backend dryrun --kind image
```

## Pipeline

```
prompts/media_plan.txt（L1，LLM）
    → data/media_plan.json         语义绑定：做什么、用在哪、为什么
L2 计划（代码）
    → assets/media_tasks.json      路径/尺寸/参数/依赖/预算闸门
    → assets/MEDIA_PLAN.md         人读版，供确认
L3 执行（代码）
    → <project>/resources/{images,video,audio}
    → assets/media_report.json     已生成 / 已登记 / 跳过 / 失败
L4 运行时（Godot autoload）
    → 视频 → 图片 → 色块；立绘 → 剪影；无 BGM → 静音
```

## 契约（不要手写文件名）

- LLM 只产出**语义键**（`location` / `character` / `ending` / `mood`），文件名与路径由代码换算
- 运行时只读 `data/media_bind.json`（含完整 `res://` 路径）
- 素材缺失一律降级，游戏照常可玩

## 对话式工作流（必须按顺序）

1. **先读再问**：读 `data/story.json`、`data/media_plan.json`、`assets/media_tasks.json`，向用户复述"打算做哪些素材、为什么、预估调用次数"。
2. **未确认前只跑 `plan` / `generate --backend dryrun`**，绝不发起真实生成。
3. **先定风格**：先生成 1 张背景确认风格，确认后才批量。
4. **视频单独确认**：必须复述 **模型 / 分辨率 / 时长** 与"按次计费"的事实，得到明确同意后才提交。
5. **验收**：产物落盘后先自动初筛（有人脸/文字/水印？风格对吗？），再让用户看一眼；不合格改 prompt 重生成，而不是凑合用。
6. **收尾**：更新 `assets/media_report.json`（已生成 / 跳过 / 失败）。

## 预算闸门

| 档位 | 图片 | 视频 | 音乐 |
|---|---|---|---|
| `minimal` | 3 | 0 | 1 |
| `standard` | 6 | 1 | 3 |
| `full` | 10 | 3 | 6 |

叠加 `MEDIA_MAX_IMAGES/VIDEOS/MUSIC`（**0 = 禁止该类生成**，这是默认值）。
超出按 `priority` 截断，被砍掉的项会写进 `MEDIA_PLAN.md` 的「被闸门截断」。

## 后端

| 后端 | 状态 | 用途 |
|---|---|---|
| `dryrun` | 可用（默认） | 打印将要发起的调用与参数 |
| `external` | 可用 | 复用外部已实现的 `pi_mode.assets` / `pi_mode.audio` |
| `minimax` | 框架已落地、**未联调** | MiniMax 开放平台（图像 / 视频）；必须 `--yes`；音乐不走它（见下节），抠图走本地 ffmpeg |
| `mcode` / `openai` | 占位 | 需要第三方 API，未实现；调用会明确失败（退出码 2） |

未实现的后端**不会静默降级**。若你的环境有第三方连接器，先在对话里发起生成，
再用 `register` 把产物登记进项目（会做归一/转码）：

```bash
uv run python -m pi_mode.media generated_games/my_vn register \
  --task-id background_咸亨酒店 --src /path/to/downloaded.png
```

## 立绘透明背景

文生图接口不保证透明背景，立绘走「纯色背景 + 本地抠图」：

- 生成时自动在 prompt 末尾追加纯色（色键）背景约束
- 生成后本地 ffmpeg 色键抠图；背景非纯色 / 接近中性色时**拒绝抠图**并保留原图
- 抠图失败不影响素材可用，原因写进 `assets/media_report.json` 的 `matting` / `skipped`

```bash
# 纯本地抠图（零成本，不调用任何 API）
uv run python -m pi_mode.media generated_games/my_vn matte --src raw.png --backend ffmpeg
# 登记外部产物时顺带抠图
uv run python -m pi_mode.media generated_games/my_vn register --task-id portrait_祥子 --src raw.png --matte
```

## 音乐（BGM / stinger）：本地 mrt-toolkit，不走生成后端

音乐**永不交给任何生成后端**（MiniMax 文档只覆盖图像与视频）。仓库已有本地链路：

1. `pi_mode/audio.py` → `<project>/audio/plan.json`（mrt2_small 批量计划）+ `<project>/data/audio.json`（运行时 cues）
2. 在 **mrt-toolkit 仓库**里跑 `python -m mrtlib.batch "<plan.json>"`（`--dry-run` / `--limit 2` / 正式跑，可续跑）
3. 后处理：试听剔除 → 响度归一 → bed 裁 loop 点（2–4s 交叉淡化）→ 编码 OGG
4. 按 cues 里的 stem 命名放进 `res://audio/`（运行时只读这个目录；bed 带 `_<phase>_<时长>s` 后缀，媒体任务的 `target` 文件名对不上）

`generate` 遇到音乐任务**不会构造后端**（所以不需要 API Key / `--yes`），只把生产命令与运行时落点写进
`assets/media_report.json` 的 `skipped[].music`；`status` 会显示音乐路由与落点。
没有音频文件时运行时静音降级，游戏照常可玩；需要占位时用 `placeholder-audio`。

## 零素材兜底（代码自带）

- **剪影**：运行时 `_draw()` 程序化生成（圆头 + 三角身，按角色色着色），无需任何文件
- **占位 BGM**：`python -m pi_mode.media <project> placeholder-audio --mood bleak`
- **地点派生色块**：由地点名 md5 派生稳定深色写入既有 `ColorRect`

## 外部实现存在时会让路

探测到项目内已有 `media_layer.gd` / `audio_manager.gd` / `data/audio.json`，
或 autoload 名被占用时，**不会**注入 `t2g_media_layer.gd`，也不会重复定义音频。
探测结论可在 `status` 与 `MEDIA_PLAN.md` 里看到。

需要强制注入/关闭：`--media-layer force|off`。

## 素材放好后

```bash
godot --headless --path generated_games/my_vn --import   # 让 Godot 生成 .import
```

`.ogv` 不需要 import；`.png` 未 import 时运行时走 `Image.load()` 兜底（导出后会失效）。

## 参考

- 设计说明：`docs/MEDIA_SKELETON.md`
- 提示词：`prompts/media_plan.txt`
- 骨架测试：`uv run python -m pytest test_media_skeleton.py -v`
