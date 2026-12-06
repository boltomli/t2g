# 媒体骨架（S0）

> 状态：**骨架已落地，默认 dry-run**。不发起任何生成、不产生任何费用。
> 需要接入第三方 API 的能力（mcode / openai 后端）本期只有占位，见 §7。

## 1. 范围

**已做**

- 契约层：`data/media_bind.json`（运行时唯一数据源，存完整 `res://` 路径）
- L1 决策：`prompts/media_plan.txt` + `VisualNovelGenerator._generate_media_plan()`
- L2 计划：`pi_mode.media.plan` → `assets/media_tasks.json` + `assets/MEDIA_PLAN.md`
- L3 执行：`pi_mode.media.executor`（缓存 / 失败隔离 / 报告 / 本地 ffmpeg 归一 / `register`）
- 运行时降级：`scripts/t2g_media_layer.gd`（autoload，零侵入）
- 代码兜底素材：占位 BGM（ffmpeg 合成）、剪影（运行时 `_draw()` 程序化）
- 外部能力探测：`pi_mode.media.compat`（存在即复用 / 让路，不覆盖）

**没做**

- 真实生图 / 生视频调用（`MEDIA_BACKEND=dryrun`）；音乐不走生成后端，见 §8.2
- Twine / Quiz 的媒体支持
- 剧情生成逻辑的任何改动（outline / branch planning / dialogue / endings 原样）

## 2. 四层结构

```
L1 决策（LLM）     prompts/media_plan.txt  →  data/media_plan.json
L2 计划（代码）    pi_mode.media.plan      →  assets/media_tasks.json + MEDIA_PLAN.md
L3 执行（代码）    pi_mode.media.executor  →  <project>/resources/{images,video,audio}
L4 运行时（Godot） t2g_media_layer.gd      →  视频 → 图片 → 色块 / 剪影 / 静音
```

L1 只产出**语义绑定**（哪个章节/角色/结局/mood 需要什么），不产出文件名；
L2 负责把语义键换算成 `res://` 路径与调用参数。这样即使 LLM 胡编，也破坏不了运行时约定。

## 3. 契约

### 3.1 `data/media_plan.json`（L1 产出）

```json
{
  "style": "全局美术风格一句话",
  "tier": "minimal | standard | full",
  "chapter_locations": [{"chapter": "chapter_03", "location": "咸亨酒店"}],
  "items": [
    {
      "kind": "background | portrait | cg | video_bg | video_cg | music_bed | music_stinger",
      "bind": {"location": "咸亨酒店", "chapter_ids": ["chapter_03"], "character": "", "ending": "", "mood": ""},
      "prompt": "可直接喂给模型的描述",
      "priority": 1,
      "reason": "为什么值得做"
    }
  ],
  "skipped": [{"kind": "background", "bind": {"location": "街道"}, "reason": "只出现一次"}]
}
```

- `bind` 用语义键；**不得出现文件名/路径**
- `chapter_locations` 是必需的补充：本仓库的章节结构里没有 `location` 字段
- `skipped` 必写理由，让"为什么没做"可审阅

### 3.2 `data/media_bind.json`（运行时唯一数据源）

```json
{
  "version": 1,
  "layout": "resources",
  "backgrounds": {
    "chapter_03": {
      "location": "咸亨酒店",
      "image": "res://resources/images/bg_x.png",
      "video": "res://resources/video/bg_x.ogv",
      "color": "#253d2d"
    }
  },
  "portraits": {"祥子": {"image": "res://resources/images/portrait_x.png", "color": "#E8B4B8"}},
  "endings": {"good": {"image": "", "video": ""}},
  "audio": {"cues": {}, "stems": {}, "default": ""},
  "chapter_locations": {},
  "meta": {"source": "llm", "style": "...", "tier": "standard"}
}
```

- 存**完整 `res://` 路径**：`res://resources/images/...`（本仓库布局）与 `res://images/...`（外部/文档口径）都能用
- 记录"素材应该在哪"，**不代表素材已存在**；缺失一律降级
- renderer 只读这个文件，不再由 GDScript 猜文件名（`safe_id` 只在 Python 一处实现）

