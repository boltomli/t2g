#!/usr/bin/env python3
"""
媒体骨架 - 绑定层（运行时唯一契约）

data/media_bind.json 由本模块生成，运行时只读它、不猜文件名。
bind 里存**完整 res:// 路径**，因此本地布局（res://resources/...）与
外部/文档布局（res://images/...）都能兼容。

注意：bind 记录"素材应该在哪"，不代表素材已存在 —— 缺失时运行时自动降级。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, List, Optional

from pi_mode.media import compat
from pi_mode.media.contracts import (
    BIND_VERSION,
    EXTENSIONS,
    FILENAME_PREFIX,
    KIND_CATEGORY,
    MediaPlan,
    empty_bind,
    layout_dir,
)
from pi_mode.media.ids import build_id_map, resolve_id


def color_for(text: str) -> str:
    """由地点/角色名派生稳定的深色（用于色块与剪影兜底）"""
    digest = hashlib.md5(str(text).encode("utf-8")).hexdigest()
    hue = int(digest[:2], 16) / 255.0
    # HSV → RGB（低饱和、偏暗，保证文字可读）
    import colorsys

    r, g, b = colorsys.hsv_to_rgb(hue, 0.38, 0.24)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def _path_for(kind: str, sid: str, layout: str) -> str:
    category = KIND_CATEGORY.get(kind, "image")
    base = layout_dir(layout, category)
    prefix = FILENAME_PREFIX.get(kind, kind)
    return f"{base}/{prefix}_{sid}{EXTENSIONS[category]}"


def _chapter_ids(story: Optional[Dict[str, Any]]) -> List[str]:
    if not story:
        return []
    ids: List[str] = []
    for key in ("prologue", "epilogue"):
        node = story.get(key)
        if isinstance(node, dict) and node.get("id"):
            ids.append(str(node["id"]))
    for ch in story.get("chapters", []) or []:
        if isinstance(ch, dict) and ch.get("id"):
            ids.append(str(ch["id"]))
    return ids


def build_bind(
    plan: Optional[MediaPlan],
    *,
    story: Optional[Dict[str, Any]] = None,
    characters: Optional[Dict[str, Any]] = None,
    endings: Optional[Dict[str, Any]] = None,
    project_path: Optional[Path] = None,
    caps: Optional[compat.ExternalCaps] = None,
) -> Dict[str, Any]:
    """由计划生成绑定文件；plan 为 None 时返回空绑定（全部走兜底）"""
    caps = caps or compat.detect(project_path)
    layout = compat.detect_layout(project_path)

    if plan is None:
        return empty_bind(layout)

    safe_id_fn, safe_id_source = compat.resolve_safe_id_fn()
    use_external = safe_id_source.startswith("pi_mode.assets")

    def id_map(names: List[str]) -> Dict[str, str]:
        if not names:
            return {}
        if use_external:
            try:
                used: Dict[str, int] = {}
                mapping: Dict[str, str] = {}
                for n in names:
                    if n in mapping:
                        continue
                    base = str(safe_id_fn(n))
                    c = used.get(base, 0) + 1
                    used[base] = c
                    mapping[n] = base if c == 1 else f"{base}_{c}"
                return mapping
            except Exception:
                pass
        return build_id_map(names)

    # ── 语义键 → id ──
    locs = [i.semantic_key() for i in plan.items if i.kind in ("background", "video_bg")]
    chars = [i.semantic_key() for i in plan.items if i.kind == "portrait"]
    ends = [i.semantic_key() for i in plan.items if i.kind in ("cg", "video_cg")]
    loc_map, char_map, end_map = id_map(locs), id_map(chars), id_map(ends)

    # ── 索引：地点 → 图片/视频路径 ──
    bg_image: Dict[str, str] = {}
    bg_video: Dict[str, str] = {}
    cg_image: Dict[str, str] = {}
    cg_video: Dict[str, str] = {}
    portrait_image: Dict[str, str] = {}

    for item in plan.items:
        key = item.semantic_key()
        if item.kind == "background":
            bg_image[key] = _path_for("background", resolve_id(loc_map, key), layout)
        elif item.kind == "video_bg":
            bg_video[key] = _path_for("video_bg", resolve_id(loc_map, key), layout)
        elif item.kind == "cg":
            cg_image[key] = _path_for("cg", resolve_id(end_map, key), layout)
        elif item.kind == "video_cg":
            cg_video[key] = _path_for("video_cg", resolve_id(end_map, key), layout)
        elif item.kind == "portrait":
            portrait_image[key] = _path_for("portrait", resolve_id(char_map, key), layout)

    # ── 章节 → 背景 ──
    backgrounds: Dict[str, Any] = {}
    chapter_locations: Dict[str, str] = dict(plan.chapter_locations)

    # 计划里用 chapter_ids 声明的绑定也并入地点表
    for item in plan.items:
        if item.kind not in ("background", "video_bg"):
            continue
        loc = item.semantic_key()
        for cid in item.bind.get("chapter_ids", []) or []:
            cid = str(cid).strip()
            if cid:
                chapter_locations.setdefault(cid, loc)

    for cid in _chapter_ids(story):
        loc = chapter_locations.get(cid, "")
        entry: Dict[str, Any] = {"location": loc, "image": "", "video": "", "color": ""}
        if loc:
            entry["image"] = bg_image.get(loc, "")
            entry["video"] = bg_video.get(loc, "")
            entry["color"] = color_for(loc)
        backgrounds[cid] = entry

    # 计划里有、但 story 里没有的章节 id 也保留（便于外部运行时按 id 查）
    for cid, loc in chapter_locations.items():
        if cid not in backgrounds:
            backgrounds[cid] = {
                "location": loc,
                "image": bg_image.get(loc, ""),
                "video": bg_video.get(loc, ""),
                "color": color_for(loc) if loc else "",
            }

    # ── 角色 → 立绘 ──
    portraits: Dict[str, Any] = {}
    for name, path in portrait_image.items():
        color = ""
        if isinstance(characters, dict):
            ch = characters.get(name)
            if isinstance(ch, dict):
                color = str(ch.get("color", ""))
        portraits[name] = {"image": path, "color": color or color_for(name)}

    # ── 结局 → CG ──
    ending_bind: Dict[str, Any] = {}
    ending_ids = list(endings.keys()) if isinstance(endings, dict) else []
    for eid in ending_ids:
        eid = str(eid)
        ending_bind[eid] = {
            "image": cg_image.get(eid, ""),
            "video": cg_video.get(eid, ""),
        }
    for key in set(cg_image) | set(cg_video):
        ending_bind.setdefault(key, {"image": cg_image.get(key, ""), "video": cg_video.get(key, "")})

    # ── 音频：外部已有 data/audio.json 时留空，不重复定义 ──
    # 规则：music_bed 的 bind.chapter_ids → cues（逐章）；
    #       否则若只有 1 条 music_bed → 作为 default（全篇播放）；
    #       多条且无 chapter_ids → 留空，由人工/后续阶段决定 cues
    audio: Dict[str, Any] = {"cues": {}, "stems": {}, "default": ""}
    if not caps.project_audio_json:
        stems: Dict[str, str] = {}
        bed_stems: List[str] = []
        cues: Dict[str, str] = {}
        for item in plan.items:
            if item.kind not in ("music_bed", "music_stinger"):
                continue
            key = item.semantic_key()
            sid = resolve_id(build_id_map([key]), key)
            stem = f"{FILENAME_PREFIX[item.kind]}_{sid}"
            stems[stem] = _path_for(item.kind, sid, layout)
            if item.kind == "music_bed":
                bed_stems.append(stem)
                for cid in item.bind.get("chapter_ids", []) or []:
                    cid = str(cid).strip()
                    if cid:
                        cues[cid] = stem
        audio["stems"] = stems
        audio["cues"] = cues
        if len(bed_stems) == 1:
            audio["default"] = bed_stems[0]

    return {
        "version": BIND_VERSION,
        "layout": layout,
        "backgrounds": backgrounds,
        "portraits": portraits,
        "endings": ending_bind,
        "audio": audio,
        "chapter_locations": chapter_locations,
        "meta": {
            "source": plan.source,
            "style": plan.style,
            "tier": plan.tier,
            "id_source": safe_id_source,
            "external_audio": caps.project_audio_json,
        },
    }
