# 更新日志

## 2026-12-12 Godot 4.7 → 4.8 升级

### 背景

项目此前锁定 Godot 4.7（`config/features` 与文档均为 4.7）。本次按官方迁移指南
<https://docs.godotengine.org/en/4.8/tutorials/migrating/upgrading_to_godot_4.8.html>
逐条核对 4.7 → 4.8 的破坏性变更、行为变更与默认值变更。

### 变更

- **版本标签 4.7 → 4.8**（4 处生成源，`config/features=PackedStringArray("4.8", "GL Compatibility")`）：
  - `godot_project/project.godot`
  - `godot_project/scripts/game_generator.gd`（内置生成器模板）
  - `pi_mode/generate.py`（通用生成器模板）
  - `pi_mode/generators/visual_novel.py`（VN 生成器模板）
- **版本声明同步**：`main.gd` 的生成完成提示与「关于」对话框、`ARCHITECTURE.md`、
  `PROJECT_SUMMARY.md`、`QUICKSTART.md`、`docs/IMPROVEMENTS.md`、
  `.agent/skills/visual-novel-generator/SKILL.md`
- **修复阻塞 4.8 加载的既有缺陷**（均为仓库原有缺陷，与 4.8 无关，**非 4.8 引入**）：
  - `godot_project/scripts/config_loader.gd`：GDScript 不支持 f-string 语法，
    `print(f"  {key}: {config[key]}")` 解析失败 → 改用 `"  %s: %s" % [key, config[key]]`
  - `godot_project/scripts/config_loader.gd`：`String.toFloat()` 是 Godot 3 API → `String.to_float()`
  - `godot_project/scripts/main.gd`：4 处节点路径与 `main.tscn` 实际结构不一致
    （`TextInput` 是 `Main` 的直接子节点；三个结果标签位于
    `AnalysisPanel/VBox/ScrollContainer/ContentVBox` 下）→ 按场景实际结构调整
- **`.gitignore` 增加 `*.uid`**：Godot 4.4+ 导入脚本时会生成 `.gd.uid` 副产物，
  与既有 `*.import` 规则一致地排除

### 验证

| 项 | 结果 |
|---|---|
| `godot --headless --path godot_project --import` | 0 错误（修复前 2 个解析错误 + 4 处节点缺失） |
| `godot --headless --path godot_project --quit` | 0 错误、0 节点缺失 |
| 生成 VN 产物的 `project.godot` | `config/features` = `"4.8"` |
| `godot --headless --path <VN产物> --import` / `--quit` | 0 错误 |
| `uv run python -m pytest -q` | 134 passed（与升级前基线一致） |
| 中文文件名 import/load（`背景 测试.png`、`立绘 角色.png`） | 4.8 下 `.import` 正常生成，`load()` 返回 `CompressedTexture2D` |
| `.ogv` 未 import 直接 `load()` | 返回 `VideoStreamTheora`（结论不变） |
| 未 import 的 `.png`：`load()` 失败 + `Image.load_from_file()` 兜底 | 与 `docs/MEDIA_SKELETON.md` 结论一致（4.8 复验） |
| 强制注入媒体层（`--media-layer force`）的 VN 产物 | `t2g_media_layer.gd` 在 4.8 下 import/运行 0 错误，autoload `T2GMedia` 正常注册 |
| `audio/video/video_delay_compensation_ms` 默认值 | 4.8 下仍为 `0`（`docs/MEDIA_SKELETON.md` 结论不变，无需改 `project.godot`） |

## 2026-12-06 缓存自愈 · 素材运行时兜底 · 导出模板

### 问题：本地 LLM 缓存被仓库自己的测试清空

`test_vn_generator.py::test_cache_system` 直接拿真实的 `.cache/vn` 做 `save_to_cache()` 与
`clear_cache()`：跑一次 `pytest` 就把整轮线上缓存清空，下一次生成只能重新调 LLM
（一次 VN 生成 20+ 次调用、十几分钟）。这次就是这样丢掉了一整轮缓存——
`.cache/vn` 目录本身还在、里面的 json 全部消失，正是 `CacheManager.clear_cache()` 的行为特征。

### 变更

