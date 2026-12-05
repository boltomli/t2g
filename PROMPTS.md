# 提示词说明

针对本地小模型优化的提示词集合。核心约束是**结构化输出**：所有提示词都要求严格 JSON，
且引用的状态变量必须先声明后使用（见 `docs/IMPROVEMENTS.md` §2）。

## 文件一览

| 文件 | 用途 | 关键约束 |
|------|------|----------|
| `analyze.txt` | 文本分析 | 提取世界观/角色/关系/事件/冲突/主题 |
| `merge.txt` | 分块合并 | 同一格式，去重合并 |
| `recommend.txt` | 类型推荐 | 6 种预定义类型，最多 3 个 |
| `outline.txt` | 故事大纲 | **声明 `state_vars`（flags / stats）**、`protagonist`、`branch_points`、`ending_variants` |
| `branch_planning.txt` | 分支规划 | 只能使用已声明状态变量；每个分支必须给 `gain` / `cost` / `payoff` |
| `vn_branches.txt` | 分支内容 | 行类型（narration/dialogue/aside/stage）、**`conditional_lines` 条件回响**、禁止伪台词、禁止剧透 |
| `endings.txt` | 结局写作 | 5–8 行具体场景 + `trigger` 条件；禁止通用套话 |
| `twine_branches.txt` | Twine 分支 | 选择 + `echoes`（回响，只能引用已引入 flag） |
| `philosophy_*.txt` / `quiz_*.txt` | 其他生成器 | 哲学故事 / 测验 |

## 三阶段剧情管线（视觉小说）

```
analysis.json
   ↓ outline.txt        大纲 + state_vars 声明（状态契约的源头）
   ↓ branch_planning.txt 每章 2-3 个走向 + 代价 + 回响承诺（payoff）
   ↓ vn_branches.txt     具体对话 + consequences + conditional_lines
   ↓ endings.txt         三个结局场景 + 达成条件
```

### 状态契约在提示词里的位置

- `outline.txt` 产出 `state_vars = {flags[], stats[]}`，是**唯一**的变量声明来源
- `branch_planning.txt` 与 `vn_branches.txt` 都会拿到「可用状态变量（只能使用这些名字）」清单
- 生成后由 `pi_mode/story_state.py` 统一校验：未声明的 flag、虚构图关系 key、
  非法条件一律丢弃并告警（输出到 `data/state.json`），**不会静默计入结局**

### 回响（consequence echo）链路

1. `branch_planning.txt` 为每个分支写 `payoff`（"这个选择会在后面以什么形式被看见"）
2. 生成器把尚未回响的 payoff 累积进 `game_state`，随下一章的提示词一起传入
3. `vn_branches.txt` 据此产出 `conditional_lines`（条件 + 1–3 行）
4. 运行时按条件在章节开头插入这些行；Twine 侧对应 `echoes` → `[if flag]`

## 媒体计划提示词（media_plan.txt）

**用途**: 决定视觉小说需要哪些背景 / 立绘 / 动态背景 / CG / BGM，以及“为什么值得做”

**特点**:
- 只输出**语义绑定**（地点 / 角色 / 结局 / mood），**不输出文件名或路径**
- 必须先给出 `chapter_locations`（章节 → 地点映射），否则无法按地点去重
- 结果只落成计划（`data/media_plan.json`），不会发起任何生成
- 遵守 `str.format()` 约定：JSON 花括号写作 `{{ }}`

**流水线**:

```bash
uv run python -m pi_mode.generate -a analysis.json -t visual_novel -n my_vn --with-media-plan
uv run python -m pi_mode.media generated_games/my_vn plan      # → assets/MEDIA_PLAN.md
```

详见 `docs/MEDIA_SKELETON.md`。

## 调优建议

如果本地小模型输出不稳定：

1. 减少字段：先只保留必需结构（如只留 `world` + `characters`）
2. 在提示词里加一个完整输出示例
3. 降低温度：`.env` 中 `LLM_TEMPERATURE=0.3`
4. 缩小 `state_vars`：flag 控制在 3–6 个、stat 1–3 个
5. 校验告警变多时，先看 `data/state.json` 里的 warnings，再决定是放宽声明还是改提示词
