#!/usr/bin/env python3
"""
Text2Game 媒体骨架（S0）

四层：
    L1 决策层（LLM）  prompts/media_plan.txt   → data/media_plan.json
    L2 计划层（代码）  pi_mode.media.plan       → assets/media_tasks.json + MEDIA_PLAN.md
    L3 执行层（代码）  pi_mode.media.executor   → <project>/resources/{images,video,audio}
    L4 运行时（Godot） t2g_media_layer.gd       → 视频 → 图片 → 色块 / 剪影 / 静音

本包默认 dry-run：不发起任何生成，不产生任何费用。
mcode / openai 后端需要接入第三方 API，本期只有占位。
"""

from pi_mode.shared import load_env

load_env()  # 先加载 .env，再让 contracts 读取 MEDIA_* 覆盖项

from pi_mode.media.contracts import (
    BIND_VERSION,
    MEDIA_KINDS,
    TIER_LIMITS,
    MediaItem,
    MediaPlan,
    MediaTask,
    empty_bind,
)
from pi_mode.media.ids import build_id_map, safe_id
from pi_mode.media.bind import build_bind, color_for
from pi_mode.media.plan import derive_plan_from_story, plan_tasks, render_plan_markdown

__all__ = [
    "BIND_VERSION",
    "MEDIA_KINDS",
    "TIER_LIMITS",
    "MediaItem",
    "MediaPlan",
    "MediaTask",
    "empty_bind",
    "safe_id",
    "build_id_map",
    "build_bind",
    "color_for",
    "derive_plan_from_story",
    "plan_tasks",
    "render_plan_markdown",
]