- **缓存镜像与自愈**（`pi_mode/generators/base.py`）
  - `CacheManager` 新增 `backup_dir`：写缓存时主目录与 `generated_games/_cache_backup/<subdir>/` 双写
  - 主目录被清空时，`load_from_cache()` 自动回落镜像并把结果回填主目录，不再重新调 LLM
  - `clear_cache()` 主目录与镜像一起清，`--clear-cache` 语义不变
  - `cache_backup_dir()` 支持环境变量 `T2G_CACHE_BACKUP_DIR` 覆盖；镜像刻意不放在 `.cache/` 旁边，
    避免同一次外部清理把两边一起扫掉
  - `get_cache_info()` 增加 `backup_count` / `backup_dir` 字段
- **测试隔离**（`test_vn_generator.py`）：`test_cache_system` 改用 `tempfile.TemporaryDirectory()`，
  不再触碰真实缓存目录——这是这次缓存丢失的直接原因
- **素材运行时兜底**（`pi_mode/generators/vn_templates.py`、`pi_mode/generators/visual_novel.py`）
  - 图片：新增 `_load_texture()` 双路径——优先用导入后的资源，没跑 `--import` 时直接
    `Image.load_from_file()` 解 PNG，背景与立绘都走这条路径
  - 音频：`_load_stream()` 增加 `AudioStreamOggVorbis.load_from_file()` /
    `AudioStreamMP3.load_from_file()` 兜底
  - 两条兜底都必须先 `ProjectSettings.globalize_path()`：`Image.load_from_file()` 与
    `AudioStreamOggVorbis.load_from_file()` 都不认 `res://`，直接喂 `res://` 会加载失败
- **回归测试**（新增 `test_cache_mirror.py`）：镜像回填、`clear_cache` 两边清、模板兜底实现断言

### 验证

| 项 | 结果 |
|---|---|
| `uv run python -m pytest -q` | 134 passed（新增 `test_cache_mirror.py` 4 项；测试不再清真实缓存） |
| 缓存自愈 | 主目录 json 被删后 `load_from_cache()` 从镜像回填成功，不触发 LLM 调用 |
| 重生成 `generated_games/summer_guests_vn` | 10 章 / 30 选择 / 3 结局；QA 试玩 200 次命中 3 个（normal 146 / good 34 / bad 20） |
| 素材按规范尺寸入库 | 7 张背景 1920×1080 + 8 张立绘 512×1024（alpha 保留）+ 7 条 ogg |
| Godot 实跑探针 | 11 个节点背景全命中、BGM 三段交叉淡化在播、走通 bad 结局且 stinger 加载成功、`errors=[]`、32 张截图 |
| 导出 exe | `build/summer_guests_vn.exe` + `.pck`；无头与窗口两种启动方式退出码均为 0；导出日志确认截图未进包 |
| 未导入状态实测 | 移走 `.godot` 导入缓存后跑探针：11/11 背景与 BGM 仍全部加载（背景 1920×1080）、`errors=[]`、结局照常走到 |

## 2026-12-06 VN 模板排版回填（对话层）

### 变更

`pi_mode/generators/vn_templates.py`（`GAME_SCENE_GD`）回填三处排版修复，重新生成的项目直接受益：

- **对话层排版**（新增 `_style_dialogue_box()`，在 `_ready()` 中调用）
  - 对话框底板由默认半透明改为 `rgba(6,6,9,0.78)` + 圆角描边；`size_flags_vertical` 改 `SHRINK_END` 收到屏幕底部，上方间隔改为 `EXPAND_FILL` 吃掉剩余空间
  - 文本左边距 280px 给立绘留位；立绘上移（`offset_top -300` / `offset_bottom -30`），不再压住台词开头
  - 章节标题加黑色描边（`outline_size 6`），亮背景上也可读
- **序章背景回退**（`_start_prologue()`）：序章没有 `location` 时回落到第一章地点，序章不再恒为纯色块
- **回归测试**（`test_vn_generator.py`）：断言模板含排版实现与序章地点回退，并生成项目校验 `_style_dialogue_box()` 引用的每个节点路径在 `game.tscn` 中真实存在（改名会直接失败，不会静默失效）

### 验证

