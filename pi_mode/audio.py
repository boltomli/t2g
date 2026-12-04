#!/usr/bin/env python3
"""
音频内容包计划生成器（BGM / stinger）

输入：VN 的 story.json（+ endings.json）
输出：
  <out>/plan.json    mrt-toolkit 批量计划（`python -m mrtlib.batch plan.json`）
  <out>/cues.json    运行时映射：章节 → bed，结局 → stinger
  <out>/README.md    生产与后处理步骤

设计依据见 docs/IMPROVEMENTS.md §6：
- MRT2 在 CPU 上不实时（RTF≈6.5），所以只做**预生成内容包**，不做进程内实时生成。
- MRT2 是音乐模型：bed 与音乐性 stinger 交给它；UI/打字/选择等 SFX 由运行时程序化合成。
- 运行时三级兜底：目标 bed → fallback bed → 静音；本模块只产出计划与映射，
  没有音频文件时游戏照常可玩。

用法：
    python -m pi_mode.audio generated_games/xxx_vn -o generated_games/xxx_vn/audio
    python -m pi_mode.audio path/to/story.json
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ── 氛围 → mood 关键词（中文） ──────────────────────────────────────
MOOD_KEYWORDS: Dict[str, List[str]] = {
    "bleak": ["压抑", "阴沉", "黑暗", "绝望", "荒凉", "冷酷", "窒息", "宿命"],
    "tense": ["紧张", "危险", "冲突", "悬疑", "压迫", "焦虑", "惊", "对峙"],
    "sorrow": ["悲伤", "哀", "悲剧", "凄", "孤独", "离别", "无奈", "苍凉"],
    "warm": ["温暖", "希望", "明亮", "温馨", "轻快", "治愈"],
    "mystic": ["神秘", "奇幻", "诡", "超自然", "梦幻", "迷雾"],
    "calm": ["平静", "日常", "宁静", "舒缓", "市井", "朴素"],
}

# ── mood → 英文风格描述（MRT2 的 prompt 用英文） ───────────────────
BED_PROMPTS: Dict[str, str] = {
    "calm": "calm ambient underscore, soft sustained pads, sparse piano, slow tempo",
    "bleak": "desolate ambient underscore, cold sustained strings, sparse low piano, slow, minor key",
    "tense": "tense cinematic underscore, low pulsing strings, slow heartbeat percussion, suspense",
    "sorrow": "melancholic underscore, solo erhu and piano, slow, sparse, mournful",
    "warm": "warm gentle underscore, soft piano and strings, hopeful, slow",
    "mystic": "mysterious ambient underscore, airy pads, distant bells, slow",
}

PHASE_MODIFIERS: Dict[str, str] = {
    "setup": "introductory, sparse arrangement",
    "conflict": "building tension, fuller arrangement",
    "resolve": "resolving, thinning out, reflective",
}

STINGER_PROMPTS: Dict[str, str] = {
    "good": "single warm piano chord with long reverb, resolved, hopeful",
    "bad": "dark low string cluster, dissonant, long decay",
    "normal": "soft neutral piano note, long reverb, ambiguous",
    "turn": "short tense string swell, unresolved, cinematic",
}

BED_DURATION_S = 60
STINGER_DURATION_S = 8
DEFAULT_MOOD = "calm"

AUDIO_EXTENSIONS = [".ogg", ".wav", ".opus", ".mp3"]


def detect_mood(text: str) -> str:
    """根据氛围/描述文本判断 mood。"""
    if not text:
        return DEFAULT_MOOD
    best, best_hits = DEFAULT_MOOD, 0
    for mood, keywords in MOOD_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in text)
        if hits > best_hits:
            best, best_hits = mood, hits
    return best


def phase_for(index: int, total: int) -> str:
    """按位置三分：铺垫 / 冲突 / 收束。"""
    if total <= 0:
        return "setup"
    ratio = index / total
    if ratio < 1 / 3:
        return "setup"
    if ratio < 2 / 3:
        return "conflict"
    return "resolve"


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return cleaned[:40] or "clip"


def build_audio_plan(story: Dict[str, Any], endings: Optional[Dict[str, Any]],
                     out_dir: Path) -> Dict[str, Any]:
    """从故事结构生成 mrt-toolkit 计划与运行时 cues。

    返回 {"plan_path", "cues", "bed_count", "stinger_count"}。
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    chapters: List[Dict[str, Any]] = list(story.get("chapters", []) or [])
    prologue: Dict[str, Any] = story.get("prologue", {}) or {}
    global_atmosphere = str(story.get("atmosphere", ""))

    # ── 聚类：章节 → (mood, phase) ──
    chapter_cues: Dict[str, str] = {}
    beds: Dict[str, Dict[str, Any]] = {}

    def register(mood: str, phase: str) -> str:
        key = f"{mood}_{phase}"
        if key not in beds:
            prompt = f"{BED_PROMPTS.get(mood, BED_PROMPTS[DEFAULT_MOOD])}, {PHASE_MODIFIERS[phase]}"
            beds[key] = {
                "stem": f"bed_{key}_{BED_DURATION_S}s",
                "prompt": prompt,
                "duration_s": BED_DURATION_S,
                "kind": "bed",
            }
        return key

    if prologue:
        mood = detect_mood(f"{prologue.get('atmosphere', '')} {global_atmosphere} {prologue.get('title', '')}")
        chapter_cues["prologue"] = register(mood, "setup")

    total = len(chapters)
    for i, chapter in enumerate(chapters):
        cid = str(chapter.get("id") or f"chapter_{i + 1:02d}")
        text = " ".join(str(chapter.get(k, "")) for k in ("atmosphere", "title", "event_title"))
        text = f"{text} {global_atmosphere}"
        mood = detect_mood(text)
        chapter_cues[cid] = register(mood, phase_for(i, total))

    # fallback bed：全局氛围
    fallback_key = register(detect_mood(global_atmosphere), "setup")

    # ── stinger：结局 + 重大抉择 ──
    stingers: Dict[str, Dict[str, Any]] = {}
    for eid in sorted((endings or {}).keys()):
        prompt = STINGER_PROMPTS.get(eid)
        if not prompt:
            continue
        stingers[eid] = {
            "stem": f"stinger_{_slug(eid)}_{STINGER_DURATION_S}s",
            "prompt": prompt,
            "duration_s": STINGER_DURATION_S,
            "kind": "stinger",
        }
    if any(ch.get("choices") for ch in chapters):
        stingers["turn"] = {
            "stem": f"stinger_turn_{STINGER_DURATION_S}s",
            "prompt": STINGER_PROMPTS["turn"],
            "duration_s": STINGER_DURATION_S,
            "kind": "stinger",
        }

    # ── mrt-toolkit plan.json ──
    items = [
        {"prompt": b["prompt"], "duration_s": b["duration_s"], "name": b["stem"]}
        for b in beds.values()
    ] + [
        {"prompt": s["prompt"], "duration_s": s["duration_s"], "name": s["stem"]}
        for s in stingers.values()
    ]
    plan = {"model": "mrt2_small", "out_dir": "audio/raw", "items": items}

    plan_path = out_dir / "plan.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    # ── 运行时 cues（data/audio.json） ──
    cues = {
        "enabled": True,
        "bed_volume_db": -10.0,
        "sfx_volume_db": -20.0,
        "extensions": AUDIO_EXTENSIONS,
        "fallback_bed": fallback_key,
        "beds": beds,
        "chapter_cues": chapter_cues,
        "stingers": stingers,
    }
    (out_dir / "cues.json").write_text(json.dumps(cues, ensure_ascii=False, indent=2), encoding="utf-8")

    _write_readme(out_dir, len(beds), len(stingers))

    return {
        "plan_path": str(plan_path),
        "cues": cues,
        "bed_count": len(beds),
        "stinger_count": len(stingers),
    }


