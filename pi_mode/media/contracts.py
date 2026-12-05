#!/usr/bin/env python3
"""
媒体骨架 - 契约与常量

只定义"可做的种类"与"硬约束"，不发起任何生成。
所有数据结构都可无损转成 JSON，便于落盘审阅。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ── 版本号（契约变更时递增）──────────────────────────────────────
BIND_VERSION = 1
TASKS_VERSION = 1

# ── 素材种类 ───────────────────────────────────────────────────
MEDIA_KINDS: Tuple[str, ...] = (
    "background",     # 章节背景图
    "portrait",       # 角色立绘（透明背景）
    "cg",             # 结局 / 开场 CG
    "video_bg",       # 动态背景（首帧来自同地点 background）
    "video_cg",       # 结局 / 开场动态 CG
    "music_bed",      # 循环背景音乐
    "music_stinger",  # 结局 / 重大抉择短音乐
)

# 种类 → 计费/闸门分类
KIND_CATEGORY: Dict[str, str] = {
    "background": "image",
    "portrait": "image",
    "cg": "image",
    "video_bg": "video",
    "video_cg": "video",
    "music_bed": "music",
    "music_stinger": "music",
}

# 文件名前缀（与运行时约定一致）
FILENAME_PREFIX: Dict[str, str] = {
    "background": "bg",
    "portrait": "portrait",
    "cg": "cg",
    "video_bg": "bg",
    "video_cg": "cg",
    "music_bed": "bed",
    "music_stinger": "stinger",
}

# ── 预算档位（tier 上限；CLI 的 --max-* 会再叠加一层）──────────────
TIER_LIMITS: Dict[str, Dict[str, int]] = {
    "minimal": {"image": 3, "video": 0, "music": 1},
    "standard": {"image": 6, "video": 1, "music": 3},
    "full": {"image": 10, "video": 3, "music": 6},
}

# ── 落盘尺寸 / 调用参数 ────────────────────────────────────────
# 默认与 pi_mode/assets.py 的 manifest 约定一致（1920x1080 / 512x1024）。
# 项目里有 assets/manifest.json 时以它的 size 为准（见 load_manifest_sizes）。
DEFAULT_SIZES: Dict[str, Tuple[int, int]] = {
    "background": (1920, 1080),
    "cg": (1920, 1080),
    "portrait": (512, 1024),
}

ASPECT_RATIOS: Dict[str, str] = {
    "background": "16:9",
    "cg": "16:9",
    "portrait": "1:2",
}


def _apply_env_sizes() -> None:
    """允许用 MEDIA_BG_SIZE=1920x1080 覆盖背景/CG 归一尺寸"""
    raw = os.getenv("MEDIA_BG_SIZE", "").strip().lower()
    if not raw or "x" not in raw:
        return
    try:
        w, h = (int(part) for part in raw.split("x", 1))
    except ValueError:
        return
    if w > 0 and h > 0:
        DEFAULT_SIZES["background"] = (w, h)
        DEFAULT_SIZES["cg"] = (w, h)


_apply_env_sizes()


def _manifest_entries(project_path) -> List[Dict[str, Any]]:
    """读外部 assets/manifest.json 的条目（支持 assets[] 与 backgrounds/portraits 两种形态）"""
    if not project_path:
        return []
    manifest = Path(project_path) / "assets" / "manifest.json"
    if not manifest.exists():
        return []
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, dict):
        return []

    entries: List[Dict[str, Any]] = []
    if isinstance(data.get("assets"), list):
        for item in data["assets"]:
            if isinstance(item, dict) and item.get("kind"):
                entries.append(item)
    for key, kind in (("backgrounds", "background"), ("portraits", "portrait")):
        for item in data.get(key, []) or []:
            if isinstance(item, dict):
                entries.append({**item, "kind": kind})
    return entries


def load_manifest_sizes(project_path) -> Dict[str, Tuple[int, int]]:
    """外部已实现 assets/manifest.json 时，以其声明的尺寸为准（存在即复用）"""
    sizes: Dict[str, Tuple[int, int]] = {}
    for entry in _manifest_entries(project_path):
        kind = str(entry.get("kind", ""))
        size = entry.get("size")
        if kind in sizes or not isinstance(size, (list, tuple)) or len(size) != 2:
            continue
        try:
            sizes[kind] = (int(size[0]), int(size[1]))
        except (TypeError, ValueError):
            continue
    return sizes


def load_manifest_paths(project_path) -> Dict[Tuple[str, str], str]:
    """manifest 里已声明过路径的，L2 直接复用，不自己重算（避免两套命名漂移）。

    返回 {(kind, 语义键): res:// 路径}
    """
    mapping: Dict[Tuple[str, str], str] = {}
    for entry in _manifest_entries(project_path):
        kind = str(entry.get("kind", ""))
        path = str(entry.get("path", "") or "")
        if not path.startswith("res://"):
            continue
        key = entry.get("location") if kind == "background" else entry.get("character")
        if not key:
            key = str(entry.get("name", "") or entry.get("id", "")).split("_", 1)[-1]
        if key:
            mapping[(kind, str(key))] = path
    return mapping


AREAS: Dict[str, str] = {
    "background": "2K",
    "cg": "2K",
    "portrait": "1K",
}

# ── 目录布局（bind 里存完整 res:// 路径，故两种布局都能兼容）──────
LAYOUT_DIRS: Dict[str, Dict[str, str]] = {
    "resources": {
        "image": "res://resources/images",
        "video": "res://resources/video",
        "music": "res://resources/audio",
    },
    "root": {
        "image": "res://images",
        "video": "res://video",
        "music": "res://audio",
    },
}


def layout_dir(layout: str, category: str) -> str:
    """取某布局下某分类的 res:// 目录（category: image|video|music）"""
    dirs = LAYOUT_DIRS.get(layout, LAYOUT_DIRS["resources"])
    return dirs.get(category, dirs["image"])

EXTENSIONS: Dict[str, str] = {
    "image": ".png",
    "video": ".ogv",
    "music": ".ogg",
}

# 音乐 mood 词库（若外部已有 pi_mode.audio，则以其为准）
MOODS: Tuple[str, ...] = ("calm", "bleak", "tense", "sorrow", "warm", "mystic")


# ── 数据结构 ───────────────────────────────────────────────────
@dataclass
class MediaItem:
    """L1 计划中的单个素材需求（语义绑定，不含文件名）"""

    kind: str
    bind: Dict[str, Any] = field(default_factory=dict)
    prompt: str = ""
    priority: int = 5
    reason: str = ""

    @classmethod
    def from_dict(cls, raw: Any) -> Optional["MediaItem"]:
        if not isinstance(raw, dict):
            return None
        kind = str(raw.get("kind", "")).strip()
        if kind not in MEDIA_KINDS:
            return None
        bind = raw.get("bind")
        if not isinstance(bind, dict):
            bind = {}
        try:
            priority = int(raw.get("priority", 5))
        except (TypeError, ValueError):
            priority = 5
        return cls(
            kind=kind,
            bind=bind,
            prompt=str(raw.get("prompt", "")).strip(),
            priority=priority,
            reason=str(raw.get("reason", "")).strip(),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "bind": self.bind,
            "prompt": self.prompt,
            "priority": self.priority,
            "reason": self.reason,
        }

    @property
    def category(self) -> str:
        return KIND_CATEGORY.get(self.kind, "image")

    def semantic_key(self) -> str:
        """语义键：用于去重与依赖判定（地点 / 角色 / 结局 / mood）"""
        b = self.bind
        if self.kind in ("background", "video_bg"):
            return str(b.get("location", "")).strip()
        if self.kind == "portrait":
            return str(b.get("character", "")).strip()
        if self.kind in ("cg", "video_cg"):
            return str(b.get("ending", "") or b.get("location", "")).strip()
        if self.kind == "music_bed":
            return str(b.get("mood", "") or "calm").strip()
        return str(b.get("ending", "") or b.get("location", "") or b.get("id", "")).strip()


@dataclass
class MediaPlan:
    """L1 媒体计划（LLM 产出或由 story 派生）"""

    style: str = ""
    tier: str = "standard"
    items: List[MediaItem] = field(default_factory=list)
    skipped: List[Dict[str, Any]] = field(default_factory=list)
    chapter_locations: Dict[str, str] = field(default_factory=dict)
    source: str = "llm"  # llm | derived
    notes: List[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: Any, *, source: str = "llm") -> Optional["MediaPlan"]:
        """解析并校验；完全不可用时返回 None（调用方回退到"无计划"）"""
        if not isinstance(raw, dict):
            return None

        notes: List[str] = []
        items: List[MediaItem] = []
        for raw_item in raw.get("items", []) or []:
            item = MediaItem.from_dict(raw_item)
            if item is None:
                notes.append(f"丢弃非法 item: {str(raw_item)[:80]}")
                continue
            if not item.semantic_key():
                notes.append(f"丢弃缺少语义键的 {item.kind} item")
                continue
            items.append(item)

        tier = str(raw.get("tier", "standard")).strip().lower()
        if tier not in TIER_LIMITS:
            notes.append(f"未知 tier '{tier}'，回退到 standard")
            tier = "standard"

        chapter_locations: Dict[str, str] = {}
        for entry in raw.get("chapter_locations", []) or []:
            if isinstance(entry, dict):
                cid = str(entry.get("chapter", "")).strip()
                loc = str(entry.get("location", "")).strip()
                if cid and loc:
                    chapter_locations[cid] = loc
        if isinstance(raw.get("chapter_locations"), dict):
            for cid, loc in raw["chapter_locations"].items():
                if str(cid).strip() and str(loc).strip():
                    chapter_locations[str(cid).strip()] = str(loc).strip()

        skipped = [s for s in (raw.get("skipped", []) or []) if isinstance(s, dict)]

        return cls(
            style=str(raw.get("style", "")).strip(),
            tier=tier,
            items=items,
            skipped=skipped,
            chapter_locations=chapter_locations,
            source=str(raw.get("source", source)),
            notes=notes,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "style": self.style,
            "tier": self.tier,
            "chapter_locations": [
                {"chapter": k, "location": v} for k, v in self.chapter_locations.items()
            ],
            "items": [i.to_dict() for i in self.items],
            "skipped": self.skipped,
            "source": self.source,
            "notes": self.notes,
        }


@dataclass
class MediaTask:
    """L2 归一后的可执行任务（已换算成精确路径与调用参数）"""

    id: str
    kind: str
    category: str
    semantic_key: str
    target: str  # 完整 res:// 路径
    prompt: str
    params: Dict[str, Any] = field(default_factory=dict)
    priority: int = 5
    reason: str = ""
    depends_on: List[str] = field(default_factory=list)
    needs_confirm: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "category": self.category,
            "semantic_key": self.semantic_key,
            "target": self.target,
            "prompt": self.prompt,
            "params": self.params,
            "priority": self.priority,
            "reason": self.reason,
            "depends_on": self.depends_on,
            "needs_confirm": self.needs_confirm,
        }


def empty_bind(layout: str = "resources") -> Dict[str, Any]:
    """空绑定：运行时不加载任何素材，全部走兜底"""
    return {
        "version": BIND_VERSION,
        "layout": layout,
        "backgrounds": {},
        "portraits": {},
        "endings": {},
        "audio": {"cues": {}, "stems": {}, "default": ""},
        "chapter_locations": {},
        "meta": {"source": "none", "style": "", "tier": ""},
    }
