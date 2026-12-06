#!/usr/bin/env python3
"""
媒体骨架 - 音乐路由（本地 mrt-toolkit 链路）

音乐**不走任何生成后端**（尤其不走 MiniMax：其文档只覆盖图像与视频）。
仓库已有本地链路，本模块只做复用与提示：

    pi_mode/audio.py  →  <project>/audio/plan.json   mrt2_small 批量计划
                      →  <project>/data/audio.json   运行时 cues（章节 → bed，结局 → stinger）
    mrt-toolkit 仓库  →  python -m mrtlib.batch <plan.json>   真正合成（可续跑）

本模块不调用 mrtlib（本仓库未安装），只负责：
1. 找到已有的 plan / cues
2. 把媒体任务（stem / mood）匹配到 plan 条目与运行时 cues 条目
3. 给出可复制的生产命令与后处理步骤，写进报告与 CLI 输出
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

PLAN_CANDIDATES = ("audio/plan.json", "assets/audio_plan.json")
CUES_CANDIDATES = ("data/audio.json", "audio/cues.json")

# 运行时实际查找音频的目录（audio_manager.gd：res://audio/<stem><ext>）
RUNTIME_DIR = "res://audio"

POSTPROCESS_STEPS = (
    "试听并剔除瑕疵 / 跑题片段，缺额补产",
    "响度归一（电平差 < 1dB）",
    "bed 首尾裁 loop 点（2–4s 交叉淡化），保证循环无接缝",
    "编码 OGG（或 Opus 128k）",
    "按 data/audio.json 的 stem 命名放进 res://audio/（运行时只看这个目录）",
)


# ── 定位已有计划 ──────────────────────────────────────────────
def _first_existing(project_path: Any, candidates) -> Optional[Path]:
    base = Path(str(project_path))
    for rel in candidates:
        p = base / rel
        if p.is_file():
            return p
    return None


def find_plan(project_path: Any) -> Optional[Path]:
    """mrt-toolkit 批量计划（pi_mode/audio.py 产出）"""
    return _first_existing(project_path, PLAN_CANDIDATES)


def find_cues(project_path: Any) -> Optional[Path]:
    """运行时 cues（VN 生成器写 data/audio.json；pi_mode.audio 写 audio/cues.json）"""
    return _first_existing(project_path, CUES_CANDIDATES)


def _load_json(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


# ── 任务 → plan / cues 条目 ───────────────────────────────────
def _base_name(name: str) -> str:
    """去掉扩展名：bed_bleak_setup_60s.ogg → bed_bleak_setup_60s"""
    return name.rsplit(".", 1)[0] if "." in name else name


def task_stem(task: Dict[str, Any]) -> str:
    """从任务目标路径取 stem：res://resources/audio/bed_bleak.ogg → bed_bleak"""
    target = str(task.get("target", "") or "")
    name = target.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[0] if "." in name else name


def _same_stem(name: str, stem: str) -> bool:
    return bool(name) and (name == stem or name.startswith(stem + "_"))


def match_plan_items(plan: Optional[Dict[str, Any]], stem: str) -> List[Dict[str, Any]]:
    """匹配 plan.items 里 name == stem 或以 stem + "_" 开头的条目"""
    items = plan.get("items") if isinstance(plan, dict) else None
    matched: List[Dict[str, Any]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "")
        if not _same_stem(name, stem):
            continue
        matched.append(
            {
                "name": name,
                "prompt": str(item.get("prompt", "") or ""),
                "duration_s": item.get("duration_s"),
            }
        )
    return matched


def match_cues_entries(cues: Optional[Dict[str, Any]], stem: str) -> List[Dict[str, Any]]:
    """从 cues（data/audio.json）里找出与本任务 stem 对应的运行时条目

    cues.beds / cues.stingers 的值形如 {"stem": "bed_bleak_setup_60s", ...}；
    运行时按 res://audio/<stem><ext> 加载，所以这里给出的是**真实落点**。
    """
    out: List[Dict[str, Any]] = []
    if not isinstance(cues, dict):
        return out
    for section, kind in (("beds", "bed"), ("stingers", "stinger")):
        table = cues.get(section)
        if not isinstance(table, dict):
            continue
        for key, entry in table.items():
            if isinstance(entry, dict):
                name = str(entry.get("stem") or entry.get("file") or "")
                duration = entry.get("duration_s")
            elif isinstance(entry, str):
                name, duration = entry, None
            else:
                continue
            if not name:
                continue
            base = _base_name(name)
            if not _same_stem(base, stem):
                continue
            out.append(
                {
                    "kind": kind,
                    "key": str(key),
                    "stem": base,
                    "duration_s": duration,
                    "path": f"{RUNTIME_DIR}/{base}.ogg",
                }
            )
    return out


