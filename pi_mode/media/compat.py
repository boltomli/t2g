#!/usr/bin/env python3
"""
媒体骨架 - 外部能力探测（存在即复用，不覆盖）

本仓库当前没有 assets.py / audio.py / vn_templates.py / audio_manager.gd，
但这些能力可能已在外部自行实现。这里统一探测，探测到就复用或让路，
并把结论写进 media_report.json 供人审阅。
"""

from __future__ import annotations

import importlib
import importlib.util
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# 外部媒体层 / 音频层可能占用的脚本名与 autoload 名
EXTERNAL_LAYER_SCRIPTS = ("media_layer.gd", "media_manager.gd", "audio_manager.gd")
OUR_LAYER_SCRIPT = "t2g_media_layer.gd"
OUR_AUTOLOAD = "T2GMedia"
RESERVED_AUTOLOADS = ("T2GMedia", "MediaLayer", "MediaManager", "AudioManager")

_AUTOLOAD_LINE = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"')


@dataclass
class ExternalCaps:
    """外部已实现能力的探测结论"""

    assets_module: bool = False
    audio_module: bool = False
    vn_templates: bool = False
    manifest_path: Optional[str] = None
    audio_plan_path: Optional[str] = None
    project_audio_json: bool = False
    project_media_layer: bool = False
    project_audio_manager: bool = False
    our_layer_exists: bool = False
    autoload_names: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "assets_module": self.assets_module,
            "audio_module": self.audio_module,
            "vn_templates": self.vn_templates,
            "manifest_path": self.manifest_path,
            "audio_plan_path": self.audio_plan_path,
            "project_audio_json": self.project_audio_json,
            "project_media_layer": self.project_media_layer,
            "project_audio_manager": self.project_audio_manager,
            "our_layer_exists": self.our_layer_exists,
            "autoload_names": self.autoload_names,
            "notes": self.notes,
        }


def module_available(name: str) -> bool:
    """安全探测模块是否存在（不触发导入副作用）"""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError, ModuleNotFoundError):
        return False


def read_autoload_names(project_path: Optional[Path]) -> List[str]:
    """读取 project.godot 里 [autoload] 段已注册的名字"""
    if not project_path:
        return []
    pg = Path(project_path) / "project.godot"
    if not pg.exists():
        return []
    names: List[str] = []
    in_section = False
    for line in pg.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_section = stripped == "[autoload]"
            continue
        if not in_section or not stripped or stripped.startswith(";"):
            continue
        m = _AUTOLOAD_LINE.match(line)
        if m:
            names.append(m.group(1))
    return names


def detect(project_path: Optional[Path] = None) -> ExternalCaps:
    """探测外部能力与目标项目现状"""
    caps = ExternalCaps()

    caps.assets_module = module_available("pi_mode.assets")
    caps.audio_module = module_available("pi_mode.audio")
    caps.vn_templates = module_available("pi_mode.generators.vn_templates")
    if caps.assets_module:
        caps.notes.append("检测到 pi_mode.assets：复用其 safe_id / manifest 约定")
    if caps.audio_module:
        caps.notes.append("检测到 pi_mode.audio：复用其 mood 词库与 stem 命名")
    if caps.vn_templates:
        caps.notes.append("检测到 vn_templates：媒体层以注入方式挂载，不改写其模板")

    if project_path:
        p = Path(project_path)
        for candidate in (p / "assets" / "manifest.json", p / "manifest.json"):
            if candidate.exists():
                caps.manifest_path = str(candidate)
                caps.notes.append(f"沿用已有清单: {candidate.name}")
                break
        for candidate in (p / "audio" / "plan.json", p / "assets" / "audio_plan.json"):
            if candidate.exists():
                caps.audio_plan_path = str(candidate)
                break

        caps.project_audio_json = (p / "data" / "audio.json").exists()
        scripts = p / "scripts"
        if scripts.is_dir():
            caps.project_media_layer = any(
                (scripts / n).exists() for n in EXTERNAL_LAYER_SCRIPTS
            )
            caps.project_audio_manager = (scripts / "audio_manager.gd").exists()
            caps.our_layer_exists = (scripts / OUR_LAYER_SCRIPT).exists()

        caps.autoload_names = read_autoload_names(p)
        if caps.project_media_layer:
            caps.notes.append("项目内已有媒体/音频层脚本：跳过注入 t2g_media_layer.gd")
        if caps.project_audio_json:
            caps.notes.append("项目内已有 data/audio.json：bind 的 audio 段留空，不重复定义")

    return caps


def resolve_safe_id_fn() -> Tuple[object, str]:
    """返回 (safe_id 函数, 来源说明)；外部已实现则复用"""
    if module_available("pi_mode.assets"):
        try:
            module = importlib.import_module("pi_mode.assets")
            fn = getattr(module, "safe_id", None)
            if callable(fn):
                return fn, "pi_mode.assets.safe_id"
        except Exception as exc:  # 外部实现有问题时不阻塞主流程
            return _local_safe_id, f"pi_mode.media.ids.safe_id (外部 safe_id 不可用: {exc})"
    return _local_safe_id, "pi_mode.media.ids.safe_id"


def _local_safe_id(name: object, **kwargs) -> str:
    from pi_mode.media.ids import safe_id

    return safe_id(name, **kwargs)


def detect_layout(project_path: Optional[Path]) -> str:
    """判断素材目录布局。

    优先跟随"实际运行时约定"，而不是目录是否存在：
    - 外部已有 vn_templates（运行时读 res://images/...）→ root
    - 项目里有 res://images/ → root
    - 否则 → resources（本骨架默认）
    """
    if module_available("pi_mode.generators.vn_templates"):
        return "root"
    if project_path:
        p = Path(project_path)
        if (p / "images").is_dir() and not (p / "resources" / "images").is_dir():
            return "root"
    return "resources"


def media_layer_allowed(
    project_path: Optional[Path], caps: ExternalCaps, mode: str = "auto"
) -> Tuple[bool, str]:
    """决定是否生成/注入 t2g_media_layer.gd 与 autoload"""
    if mode == "off":
        return False, "media_layer=off"
    if mode not in ("auto", "force"):
        return False, f"未知 media_layer 模式: {mode}"

    if caps.our_layer_exists:
        return False, "t2g_media_layer.gd 已存在，不覆盖"
    if mode == "auto":
        if caps.vn_templates:
            return False, "已有 vn_templates 运行时（自带背景/立绘/音频处理）"
        if caps.project_media_layer:
            return False, "项目内已有媒体/音频层脚本"
        taken = [n for n in caps.autoload_names if n in RESERVED_AUTOLOADS]
        if taken:
            return False, f"autoload 名已被占用: {', '.join(taken)}"
    return True, "ok"