| 项 | 结果 |
|---|---|
| `uv run python -m pytest -q` | 130 passed（新增 `test_dialogue_box_layout_template`） |
| 重新生成 `generated_games/summer_guests_vn` | 10 章 / 30 选择 / 3 结局，QA 通过；大纲、分支、结局、媒体计划全部命中缓存，无额外 LLM 调用 |
| Godot 实跑探针 | 11 个节点背景全命中、BGM 全在播、走通结局 `normal`、stinger 加载成功、`errors=[]`；31 张截图 |

## 2026-12-04 Twine 示例按新渲染器重生成 + 三个修复

### 示例（`docs/`，GitHub Pages）

| 文件 | 内容 | 规模 |
|---|---|---|
| `camel_xiangzi.html` | 骆驼祥子（前六章节选，改写为简体） | 16 章 · 3 结局 |
| `mengzi_three_chapters.html` | 孟子三章 | 5 章 · 3 结局 |
| `kongyiji_twine.html` | 孔乙己（新增） | 8 章 · 3 结局 |

- 全部用当前 `twine.py` + `compile_twee.py`（内嵌 `MINIMAL_RUNTIME`）生成：
  链接带 setter（`set('chNN_...', true)` / `add('good_count', 1)`）、
  章节带 `[if]` 条件回响、末章进 `Ending_Router` 按真实计数分流
- 分析阶段走新版 `prompts/analyze.txt`（事件含 location/time/present/tension/source_quote）
- `docs/index.html` 描述与链接同步更新（原“16 章 / 9 章 4 结局”等旧数据已改）

### 修复

- **LLM 分支 flag 重名（Twine）**：每章 LLM 都按提示词示例输出 `choice_a_flag`，
  前一章置 `true` 后，后续章节的 `[if]` 回响会被旧选择反复触发。
  改为按章前缀 `chNN_<flag>`，分支缓存键升到 `twine_branch_v3`
- **结局主角取 `characters[0]`**：角色表顺序不可靠，《骆驼祥子》会把结局写成
  “刘四爷的命运”。改为 role 含“主角/主人公”优先，否则取事件中出现次数最多的角色
- **选择只写不读（Twine）**：LLM 漏给回响时，上一章的某个 flag 只被 `set` 而无人读取，
  选了等于没选（示例里 camel 有 21 个）。改为按「上一章」的 flag 强制覆盖：
  缺的回响用选项文本兜底（`上一回你“X”，这件事并未就此过去。`）；
  模板模式同样输出兜底回响；分支缓存键升到 `twine_branch_v4`；
  提示词要求“每个上一章 flag 至少一条回响”

### 验证

| 项 | 结果 |
|---|---|
| `test_improvements.py` | 13/13（新增 flag 前缀、回响覆盖、结局主角三项） |
| `test_shared_and_generators.py` | 35/35 |
| `test_vn_generator.py` | 13/13 |
| 三份 HTML 自动试玩 | Node + linkedom：无 JS 错误，均能走到三种结局 |
| `test_system.py` | 14/15；`模拟分析` 项因 `uv run python` 要装 CPython 3.15.2 失败，与本次改动无关 |

> 注：`docs/` 三份示例是“只写不读”修复**之前**的产物（按要求没有重跑）；
> 用当前代码重新生成时，每个上一章选择都会有回响（LLM 原生或兜底）。
> 末章 flag 仍属结构性例外（没有下一章可回应）。

---

## 2026-07-06 文档：Ink 迁移评估（仅文档，无代码改动）

- `docs/IMPROVEMENTS.md` 新增 **§10 Ink 评估（结论：暂不实施）**
  - 10.2 Ink 能补的短板：算术条件、`LIST` 线索、tunnel 场景复用、
    编译器级校验、`state.ToJson()` 存档、成熟运行时替掉自研 HTML 运行时
  - 10.3 问题与代价：Godot 运行时依赖（GODOT 4.7 + addon 二进制）、表现层元数据
    退化成 tag、现有 QA 闸门失效/需重写、小模型不适配 Ink 语法、逐行呈现模型要重做、
    迁移面广、Twine 编辑路径消失
  - 10.4 若将来要做：保持 JSON 为 IR，Ink 只作导出/评审格式（`story.json → .ink`）
  - 10.5 触发真正迁移的条件；10.6 不迁 Ink 也能拿到的部分收益（`clues` 集合型状态、场景复用）
- §7 路线图的 P3 行改为「暂不实施，见 §10」

