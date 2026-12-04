# Text2Game 改进方案

> 本文是针对当前 text-to-game 框架的评估结论与改进路线图。
> 覆盖三块：**文本分析 / 剧情撰写 / 游戏表现力**，重点在游戏设计本身。
> 音频（BGM / 音效）方案参考 [boltomli/mrt-toolkit](https://github.com/boltomli/mrt-toolkit)（Magenta RealTime 2 本地音乐生成工具集），见 §6。
>
> 落地状态见 §9「落地进度」。所有结论都基于对代码与实际生成产物（`generated_games/孔乙己_vn`、`generated_games/孔乙己_twine`）的检查。

---

## 1. 现状评估

### 1.1 管线

```
文本 → analyze.py（分块 → LLM 提取 → 分字段 LLM 合并）
     → recommend（6 个类型名里挑 3 个）
     → 生成器
        ├─ visual_novel.py：outline → branch_planning → vn_branches → Godot 项目
        ├─ twine.py：每章 LLM 分支 → .twee → compile_twee.py → 单文件 HTML
        ├─ quiz.py / philosophy.py
     → 可玩产物
```

### 1.2 实际产物长什么样（孔乙己 VN）

- 4 章，每章 5–6 行，**每章固定 3 个选项**
- 每个选项播 3 行 `branch_lines`，然后 `game_scene.gd` 无条件进入下一章
- 3 个结局，全部是模板句（"也许，明天会更好。"），由 `ending_hint` 计数 + 硬编码 flag 决定
- 角色"台词"实为分析阶段的目标描述：`孔乙己：「在困境中寻求生存，并试图维护一种虚假的体面。」`
- Twine 版：所有选项 target 被强制改写为下一章；flag 用 `[if flag]story.state.set(...)` 包裹（flag 永不为真 → **永不赋值**）；结局页读 `good_count` 永远是 0

**结论：两个输出都是"带选项的线性 PPT"，选择只影响最后一页的计数。**

### 1.3 问题清单

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| 1 | 假分支：分支播完直接回主线，无 state-gated 后续内容 | `game_scene.gd` `_on_branch_finished → _go_to_next_chapter` | 选择无意义 |
| 2 | 结局是计分器：大纲的 `branch_points`/`ending_variants`/`character_arcs` 生成后从未被消费；`endings.json` 无 `trigger`；运行时 `_check_endings()` 写了从不调用 | `visual_novel.py::_build_endings`、`game_scene.gd:277` | 多结局是假的 |
| 3 | 状态无 schema：LLM 自由命名 flag、虚构关系 key（`孔乙己_narrator`） | `story.json` choices.consequences | 运行时只能计数，无法判断 |
| 4 | `game_state` 从不累积：分支规划提示词里的"之前的选择累积"永远为空 | `visual_novel.py:694` 初始化后无写入 | 分支之间无因果链 |
| 5 | 玩家身份/POV 未定义，主角 = `characters[0]` | 无 protagonist 字段 | 选项与叙述视角错位 |
| 6 | 事件是摘要不是场景：无地点/在场者/张力/原文依据 | `prompts/analyze.txt` | 章节稀薄、无法驱动表现层 |
| 7 | 角色台词 = goal 文本 | `_build_dialogue_text` 兜底 `return goal` | 叙事质量崩塌 |
| 8 | 选项文本丢失：规划的 `choice_texts` 被丢弃，按钮用内部标签 `branch_name`，副标题用 `plot_impact`（剧透） | `visual_novel.py:451-455` | 选择不可读 + 剧透 |
| 9 | 选择密度/权重失控：每章必选、必是 good/normal/bad 三选 | `prompts/vn_branches.txt` 规则 10 | 选择疲劳、无策略 |
| 10 | 严重过拟合单一语料：模板与运行时里全是《骆驼祥子》词汇与 flag | `_build_dialogue_text`、`_write_game_scene_script` | 换文本即露馅 |
| 11 | 表现层近乎为零：纯文字 + 打字机；无 backlog/auto/skip/存档/流程图/结局收集；知识面板与 `_show_feedback` 是死代码；知识解锁指向不存在的章节；14 处调试 print | `game_scene.gd`、`_build_knowledge` | 不像一个游戏 |
| 12 | 推荐环节不接机制：只在类型名里挑 | `prompts/recommend.txt` | 类型与文本特征脱节 |
| 13 | 无音频 | — | 氛围缺失 |

---

## 2. 目标架构

核心思想：**把"状态"和"分支图"从渲染器里抽出来，做成引擎无关的中间层**，LLM 只产出这一种格式，Godot 与 HTML 都是渲染器。

```
文本
 └─ analysis.json        世界/角色/关系/事件/冲突/主题            （现状）
     └─ design.json      设计中间层：主角与POV、动词集、资源、秘密、关系轴、状态变量表、结局锚点
         └─ story.json   分支图：chapters × lines × choices × conditional_lines × endings(trigger)
             ├─ Godot 渲染器（VN）
             ├─ HTML 渲染器（Twine 兼容运行时）
             └─ audio/plan.json（mrt-toolkit 内容包计划）
```

### 2.1 状态契约（state schema）

所有状态变量**先声明后使用**，生成后做校验与归一：

```json
{
  "flags": [{"name": "kept_dignity", "description": "是否维护了体面"}],
  "stats": [{"name": "face", "label": "体面", "initial": 0, "min": -5, "max": 5}],
  "relations": [{"key": "孔乙己_掌柜", "from": "孔乙己", "to": "掌柜", "initial": 0}]
}
```

- 选择的后果只能引用已声明的 flag / stat / relation key
- 未知 key：归一（关系端点都是已知角色则规范化 key）或丢弃 + 警告，**绝不静默计入总分**
- 关系 key 统一 `from_to`（按 relationships.json 的方向），不再出现 `孔乙己_narrator` 这类虚构 key

### 2.2 条件表达式（condition）

生成器与两个渲染器共用同一套条件类型：

| type | 字段 | 含义 |
|---|---|---|
| `flag` | `key`, `value`(默认 true) | 标志等于某值 |
| `flag_count` | `prefix`, `min` | 以 prefix 开头的真 flag 数量 ≥ min |
| `stat` | `key`, `op`(>=,<=,>,<,==), `value` | 数值比较 |
| `relation` | `key`, `op`, `value` | 关系值比较 |
| `hint_count` | `hint`(good/bad/normal), `min` | 结局倾向计数（兼容旧数据） |
| `min_chapters` | `value` | 已完成章节数 |

组合：`{"type": "and"|"or", "conditions": [...]}`。

### 2.3 行类型（line）

`narration` / `dialogue` / `aside`（内心独白）/ `stage`（舞台指示：表情、动作、镜头）/ `title`。
现有数据只有 `speaker + text + effect`，表现层没有东西可驱动——扩展后立绘、镜头、音效才有依据。

---

## 3. 文本分析改进

1. **新增设计中间层 `design.json`**（最关键）：
   - `protagonist` + `pov` + 玩家可控范围（能改变什么、不能改变什么）
   - `verbs` 动词集：这个故事里玩家能做什么（隐忍/反抗/辩解/交易/偷窃/调查/求助/离开…）→ 决定选项空间
   - `resources` 可数值化的筹码（钱、体面、健康、信任、证据）+ 初值/范围 → stat 系统
   - `secrets` 信息差表（谁知道什么、谁隐瞒什么）→ 线索/解锁机制
   - `relations` 带极性(-3..+3)与张力
   - `pivots` 原文中的可改变点，标注 `reversible` / `cost`
   - `state_vars` 状态变量表（§2.1）
   - `ending_anchors` 结局锚点 + 达成条件
2. **事件 → 场景**：每个 event 拆 1–3 个 scene，补 `location / time / present / goal / obstacle / turn / outcome / tension(1-10) / source_quote / dialogue_seeds`。`source_quote` 同时解决保真与风格问题。
3. **风格指纹**：人称、句长、文白程度、意象库、称谓习惯 → 写作阶段复用，避免 AI 腔。
4. **合并不重写**：保留 `source_span`（chunk + 段落范围）与 evidence；merge 只做归并去重，不让 LLM 重排 `order`、改写描述（非线性叙事有风险）。
5. **拆分世界观字段**：`world.name` 语义混乱（"酒店/市井社会"）→ `title` / `setting` / `playable_rules`（什么能做、代价是什么）。
6. **可玩性评估**：输出选择点密度、可追踪状态量、可分叉结局数，作为推荐依据。

---

## 4. 剧情撰写改进

1. **先画分支图，再写内容**：outline 的 `branch_points` 作为图的一级输入；每条边必须声明 `payoff`（"这个选择在第 N 章以什么形式回响"）。生成后做**引用完整性校验**：每个 flag 至少被消费一次（出现在某个 `conditional_lines` / ending trigger 里），否则删除。
2. **状态先定义后使用**：把合法变量清单塞进提示词，禁止自由命名（§2.1）。
3. **选择设计规范**（写进 prompt + 校验器）：
   - 密度按张力曲线：3–5 章一次重大抉择，其余轻选择/对话选择，允许无选择章
   - 用**代价**而非善恶：每个选项 `gain` + `cost`，避免"明显好 vs 明显坏"
   - 区分**不可逆选择**（影响结局/角色存亡）与**态度选择**（只影响关系/台词）
   - 允许第三种：**沉默/超时**
   - 选项文字用玩家动词短语；副标题给内心暗示，**不要把 `plot_impact` 当副标题剧透**
4. **后果回响（consequence echo）**：每个重大选择产出 1–2 段回响片段，按条件插入后续章节（`conditional_lines`）；同一场景按关系值准备多套台词；支持角色缺席/存活分支。
5. **结局按条件表达式写作**：结局 = `trigger` + LLM 基于原文结局与主题写的结局场景，替换通用模板；补"角色命运后记"与结局收集。
6. **修掉写作层硬伤**：禁止把 `goal`/`background` 当台词；POV 全局统一；提示词附 `source_quote` 与风格指纹；每场 8–15 行、冲突—缓解交替。
7. **质量闸门（critic pass）**：分支文本相似度检测（防"换词式分支"）、speaker 必须在场、flag 消费检查、结局可达性（图遍历）、套话黑名单。

---

## 5. 游戏表现力改进

1. **让状态成为真系统**：`GameState`（flags / stats / relations / clues / 已读集合）+ 条件求值器；结局 = trigger，章节支持 conditional_lines 与 variant。
2. **VN 必备系统**（当前全缺）：backlog、auto、skip（已读快进）、多槽存档/读档、**分支流程图**（兼作"你错过的分支"提示）、结局收集、设置（字速/音量/透明度）、全局已读标记。
3. **选择反馈可感知**：关系/数值变化提示、不可逆标记、结局前的"命运回顾"（由实际选择生成，而非三句硬编码）。
4. **表现层最小可行升级**（无美术素材也能做）：
   - 背景按 `scene.location` 映射 + 转场（fade / iris / shake / flash）
   - 角色用"剪影 + 色调 + 名牌"占位，有素材时换立绘与表情差分
   - 逐字速度可调、标点停顿、强调字、冲击场景慢字
   - 音频见 §6
5. **机制扩展（不止 VN）**——按文本能支撑的动词/资源选机制组合，而不是在类型名里挑：
   - 数值/资源型：stat + **检定**（门槛或成功率）、行动点
   - 线索/推理型：`secrets` → 线索簿，收集线索解锁选项（选项带 lock 条件 + "需要线索 X"提示）
   - 关系型：好感/信任门槛解锁支线
   - 时间压力型：日程/期限、限时抉择
   - 探索型：地点 hub + 自由访问节点
6. **统一叙事中间格式**：LLM 只产出一种格式（分支图 + 状态 + 条件），Godot/HTML 都是渲染器——一次校验，两端一致。远期可直接采用 Ink。
7. **素材管线**：角色卡 → 立绘/表情差分，`location` → 背景，风格统一；缺失时降级占位。
8. **自动试玩与回归**：bot 遍历分支图，统计可达结局数、死路、选择分布、每章字数/时长。现有测试只测管线不测内容质量。

---

## 6. 音频方案（参考 mrt-toolkit）

### 6.1 mrt-toolkit 是什么、约束是什么

[mrt-toolkit](https://github.com/boltomli/mrt-toolkit) = **Magenta RealTime 2（MRT2）本地音乐生成工具集**：MCP 服务端 + 可续跑批量 CLI + skill + 设计方案。关键事实（来自其 README / `docs/design.md` / `skill/SKILL.md`）：

| 项 | 结论 |
|---|---|
| 模型 | `mrt2_small` 230M（JAX CPU 后端）；`mrt2_base` 2.4B **未标定**，不得写进产能计划 |
| 速度 | **RTF ≈ 6.5**（1s 音频 = 6.5s 算力），模型加载 15s，热态嵌入 0.42s |
| 实时性 | **CPU 不实时**；实时流式仅 Apple Silicon（MLX）。Windows 只能"预生成内容包 + 后台生成接管" |
| 输出 | 48kHz 立体声 wav；prompt 用**英文风格描述**（如 `"calm ambient forest, sparse piano"`） |
| 生产入口 | `python -m mrtlib.batch plan.json`（**不要用 MCP 跑内容包**：预估超 15 分钟直接拒绝，且进程被杀无法续跑） |
| 续跑 | 每出一条原子写 manifest；`key = hash(prompt+model+params+duration)`，重跑自动跳过已完成项 |
| 资源 | 生成吃满全部 CPU 线程，**勿与游戏并跑**（限速后 RTF 恶化到 8~12×，未实测） |
| 许可 | 代码 MIT；**权重许可以 HF 模型卡为准，商用发行前必须自行确认** |
| 消费端 | 其 skill 明确"游戏内消费（环形缓冲、三级兜底、ducking）**不在其范围**"，需我们自己实现 |

**对我们的直接结论：**
- **BGM 走"形态 A：预生成内容包"**（保底、零运行时依赖、可质检），不做进程内实时生成。
- **MRT2 是音乐模型，不适合做 UI/打字/选择这类音效**。SFX 走**程序化合成**（Godot `AudioStreamGenerator` / 预置合成）或 CC0 素材库；短促的**音乐性 stinger**（结局、重大转折）可以用 MRT2 生成 5–10s 片段。

### 6.2 状态聚类与词库（我们的核心工作）

MRT2 需要"状态 → 英文风格 prompt"的词库（其 design.md §5 步骤 2 明确词库尚未产出）。我们从 story.json 自动聚类：

| 维度 | 来源 | 档位 |
|---|---|---|
| `mood` | 章节 `atmosphere` / 事件张力 | calm / tense / bleak / warm / … |
| `phase` | 章节在整体中的位置 | setup / conflict / resolve（按 order 三分） |
| `kind` | 用途 | `bed`（循环底噪）/ `stinger`（一次性） |

生成 `audio/plan.json`（mrt-toolkit 批量计划格式）：

```json
{
  "model": "mrt2_small",
  "out_dir": "audio/raw",
  "items": [
    {"prompt": "sparse guzheng, cold room tone, slow, melancholic", "duration_s": 60, "name": "bed_bleak_setup"},
    {"prompt": "tense low strings, slow heartbeat percussion", "duration_s": 60, "name": "bed_tense_conflict"},
    {"prompt": "single piano note, long reverb, resolved, hopeful", "duration_s": 8, "name": "stinger_good"}
  ]
}
```

配套产出 `audio/cues.json`（运行时映射，state/mood → clip 文件），与 mrt 的 `manifest.json`（生成事实）分层——后者记"怎么重产"，前者记"游戏怎么用"。

### 6.3 生产流程

1. `python -m pi_mode.audio <story.json|project_dir> -o <project>/audio` → 生成 `plan.json` + `cues.json` + 词库说明
2. 在 mrt-toolkit 仓库跑 `.venv/Scripts/python -m mrtlib.batch <plan.json> --dry-run` 看估算，再 `--limit 2` 试产，最后正式跑（可续跑，Ctrl-C 安全）
3. **试听质检（必做）**：模型输出不可预审，人工剔除瑕疵/跑题，缺额补产
4. 后处理：响度归一（电平差 <1dB）、首尾 2–4s 交叉淡化裁 loop 点
5. 编码打包：Opus 128k（≈58MB/h）；一个 VN 内容包控制在 8–16 条 bed + 4–6 条 stinger
6. 增量：改词库只重产变化聚类（mrt 的 manifest key 已支持）

### 6.4 运行时消费（我们自己实现）

- **层结构**：`bed`（常驻 loop）+ `stinger`（一次性）+ `sfx`（程序化）
- **切换**：章节/情绪切换时**交叉淡化**（1.5–2.5s），不做硬切；状态防抖（同一 bed 最小驻留时间），避免来回跳
- **连续参数**（音量、滤波）走引擎内 DSP，即时生效，不等模型
- **ducking 在引擎侧**：音乐独立 bus，SFX/对白侧链压限
- **永不静音**：三级兜底 = 目标 bed → 同 mood 的通用 bed → 静音（最后一级，宁可无声也不报错）
- **无素材降级**：`cues.json` 缺失或音频文件不存在时，音频层整体静默关闭，游戏照常可玩（这是首版必须保证的）

### 6.5 验收与风险

| 项 | 标准 |
|---|---|
| 生产 | 一晚产出 ≥ 16 条通过试听的片段；归一后电平差 <1dB；loop 无接缝 |
| 运行时 | 章节切换 0–2s 出声；无素材时零报错；连续切换 10 次无爆音 |
| 风险 | ① 生成"游戏感"不足 → 迭代词库；② 抢 CPU → 限线程 + 降优先级，且**生成绝不与游戏同机并跑**；③ 权重许可 → 发行前核对 HF 模型卡 |

---

## 7. 路线图

| 阶段 | 内容 | 说明 |
|---|---|---|
| **P0 缺陷** ✅ | 选项文本丢失、game_state 不累积、flag/关系无 schema、goal 当台词、endings 无 trigger、知识解锁越界、运行时硬编码 flag 与死代码、Twine flag/结局失效 | 改动小、收益最大，先做 |
| **P1 重要** ✅ | 状态契约（声明式 state vars）+ 条件表达式求值（结局 trigger、conditional_lines 回响）+ VN 必备系统（backlog/auto/skip/存档/流程图）+ 音频首版（内容包计划 + 运行时消费层） | 让"选择真的有后果" |
| **P2** ✅ | design.json 设计中间层 + 场景级分析 + 机制级推荐 + 表现层（背景/立绘占位/转场）+ 质量闸门与自动试玩 + 素材清单 | 从"能跑"到"好玩" |
| **P3** | 统一叙事中间格式（Ink）与多引擎渲染 | 规模化，未开始 |

> P0–P2 已落地并验证；唯一未做的是 P3 的「统一叙事中间格式（Ink）」——
> 目前 VN（Godot）与 Twine（HTML）各自渲染同一份 story/state 语义，
> 换 Ink 属于架构演进，收益在于跨引擎复用与更强的条件/变量语法。

---

## 8. 验收标准（每阶段）

- **P0**：重新生成孔乙己 VN/Twine，① 选项文字来自规划阶段、② 无 `goal` 伪台词、③ endings.json 带 trigger 且运行时按数据判定、④ 生成的 `game_scene.gd` 无任何特定作品词汇、⑤ Twine 的 flag 真实生效且结局按状态分流、⑥ 知识解锁章节均存在
- **P1**：① 存在被后续章节消费的状态（回响）、② 结局可达性检查通过、③ 无音频素材时游戏零报错、④ 有存档/backlog/auto/skip
- **P2/P3**：见各阶段细则

---

## 9. 落地进度

| 项 | 状态 |
|---|---|
| P0 缺陷修复（VN 生成器 / VN 运行时 / Twine） | ✅ 已完成（见下） |
| 状态契约 + 条件表达式 + 结局 trigger + conditional_lines 回响 | ✅ 已完成 |
| 音频内容包计划生成 + VN 运行时音频层（无素材静默降级） | ✅ 首版完成 |
| VN 必备系统（backlog / auto / skip / 存档 / 流程图 / 结局收集 / 设置） | ✅ 已完成 |
| design.json 设计中间层（动词/资源/秘密/可改变点/机制） | ✅ 已完成 |
| 质量闸门（悬空 flag / 结局可达性 / 换词分支）+ 自动试玩 | ✅ 已完成 |
| 场景级分析（event → scene，含 location/present/tension/source_quote） | ✅ 已完成 |
| 表现层（地点背景 + 转场、立绘占位/贴图、张力影响字速） | ✅ 首版完成 |
| 素材清单（assets/manifest.json + 命名约定 + 降级） | ✅ 已完成 |
| 统一叙事中间格式（Ink） | ⬜ 未开始 |

### 本次改动清单

**提示词**
- `prompts/outline.txt`：新增 `state_vars`（flag / stat / relation 声明）
- `prompts/branch_planning.txt`：注入合法变量清单与待回响列表；分支需给出 `payoff`
- `prompts/vn_branches.txt`：`conditional_lines`（条件回响行）、行类型、禁止剧透
- `prompts/endings.txt`（新增）：基于主题与结局锚点写结局场景 + trigger 条件

**VN 生成器 `pi_mode/generators/visual_novel.py`**
- 状态变量表构建与校验归一（`StoryState`）：未知 flag 丢弃并告警、关系 key 规范化
- `game_state` 逐章累积（已引入变量 + 待回响 payoff）
- 选项文本改用规划阶段的 `choice_texts`（`short_text` / `hint_text`），`plot_impact` 不再当副标题
- 删除《骆驼祥子》硬编码台词模板；无 LLM 时章节只保留旁白（不再把 `goal` 当台词）
- 结局：`endings.json` 带 `trigger` + `priority` + `default`，LLM 写结局文本（失败回退模板）
- 知识碎片解锁章节按实际章节数分配（不再指向不存在的章节）
- 章节新增 `conditional_lines`（条件回响）

**VN 运行时模板（生成物 `scripts/game_scene.gd`）**
- 结局判定完全数据驱动（`_evaluate_condition` 支持 flag / flag_count / stat / relation / hint_count / min_chapters），移除硬编码 hope/despair flag
- 章节加载时按条件插入 `conditional_lines`
- 选择后显示数值/关系变化反馈；知识碎片解锁提示
- 移除调试 print 与死代码；修复 `ending_title` 文案未显示的 bug

**Twine `pi_mode/generators/twine.py` + `pi_mode/compile_twee.py`**
- 运行时支持链接 setter：`[[文本->目标][set('flag', true); add('stat', 1)]]`
- 选择真实写入状态；末章进入 `Ending_Router`，按状态条件分流到三个结局
- 章节支持 `[if]` 条件回响文本；结局页不再显示永远为 0 的 `good_count`

**音频**
- `pi_mode/audio.py`（新增）：story.json → 状态聚类 → mrt-toolkit `plan.json` + `cues.json`
- VN 运行时音频层：`bed` 交叉淡化 + `stinger` + 程序化 SFX，无素材时静默降级

### 第二批（遗留项）

**VN 必备系统（`pi_mode/generators/vn_templates.py`）**
- 运行时脚本外置为模板文件（不再在 Python 里拼 GDScript，避免转义/`{text}`
  未替换这类历史 bug）
- 新增 `scripts/save_manager.gd`：3 个手动槽 + 自动槽、`user://` 存储、
  结局收集（`meta.json`）与已读行记录（跨存档共享）
- scene 脚本新增：backlog（Tab）、auto（A）、skip（S，只跳已读）、
  3 槽存档/读档（F5/F9）、流程图（章节进度 + 做过什么选择）、
  结局收集（未解锁显示 `???`）、设置（字速 3 档、音量）
- 所有面板**程序化构建**，`.tscn` 保持最小，便于逐版本升级

**设计中间层（`pi_mode/design.py`）**
- 从分析结果推导 `design.json`：`protagonist/pov/agency`、`verbs`（含 gain/cost 与
  主动/退让倾向）、`resources`（对应 stats）、`secrets`、`pivots`、`mechanisms`
- 纯启发式，无 LLM 也有设计层；动词集强制包含「主动」与「退让」两类
  （只有主动动词的故事做不出取舍）
- 模板模式的选项改用动词生成（`辩白/求人/讨价/走开…`，副标题写代价），
  不再千篇一律的「直面/回避」；`design.json` 一并写入 `data/`

**质量闸门与自动试玩（`pi_mode/qa.py`）**
- `audit()`：悬空 flag（只写不读，末章属结构性例外）、未使用的声明、
  结局可达性（200 次随机试玩）、换词式分支（正文相似度 ≥0.72）、
  选项无状态变化、章节正文过少
- `playthroughs()`：随机走 N 遍，统计结局分布、死路、不同路径数
- VN 生成后自动运行并写 `data/qa.json`，生成日志里直接打印结论
- CLI：`python -m pi_mode.qa <项目目录或 story.json> [--runs N]`

### 第三批（场景与表现力）

**场景级分析**
- `prompts/analyze.txt` 的 event 增加可选场景字段：`location / time / present / tension /
  source_quote / dialogue_seeds`；`analyze.py` 校验时容忍缺失（老数据不受影响）
- VN 章节现在有场景头（地点 · 时间）、在场提示，并引用 `source_quote` 原文句，
  避免整章都是分析摘要

**表现层（无美术素材也能跑）**
- 背景：按 `chapter.location` 派生稳定色调并在切换时淡入；若存在
  `res://images/bg_<id>.png` 则自动贴图
- 立绘：非旁白说话时显示角色色块剪影 + 名牌；若存在
  `res://images/portrait_<id>.png` 则换成贴图（`_neutral` 作为回退）
- 节奏：`tension >= 7` 的章节字速放慢 1.5 倍（压迫感）
- `_safe_id` 只替换路径不安全字符，**保留中文**（否则所有地点会共用一张背景）

**素材管线 `pi_mode/assets.py`**
- 扫描 story/characters 生成 `assets/manifest.json` + `assets/README.md`：
  需要哪些背景/立绘、目标路径、尺寸、生成 prompt、降级方案
- 所有素材标记为可选（`required: false`），缺失时运行时用占位
- CLI：`python -m pi_mode.assets <项目目录>`

**测试**
- `test_improvements.py`（10 项）：状态契约、条件校验、VN 产物、Twine setter/结局路由、
  编译运行时、音频计划、QA 闸门、设计层、生成物新系统、**场景字段与素材清单**

### 验证方式与结果

| 验证 | 方式 | 结果 |
|---|---|---|
| Python 回归 | `test_shared_and_generators.py` / `test_vn_generator.py` / `test_improvements.py` | 35/35、13/13、6/6 通过 |
| VN 产物可运行 | `godot --headless --path <project>` 加载脚本 + 驱动一次选择 | 脚本无解析错误；stat/flag 初值正确；选择后 `face -1 / kept_job=true`；第二章出现条件回响 |
| 结局数据驱动 | 同一产物跑两次不同选择路径 | `face<=-1` → bad 结局，`face>=1` → good 结局 |
| Twine 真实状态 | 编译产物在 headless JS 环境逐步走完四章 | `good_count=4` → 希望结局；`bad_count=4` → 堕落结局 |
| 音频无素材 | 项目内无音频文件启动 | 静默运行，无报错 |
| 便捷系统 | Godot headless 驱动 backlog/流程图/结局收集/auto/skip/存档读档 | 面板行数正确；存档后 `stats` 与存档前一致（int 类型保持） |
| 模板条件回响 | 生成后检查 `conditional_lines` 与 QA | 第 2 章起插入「上回你选择了…」；`dangling_flags` 为空 |
| 结局可达性 | QA 200 次随机试玩 | 三结局分布 68/70/62，无死路；阈值改为「多数决」（≥0.7n）后才全部可达 |
| 表现层 | Godot headless 驱动 `_apply_background` / `_update_portrait` | 背景色随地点变化并淡入；旁白时立绘隐藏、角色说话时显示占位；`_safe_id` 保留中文 |
| 场景字段 | 生成 4 章带 location/tension 的产物 | 章节有场景头与原文引用；`story.locations` 去重正确 |
| 素材清单 | 生成后检查 manifest | 背景 4 / 立绘 3，全部可选且带降级；中文文件名正确 |

### 已知遗留

- `test_system.py` 的「模拟分析」用例调用 `uv run`，在已有 `.venv` 的环境下会因
  目录占用失败（环境问题，非本次改动引入）。
- 模板（无 LLM）模式的章节仍是旁白 + 选择，没有对话：台词只由 LLM 阶段产出，
  宁可少也不要伪台词。