def _write_readme(out_dir: Path, bed_count: int, stinger_count: int) -> None:
    total_s = bed_count * BED_DURATION_S + stinger_count * STINGER_DURATION_S
    est_min = total_s * 6.5 / 60.0
    text = f"""# 音频内容包（mrt-toolkit）

本目录由 `pi_mode/audio.py` 自动生成，只包含**计划与映射**，不含音频文件。
没有音频文件时，游戏会静默运行（不会报错）。

- bed（循环底噪）：{bed_count} 条 × {BED_DURATION_S}s
- stinger（一次性）：{stinger_count} 条 × {STINGER_DURATION_S}s
- 预计算力：约 {est_min:.0f} 分钟（mrt2_small，CPU RTF≈6.5）

## 1. 生成（预生成内容包，CPU 不实时）

在 mrt-toolkit 仓库里跑（**不要用 MCP 跑内容包**：预估超 15 分钟会被拒绝，且无法续跑）：

```bash
cd <mrt-toolkit>
.venv/Scripts/python -m mrtlib.batch "{out_dir.as_posix()}/plan.json" --dry-run   # 只看估算
.venv/Scripts/python -m mrtlib.batch "{out_dir.as_posix()}/plan.json" --limit 2   # 先试 2 条
.venv/Scripts/python -m mrtlib.batch "{out_dir.as_posix()}/plan.json"             # 正式跑，可续跑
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
"""
    (out_dir / "README.md").write_text(text, encoding="utf-8")


def _load_story(path: Path) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Path]:
    """支持传入项目目录或 story.json。"""
    if path.is_dir():
        story_path = path / "data" / "story.json"
        endings_path = path / "data" / "endings.json"
        out_dir = path / "audio"
    else:
        story_path = path
        endings_path = path.parent / "endings.json"
        out_dir = path.parent.parent / "audio" if path.parent.name == "data" else path.parent / "audio"

    story = json.loads(story_path.read_text(encoding="utf-8"))
    endings = None
    if endings_path.exists():
        endings = json.loads(endings_path.read_text(encoding="utf-8"))
    return story, endings, out_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="生成 mrt-toolkit 音频内容包计划")
    parser.add_argument("input", help="VN 项目目录或 story.json")
    parser.add_argument("-o", "--output", help="输出目录（默认 <project>/audio）")
    args = parser.parse_args()

    story, endings, default_out = _load_story(Path(args.input))
    out_dir = Path(args.output) if args.output else default_out

    result = build_audio_plan(story, endings, out_dir)
    print(f"[audio] plan: {result['plan_path']}")
    print(f"[audio] beds={result['bed_count']} stingers={result['stinger_count']}")
    print(f"[audio] cues: {out_dir / 'cues.json'}")


if __name__ == "__main__":
    main()
