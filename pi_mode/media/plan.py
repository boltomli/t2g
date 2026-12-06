#!/usr/bin/env python3
"""
媒体骨架 - L2 计划层

把 L1 的语义计划（media_plan.json）归一成可执行、可估算、可审阅的任务表：
路径/尺寸/调用参数换算、tier + max 双重预算闸门、依赖拓扑排序。
**本模块不发起任何生成。**
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pi_mode.media import compat
from pi_mode.media.contracts import (
    AREAS,
    ASPECT_RATIOS,
    DEFAULT_SIZES,
    EXTENSIONS,
    FILENAME_PREFIX,
    KIND_CATEGORY,
    MEDIA_KINDS,
    TASKS_VERSION,
    TIER_LIMITS,
    layout_dir,
    load_manifest_paths,
    load_manifest_sizes,
    MediaItem,
    MediaPlan,
    MediaTask,
)
from pi_mode.media.ids import build_id_map, resolve_id


# ── 派生计划（无 LLM 时也能跑通 plan/dry-run）────────────────────
def derive_plan_from_story(
    story: Dict[str, Any],
    *,
    tier: str = "minimal",
) -> MediaPlan:
    """从 story.json 派生一个最小计划：每章一个地点（用章节标题），只做背景。

    仅用于本地验证管线与 dry-run，不等价于 LLM 计划。
    """
    chapter_locations: Dict[str, str] = {}
    items: List[MediaItem] = []

    chapters = story.get("chapters", []) or []
    for ch in chapters:
        if not isinstance(ch, dict):
            continue
        cid = str(ch.get("id", "")).strip()
        if not cid:
            continue
        location = str(ch.get("location") or ch.get("title") or cid).strip()
        chapter_locations[cid] = location

    # 按地点聚合，出现在越多章节优先级越高
    counts: Dict[str, int] = {}
    for loc in chapter_locations.values():
        counts[loc] = counts.get(loc, 0) + 1

    for loc, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        chapter_ids = [c for c, l in chapter_locations.items() if l == loc]
        items.append(
            MediaItem(
                kind="background",
                bind={"location": loc, "chapter_ids": chapter_ids},
                prompt="",  # 派生计划不含提示词，生成前需人工/LLM 补全
                priority=1 if count >= 2 else 3,
                reason=f"派生计划：{count} 个章节复用该地点",
            )
        )

    return MediaPlan(
        style="",
        tier=tier if tier in TIER_LIMITS else "minimal",
        items=items,
        skipped=[],
        chapter_locations=chapter_locations,
        source="derived",
        notes=["由 story.json 派生（无 LLM），prompt 为空，仅用于管线验证"],
    )


# ── 路径与参数换算 ─────────────────────────────────────────────
def _target_path(kind: str, category: str, sid: str, layout: str) -> str:
    base = layout_dir(layout, category)
    prefix = FILENAME_PREFIX.get(kind, kind)
    return f"{base}/{prefix}_{sid}{EXTENSIONS[category]}"


def _call_params(kind: str, category: str,
                 sizes: Optional[Dict[str, Tuple[int, int]]] = None) -> Dict[str, Any]:
    if category == "image":
        table = dict(DEFAULT_SIZES)
        table.update(sizes or {})
        size = table.get(kind, table["background"])
        params: Dict[str, Any] = {
            "aspect_ratio": ASPECT_RATIOS.get(kind, "auto"),
            "area": AREAS.get(kind, "2K"),
            "output_format": "png",
            "normalize_to": list(size),
        }
        if kind == "portrait":
            params["postprocess"] = ["remove_background", "normalize"]
            # 立绘要透明背景：生成时要求纯色（色键）背景，生成后本地抠图
            params["matting"] = {
                "solid_background": True,
                "key_color": "auto",
                "backend": "auto",
            }
        else:
            params["postprocess"] = ["normalize"]
        return params
    if category == "video":
        # 模型/分辨率/时长涉及计费，必须由人显式确认 —— 这里绝不预设
        return {
            "model": None,
            "duration": None,
            "resolution": None,
            "reference_type": "first_frame",
            "postprocess": ["transcode_ogv", "strip_audio", "loop_fix"],
        }
    return {
        "instrumental": True,
        "mood": None,
        "postprocess": ["trim", "fade"],
    }


def _needs_confirm(task: MediaTask) -> bool:
    return task.category == "video"


# ── 依赖与排序 ─────────────────────────────────────────────────
_DEPENDENCY = {
    "video_bg": ("background", "video_bg 依赖同地点背景作首帧"),
    "video_cg": ("cg", "video_cg 依赖同结局 CG 作首帧"),
}


def _attach_dependencies(tasks: List[MediaTask]) -> List[str]:
    notes: List[str] = []
    index: Dict[Tuple[str, str], str] = {}
    for t in tasks:
        index[(t.kind, t.semantic_key)] = t.id

    for t in tasks:
        dep = _DEPENDENCY.get(t.kind)
        if not dep:
            continue
        need_kind, why = dep
        dep_id = index.get((need_kind, t.semantic_key))
        if dep_id:
            t.depends_on.append(dep_id)
        else:
            notes.append(f"{t.id}: 未找到依赖 {need_kind}（{t.semantic_key}），{why} —— 需先补首帧")
            t.needs_confirm = True
    return notes


def _topo_sort(tasks: List[MediaTask]) -> Tuple[List[MediaTask], List[str]]:
    """稳定拓扑排序（依赖先于被依赖）；存在环时保持原顺序并记一条 note"""
    by_id = {t.id: t for t in tasks}
    order: List[MediaTask] = []
    state: Dict[str, int] = {}  # 0=未访问 1=访问中 2=完成
    notes: List[str] = []
    cyclic = False

    def visit(task: MediaTask) -> None:
        nonlocal cyclic
        st = state.get(task.id, 0)
        if st == 2:
            return
        if st == 1:
            cyclic = True
            return
        state[task.id] = 1
        for dep_id in task.depends_on:
            dep = by_id.get(dep_id)
            if dep is not None:
                visit(dep)
        state[task.id] = 2
        order.append(task)

    for t in tasks:
        visit(t)

    if cyclic:
        notes.append("依赖存在环，已退回优先级顺序")
        return list(tasks), notes
    return order, notes


# ── 主入口 ────────────────────────────────────────────────────
def plan_tasks(
    plan: MediaPlan,
    *,
    project_path: Optional[Path] = None,
    tier: Optional[str] = None,
    max_images: Optional[int] = None,
    max_videos: Optional[int] = None,
    max_music: Optional[int] = None,
    caps: Optional[compat.ExternalCaps] = None,
) -> Dict[str, Any]:
    """把计划归一成任务表（不生成任何素材）"""
    from pi_mode.shared import (
        DEFAULT_MEDIA_MAX_IMAGES,
        DEFAULT_MEDIA_MAX_MUSIC,
        DEFAULT_MEDIA_MAX_VIDEOS,
        DEFAULT_MEDIA_TIER,
    )

    caps = caps or compat.detect(project_path)
    layout = compat.detect_layout(project_path)
    manifest_sizes = load_manifest_sizes(project_path)
    manifest_paths = load_manifest_paths(project_path)
    if manifest_sizes:
        notes_size = "尺寸取自 assets/manifest.json: " + ", ".join(
            f"{k}={v[0]}x{v[1]}" for k, v in manifest_sizes.items()
        )
    else:
        notes_size = ""
    safe_id_fn, safe_id_source = compat.resolve_safe_id_fn()

    eff_tier = (tier or plan.tier or DEFAULT_MEDIA_TIER or "standard").lower()
    if eff_tier not in TIER_LIMITS:
        eff_tier = "standard"
    limits = dict(TIER_LIMITS[eff_tier])

    # max_* 语义：None → 用环境默认；0 → 禁止该类生成
    caps_max = {
        "image": DEFAULT_MEDIA_MAX_IMAGES if max_images is None else max_images,
        "video": DEFAULT_MEDIA_MAX_VIDEOS if max_videos is None else max_videos,
        "music": DEFAULT_MEDIA_MAX_MUSIC if max_music is None else max_music,
    }

    notes: List[str] = list(plan.notes)
    notes.append(f"id 来源: {safe_id_source}；目录布局: {layout}")
    if notes_size:
        notes.append(notes_size)
    if manifest_paths:
        notes.append(f"沿用 assets/manifest.json 的路径 {len(manifest_paths)} 条")

    # ── 语义键 → id 映射（一次算好，保证冲突处理稳定）──
    locations = [i.semantic_key() for i in plan.items if i.kind in ("background", "video_bg")]
    characters = [i.semantic_key() for i in plan.items if i.kind == "portrait"]
    endings = [i.semantic_key() for i in plan.items if i.kind in ("cg", "video_cg")]
    moods = [i.semantic_key() for i in plan.items if i.kind in ("music_bed", "music_stinger")]

    loc_map = _id_map(locations, safe_id_fn, safe_id_source, notes)
    char_map = _id_map(characters, safe_id_fn, safe_id_source, notes)
    end_map = _id_map(endings, safe_id_fn, safe_id_source, notes)
    mood_map = _id_map(moods, safe_id_fn, safe_id_source, notes)

    # ── 逐项归一 ──
    candidates: List[MediaTask] = []
    for item in plan.items:
        category = KIND_CATEGORY.get(item.kind, "image")
        key = item.semantic_key()
        if item.kind in ("background", "video_bg"):
            sid = resolve_id(loc_map, key)
        elif item.kind == "portrait":
            sid = resolve_id(char_map, key)
        elif item.kind in ("cg", "video_cg"):
            sid = resolve_id(end_map, key)
        else:
            sid = resolve_id(mood_map, key)

        task = MediaTask(
            # 任务 id 带种类前缀，保证跨种类唯一（背景与动态背景可共享同一个 sid）
            id=f"{item.kind}_{sid}",
            kind=item.kind,
            category=category,
            semantic_key=key,
            target=manifest_paths.get((item.kind, key))
                   or _target_path(item.kind, category, sid, layout),
            prompt=item.prompt,
            params=_call_params(item.kind, category, manifest_sizes),
            priority=item.priority,
            reason=item.reason,
        )
        if category == "music":
            task.params["mood"] = key
        if not task.prompt:
            task.needs_confirm = True
            notes.append(f"{task.id}: prompt 为空，生成前需补全")
        task.needs_confirm = task.needs_confirm or _needs_confirm(task)
        candidates.append(task)

    # ── 预算闸门：先按 priority 排，再按 tier / max 截断 ──
    candidates.sort(key=lambda t: (t.priority, t.id))
    kept: List[MediaTask] = []
    dropped: List[Dict[str, Any]] = []
    used = {"image": 0, "video": 0, "music": 0}

    for task in candidates:
        cat = task.category
        if used[cat] >= limits.get(cat, 0):
            dropped.append({**task.to_dict(), "dropped_by": f"tier={eff_tier}"})
            continue
        if caps_max.get(cat, 0) <= 0:
            dropped.append({**task.to_dict(), "dropped_by": f"max_{cat}=0（禁止生成）"})
            continue
        if used[cat] >= caps_max[cat]:
            dropped.append({**task.to_dict(), "dropped_by": f"max_{cat}={caps_max[cat]}"})
            continue
        used[cat] += 1
        kept.append(task)

    notes.extend(_attach_dependencies(kept))
    ordered, sort_notes = _topo_sort(kept)
    notes.extend(sort_notes)

    return {
        "version": TASKS_VERSION,
        "source": plan.source,
        "style": plan.style,
        "tier": eff_tier,
        "limits": {"tier": limits, "max": caps_max, "used": used},
        "layout": layout,
        "external": caps.to_dict(),
        "tasks": [t.to_dict() for t in ordered],
        "dropped": dropped,
        "skipped": plan.skipped,
        "needs_confirm": [t.id for t in ordered if t.needs_confirm],
        "notes": notes,
    }


def _id_map(
    names: List[str], fn, source: str, notes: List[str]
) -> Dict[str, str]:
    """生成语义键 → id 映射；外部 safe_id 可用则复用，失败即回退本地实现"""
    if not names:
        return {}
    if source.startswith("pi_mode.assets"):
        try:
            return _ext_map(names, fn)
        except Exception as exc:
            notes.append(f"外部 safe_id 失败，回退本地实现: {exc}")
    return build_id_map(names)


def _ext_map(names: List[str], fn) -> Dict[str, str]:
    """用外部 safe_id 生成映射（外部实现可能不支持关键字参数）"""
    used: Dict[str, int] = {}
    mapping: Dict[str, str] = {}
    for name in names:
        if name in mapping:
            continue
        base = str(fn(name))
        count = used.get(base, 0) + 1
        used[base] = count
        mapping[name] = base if count == 1 else f"{base}_{count}"
    return mapping


# ── 人读报告 ──────────────────────────────────────────────────
def render_plan_markdown(doc: Dict[str, Any]) -> str:
    """生成 assets/MEDIA_PLAN.md（做什么 / 为什么 / 预估调用 / 需人工确认）"""
    lines: List[str] = []
    lines.append("# 媒体计划（人读版）")
    lines.append("")
    lines.append(f"- 来源: `{doc.get('source')}`　档位: `{doc.get('tier')}`　布局: `{doc.get('layout')}`")
    if doc.get("style"):
        lines.append(f"- 全局风格: {doc['style']}")
    used = doc.get("limits", {}).get("used", {})
    max_ = doc.get("limits", {}).get("max", {})
    lines.append(
        f"- 预估调用: 图片 {used.get('image', 0)}（上限 {max_.get('image', 0)}）、"
        f"视频 {used.get('video', 0)}（上限 {max_.get('video', 0)}）、"
        f"音乐 {used.get('music', 0)}（上限 {max_.get('music', 0)}）"
    )
    lines.append("")

    lines.append("## 任务表（按依赖顺序）")
    lines.append("")
    tasks = doc.get("tasks", [])
    if not tasks:
        lines.append("_无任务（计划为空或全部被闸门截断）_")
    else:
        lines.append("| # | id | 种类 | 语义键 | 目标 | 优先级 | 依赖 | 需确认 |")
        lines.append("|---|----|------|--------|------|--------|------|--------|")
        for i, t in enumerate(tasks, 1):
            deps = ", ".join(t.get("depends_on", [])) or "-"
            confirm = "是" if t.get("needs_confirm") else ""
            lines.append(
                f"| {i} | `{t['id']}` | {t['kind']} | {t['semantic_key']} | `{t['target']}` | "
                f"{t.get('priority')} | {deps} | {confirm} |"
            )
    lines.append("")

    confirm_ids = doc.get("needs_confirm", [])
    lines.append("## 需人工确认")
    lines.append("")
    if not confirm_ids:
        lines.append("_无_")
    else:
        for tid in confirm_ids:
            lines.append(f"- `{tid}`")
        lines.append("")
        lines.append("> 视频必须显式指定模型 / 分辨率 / 时长并由人确认后才允许提交。")
    lines.append("")

    dropped = doc.get("dropped", [])
    lines.append("## 被闸门截断")
    lines.append("")
    if not dropped:
        lines.append("_无_")
    else:
        for d in dropped:
            lines.append(f"- `{d['id']}`（{d['kind']}）—— {d.get('dropped_by')}")
    lines.append("")

    skipped = doc.get("skipped", [])
    lines.append("## L1 主动跳过（附理由）")
    lines.append("")
    if not skipped:
        lines.append("_无_")
    else:
        for s in skipped:
            bind = s.get("bind", {})
            key = bind.get("location") or bind.get("character") or bind.get("ending") or ""
            lines.append(f"- {s.get('kind')} `{key}` —— {s.get('reason', '')}")
    lines.append("")

    notes = doc.get("notes", [])
    if notes:
        lines.append("## 说明")
        lines.append("")
        for n in notes:
            lines.append(f"- {n}")
        lines.append("")

    ext = doc.get("external", {})
    if ext:
        lines.append("## 外部能力探测")
        lines.append("")
        flags = {k: v for k, v in ext.items() if isinstance(v, bool) and v}
        lines.append(f"- 已探测到: {', '.join(sorted(flags)) or '无'}")
        for n in ext.get("notes", []):
            lines.append(f"- {n}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


__all__ = [
    "derive_plan_from_story",
    "plan_tasks",
    "render_plan_markdown",
    "MEDIA_KINDS",
]