### 3.3 `assets/media_tasks.json`（L2 产出）

每个任务含：`id`（`<kind>_<sid>`，跨种类唯一）、`target`（`res://` 路径）、
`params`（aspect_ratio / area / normalize_to / postprocess）、`depends_on`、`needs_confirm`。
另有 `limits`（tier / max / used）、`dropped`（被闸门截断及原因）、`notes`、`external`。

### 3.4 `assets/media_report.json`（L3 产出）

`generated` / `registered` / `skipped` / `failed` 四个列表，逐项记录原因。
`register` 会把外部生成的产物归一/转码到目标路径并在这里登记。

## 4. 降级矩阵

| 层 | 有素材 | 无素材 | 兜底实现 |
|---|---|---|---|
| 背景 | `.ogv` 循环播放 | 无视频 | 图片 `.png` |
| 背景 | — | 无图片 | 地点派生色块（写入既有 `ColorRect`） |
| 背景 | — | 无绑定/无地点 | 保持既有固定色（完全不干预） |
| 立绘 | `portrait_*.png` | 无图片 | **程序化剪影**（`_draw()` 圆头 + 三角身，按角色色着色） |
| 立绘 | — | 无数据 | 不显示 |
| 结局 CG | 图 / 视频 | — | 保持既有文本结局表现 |
| BGM | `<stem>.ogg` | 无文件 | 静音（可选 `placeholder-audio` 用 ffmpeg 合成占位） |
| 计划 | `media_plan.json` | LLM 不可用 / 校验失败 | 空绑定，色块 + 剪影，游戏照常可玩 |

降级实现在 `scripts/t2g_media_layer.gd`，**不修改** `game.tscn` / `game_scene.gd`。

## 5. 运行时媒体层

零侵入挂载：autoload `T2GMedia`，每帧观察 `current_scene` 的
`current_chapter_id` / `current_lines[current_line_index].speaker`，
据此切换背景 / 立绘 / 音频。字段不存在时静默 no-op（主菜单、非 VN 场景安全）。

素材加载双路径（Godot 4.7.2 实测必要）：

1. `ResourceLoader.exists()` + `load()` —— 需要素材已被 import
2. 否则 `Image.load()` 兜底 —— 未 import 也能显示（导出后会失效）

`--import` 建议在放素材后跑一次：`godot --headless --path <project> --import`。

已知实测结论（Godot 4.7.2）：

- `.ogv` 可直接 `load()`，**不需要 import**
- `.png` 未 import 时 `load()` 会报 `No loader found`，须走 `Image.load()` 兜底
- `audio/video/video_delay_compensation_ms` 默认已是 0，**无需改 `project.godot`**
- 中文文件名可正常 import / load

## 6. 外部实现对接（存在即复用）

| 外部可能已有 | 探测方式 | 我们的行为 |
|---|---|---|
| `pi_mode.assets` | `find_spec` | 复用其 `safe_id`；失败则回退本地实现 |
| `pi_mode.audio` | `find_spec` | 复用 mood 词库 / stem 命名（`external` 后端） |
| `pi_mode.generators.vn_templates` | `find_spec` | 记录其存在，媒体层以注入方式挂载，不动其模板 |
| `assets/manifest.json` | 文件 | 记录路径；L2 优先以其 `path`/`size` 为准 |
| `audio/plan.json` | 文件 | 记录路径 |
| `data/audio.json` | 文件 | bind 的 `audio` 段留空，不重复定义 |
| 项目内 `media_layer.gd` / `audio_manager.gd` | 文件 | **不注入** `t2g_media_layer.gd` |
| autoload 名被占用（`T2GMedia` 等） | 解析 `project.godot` | 不注入，记结论 |

结论写入 `media_report.json` 与 `MEDIA_PLAN.md` 的「外部能力探测」段。

### 6.1 本仓库的上游实现（已对齐）

`origin/main` 上已有 `pi_mode/assets.py`、`pi_mode/audio.py`、
`pi_mode/generators/vn_templates.py`，因此本骨架默认处于「复用 + 让路」状态：