def chapters_for(cues: Optional[Dict[str, Any]], bed_keys) -> List[str]:
    """哪些章节会用到这些 bed（cues.chapter_cues: 章节 → bed key）"""
    if not isinstance(cues, dict):
        return []
    mapping = cues.get("chapter_cues")
    if not isinstance(mapping, dict):
        return []
    keys = {str(k) for k in bed_keys}
    return [str(cid) for cid, key in mapping.items() if str(key) in keys]


def production_commands(plan_file: Any) -> List[str]:
    """mrt-toolkit 的生产命令（在其仓库里跑，可续跑）"""
    p = str(plan_file)
    return [
        f'python -m mrtlib.batch "{p}" --dry-run   # 先看估算',
        f'python -m mrtlib.batch "{p}" --limit 2   # 试产 2 条',
        f'python -m mrtlib.batch "{p}"             # 正式跑，可续跑',
    ]


# ── 提示 ──────────────────────────────────────────────────────
def music_hint(project_path: Any, task: Dict[str, Any]) -> Dict[str, Any]:
    """给单个音乐任务生成"本地生产"提示（写进报告 skipped[].music）"""
    project = Path(str(project_path))
    stem = task_stem(task)
    params = task.get("params") if isinstance(task.get("params"), dict) else {}

    plan_file = find_plan(project)
    cues_file = find_cues(project)
    plan = _load_json(plan_file)
    cues = _load_json(cues_file)
    items = match_plan_items(plan, stem)
    runtime_entries = match_cues_entries(cues, stem)
    bed_keys = [e["key"] for e in runtime_entries if e["kind"] == "bed"]

    target = str(task.get("target", "") or "")
    target_path = project / target[len("res://"):] if target.startswith("res://") else None

    hint: Dict[str, Any] = {
        "id": task.get("id"),
        "kind": task.get("kind"),
        "stem": stem,
        "mood": str(params.get("mood", "") or ""),
        "target": target,
        "target_exists": bool(target_path is not None and target_path.is_file()),
        "runtime_dir": RUNTIME_DIR,
        "plan": str(plan_file) if plan_file else "",
        "plan_exists": plan_file is not None,
        "cues": str(cues_file) if cues_file else "",
        "cues_exists": cues_file is not None,
        "items": items,
        "runtime_entries": runtime_entries,
        "chapters": chapters_for(cues, bed_keys),
        "commands": production_commands(plan_file) if plan_file else [],
        "steps": list(POSTPROCESS_STEPS),
    }

    if cues_file is not None and cues_file.name == "audio.json":
        hint["runtime"] = (
            f"运行时读 data/audio.json（bed 交叉淡化 / stinger），按 cues 里的 stem 在 {RUNTIME_DIR}/ 找文件"
            "（bed 带 _<phase>_<时长>s 后缀，任务 target 的文件名对不上）；本骨架不重复定义音频"
        )
    elif cues_file is not None:
        hint["runtime"] = (
            f"运行时 cues 在 {cues_file}（VN 生成器会复制成 data/audio.json）；"
            f"音频放 {RUNTIME_DIR}/<stem>，没有 data/audio.json 则整体静音"
        )
    else:
        hint["runtime"] = (
            "未找到 data/audio.json：无音频文件时运行时静音降级，游戏照常可玩"
            "（占位可用 placeholder-audio）"
        )

    if plan_file is None:
        hint["reason"] = (
            "音乐走本地 mrt-toolkit（不调用生成后端）：未找到 audio/plan.json，"
            f"先跑 python -m pi_mode.audio {project} 生成 mrt 批量计划"
        )
    else:
        names = "、".join(i["name"] for i in items) or "（plan 中暂无同 stem 条目）"
        hint["reason"] = (
            f"音乐走本地 mrt-toolkit（不调用生成后端）：{stem} → {names}；"
            f'在 mrt-toolkit 仓库跑 python -m mrtlib.batch "{plan_file}"'
        )
    return hint


def music_hints_in_report(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从报告里取出所有音乐提示"""
    out: List[Dict[str, Any]] = []
    for entry in (report or {}).get("skipped", []) or []:
        if isinstance(entry, dict) and isinstance(entry.get("music"), dict):
            out.append(entry["music"])
    return out


__all__ = [
    "PLAN_CANDIDATES",
    "CUES_CANDIDATES",
    "POSTPROCESS_STEPS",
    "RUNTIME_DIR",
    "find_plan",
    "find_cues",
    "task_stem",
    "match_plan_items",
    "match_cues_entries",
    "chapters_for",
    "production_commands",
    "music_hint",
    "music_hints_in_report",
]
