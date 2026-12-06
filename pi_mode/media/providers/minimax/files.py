#!/usr/bin/env python3
"""
MiniMax provider - 文件上传与素材引用

三种引用方式（图片编辑与视频 content 通用）：
    1. 公网 URL
    2. `mm_file://{file_id}`  —— 先上传（有效期 7 天），适合大文件
    3. `data:<mime>;base64,<...>` —— 免上传，但会让请求体膨胀约 1/3
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any, Optional

from pi_mode.media.providers.minimax.errors import MiniMaxError, MiniMaxValidationError
from pi_mode.media.providers.minimax.transport import MiniMaxTransport

PURPOSE_IMAGE = "image_generation_input"
PURPOSE_VIDEO = "video_generation_input"
PURPOSES = (
    "voice_clone",
    "prompt_audio",
    "t2a_async_input",
    "video_understanding",
    PURPOSE_VIDEO,
    PURPOSE_IMAGE,
)

MIME_BY_SUFFIX = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
}


def guess_mime(path: Any, default: str = "application/octet-stream") -> str:
    return MIME_BY_SUFFIX.get(Path(str(path)).suffix.lower(), default)


def mm_file_ref(file_id: Any) -> str:
    """把 file_id 转成 `mm_file://{file_id}` 引用"""
    fid = str(file_id or "").strip()
    if not fid:
        raise MiniMaxValidationError("file_id 不能为空")
    return f"mm_file://{fid}"


def data_uri(path: Any) -> str:
    """本地文件 → data URI（格式名小写，如 `data:image/png;base64,...`）"""
    p = Path(str(path))
    if not p.is_file():
        raise MiniMaxValidationError(f"文件不存在: {p}")
    payload = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{guess_mime(p)};base64,{payload}"


def upload_file(
    transport: MiniMaxTransport,
    path: Any,
    *,
    purpose: str = PURPOSE_IMAGE,
) -> str:
    """上传文件并返回 file_id（用 `mm_file_ref` 转成引用）"""
    if purpose not in PURPOSES:
        raise MiniMaxValidationError(
            f"purpose 非法: {purpose!r}（可选: {', '.join(PURPOSES)}）"
        )
    p = Path(str(path))
    if not p.is_file():
        raise MiniMaxValidationError(f"文件不存在: {p}")

    with open(p, "rb") as fh:
        body = transport.request_json(
            "POST",
            "/v1/files/upload",
            files={"file": (p.name, fh, guess_mime(p))},
            data={"purpose": purpose},
            timeout=transport.config.upload_timeout,
        )

    file_obj = body.get("file") if isinstance(body, dict) else None
    file_id = file_obj.get("file_id") if isinstance(file_obj, dict) else None
    if file_id in (None, ""):
        raise MiniMaxError(f"上传响应缺少 file.file_id: {body}")
    return str(file_id)


def resolve_reference(
    transport: MiniMaxTransport,
    ref: Any,
    *,
    purpose: str = PURPOSE_IMAGE,
    prefer: str = "auto",
    data_uri_max_bytes: int = 8 * 1024 * 1024,
) -> str:
    """把"本地路径 / 公网 URL / mm_file:// / data URI"统一成可直接放进请求的字符串。

    prefer:
        - "auto"     本地文件 ≤ data_uri_max_bytes 用 data URI，否则上传
        - "upload"   本地文件一律上传成 mm_file://
        - "data_uri" 本地文件一律转 data URI
        - "url"      只接受公网 URL / mm_file:// / data URI，本地路径直接报错
    """
    text = str(ref or "").strip()
    if not text:
        raise MiniMaxValidationError("素材引用不能为空")
    if text.startswith(("http://", "https://", "mm_file://", "data:")):
        return text

    p = Path(text)
    if not p.is_file():
        raise MiniMaxValidationError(
            f"既不是 URL 也不是已存在的本地文件: {text!r}"
        )

    if prefer == "url":
        raise MiniMaxValidationError(
            f"prefer='url' 时不接受本地文件，请先上传或提供公网 URL: {p}"
        )
    if prefer == "data_uri" or (prefer == "auto" and p.stat().st_size <= data_uri_max_bytes):
        return data_uri(p)
    if prefer in ("auto", "upload"):
        return mm_file_ref(upload_file(transport, p, purpose=purpose))
    raise MiniMaxValidationError(f"未知 prefer: {prefer!r}")


def as_image_input(ref: Any) -> dict:
    """图片编辑 / Prompt 增强的 `images[]` 元素"""
    if isinstance(ref, dict):
        url = str(ref.get("image_url", "") or "").strip()
        if not url:
            raise MiniMaxValidationError("images[] 元素缺少 image_url")
        return {"image_url": url}
    text = str(ref or "").strip()
    if not text:
        raise MiniMaxValidationError("images[] 元素不能为空")
    return {"image_url": text}


def as_image_inputs(refs: Any) -> list:
    if refs is None:
        return []
    if isinstance(refs, (str, dict)):
        refs = [refs]
    items = [as_image_input(r) for r in refs]
    if not items:
        raise MiniMaxValidationError("参考图列表不能为空")
    return items


def optional_ref(ref: Optional[Any]) -> str:
    return "" if ref is None else str(ref).strip()
