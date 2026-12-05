# 音频内容包（mrt-toolkit）

本目录由 `pi_mode/audio.py` 自动生成，只包含**计划与映射**，不含音频文件。
没有音频文件时，游戏会静默运行（不会报错）。

- bed（循环底噪）：3 条 × 60s
- stinger（一次性）：4 条 × 8s
- 预计算力：约 23 分钟（mrt2_small，CPU RTF≈6.5）

## 1. 生成（预生成内容包，CPU 不实时）

在 mrt-toolkit 仓库里跑（**不要用 MCP 跑内容包**：预估超 15 分钟会被拒绝，且无法续跑）：

```bash
cd <mrt-toolkit>
.venv/Scripts/python -m mrtlib.batch "test_improvements_output/demo_systems/audio/plan.json" --dry-run   # 只看估算
.venv/Scripts/python -m mrtlib.batch "test_improvements_output/demo_systems/audio/plan.json" --limit 2   # 先试 2 条
.venv/Scripts/python -m mrtlib.batch "test_improvements_output/demo_systems/audio/plan.json"             # 正式跑，可续跑
```

生成是**不可预审**的：必须人工试听，剔除瑕疵/跑题片段，缺额补产。

## 2. 后处理

1. 响度归一（电平差 < 1dB）
2. bed 首尾裁 loop 点（2–4s 交叉淡化），保证循环无接缝
3. 编码：Opus 128k 或 OGG（运行时按 `extensions` 顺序查找 `.ogg/.wav/.opus/.mp3`）

## 3. 放置

把处理好的文件按 `cues.json` 里的 `stem` 命名，放到 Godot 项目的 `res://audio/`：

```
<project>/audio/bed_bleak_setup_60s.ogg
<project>/audio/stinger_good_8s.ogg
```

文件扩展名可以变（只要 stem 一致）；`data/audio.json` 是运行时实际读取的映射。

## 4. 注意

- 生成会吃满全部 CPU 线程，**不要与游戏同机并跑**
- 权重许可以 HuggingFace 模型卡为准，商用发行前自行确认
- 改词库后只需重产变化的聚类（mrt 的 manifest key = hash(prompt+model+params+duration)）
