#!/usr/bin/env python3
"""
MiniMax provider - 视频能力（MiniMax-H3）

接口：
    POST   /v2/video_generation              创建任务（异步，返回 task_id）
    GET    /v2/query/video_generation/{id}   查询单个任务（最近 7 天）
    GET    /v2/query/video_generation        查询任务列表
    DELETE /v2/video_generation/{id}         取消排队中的任务 / 删除成功或失败的任务记录
    POST   /v2/h3_context_ir                 只产出增强提示词（异步，task_type=h3_context_ir）
    POST   /v2/video_regeneration            768P → 2K 再生成（异步，task_type=regeneration）

工作流：创建任务 → 轮询状态 → 成功后从 `content.url` 下载（链接有时效，需及时转存）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from pi_mode.media.providers.minimax import files as mm_files
from pi_mode.media.providers.minimax.config import VIDEO_MODEL
from pi_mode.media.providers.minimax.errors import (
    MiniMaxError,
    MiniMaxTaskFailed,
    MiniMaxValidationError,
)
from pi_mode.media.providers.minimax.transport import MiniMaxTransport
from pi_mode.media.providers.minimax.validators import (
    BASE_VIDEO_ROLE,
    VIDEO_MODEL_SPECS,
    validate_context_ir_request,
    validate_poll_interval,
    validate_regeneration_request,
    validate_video_request,
)

PATH_CREATE = "/v2/video_generation"
PATH_QUERY_ONE = "/v2/query/video_generation/{task_id}"
PATH_QUERY_LIST = "/v2/query/video_generation"
PATH_DELETE = "/v2/video_generation/{task_id}"
PATH_CONTEXT_IR = "/v2/h3_context_ir"
PATH_REGENERATION = "/v2/video_regeneration"

TERMINAL_STATUSES = ("succeeded", "failed", "cancelled")


# ── 数据结构 ──────────────────────────────────────────────────
@dataclass
class VideoTask:
    """H3 共享的任务对象（查询 / 列表 / 回调共用同一形状）"""

    id: str = ""
    model: str = ""
    status: str = ""
    created_at: int = 0
    updated_at: int = 0
    content_url: str = ""
    content_prompt: str = ""
    resolution: str = ""
    duration: int = 0
    ratio: str = ""
    task_type: str = ""
    modality: str = ""
    error_code: str = ""
    error_message: str = ""
    usage: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any) -> "VideoTask":
        raw = raw if isinstance(raw, dict) else {}
        # response_format=task 时任务字段包在 task 对象内；flat 时平铺在顶层
        if isinstance(raw.get("task"), dict):
            raw = raw["task"]
        content = raw.get("content") if isinstance(raw.get("content"), dict) else {}
        error = raw.get("error") if isinstance(raw.get("error"), dict) else {}
        usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}

        def _int(value: Any) -> int:
            try:
                return int(value)
            except (TypeError, ValueError):
                return 0

        return cls(
            id=str(raw.get("id", "") or ""),
            model=str(raw.get("model", "") or ""),
            status=str(raw.get("status", "") or ""),
            created_at=_int(raw.get("created_at")),
            updated_at=_int(raw.get("updated_at")),
            content_url=str(content.get("url", "") or ""),
            content_prompt=str(content.get("prompt", "") or ""),
            resolution=str(raw.get("resolution", "") or ""),
            duration=_int(raw.get("duration")),
            ratio=str(raw.get("ratio", "") or ""),
            task_type=str(raw.get("task_type", "") or ""),
            modality=str(raw.get("modality", "") or ""),
            error_code=str(error.get("code", "") or ""),
            error_message=str(error.get("message", "") or ""),
            usage=usage,
            raw=raw,
        )

    @property
    def succeeded(self) -> bool:
        return self.status == "succeeded"

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    @property
    def is_context_ir(self) -> bool:
        return self.task_type == "h3_context_ir"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "model": self.model,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "url": self.content_url,
            "prompt": self.content_prompt,
            "resolution": self.resolution,
            "duration": self.duration,
            "ratio": self.ratio,
            "task_type": self.task_type,
            "modality": self.modality,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "usage": self.usage,
        }


# ── content 构造 ─────────────────────────────────────────────
def text_item(text: str) -> Dict[str, Any]:
    value = str(text or "").strip()
    if not value:
        raise MiniMaxValidationError("text 项不能为空（prompt 必填）")
    return {"type": "text", "text": value}


def image_item(url: str, *, role: Optional[str] = None) -> Dict[str, Any]:
    item: Dict[str, Any] = {"type": "image_url", "image_url": {"url": str(url)}}
    if role:
        item["role"] = role
    return item


def video_item(url: str, *, role: Optional[str] = None) -> Dict[str, Any]:
    item: Dict[str, Any] = {"type": "video_url", "video_url": {"url": str(url)}}
    if role:
        item["role"] = role
    return item


def audio_item(url: str, *, role: Optional[str] = None) -> Dict[str, Any]:
    item: Dict[str, Any] = {"type": "audio_url", "audio_url": {"url": str(url)}}
    if role:
        item["role"] = role
    return item


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, (str, Path, dict)):
        return [value]
    return list(value)


def _resolve(transport: Optional[MiniMaxTransport], value: Any, *, prefer: str) -> str:
    if transport is None:
        text = str(value or "").strip()
        if not text.startswith(("http://", "https://", "mm_file://", "data:")):
            raise MiniMaxValidationError(
                "未提供 transport 时，素材只能是公网 URL / mm_file:// / data URI"
            )
        return text
    return mm_files.resolve_reference(
        transport, value, purpose=mm_files.PURPOSE_VIDEO, prefer=prefer
    )


def build_content(
    prompt: str,
    *,
    transport: Optional[MiniMaxTransport] = None,
    first_frame: Any = None,
    last_frame: Any = None,
    reference_images: Any = None,
    reference_videos: Any = None,
    reference_audios: Any = None,
    base_video: Any = None,
    prefer: str = "auto",
) -> List[Dict[str, Any]]:
    """组装多模态 content 数组。

    - 首帧 / 尾帧（i2va）与参考素材（r2va）互斥，由 validators 统一拦截
    - 本地文件在有 transport 时自动转 data URI 或上传成 mm_file://
    - `base_video` 仅用于再生成
    """
    items: List[Dict[str, Any]] = [text_item(prompt)]

    if first_frame is not None:
        items.append(image_item(_resolve(transport, first_frame, prefer=prefer), role="first_frame"))
    if last_frame is not None:
        items.append(image_item(_resolve(transport, last_frame, prefer=prefer), role="last_frame"))

    for ref in _as_list(reference_images):
        items.append(image_item(_resolve(transport, ref, prefer=prefer), role="reference_image"))
    for ref in _as_list(reference_videos):
        items.append(video_item(_resolve(transport, ref, prefer=prefer), role="reference_video"))
    for ref in _as_list(reference_audios):
        items.append(audio_item(_resolve(transport, ref, prefer=prefer), role="reference_audio"))

    if base_video is not None:
        items.append(video_item(_resolve(transport, base_video, prefer=prefer), role=BASE_VIDEO_ROLE))

    return items


# ── 任务创建 ──────────────────────────────────────────────────
def _task_id_from(body: Any) -> str:
    if isinstance(body, dict):
        task_id = body.get("task_id")
        if task_id:
            return str(task_id)
        task = body.get("task")
        if isinstance(task, dict) and task.get("id"):
            return str(task["id"])
    raise MiniMaxError(f"创建任务响应缺少 task_id: {body}")


def create_task(
    transport: MiniMaxTransport,
    *,
    content: Sequence[Dict[str, Any]],
    resolution: str,
    duration: int,
    model: Optional[str] = None,
    ratio: Optional[str] = None,
    generate_audio: bool = True,
    callback_url: Optional[str] = None,
    aigc_watermark: bool = False,
    response_format: str = "task",
    prompt_expansion_mode: Optional[str] = None,
) -> str:
    """创建视频生成任务，返回 task_id。

    注意：返回 task_id 不代表素材校验通过（例如 base_video 无音轨会在异步校验阶段被拒），
    必须查询任务终态。
    """
    model = model or transport.config.video_model
    summary = validate_video_request(
        model=model,
        content=list(content),
        resolution=resolution,
        duration=duration,
        ratio=ratio,
    )

    payload: Dict[str, Any] = {
        "model": model,
        "content": list(content),
        "resolution": resolution,
        "duration": int(duration),
        "generate_audio": bool(generate_audio),
        "aigc_watermark": bool(aigc_watermark),
        "response_format": response_format,
    }
    if summary["mode"] == "i2va":
        payload["ratio"] = "adaptive"  # 图生视频的宽高比由输入图片决定
    elif ratio:
        payload["ratio"] = ratio
    if callback_url:
        payload["callback_url"] = callback_url
    if prompt_expansion_mode:
        if model != "MiniMax-H3-Max":
            raise MiniMaxValidationError("extra.prompt_expansion_mode 仅 MiniMax-H3-Max 支持")
        if prompt_expansion_mode not in ("disabled", "balanced", "quality"):
            raise MiniMaxValidationError(
                "prompt_expansion_mode 只能是 disabled / balanced / quality"
            )
        payload["extra"] = {"prompt_expansion_mode": prompt_expansion_mode}

    body = transport.request_json(
        "POST", PATH_CREATE, json_body=payload, timeout=transport.config.video_timeout
    )
    return _task_id_from(body)


def create_context_ir_task(
    transport: MiniMaxTransport,
    *,
    content: Sequence[Dict[str, Any]],
    duration: int,
    ratio: Optional[str] = None,
    model: str = VIDEO_MODEL,
    callback_url: Optional[str] = None,
) -> str:
    """创建 H3-Context-IR 任务（只产出增强提示词，不创建视频）"""
    summary = validate_context_ir_request(
        model=model, content=list(content), duration=duration, ratio=ratio
    )
    payload: Dict[str, Any] = {
        "model": model,
        "content": list(content),
        "duration": int(duration),
    }
    if summary["mode"] == "i2va":
        payload["ratio"] = "adaptive"
    elif ratio:
        payload["ratio"] = ratio
    if callback_url:
        payload["callback_url"] = callback_url

    body = transport.request_json(
        "POST", PATH_CONTEXT_IR, json_body=payload, timeout=transport.config.video_timeout
    )
    return _task_id_from(body)


def create_regeneration_task(
    transport: MiniMaxTransport,
    *,
    source_task_id: Optional[str] = None,
    content: Optional[Sequence[Dict[str, Any]]] = None,
    resolution: str = "2K",
    model: str = VIDEO_MODEL,
    generate_audio: Optional[bool] = None,
    callback_url: Optional[str] = None,
    aigc_watermark: bool = False,
) -> str:
    """创建视频再生成任务（768P 源 → 2K）。

    `source_task_id`（需白名单）与 `content`（含且仅含一个 role=base_video）二选一。
    """
    validate_regeneration_request(
        model=model,
        source_task_id=source_task_id,
        content=list(content) if content is not None else None,
        resolution=resolution,
    )

    payload: Dict[str, Any] = {"model": model, "resolution": resolution}
    if source_task_id:
        payload["source_task_id"] = str(source_task_id)
    else:
        payload["content"] = list(content or [])
    if generate_audio is not None:
        payload["generate_audio"] = bool(generate_audio)
    if callback_url:
        payload["callback_url"] = callback_url
    if aigc_watermark:
        payload["aigc_watermark"] = True

    body = transport.request_json(
        "POST", PATH_REGENERATION, json_body=payload, timeout=transport.config.video_timeout
    )
    return _task_id_from(body)


# ── 任务查询与管理 ────────────────────────────────────────────
def query_task(transport: MiniMaxTransport, task_id: str) -> VideoTask:
    """查询单个任务（仅支持最近 7 天内的记录）"""
    tid = str(task_id or "").strip()
    if not tid:
        raise MiniMaxValidationError("task_id 不能为空")
    body = transport.request_json(
        "GET",
        PATH_QUERY_ONE.format(task_id=tid),
        timeout=transport.config.query_timeout,
    )
    return VideoTask.from_dict(body)


def list_tasks(
    transport: MiniMaxTransport,
    *,
    page_num: int = 1,
    page_size: int = 20,
    status: Optional[str] = None,
    task_ids: Optional[Sequence[str]] = None,
    model: Optional[str] = None,
    task_type: Optional[str] = None,
) -> Tuple[List[VideoTask], int]:
    """分页查询最近 7 天内的任务，返回 (items, total)"""
    params: List[Tuple[str, Any]] = [("page_num", int(page_num)), ("page_size", int(page_size))]
    if status:
        params.append(("filter.status", status))
    if model:
        params.append(("filter.model", model))
    if task_type:
        params.append(("filter.task_type", task_type))
    for tid in task_ids or ():
        params.append(("filter.task_ids", str(tid)))

    body = transport.request_json(
        "GET", PATH_QUERY_LIST, params=params, timeout=transport.config.query_timeout
    )
    items = body.get("items") if isinstance(body, dict) else None
    tasks = [VideoTask.from_dict(item) for item in items] if isinstance(items, list) else []
    try:
        total = int(body.get("total", len(tasks))) if isinstance(body, dict) else len(tasks)
    except (TypeError, ValueError):
        total = len(tasks)
    return tasks, total


def cancel_or_delete(transport: MiniMaxTransport, task_id: str) -> Dict[str, Any]:
    """取消排队中的任务，或删除已成功 / 已失败的任务记录。

    running / cancelled 状态不可操作（服务端返回错误）。
    """
    tid = str(task_id or "").strip()
    if not tid:
        raise MiniMaxValidationError("task_id 不能为空")
    return transport.request_json(
        "DELETE",
        PATH_DELETE.format(task_id=tid),
        timeout=transport.config.query_timeout,
    )


def wait_for_task(
    transport: MiniMaxTransport,
    task_id: str,
    *,
    interval: float = 10.0,
    timeout: float = 1800.0,
    on_update: Optional[Callable[[VideoTask], None]] = None,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> VideoTask:
    """轮询直到任务进入终态；成功返回任务，失败/取消抛 MiniMaxTaskFailed，超时抛 MiniMaxError"""
    poll = validate_poll_interval(interval)
    deadline = now() + float(timeout)

    while True:
        task = query_task(transport, task_id)
        if on_update is not None:
            on_update(task)
        if task.terminal:
            if task.succeeded:
                return task
            raise MiniMaxTaskFailed(
                task_id=task.id or str(task_id),
                status=task.status,
                code=task.error_code,
                message=task.error_message,
            )
        if now() >= deadline:
            raise MiniMaxError(
                f"等待任务 {task_id} 超时（{timeout}s），当前状态 {task.status}"
            )
        sleep(poll)


def download_task_video(
    transport: MiniMaxTransport,
    task: VideoTask,
    dst: Any,
) -> Path:
    """下载成功任务的成片（`content.url` 有时效，需及时转存）"""
    if not task.succeeded:
        raise MiniMaxError(f"任务 {task.id} 尚未成功（status={task.status}），不能下载")
    if not task.content_url:
        raise MiniMaxError(f"任务 {task.id} 成功但缺少 content.url")
    return transport.download(task.content_url, Path(str(dst)))


def supported_models() -> Dict[str, Dict[str, Any]]:
    """返回模型能力表（供 CLI / 文档展示）"""
    return {name: dict(spec) for name, spec in VIDEO_MODEL_SPECS.items()}


__all__ = [
    "VideoTask",
    "text_item",
    "image_item",
    "video_item",
    "audio_item",
    "build_content",
    "create_task",
    "create_context_ir_task",
    "create_regeneration_task",
    "query_task",
    "list_tasks",
    "cancel_or_delete",
    "wait_for_task",
    "download_task_video",
    "supported_models",
]