---

## 2026-07-06 第三批：场景级分析、表现层、素材清单

### 新增

- **场景级分析**：`prompts/analyze.txt` 的 event 增加可选字段
  `location / time / present / tension / source_quote / dialogue_seeds`；
  `analyze.py` 校验时容忍缺失（老分析结果不受影响）
  - VN 章节新增场景头（地点 · 时间）、在场提示，并引用原文原句，避免整章都是分析摘要
- **表现层（无美术素材也能跑）**
  - 背景：按 `chapter.location` 派生稳定色调 + 0.6s 淡入；存在
    `res://images/bg_<id>.png` 时自动贴图
  - 立绘：非旁白说话时显示角色色块剪影 + 名牌；存在 `res://images/portrait_<id>.png`
    时换成贴图（`_neutral` 回退）
  - 节奏：`tension >= 7` 的章节字速放慢 1.5 倍
- **素材管线 `pi_mode/assets.py`** → `assets/manifest.json` + `assets/README.md`
  - 列出需要的背景/立绘、目标路径、尺寸、生成 prompt、降级方案；全部标记为可选
  - CLI：`python -m pi_mode.assets <项目目录>`

### 修复

- **中文名退化**：`_safe_id` 原来只保留 ASCII，导致所有中文地点退化成 `default`
  共用一张背景；改为只替换路径不安全字符，保留中文（Python 与 GDScript 两侧一致）

### 验证

| 项 | 结果 |
|---|---|
| Python 回归 | 35/35、13/13、10/10 通过 |
| Godot headless | 背景随地点变色并淡入；立绘占位随说话人显隐；`_safe_id` 保留中文 |
| 场景字段 | 4 章带 location/tension 的产物：场景头、原文引用、`story.locations` 去重正确 |
| 素材清单 | 背景 4 / 立绘 3，全部可选且带降级；中文文件名正确 |

---

## 2026-07-06 第二批：便捷系统、设计层、质量闸门

### 新增

- **VN 便捷系统**（运行时脚本改为外部模板 `pi_mode/generators/vn_templates.py`，不再在 Python 里拼 GDScript）
  - `scripts/save_manager.gd`：3 个手动槽 + 自动槽（`user://`）、结局收集（跨存档）、已读行记录
  - backlog（Tab）、auto（A）、skip（S，只跳已读）、存/读档（F5/F9、菜单 3 槽）、
    流程图（章节进度 + 每章做过的选择）、结局收集（未解锁显示 `???`）、设置（字速 3 档 / 音量）
  - 全部面板程序化构建，`.tscn` 保持最小
- **设计中间层 `pi_mode/design.py`** → `data/design.json`
  - `protagonist/pov/agency`、`verbs`（带 gain/cost 与主动·退让倾向）、`resources`（→ stats）、
    `secrets`、`pivots`、`mechanisms`
  - 模板模式的选项改用动词生成（辩白/求人/讨价/走开…，副标题写代价），
    不再千篇一律的「直面/回避」；动词集强制包含主动与退让两类
- **质量闸门与自动试玩 `pi_mode/qa.py`**
  - `audit()`：悬空 flag（只写不读）、未使用声明、结局可达性（200 次随机试玩）、
    换词式分支（正文相似度 ≥0.72）、选项无状态变化、章节正文过少
  - VN 生成后自动运行，结论打进生成日志并写 `data/qa.json`
  - CLI：`python -m pi_mode.qa <项目目录|story.json> [--runs N]`

### 修复

- **模板模式 flag 只写不读**：模板模式现在也会生成 `conditional_lines`
  （「上回你选择了…」），选择在后续章节真的被看见
- **normal 结局恒不可达**：结局阈值改为多数决（≥0.7n），混合走向落到 normal；
  QA 200 次试玩分布 68/70/62，三结局全可达
- **存档读档类型错误**：JSON 读回的数字是 float，`_deserialize` 统一转回 int
  （GDScript 的 `or` 返回 bool，原写法 `dict or {}` 会得到 `true` 并报错）
- **末章 flag 误报**：QA 不再把末章写入的 flag 判为悬空（只能通过结局倾向生效，属结构性）

### 验证