| 上游事实 | 本骨架的行为 |
|---|---|
| `assets.safe_id` 保留中文、只替换路径不安全字符 | `compat.resolve_safe_id_fn()` 直接复用，L2 不再用自己的规则 |
| manifest `textures_dir = res://images/`、背景 1920×1080、立绘 512×1024 | `detect_layout()` 返回 `root`；`load_manifest_sizes()` 取 manifest 的 `size` |
| manifest `assets[]` 已声明 `id/kind/path/size` | `load_manifest_paths()` 直接复用其 `path`，不重算命名 |
| `vn_templates` 运行时自带 `_apply_background` / `_apply_portrait` / `audio_manager.gd` | `--media-layer auto` 时**不注入** `t2g_media_layer.gd`，只写 `data/media_bind.json` |
| 章节已有 `location` 字段 | L1 摘要直接带上 `location`，`chapter_locations` 仅作补充/纠偏 |

想强制启用本骨架自己的运行时（例如做视频背景实验）：`--media-layer force`。

> 已知上游问题（不在本骨架范围）：`vn_templates._apply_background()` 每次切章都向
> `Background` add 一个 `TextureRect` 而不清理旧节点 → 连续切章会叠加背景。

## 7. 后端状态

| 后端 | 状态 | 说明 |
|---|---|---|
| `dryrun` | 可用（默认） | 只打印将要发起的调用与参数，不产生文件、不产生费用 |
| `external` | 可用 | 委托外部已实现的 `pi_mode.assets` / `pi_mode.audio`；缺失即明确报错 |
| `minimax` | 框架已落地、**未联调** | MiniMax 开放平台（MiniMax-H3-Image / MiniMax-H3）；需 `MINIMAX_API_KEY` + `--yes`；音乐不走它（本地 mrt-toolkit，见 §8.2）；抠图走本地 ffmpeg；超分不实现。规划见 `docs/MINIMAX_MEDIA_PLAN.md` |
| `mcode` | **占位** | 需要第三方 API（connector），本期不实现 |
| `openai` | **占位** | 需要第三方 API（`/images/generations`），本期不实现 |

未实现的后端会抛 `BackendNotAvailable` 并以退出码 2 结束，**不会静默降级**。

## 8. CLI

```bash
# L2：出任务表 + 人读报告（零成本）
python -m pi_mode.media <project> plan --from-story --tier minimal --max-images 3

# 查看任务 / 报告 / 外部能力探测
python -m pi_mode.media <project> status

# L3：dry-run（默认，不产生文件）
python -m pi_mode.media <project> generate --backend dryrun --kind image

# L3：视频必须显式确认模型/分辨率/时长 + --yes
python -m pi_mode.media <project> generate --kind video \
  --video-model H3 --video-duration 6 --video-resolution 768P --yes

# 登记外部已生成的产物（归一/转码 + 写报告）
python -m pi_mode.media <project> register --task-id background_xxx --src out.png

# 用 ffmpeg 合成占位 BGM（纯本地）
python -m pi_mode.media <project> placeholder-audio --mood bleak
```

生成项目时启用：

```bash
python -m pi_mode.generate -a analysis.json -t visual_novel -n my_vn --with-media-plan
python -m pi_mode.generate -a analysis.json -t visual_novel -n my_vn --media-layer off
```

## 8.1 立绘透明背景链路

H3-Image 等文生图接口不保证透明背景，所以立绘走"纯色背景 + 本地抠图"两段式：

| 阶段 | 位置 | 行为 |
|---|---|---|
| 计划 | `pi_mode.media.plan` | portrait 任务带 `params.matting = {solid_background, key_color, backend}` |
| 生成 | `backends/minimax.py` | prompt 末尾追加纯色（色键）背景约束，并把实际色键写进 `<file>.key.json` |
| 抠图 | `pi_mode.media.matting` | 采样四角/四边定色键 → `colorkey` → `despill` → alpha 占比校验 |
| 登记 | `executor.register` | 抠图成功后再做尺寸归一；`media_report.json` 记录 `matting` 段 |

