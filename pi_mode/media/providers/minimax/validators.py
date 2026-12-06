#!/usr/bin/env python3
"""
MiniMax provider - 本地参数预检

目的：把服务端会返回 400 的请求在本地拦下，**不产生任何费用**。
规则全部来自官方接口文档（见 docs/MINIMAX_MEDIA_PLAN.md §2）。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from pi_mode.media.providers.minimax.errors import MiniMaxValidationError

# ── 图片 ──────────────────────────────────────────────────────
IMAGE_MODELS: Tuple[str, ...] = ("MiniMax-H3-Image", "MiniMax-H3-Image-Highspeed")

IMAGE_PROMPT_MAX = 32000
IMAGE_N_MIN = 1
IMAGE_N_MAX = 10
IMAGE_AREA_MIN = 655_360
IMAGE_AREA_MAX = 20_000_000
IMAGE_ASPECT_MIN = 1.0 / 3.0
IMAGE_ASPECT_MAX = 3.0
IMAGE_AREAS: Tuple[str, ...] = ("1K", "2K", "4K")
IMAGE_AREA_PIXELS: Dict[str, int] = {
    "1K": 1024 * 1024,
    "2K": 2048 * 2048,
    "4K": 4096 * 4096,
}
IMAGE_OUTPUT_FORMATS: Tuple[str, ...] = ("png", "jpeg", "jpg", "webp")
IMAGE_RESPONSE_FORMATS: Tuple[str, ...] = ("url", "b64_json")
IMAGE_REFERENCE_MAX = 16

# b64_json 的总输出面积（n × 宽 × 高）上限
B64_TOTAL_AREA_LIMIT: Dict[str, int] = {
    "png": 20_000_000,
    "jpeg": 80_000_000,
    "jpg": 80_000_000,
    "webp": 80_000_000,
}

# ── 视频 ──────────────────────────────────────────────────────
VIDEO_MODEL_SPECS: Dict[str, Dict[str, Any]] = {
    "MiniMax-H3": {"resolutions": ("768P", "2K"), "duration": (4, 15), "adaptive_ratio": True},
    "MiniMax-H3-Highspeed": {"resolutions": ("480P", "768P"), "duration": (4, 15), "adaptive_ratio": True},
    "MiniMax-H3-Lite": {"resolutions": ("480P", "768P"), "duration": (4, 15), "adaptive_ratio": False},
    "MiniMax-H3-Max": {"resolutions": ("480P", "768P"), "duration": (5, 15), "adaptive_ratio": True},
}

VIDEO_RATIOS: Tuple[str, ...] = ("adaptive", "21:9", "16:9", "4:3", "1:1", "3:4", "9:16")
VIDEO_TEXT_MAX = 7000
REGEN_TEXT_MAX = 40000
CONTEXT_IR_DURATION = (4, 15)

CONTENT_TYPES: Tuple[str, ...] = ("text", "image_url", "video_url", "audio_url")
FRAME_ROLES: Tuple[str, ...] = ("first_frame", "last_frame")
REFERENCE_ROLES: Tuple[str, ...] = ("reference_image", "reference_video", "reference_audio")
BASE_VIDEO_ROLE = "base_video"

MAX_ROLE_COUNT: Dict[str, int] = {
    "first_frame": 1,
    "last_frame": 1,
    "reference_image": 9,
    "reference_video": 3,
    "reference_audio": 3,
}
MAX_MEDIA_FILES = 12

VIDEO_STATUSES: Tuple[str, ...] = ("queued", "running", "succeeded", "failed", "cancelled")
VIDEO_TASK_TYPES: Tuple[str, ...] = ("generation", "h3_context_ir", "regeneration")


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


# ── 图片预检 ──────────────────────────────────────────────────
def parse_size(size: Any) -> Optional[Tuple[int, int]]:
    """解析 `宽x高`；非该形态返回 None"""
    if not isinstance(size, str):
        return None
    raw = size.strip().lower().replace("×", "x")
    if "x" not in raw:
        return None
    left, _, right = raw.partition("x")
    try:
        width, height = int(left), int(right)
    except ValueError:
        return None
    if width <= 0 or height <= 0:
        return None
    return width, height


def parse_aspect_ratio(aspect_ratio: Any) -> Optional[Tuple[int, int]]:
    """解析 `X:Y`；非该形态返回 None"""
    if not isinstance(aspect_ratio, str):
        return None
    raw = aspect_ratio.strip()
    if ":" not in raw:
        return None
    left, _, right = raw.partition(":")
    try:
        x, y = int(left), int(right)
    except ValueError:
        return None
    if x <= 0 or y <= 0:
        return None
    return x, y


def _check_ratio(width: int, height: int, what: str) -> None:
    ratio = width / height
    if ratio < IMAGE_ASPECT_MIN - 1e-9 or ratio > IMAGE_ASPECT_MAX + 1e-9:
        raise MiniMaxValidationError(
            f"{what} {width}:{height} 超出允许范围 1:3 ~ 3:1"
        )


def validate_image_request(
    *,
    prompt: str,
    model: Optional[str] = None,
    n: int = 1,
    size: Optional[str] = None,
    aspect_ratio: Optional[str] = None,
    area: Optional[str] = None,
    output_format: str = "jpeg",
    response_format: str = "url",
    disable_prompt_enhanced: bool = False,
    stream: bool = False,
    reference_count: int = 0,
) -> Optional[Tuple[int, int]]:
    """校验图片生成/编辑请求；返回显式 `size`（若有）供调用方复用。

    规则：
    - `size=宽x高` 与 `aspect_ratio` / `area` 二选一，混传返回 400
    - 面积 655,360 ~ 20,000,000 px，宽高比 1:3 ~ 3:1（含边界）
    - 关闭 Prompt 增强时必须给出 `size` 或固定 `aspect_ratio`
    - 流式仅支持 `response_format=url`
    """
    if model is not None and model not in IMAGE_MODELS:
        raise MiniMaxValidationError(
            f"未知图片模型 {model!r}（可选: {', '.join(IMAGE_MODELS)}）"
        )

    text = (prompt or "").strip()
    if not text:
        raise MiniMaxValidationError("prompt 不能为空")
    if len(text) > IMAGE_PROMPT_MAX:
        raise MiniMaxValidationError(
            f"prompt 超长：{len(text)} > {IMAGE_PROMPT_MAX} 字符"
        )

    if not isinstance(n, int) or isinstance(n, bool) or not IMAGE_N_MIN <= n <= IMAGE_N_MAX:
        raise MiniMaxValidationError(f"n 必须是 {IMAGE_N_MIN}~{IMAGE_N_MAX} 的整数")

    if output_format not in IMAGE_OUTPUT_FORMATS:
        raise MiniMaxValidationError(
            f"output_format 非法: {output_format!r}（可选: {', '.join(IMAGE_OUTPUT_FORMATS)}）"
        )
    if response_format not in IMAGE_RESPONSE_FORMATS:
        raise MiniMaxValidationError(
            f"response_format 非法: {response_format!r}（可选: {', '.join(IMAGE_RESPONSE_FORMATS)}）"
        )
    if stream and response_format != "url":
        raise MiniMaxValidationError("流式输出仅支持 response_format='url'")

    if reference_count and not 1 <= reference_count <= IMAGE_REFERENCE_MAX:
        raise MiniMaxValidationError(
            f"参考图数量须为 1~{IMAGE_REFERENCE_MAX} 张，当前 {reference_count}"
        )

    size_is_auto = _is_blank(size) or (isinstance(size, str) and size.strip().lower() == "auto")
    explicit_size = None if size_is_auto else parse_size(size)
    if not size_is_auto and explicit_size is None:
        raise MiniMaxValidationError(f"size 必须是 '宽x高' 或 'auto'，当前 {size!r}")

    if explicit_size is not None:
        if not _is_blank(aspect_ratio) or not _is_blank(area):
            raise MiniMaxValidationError(
                "size 为 '宽x高' 时不能再传 aspect_ratio 或 area（否则返回 400）"
            )
        width, height = explicit_size
        pixels = width * height
        if not IMAGE_AREA_MIN <= pixels <= IMAGE_AREA_MAX:
            raise MiniMaxValidationError(
                f"size {width}x{height} 面积 {pixels} 不在 "
                f"{IMAGE_AREA_MIN}~{IMAGE_AREA_MAX} 像素之间"
            )
        _check_ratio(width, height, "size 宽高比")
    else:
        ratio_is_auto = _is_blank(aspect_ratio) or (
            isinstance(aspect_ratio, str) and aspect_ratio.strip().lower() == "auto"
        )
        parsed_ratio = None if ratio_is_auto else parse_aspect_ratio(aspect_ratio)
        if not ratio_is_auto and parsed_ratio is None:
            raise MiniMaxValidationError(
                f"aspect_ratio 必须是 'X:Y' 或 'auto'，当前 {aspect_ratio!r}"
            )
        if parsed_ratio is not None:
            x, y = parsed_ratio
            if not (1 <= x <= 300 and 1 <= y <= 300):
                raise MiniMaxValidationError("aspect_ratio 的 X、Y 须为 1~300 的整数")
            _check_ratio(x, y, "aspect_ratio")
        if not _is_blank(area) and area not in IMAGE_AREAS:
            raise MiniMaxValidationError(
                f"area 非法: {area!r}（可选: {', '.join(IMAGE_AREAS)}）"
            )
        if disable_prompt_enhanced and parsed_ratio is None:
            raise MiniMaxValidationError(
                "关闭 Prompt 增强时必须用 size 指定宽高，或用 aspect_ratio 指定 X:Y"
            )

    if response_format == "b64_json":
        fmt = "jpeg" if output_format == "jpg" else output_format
        per_image = (
            explicit_size[0] * explicit_size[1]
            if explicit_size is not None
            else IMAGE_AREA_PIXELS.get(area or "4K", IMAGE_AREA_PIXELS["4K"])
        )
        total = per_image * n
        limit = B64_TOTAL_AREA_LIMIT[fmt]
        if total > limit:
            raise MiniMaxValidationError(
                f"b64_json 总面积 {total} 超过 {fmt} 上限 {limit}，请改用 url 或减小尺寸/张数"
            )

    return explicit_size


# ── 视频预检 ──────────────────────────────────────────────────
def validate_content(
    content: Any,
    *,
    text_max: int = VIDEO_TEXT_MAX,
    allow_base_video: bool = False,
) -> Dict[str, Any]:
    """校验多模态 content 数组并判定生成模式。

    返回 `{"mode": t2va|i2va|r2va, "roles": {...}, "texts": [...], "media": n}`
    """
    if not isinstance(content, list) or not content:
        raise MiniMaxValidationError("content 必须是非空数组")

    allowed_roles = FRAME_ROLES + REFERENCE_ROLES + ((BASE_VIDEO_ROLE,) if allow_base_video else ())
    roles: Dict[str, int] = {}
    texts: List[str] = []
    media = 0

    for i, item in enumerate(content):
        if not isinstance(item, dict):
            raise MiniMaxValidationError(f"content[{i}] 必须是对象")
        kind = item.get("type")
        if kind not in CONTENT_TYPES:
            raise MiniMaxValidationError(
                f"content[{i}].type 非法: {kind!r}（可选: {', '.join(CONTENT_TYPES)}）"
            )

        if kind == "text":
            text = str(item.get("text", "") or "")
            if not text.strip():
                raise MiniMaxValidationError(f"content[{i}] 的 text 不能为空")
            if len(text) > text_max:
                raise MiniMaxValidationError(
                    f"content[{i}] 的 text 超长：{len(text)} > {text_max} 字符"
                )
            texts.append(text)
            continue

        holder = item.get(kind)
        if not isinstance(holder, dict) or not str(holder.get("url", "") or "").strip():
            raise MiniMaxValidationError(f"content[{i}] 缺少 {kind}.url")

        role = item.get("role")
        if _is_blank(role):
            if kind == "image_url":
                role = "first_frame"  # 仅一张图且不填 role 时默认按 first_frame 处理
            else:
                raise MiniMaxValidationError(f"content[{i}]（{kind}）必须标注 role")
        role = str(role)
        if role not in allowed_roles:
            raise MiniMaxValidationError(
                f"content[{i}] 的 role 非法: {role!r}（可选: {', '.join(allowed_roles)}）"
            )
        roles[role] = roles.get(role, 0) + 1
        media += 1

    if not texts:
        raise MiniMaxValidationError("content 必须包含一个非空 text 项（prompt 必填）")

    frames = sum(roles.get(r, 0) for r in FRAME_ROLES)
    references = sum(roles.get(r, 0) for r in REFERENCE_ROLES)
    if frames and references:
        raise MiniMaxValidationError(
            "图生视频（first_frame/last_frame）与多模态参考（reference_*）互斥，不能混用"
        )

    for role, limit in MAX_ROLE_COUNT.items():
        if roles.get(role, 0) > limit:
            raise MiniMaxValidationError(f"{role} 最多 {limit} 个，当前 {roles[role]}")
    if roles.get("last_frame") and not roles.get("first_frame"):
        raise MiniMaxValidationError("last_frame 需与 first_frame 成对出现")
    if media > MAX_MEDIA_FILES:
        raise MiniMaxValidationError(f"混合输入总上限 {MAX_MEDIA_FILES} 个文件，当前 {media}")

    if frames:
        mode = "i2va"
    elif references:
        mode = "r2va"
    else:
        mode = "t2va"

    return {"mode": mode, "roles": roles, "texts": texts, "media": media}


def validate_video_request(
    *,
    model: str,
    content: Any,
    resolution: str,
    duration: Any,
    ratio: Optional[str] = None,
) -> Dict[str, Any]:
    """校验创建视频生成任务请求；返回 content 摘要（含 mode）"""
    spec = VIDEO_MODEL_SPECS.get(model)
    if spec is None:
        raise MiniMaxValidationError(
            f"未知视频模型 {model!r}（可选: {', '.join(VIDEO_MODEL_SPECS)}）"
        )
    if resolution not in spec["resolutions"]:
        raise MiniMaxValidationError(
            f"{model} 不支持分辨率 {resolution!r}（可选: {', '.join(spec['resolutions'])}）"
        )
    if not isinstance(duration, int) or isinstance(duration, bool):
        raise MiniMaxValidationError("duration 必须是整数秒")
    low, high = spec["duration"]
    if not low <= duration <= high:
        raise MiniMaxValidationError(f"{model} 的 duration 须为 {low}~{high} 秒，当前 {duration}")
    if not _is_blank(ratio) and ratio not in VIDEO_RATIOS:
        raise MiniMaxValidationError(
            f"ratio 非法: {ratio!r}（可选: {', '.join(VIDEO_RATIOS)}）"
        )

    summary = validate_content(content)
    mode = summary["mode"]
    if mode == "t2va":
        if _is_blank(ratio) or ratio == "adaptive":
            raise MiniMaxValidationError("文生视频 ratio 必填，且不能为 adaptive")
    elif mode == "r2va":
        if not spec["adaptive_ratio"] and (_is_blank(ratio) or ratio == "adaptive"):
            raise MiniMaxValidationError(f"{model} 的参考模式不支持 adaptive，须显式指定比例")
    # i2va：宽高比由输入图片决定，ratio 恒为 adaptive（传入其他值会被忽略）
    return summary


def validate_context_ir_request(
    *,
    model: str,
    content: Any,
    duration: Any,
    ratio: Optional[str] = None,
) -> Dict[str, Any]:
    """校验 H3-Context-IR 任务请求（只产出增强 prompt，不创建视频）"""
    if model != "MiniMax-H3":
        raise MiniMaxValidationError("H3-Context-IR 仅支持 MiniMax-H3")
    if not isinstance(duration, int) or isinstance(duration, bool):
        raise MiniMaxValidationError("duration 必须是整数秒")
    low, high = CONTEXT_IR_DURATION
    if not low <= duration <= high:
        raise MiniMaxValidationError(f"duration 须为 {low}~{high} 秒，当前 {duration}")
    if not _is_blank(ratio) and ratio not in VIDEO_RATIOS:
        raise MiniMaxValidationError(f"ratio 非法: {ratio!r}")

    summary = validate_content(content)
    if summary["mode"] == "t2va" and (_is_blank(ratio) or ratio == "adaptive"):
        raise MiniMaxValidationError("文生视频场景 ratio 必填，且不能为 adaptive")
    return summary


def validate_regeneration_request(
    *,
    model: str,
    source_task_id: Optional[str] = None,
    content: Any = None,
    resolution: str = "2K",
) -> Dict[str, Any]:
    """校验视频再生成（768P → 2K）请求"""
    if model != "MiniMax-H3":
        raise MiniMaxValidationError("视频再生成仅支持 MiniMax-H3")
    if resolution != "2K":
        raise MiniMaxValidationError("视频再生成的目标分辨率仅支持 2K")

    has_source = not _is_blank(source_task_id)
    has_content = content is not None
    if has_source == has_content:
        raise MiniMaxValidationError(
            "source_task_id 与 content（含 base_video）必须且只能提供其一"
        )

    if has_content:
        summary = validate_content(
            content, text_max=REGEN_TEXT_MAX, allow_base_video=True
        )
        base_count = summary["roles"].get(BASE_VIDEO_ROLE, 0)
        if base_count != 1:
            raise MiniMaxValidationError(
                f"content 中必须且只能有 1 个 role=base_video 的源视频项，当前 {base_count}"
            )
        return summary

    return {"mode": "source_task", "roles": {}, "texts": [], "media": 0}


def validate_poll_interval(interval: Any) -> float:
    try:
        value = float(interval)
    except (TypeError, ValueError):
        raise MiniMaxValidationError("轮询间隔必须是数字")
    if value <= 0:
        raise MiniMaxValidationError("轮询间隔必须大于 0")
    return value


def iter_role_names(summary: Dict[str, Any]) -> Iterable[str]:
    return tuple(summary.get("roles", {}).keys())