| 项 | 结果 |
|---|---|
| Python 回归 | 35/35、13/13、9/9 通过 |
| Godot headless | backlog/流程图/结局收集/auto/skip/存档读档全部可用；存档前后 `stats` 一致 |
| 模板条件回响 | 第 2 章起插入回响行；`dangling_flags` 为空 |
| 结局可达性 | 三结局分布 68/70/62，无死路 |

---

## 2026-07-06 状态契约 + 真实分支/结局 + 音频首版

设计与评估见 `docs/IMPROVEMENTS.md`。

### 新增

- **状态契约 `pi_mode/story_state.py`**：状态变量先声明后使用
  - `StoryState` 从大纲的 `state_vars` + 分析的角色/关系构建 flags / stats / relations 表
  - 选择后果与条件表达式统一校验：未声明的 flag、虚构的关系 key（如 `角色_society`）、
    非法条件一律**丢弃并告警**，写入 `data/state.json`，不再静默计入结局
  - 关系 key 方向自动归一（`掌柜_孔乙己` → `孔乙己_掌柜`）
- **结局数据驱动**：`endings.json` 现在带 `trigger` + `priority` + `default`
  - 支持 flag / flag_count / stat / relation / hint_count / min_chapters 及 and/or 组合
  - `prompts/endings.txt`（新增）让 LLM 按主题与结局锚点写结局场景与达成条件
- **条件回响 `conditional_lines`**：早期选择在后续章节被看见
  - `branch_planning.txt` 为每个分支写 `payoff`，生成器累积"待回响"清单传给下一章
  - `vn_branches.txt` 产出条件回响行，运行时按状态插入章节