抠图后端可插拔：`external`（委托 `pi_mode.assets.remove_background`）→ `ffmpeg` → `none`。
背景非纯色或接近中性色时**明确拒绝**（保留不透明原图 + 报告写原因），不硬抠、不静默降级。

```bash
# 纯本地抠图（零成本）
python -m pi_mode.media <project> matte --src raw.png --backend ffmpeg --key-color auto

# 登记外部产物时顺带抠图
python -m pi_mode.media <project> register --task-id portrait_祥子 --src raw.png --matte
```

## 8.2 音乐路由（本地 mrt-toolkit）

音乐**永不交给任何生成后端**（尤其不走 MiniMax：其文档只覆盖图像与视频），复用仓库已有链路：

| 阶段 | 位置 | 行为 |
|---|---|---|
| 计划 | `pi_mode/audio.py` | 产出 `<project>/audio/plan.json`（mrt2_small 批量计划）与 `<project>/audio/cues.json` |
| 运行时映射 | VN 生成器 | 把 cues 复制成 `<project>/data/audio.json`（章节 → bed，结局 → stinger） |
| 路由 | `pi_mode/media/music.py` | 找 plan / cues，把任务 stem 匹配到 plan 条目与运行时 stem，给生产命令与后处理步骤 |
| 执行 | `pi_mode/media/executor.py` | 音乐任务在**构造后端之前**就被路由掉：写 `media_report.json` 的 `skipped[].music`；纯音乐任务不需要 API Key / `--yes` |
| 生产 | mrt-toolkit 仓库 | `python -m mrtlib.batch "<plan.json>"`（`--dry-run` / `--limit 2` / 正式跑，可续跑） |
| 落点 | Godot 运行时 | `res://audio/<cues 里的 stem>`（`audio_manager.gd` 只读这个目录；bed 带 `_<phase>_<时长>s` 后缀，与媒体任务的 `target` 文件名不同） |

本仓库**不调用 mrtlib**（未安装），只做路由与提示；`backends/minimax.py` 的 `generate_music` 仍抛
`BackendNotAvailable`，消息指向本地 mrt-toolkit，仅作显式报错。

后处理：试听剔除 → 响度归一（< 1dB）→ bed 裁 loop 点（2–4s 交叉淡化）→ 编码 OGG → 按 stem 放进 `res://audio/`。
没有音频文件时运行时静音降级，游戏照常可玩；占位可用 `placeholder-audio`。

## 9. 配置（`.env`，全部可选）

```
MEDIA_BACKEND=dryrun            # dryrun | external | mcode | openai
MEDIA_TIER=standard             # minimal | standard | full
MEDIA_MAX_IMAGES=0              # 0 = 禁止该类生成（安全默认）
MEDIA_MAX_VIDEOS=0
MEDIA_MAX_MUSIC=0
MEDIA_BG_SIZE=1280x720          # 背景/CG 归一尺寸（匹配生成项目视口）
MCODE_TOOLS_BIN=mcode-tools     # 仅 mcode 后端使用（未实现）

# minimax 后端（仅 --backend minimax --yes 时读取）
MINIMAX_API_KEY=
MINIMAX_BASE_URL=https://api.minimax.cn
MINIMAX_IMAGE_MODEL=MiniMax-H3-Image
MINIMAX_VIDEO_MODEL=MiniMax-H3
MINIMAX_IMAGE_TIMEOUT=660         # 服务端最长等待 600s，客户端超时需不低于 600
```

`_media_raw/<project>/` 保存原件（在 `generated_games/` 下，已被 `.gitignore` 忽略）。

## 10. 验收要求

### 10.1 自动化（必须绿）

```bash
uv run python -m pytest -q                    # 全量，含 test_media_skeleton.py
uv run python -m pytest test_media_skeleton.py -v
```

### 10.2 Godot 实跑（无第三方 API 也能跑）

> 先 `taskkill //F //IM godot.exe //T` 清掉上一轮残留进程，否则会卡在 `.godot` 锁上。

1. `godot --headless --path <project> --import` 让素材生成 `.import`
2. 用 `timeout 90 godot --headless --path <project> res://scenes/game.tscn` 跑
3. 判定标准：**退出码 0** + 无 `ERROR:` 行 + 降级行为符合 §4 矩阵

