#!/usr/bin/env python3
"""
质量闸门与自动试玩

解决问题：生成器过去只保证「结构合法」，不保证「内容能玩」——悬空 flag、
不可达结局、换词式分支、死路章节都不会被发现（docs/IMPROVEMENTS.md §4.7 / §5.8）。

提供：
  audit(story, endings, state)      结构与内容质量报告
  playthroughs(story, endings, n)   随机试玩，统计结局分布与死路
  format_report(report)             人类可读摘要

用法：
    python -m pi_mode.qa generated_games/xxx_vn
    python -m pi_mode.qa path/to/story.json --runs 500
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).parent.parent))

from pi_mode.story_state import (
    StoryState,
    apply_consequences,
    evaluate_condition,
    pick_ending,
)

# 分支文本相似度阈值：超过即判为「换词式分支」
SIMILARITY_WARN = 0.72


# ── 工具 ──────────────────────────────────────────────────────

def _line_text(lines: Any) -> str:
    if not isinstance(lines, list):
        return ""
    return " ".join(str(l.get("text", "")) for l in lines if isinstance(l, dict))


def _flags_in_condition(cond: Any, out: set) -> None:
    if not isinstance(cond, dict):
        return
    if cond.get("type") == "flag" and cond.get("key"):
        out.add(cond["key"])
    if cond.get("type") == "flag_count" and cond.get("prefix"):
        out.add(str(cond["prefix"]) + "*")
    for child in cond.get("conditions", []) or []:
        _flags_in_condition(child, out)


def _new_ctx(state: Optional[StoryState]) -> Dict[str, Any]:
    ctx: Dict[str, Any] = {"flags": {}, "stats": {}, "relations": {}, "hints": [], "chapters": 0}
    if state is not None:
        for name in state.flags:
            ctx["flags"][name] = False
        for name, meta in state.stats.items():
            ctx["stats"][name] = int(meta.get("initial", 0))
        for key, meta in state.relations.items():
            ctx["relations"][key] = int(meta.get("initial", 0))
    return ctx


# ── 审计 ──────────────────────────────────────────────────────

def audit(story: Dict[str, Any], endings: Dict[str, Any],
          state: Optional[StoryState] = None) -> Dict[str, Any]:
    chapters: List[Dict] = list(story.get("chapters", []) or [])
    issues: List[Dict[str, str]] = []

    written: set = set()
    read: set = set()
    choice_count = 0
    branch_sim: List[Tuple[str, str, float]] = []
    chapter_stats: List[Dict[str, Any]] = []

    for chapter in chapters:
        cid = chapter.get("id", "")
        choices = chapter.get("choices", []) or []

        # 条件回响读取的 flag
        for block in chapter.get("conditional_lines", []) or []:
            _flags_in_condition(block.get("condition"), read)
            if not (block.get("lines") or []):
                issues.append({"level": "warn", "where": cid,
                               "issue": "条件回响块没有内容行"})

        # 选项写入的 flag
        for choice in choices:
            choice_count += 1
            cons = choice.get("consequences", {}) or {}
            written.update((cons.get("flags") or {}).keys())
            hints = choice.get("ending_hint", "none")
            if hints not in ("good", "normal", "bad", "none"):
                issues.append({"level": "warn", "where": cid,
                               "issue": f"ending_hint 非法: {hints}"})
            if not cons.get("flags") and not cons.get("stats") and not cons.get("relationship_changes"):
                issues.append({"level": "warn", "where": cid,
                               "issue": f"选项「{choice.get('text', '')}」没有任何状态变化"})
            if not (choice.get("branch_lines") or []) and choice.get("ending_hint", "none") != "none":
                issues.append({"level": "info", "where": cid,
                               "issue": f"选项「{choice.get('text', '')}」没有分支正文"})

        # 换词式分支检测（同章选项之间的正文相似度）
        texts = [_line_text(c.get("branch_lines")) for c in choices]
        for i in range(len(texts)):
            for j in range(i + 1, len(texts)):
                if not texts[i] or not texts[j]:
                    continue
                ratio = SequenceMatcher(None, texts[i], texts[j]).ratio()
                if ratio >= SIMILARITY_WARN:
                    branch_sim.append((f"{cid}#{i + 1}", f"{cid}#{j + 1}", round(ratio, 2)))

        # 死路：没有选项且不是最后一章（运行时靠 order 兜底，但仍提示）
        if not choices and chapter is not chapters[-1]:
            issues.append({"level": "info", "where": cid, "issue": "本章没有选择（线性章节）"})

        body = _line_text(chapter.get("lines"))
        chapter_stats.append({
            "id": cid,
            "title": chapter.get("title", ""),
            "lines": len(chapter.get("lines", []) or []),
            "chars": len(body),
            "choices": len(choices),
            "conditional_blocks": len(chapter.get("conditional_lines", []) or []),
        })

    # 结局 trigger 读取的 flag
    for ending in (endings or {}).values():
        _flags_in_condition(ending.get("trigger"), read)

    written_flags = {f for f in written if f}
    read_flags = {f[:-1] for f in read if f.endswith("*")}  # 前缀匹配粗化
    read_exact = {f for f in read if not f.endswith("*")}

    dangling_all = sorted(f for f in written_flags
                          if f not in read_exact and not any(f.startswith(p) for p in read_flags))
    # 末章写入的 flag 没有"后续章节"可回响，只能通过结局倾向生效：不算问题
    last_written: set = set()
    if chapters:
        for choice in chapters[-1].get("choices", []) or []:
            last_written.update(((choice.get("consequences") or {}).get("flags") or {}).keys())
    dangling = [f for f in dangling_all if f not in last_written]
    terminal = [f for f in dangling_all if f in last_written]
    if dangling:
        issues.append({"level": "warn", "where": "-",
                       "issue": f"{len(dangling)} 个 flag 只写不读（选择没有回响）: "
                                + ", ".join(dangling[:8])})
    if terminal:
        issues.append({"level": "info", "where": "-",
                       "issue": f"{len(terminal)} 个末章 flag 只影响结局倾向（结构性，正常）"})

    if state is not None:
        unused = sorted(set(state.flags) - written_flags)
        if unused:
            issues.append({"level": "info", "where": "-",
                           "issue": f"{len(unused)} 个已声明 flag 从未被写入: " + ", ".join(unused[:8])})

    for a, b, ratio in branch_sim:
        issues.append({"level": "warn", "where": a,
                       "issue": f"与 {b} 的分支正文高度相似（{ratio}），可能是换词式分支"})

    # 结局可达性（随机试玩）
    sim = playthroughs(story, endings, state=state, runs=200, seed=7)

    # 章节文本量
    thin = [c for c in chapter_stats if c["lines"] and c["chars"] < 40]
    for c in thin:
        issues.append({"level": "info", "where": c["id"],
                       "issue": f"章节正文偏少（{c['chars']} 字），可能撑不起一个场景"})

    return {
        "chapters": len(chapters),
        "choices_total": choice_count,
        "flag_written": len(written_flags),
        "flag_read": len(read_exact),
        "dangling_flags": dangling,
        "terminal_flags": terminal,
        "chapter_stats": chapter_stats,
        "branch_similarity": [{"a": a, "b": b, "ratio": r} for a, b, r in branch_sim],
        "endings": {
            "declared": sorted((endings or {}).keys()),
            "hit": sorted(sim["endings_hit"].keys()),
            "distribution": sim["endings_hit"],
            "unreachable": sorted(set((endings or {}).keys()) - set(sim["endings_hit"].keys())),
        },
        "playthroughs": {"runs": sim["runs"], "dead_ends": sim["dead_ends"]},
        "issues": issues,
        "ok": not any(i["level"] == "warn" for i in issues),
    }


# ── 自动试玩 ──────────────────────────────────────────────────

def playthroughs(story: Dict[str, Any], endings: Dict[str, Any],
                 state: Optional[StoryState] = None,
                 runs: int = 200, seed: Optional[int] = None) -> Dict[str, Any]:
    """随机走 N 遍，统计结局分布、死路与选择分布。"""
    chapters: List[Dict] = list(story.get("chapters", []) or [])
    rng = random.Random(seed)
    hit: Counter = Counter()
    dead_ends = 0
    choice_paths: Counter = Counter()

    for _ in range(runs):
        ctx = _new_ctx(state)
        picked: List[str] = []
        for i, chapter in enumerate(chapters):
            # 条件回响写入 context 前先应用（与运行时一致：进入章节时判定）
            choices = chapter.get("choices", []) or []
            if not choices:
                ctx["chapters"] = i + 1
                continue
            choice = rng.choice(choices)
            picked.append(f"{chapter.get('id', '')}:{choice.get('text', '')}")
            hint = choice.get("ending_hint", "none")
            if hint in ("good", "normal", "bad"):
                ctx["hints"].append(hint)
            apply_consequences(choice.get("consequences", {}) or {}, ctx, state)
            ctx["chapters"] = i + 1

        if not chapters:
            dead_ends += 1
            continue
        ending_id = pick_ending(endings or {}, ctx)
        if not ending_id:
            dead_ends += 1
            continue
        hit[ending_id] += 1
        choice_paths["|".join(picked)] += 1

    return {
        "runs": runs,
        "endings_hit": dict(hit),
        "dead_ends": dead_ends,
        "distinct_paths": len(choice_paths),
    }


# ── 报告 ──────────────────────────────────────────────────────

def format_report(report: Dict[str, Any]) -> str:
    lines = []
    lines.append(f"章节 {report['chapters']} 个 · 选择 {report['choices_total']} 个 · "
                 f"flag 写入 {report['flag_written']} / 读取 {report['flag_read']}")
    endings = report["endings"]
    lines.append(f"结局：声明 {len(endings['declared'])} 个，200 次试玩命中 {len(endings['hit'])} 个")
    lines.append("  分布：" + (", ".join(f"{k}={v}" for k, v in endings["distribution"].items()) or "（无）"))
    if endings["unreachable"]:
        lines.append("  ⚠ 未命中：" + ", ".join(endings["unreachable"]))
    if report["playthroughs"]["dead_ends"]:
        lines.append(f"  ⚠ 死路 {report['playthroughs']['dead_ends']} 次")

    if report["branch_similarity"]:
        lines.append("分支相似度告警：")
        for item in report["branch_similarity"][:5]:
            lines.append(f"  - {item['a']} vs {item['b']}: {item['ratio']}")

    if report["issues"]:
        lines.append("问题清单：")
        for issue in report["issues"][:15]:
            lines.append(f"  [{issue['level']}] {issue['where']} — {issue['issue']}")
        if len(report["issues"]) > 15:
            lines.append(f"  ... 其余 {len(report['issues']) - 15} 条")
    else:
        lines.append("未发现问题")

    lines.append("结论：" + ("通过" if report["ok"] else "有告警（可玩但需人工确认）"))
    return "\n".join(lines)


# ── CLI ───────────────────────────────────────────────────────

def _load_project(path: Path) -> Tuple[Dict, Dict, Optional[StoryState]]:
    if path.is_dir():
        data = path / "data"
        story = json.loads((data / "story.json").read_text(encoding="utf-8"))
        endings_path = data / "endings.json"
        endings = json.loads(endings_path.read_text(encoding="utf-8")) if endings_path.exists() else {}
        state = None
        schema = (story.get("state") or {})
        if schema:
            state = StoryState()
            for f in schema.get("flags", []):
                state.flags[f.get("name", "")] = f.get("description", "")
            for s in schema.get("stats", []):
                state.stats[s.get("name", "")] = {
                    "label": s.get("label", ""), "description": s.get("description", ""),
                    "initial": int(s.get("initial", 0)),
                    "min": int(s.get("min", -5)), "max": int(s.get("max", 5)),
                }
            for r in schema.get("relations", []):
                state.relations[r.get("key", "")] = r
        return story, endings, state

    story = json.loads(path.read_text(encoding="utf-8"))
    endings_path = path.parent / "endings.json"
    endings = json.loads(endings_path.read_text(encoding="utf-8")) if endings_path.exists() else {}
    return story, endings, None


def main() -> None:
    parser = argparse.ArgumentParser(description="故事质量审计与自动试玩")
    parser.add_argument("input", help="VN 项目目录或 story.json")
    parser.add_argument("--runs", type=int, default=200, help="试玩次数（默认 200）")
    parser.add_argument("-o", "--output", help="把报告写入 JSON 文件")
    args = parser.parse_args()

    story, endings, state = _load_project(Path(args.input))
    report = audit(story, endings, state)
    if args.runs != 200:
        sim = playthroughs(story, endings, state, runs=args.runs, seed=7)
        report["endings"]["distribution"] = sim["endings_hit"]
        report["endings"]["hit"] = sorted(sim["endings_hit"].keys())
        report["endings"]["unreachable"] = sorted(set(endings) - set(sim["endings_hit"]))
        report["playthroughs"] = {"runs": sim["runs"], "dead_ends": sim["dead_ends"]}

    print(format_report(report))
    if args.output:
        Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[qa] 报告已写入 {args.output}")


if __name__ == "__main__":
    main()