- **音频内容包计划 `pi_mode/audio.py`**（参考 [mrt-toolkit](https://github.com/boltomli/mrt-toolkit)）
  - story.json → 章节情绪/阶段聚类 → `audio/plan.json`（mrt2_small 批量计划）+ `data/audio.json`（运行时 cues）+ `audio/README.md`（生产步骤）
  - VN 运行时新增 `scripts/audio_manager.gd`：bed 交叉淡化 + stinger + 程序化合成 SFX（不需素材），
    三级兜底（目标 bed → fallback bed → 静音），**无音频文件时静默运行**
- **测试 `test_improvements.py`**：状态契约、条件校验、VN 产物结构、Twine setter/结局路由、编译运行时、音频计划

### 修复（缺陷级）

- **选项文本丢失**：按钮文字改用规划阶段的 `choice_texts.short_text`，副标题改用 `hint_text`，
  不再把内部标签 `branch_name` 当选项、把 `plot_impact` 当副标题剧透
- **`game_state` 不累积**：分支规划提示词里的"之前的选择"现在真的会累积并传入
- **伪台词**：删除把角色 `goal`/`background` 当台词的兜底；无 LLM 时章节退化为旁白（宁可少也不要假）
- **过拟合单一语料**：删除《骆驼祥子》专用的台词模板、选项模板与运行时硬编码 flag 名单
- **知识碎片越界**：解锁章节按实际章节数分配，不再指向不存在的 `chapter_14/21`
- **`ending_title` 文案不显示**：模板字符串转义导致 `{text}` 未替换，结局标题从未显示
- **运行时死代码与噪音**：移除 14 处调试 `print`、未调用的 `_check_endings`/`_show_feedback`（改为真正调用）
- **Twine 分支与结局完全失效**：
  - 运行时新增链接 setter：`[[文本->目标][set('flag', true); add('stat', 1)]]`，选择真正写入状态
  - 新增 `Ending_Router`：按 `good_count`/`bad_count` 条件分流到三个结局，不再显示永远为 0 的占位
  - 修复块级 `[if]`/`[else]` 正则（原本从不匹配）与嵌套条件泄漏（外层为假时内层文本仍会渲染）
  - 章节支持 `echoes` → `[if flag]` 的条件回响

### 验证

| 项 | 结果 |
|---|---|
| Python 回归 | 35/35、13/13、6/6 通过 |
| VN 产物在 Godot 4.7 headless 运行 | 脚本无解析错误；选择后 `face -1 / kept_job=true`；第二章出现条件回响；结局按 trigger 命中 |
| Twine 编译产物逐步走完四章 | 4 次坚守 → 希望结局；4 次退让 → 堕落结局 |
| 无音频素材启动 | 静默运行，无报错 |

---

## 2026-07-05 叙事系统升级

### 新增

- **故事大纲生成**: 新增 `prompts/outline.txt` 提示词，在分析情节前先生成高层大纲
  - 包含：故事梗概（logline）、三幕结构、分支点识别、角色弧线、结局变体
  - 大纲作为后续分支生成的参考，保持整体一致性
  
- **分支方向规划**: 新增 `prompts/branch_planning.txt` 提示词，在生成具体对话前先规划分支走向
  - 包含：情感基调、核心动作、剧情后果、角色影响、结局偏向
  - 先确定"走向方案"，再据此生成具体对话内容
  
- **情节真正影响选择**: 修改 `prompts/vn_branches.txt`，让选择真正改变剧情走向
  - 每个分支必须有明显不同的剧情发展（不只是语气变化）
  - 新增 `plot_impact` 字段，明确说明选择对后续剧情的具体影响
  - 要求至少一个"正面"选择和一个"负面"选择

### 改进

- **视觉小说生成器升级**: `visual_novel.py` 集成新的三阶段流程
  - 阶段1：生成故事大纲
  - 阶段2：为每个事件规划分支方向
  - 阶段3：基于规划生成具体对话内容
  
- **序章增强**: 序章现在会显示故事梗概和主题，帮助玩家快速理解故事

### 架构变化

```
原流程：
  文本 → 分析 → 生成分支 → 生成对话

新流程：
  文本 → 分析 → 生成大纲 → 规划分支方向 → 生成对话
```

---

## 2026-06-30 Web界面

### 新增

- **Web界面**: 新增 `web_server.py` + `web/index.html`，支持在浏览器中上传文本、分析、生成Twine游戏并实时预览
  - 启动方式: `uv run python web_server.py`，访问 http://localhost:8080
  - 支持粘贴文本、上传.txt文件、加载内置示例
  - SSE实时进度推送
  - 右侧iframe直接运行生成的互动故事

### 修复

- **Twine开场跳过**: 修复 `twine.py` 中 `story.initialPassage` 硬编码为 `'Chapter_01'` 导致首次进入游戏跳过序章的问题，改为 `'Start'`

## 2026-06-20 最新更新

### 模型配置

- **默认模型**: 更改为 `google/gemma-4-12b-qat`
- **Reasoning**: 设置为关闭，但注意 gemma 模型仍会生成 reasoning tokens

### Token 配置

- **max_tokens**: 增加到 `16384`，以容纳 reasoning tokens + 实际内容
- **chunk_size**: 减小到 `1200` 字符，提高成功率
- **timeout**: 增加到 `180` 秒（3分钟）

### 重要说明

gemma 模型即使设置 `reasoning.enabled: false`，仍会生成 reasoning tokens。这些 tokens 会占用 max_tokens 配额。因此需要：

1. 增加 max_tokens 到足够大（建议 16384 或更高）
2. 增加超时时间（建议 180 秒）
3. 减小文本分块大小（建议 1200 字符）

详见 `REASONING_NOTES.md`

---

## 2026-06-20 早期更新

### 文本分析优化

1. **分块处理**: 长文本自动分割成小块处理
2. **超时控制**: 可配置的超时时间，支持自动重试
3. **进度显示**: 实时显示分析进度
4. **错误处理**: 改进的错误提示和解决方案

### 新增文件

- `OPTIMIZATIONS.md` - 优化说明文档
- `REASONING_NOTES.md` - Reasoning tokens 说明
- `CHANGES.md` - 更新日志

### 配置更新

#### Godot 项目 (llm_client.gd)

```gdscript
@export var model: String = "google/gemma-4-12b-qat"
@export var max_tokens: int = 16384
@export var timeout_seconds: int = 180
@export var chunk_size: int = 1200
@export var enable_reasoning: bool = false
```

#### Python 脚本 (analyze.py)

```python
DEFAULT_MODEL = "google/gemma-4-12b-qat"
DEFAULT_MAX_TOKENS = 16384
DEFAULT_TIMEOUT = 180
DEFAULT_CHUNK_SIZE = 1200
DEFAULT_ENABLE_REASONING = False
```

### 测试更新

- 增加了 API 连接测试
- 更新了超时时间配置
- 添加了 reasoning tokens 说明