**必须验证的四个场景**

| # | 场景 | 预期 |
|---|------|------|
| 1 | 有图 + 有视频 | 视频播放，图片 `visible=false` |
| 2 | 只有图（无视频） | 切章后旧播放器释放为 `null`，图片 `visible=true` |
| 3 | 完全无素材 | 地点派生色块 + 程序化剪影 + 静音，**零 ERROR** |
| 4 | 未 `--import` 的 png | `ResourceLoader.exists=false` 但仍显示（`Image.load()` 兜底） |

### 10.3 写验收探针的硬性要求（踩过的坑）

Godot 的探针脚本（autoload / 临时场景）**必须保证一定会退出**，否则终端看起来就是"卡死"：

1. **`quit()` 不能挂在可能出错的语句后面**。`get_node_or_null()` 返回 `null` 时该帧 `_process` 直接报错中断，后面的 `quit()` 永远执行不到 → 进程无限跑。
2. **用帧计数/时间做硬性退出**，不依赖"走到第 N 步"：

```gdscript
var _frames := 0

func _process(_d: float) -> void:
	_frames += 1
	if _frames < 30:          # 先无条件计时，再干活
		return
	set_process(false)
	# …检查逻辑（每处都用 null 守卫）…
	get_tree().quit()
```

3. **每个节点查询都加守卫**：`var n := parent.get_node_or_null("X")`，用到时再判 `n != null`；
   不要写成 `node.get_node("X").visible` 那种一错到底的链式访问。
4. **外部再加一层超时**：`timeout 90 godot …`，避免探针逻辑出错时拖住整条流水线。
5. **别把 Godot 输出直接管到 `head`**（`| head -12`）：行数不够时管道早关，表现上和卡死难区分；先重定向到文件再 `grep`。
6. **命令被中断后一定要先清进程**：`taskkill //F //IM godot.exe //T`（或 `ps -W | grep -i godot` 确认）。
   残留的 godot 进程会**占着 `.godot` 目录锁**，之后每次启动都在等锁 → 看起来就是"又卡住了"。
7. **往 `project.godot` 追加 autoload 时必须插到 `[autoload]` 段内**，
   直接 `printf >> project.godot` 会落到最后一个段（通常是 `[rendering]`）里，配置无效。
   仓库实现见 `VisualNovelGenerator._inject_autoload()`，探针请复用它或手工定位段首。
8. **每条命令都加硬超时**：`timeout -k 5 90 godot …`，让"挂住"变成"失败"而不是"等下去"。

> 产品代码（`scripts/t2g_media_layer.gd`）不违反这些约束：它没有无界循环，
> `_process` 全程用 `is_instance_valid` / `get_node_or_null` 守卫，
> 无绑定文件时直接 `set_process(false)`。上面的要求只针对"验收探针"。

## 11. 阶段与回滚

| 阶段 | 内容 | 状态 |
|---|---|---|
| **S0** | 契约 + 计划层 + 绑定 + 运行时降级 + 代码兜底 + 测试 + 文档 | 已完成（默认 dry-run） |
| S1 | 手工放素材验证四级降级（已有实跑记录，见 §10.2） | 已完成 |
| S2 | 真实后端（minimax 框架已落地、未联调；mcode / openai 仍占位）+ 抠图 + 缓存 | 进行中（见 `docs/MINIMAX_MEDIA_PLAN.md`） |
| S3 | 视频转码打磨（首尾交叉淡化 / ping-pong） | 待做 |
| S4 | Twine / Quiz 媒体（音乐已定为本地 mrt-toolkit，不再做音乐后端，见 §8.2） | 待做 |

回滚方式（任一层都不影响游戏可玩）：

- 删 `scripts/t2g_media_layer.gd` + `project.godot` 的 `[autoload]` 段 → 回到无媒体层
- 删 `data/media_plan.json` / `data/media_bind.json` → 回到纯色块
- 删 `resources/{images,video,audio}` 下的素材 → 回到色块 + 剪影 + 静音
