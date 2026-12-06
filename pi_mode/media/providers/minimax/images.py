#!/usr/bin/env python3
"""
MiniMax provider - 图片能力（MiniMax-H3-Image）

接口：
    POST /v1/images/generations      文生图（同步，可 SSE）
    POST /v1/images/edits            图片编辑（1~16 张参考图；始终开启 Prompt 增强）
    POST /v1/h3_image_context_ir     只取增强后的 prompt，不生成图片

两个生成接口都是同步接口：服务端最长等待 600 秒，**不幂等**，
客户端超时或断开后服务端仍会完成生成并计费 —— 因此这里不做任何自动重试。
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

from pi_mode.media.providers.minimax import files as mm_files
from pi_mode.media.providers.minimax.config import IMAGE_MODEL, IMAGE_MODEL_HIGHSPEED
from pi_mode.media.providers.minimax.errors import (
    MiniMaxError,
    MiniMaxValidationError,
    raise_for_error,
)
from pi_mode.media.providers.minimax.transport import MiniMaxTransport
from pi_mode.media.providers.minimax.validators import parse_size, validate_image_request

PATH_GENERATIONS = "/v1/images/generations"
PATH_EDITS = "/v1/images/edits"
PATH_CONTEXT_IR = "/v1/h3_image_context_ir"

_EXT_BY_FORMAT = {"png": ".png", "jpeg": ".jpg", "jpg": ".jpg", "webp": ".webp"}


# ── 数据结构 ──────────────────────────────────────────────────
@dataclass
class ImageAsset:
    """单张图片结果（失败项只带 error）"""

    index: int = 0
    url: str = ""
    b64_json: str = ""
    size: str = ""
    revised_prompt: str = ""
    error_code: str = ""
    error_message: str = ""

    @property
    def ok(self) -> bool:
        return not self.error_code and bool(self.url or self.b64_json)

    @property
    def dimensions(self):
        return parse_size(self.size)

    @classmethod
    def from_dict(cls, raw: Any, index: int = 0) -> "ImageAsset":
        raw = raw if isinstance(raw, dict) else {}
        error = raw.get("error") if isinstance(raw.get("error"), dict) else {}
        return cls(
            index=index,
            url=str(raw.get("url", "") or ""),
            b64_json=str(raw.get("b64_json", "") or ""),
            size=str(raw.get("size", "") or ""),
            revised_prompt=str(raw.get("revised_prompt", "") or ""),
            error_code=str(error.get("code", "") or ""),
            error_message=str(error.get("message", "") or ""),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "url": self.url,
            "size": self.size,
            "revised_prompt": self.revised_prompt,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "ok": self.ok,
        }


@dataclass
class ImageResult:
    """一次图片请求的完整结果（可能部分失败）"""

    created: int = 0
    assets: List[ImageAsset] = field(default_factory=list)
    output_format: str = ""
    usage: Dict[str, Any] = field(default_factory=dict)
    request_id: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any) -> "ImageResult":
        raw = raw if isinstance(raw, dict) else {}
        data = raw.get("data")
        items = data if isinstance(data, list) else []
        return cls(
            created=int(raw.get("created", 0) or 0),
            assets=[ImageAsset.from_dict(item, i) for i, item in enumerate(items)],
            output_format=str(raw.get("output_format", "") or ""),
            usage=raw.get("usage") if isinstance(raw.get("usage"), dict) else {},
            request_id=str(raw.get("request_id", "") or ""),
            raw=raw,
        )

    @property
    def ok_assets(self) -> List[ImageAsset]:
        return [a for a in self.assets if a.ok]

    @property
    def failed_assets(self) -> List[ImageAsset]:
        return [a for a in self.assets if not a.ok]

    @property
    def generated_images(self) -> int:
        try:
            return int(self.usage.get("generated_images", len(self.ok_assets)))
        except (TypeError, ValueError):
            return len(self.ok_assets)

    def first_ok(self) -> ImageAsset:
        for asset in self.assets:
            if asset.ok:
                return asset
        raise MiniMaxError(
            "本次请求没有成功生成的图片: "
            + "; ".join(f"[{a.error_code}] {a.error_message}" for a in self.assets)
        )


@dataclass
class ImageStreamEvent:
    """SSE 事件（`image_generation.*` / `image_edit.*` / `error`）"""

    type: str = ""
    created: int = 0
    model: str = ""
    image_index: Optional[int] = None
    url: str = ""
    size: str = ""
    output_format: str = ""
    revised_prompt: str = ""
    code: str = ""
    message: str = ""
    usage: Dict[str, Any] = field(default_factory=dict)
    error: Dict[str, Any] = field(default_factory=dict)
    request_id: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any) -> "ImageStreamEvent":
        raw = raw if isinstance(raw, dict) else {}
        index = raw.get("image_index")
        return cls(
            type=str(raw.get("type", "") or ""),
            created=int(raw.get("created", 0) or 0),
            model=str(raw.get("model", "") or ""),
            image_index=int(index) if isinstance(index, int) else None,
            url=str(raw.get("url", "") or ""),
            size=str(raw.get("size", "") or ""),
            output_format=str(raw.get("output_format", "") or ""),
            revised_prompt=str(raw.get("revised_prompt", "") or ""),
            code=str(raw.get("code", "") or ""),
            message=str(raw.get("message", "") or ""),
            usage=raw.get("usage") if isinstance(raw.get("usage"), dict) else {},
            error=raw.get("error") if isinstance(raw.get("error"), dict) else {},
            request_id=str(raw.get("request_id", "") or ""),
            raw=raw,
        )

    @property
    def kind(self) -> str:
        """partial_succeeded | partial_failed | completed | error"""
        return self.type.split(".")[-1] if self.type else ""


@dataclass
class PromptEnhancement:
    """H3-Image-Context-IR 结果"""

    revised_prompt: str = ""
    aspect_ratio: str = ""
    usage: Dict[str, Any] = field(default_factory=dict)
    request_id: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any) -> "PromptEnhancement":
        raw = raw if isinstance(raw, dict) else {}
        return cls(
            revised_prompt=str(raw.get("revised_prompt", "") or ""),
            aspect_ratio=str(raw.get("aspect_ratio", "") or ""),
            usage=raw.get("usage") if isinstance(raw.get("usage"), dict) else {},
            request_id=str(raw.get("request_id", "") or ""),
            raw=raw,
        )


# ── 请求构造 ──────────────────────────────────────────────────
def _size_fields(
    *,
    size: Optional[str],
    aspect_ratio: Optional[str],
    area: Optional[str],
) -> Dict[str, Any]:
    """二选一：`size=宽x高` 时不带 aspect_ratio / area"""
    if size and str(size).strip().lower() not in ("", "auto"):
        return {"size": str(size).strip()}
    fields: Dict[str, Any] = {}
    if aspect_ratio and str(aspect_ratio).strip():
        fields["aspect_ratio"] = str(aspect_ratio).strip()
    if area and str(area).strip():
        fields["area"] = str(area).strip()
    return fields


def build_generation_payload(
    prompt: str,
    *,
    model: str = IMAGE_MODEL,
    n: int = 1,
    size: Optional[str] = None,
    aspect_ratio: Optional[str] = None,
    area: Optional[str] = None,
    output_format: str = "jpeg",
    response_format: str = "url",
    disable_prompt_enhanced: bool = False,
    stream: bool = False,
    output_compression: Optional[int] = None,
    aigc_watermark: bool = False,
) -> Dict[str, Any]:
    validate_image_request(
        prompt=prompt,
        model=model,
        n=n,
        size=size,
        aspect_ratio=aspect_ratio,
        area=area,
        output_format=output_format,
        response_format=response_format,
        disable_prompt_enhanced=disable_prompt_enhanced,
        stream=stream,
    )
    payload: Dict[str, Any] = {
        "model": model,
        "prompt": str(prompt).strip(),
        "n": int(n),
        "output_format": output_format,
        "response_format": response_format,
        "stream": bool(stream),
        "aigc_watermark": bool(aigc_watermark),
    }
    payload.update(_size_fields(size=size, aspect_ratio=aspect_ratio, area=area))
    if disable_prompt_enhanced:
        payload["disable_prompt_enhanced"] = True
    if output_compression is not None:
        if not 0 <= int(output_compression) <= 100:
            raise MiniMaxValidationError("output_compression 须在 0~100 之间")
        payload["output_compression"] = int(output_compression)
    return payload


def build_edit_payload(
    prompt: str,
    images: Sequence[Any],
    *,
    model: str = IMAGE_MODEL,
    n: int = 1,
    size: Optional[str] = None,
    aspect_ratio: Optional[str] = None,
    area: Optional[str] = None,
    output_format: str = "jpeg",
    response_format: str = "url",
    stream: bool = False,
    output_compression: Optional[int] = None,
    aigc_watermark: bool = False,
) -> Dict[str, Any]:
    items = mm_files.as_image_inputs(images)
    validate_image_request(
        prompt=prompt,
        model=model,
        n=n,
        size=size,
        aspect_ratio=aspect_ratio,
        area=area,
        output_format=output_format,
        response_format=response_format,
        disable_prompt_enhanced=False,  # 图片编辑始终开启 Prompt 增强
        stream=stream,
        reference_count=len(items),
    )
    payload: Dict[str, Any] = {
        "model": model,
        "prompt": str(prompt).strip(),
        "images": items,
        "n": int(n),
        "output_format": output_format,
        "response_format": response_format,
        "stream": bool(stream),
        "aigc_watermark": bool(aigc_watermark),
    }
    payload.update(_size_fields(size=size, aspect_ratio=aspect_ratio, area=area))
    if output_compression is not None:
        if not 0 <= int(output_compression) <= 100:
            raise MiniMaxValidationError("output_compression 须在 0~100 之间")
        payload["output_compression"] = int(output_compression)
    return payload


# ── 同步调用 ──────────────────────────────────────────────────
def text_to_image(transport: MiniMaxTransport, prompt: str, **kwargs: Any) -> ImageResult:
    """文生图（同步）。kwargs 见 build_generation_payload"""
    payload = build_generation_payload(prompt, **kwargs)
    body = transport.request_json(
        "POST",
        PATH_GENERATIONS,
        json_body=payload,
        timeout=transport.config.image_timeout,
    )
    return ImageResult.from_dict(body)


def edit_image(
    transport: MiniMaxTransport,
    prompt: str,
    images: Sequence[Any],
    **kwargs: Any,
) -> ImageResult:
    """图片编辑（同步）。`images` 为 1~16 张参考图（URL / mm_file:// / data URI）"""
    payload = build_edit_payload(prompt, images, **kwargs)
    body = transport.request_json(
        "POST",
        PATH_EDITS,
        json_body=payload,
        timeout=transport.config.image_timeout,
    )
    return ImageResult.from_dict(body)


def enhance_prompt(
    transport: MiniMaxTransport,
    prompt: str,
    *,
    images: Optional[Sequence[Any]] = None,
    size: Optional[str] = None,
    aspect_ratio: Optional[str] = None,
    area: Optional[str] = None,
    model: str = IMAGE_MODEL,
) -> PromptEnhancement:
    """单独获取增强后的 prompt（不生成图片）。

    仅支持 `MiniMax-H3-Image`；不传 images 时按文生图增强，传入则按图片编辑增强。
    """
    if model != IMAGE_MODEL:
        raise MiniMaxValidationError(
            f"H3-Image-Context-IR 仅支持 {IMAGE_MODEL}（Highspeed 不支持）"
        )
    text = str(prompt or "").strip()
    if not text:
        raise MiniMaxValidationError("prompt 不能为空")
    if len(text) > 32000:
        raise MiniMaxValidationError("prompt 超过 32000 字符")

    payload: Dict[str, Any] = {"model": model, "prompt": text}
    if images:
        payload["images"] = mm_files.as_image_inputs(images)
    payload.update(_size_fields(size=size, aspect_ratio=aspect_ratio, area=area))

    body = transport.request_json(
        "POST",
        PATH_CONTEXT_IR,
        json_body=payload,
        timeout=transport.config.image_timeout,
    )
    return PromptEnhancement.from_dict(body)


# ── 流式调用 ──────────────────────────────────────────────────
def stream_text_to_image(
    transport: MiniMaxTransport,
    prompt: str,
    **kwargs: Any,
) -> Iterator[ImageStreamEvent]:
    kwargs["stream"] = True
    kwargs.setdefault("response_format", "url")
    payload = build_generation_payload(prompt, **kwargs)
    for raw in transport.iter_sse(
        "POST", PATH_GENERATIONS, json_body=payload, timeout=transport.config.image_timeout
    ):
        yield ImageStreamEvent.from_dict(raw)


def stream_edit_image(
    transport: MiniMaxTransport,
    prompt: str,
    images: Sequence[Any],
    **kwargs: Any,
) -> Iterator[ImageStreamEvent]:
    kwargs["stream"] = True
    kwargs.setdefault("response_format", "url")
    payload = build_edit_payload(prompt, images, **kwargs)
    for raw in transport.iter_sse(
        "POST", PATH_EDITS, json_body=payload, timeout=transport.config.image_timeout
    ):
        yield ImageStreamEvent.from_dict(raw)


def collect_stream(events: Iterator[ImageStreamEvent]) -> ImageResult:
    """把 SSE 事件归并成与非流式一致的 ImageResult（按 image_index 对应张序）"""
    assets: Dict[int, ImageAsset] = {}
    usage: Dict[str, Any] = {}
    output_format = ""
    request_id = ""
    created = 0

    for event in events:
        kind = event.kind
        if kind == "partial_succeeded":
            index = event.image_index if event.image_index is not None else len(assets)
            assets[index] = ImageAsset(
                index=index,
                url=event.url,
                size=event.size,
                revised_prompt=event.revised_prompt,
            )
            output_format = event.output_format or output_format
        elif kind == "partial_failed":
            index = event.image_index if event.image_index is not None else len(assets)
            assets[index] = ImageAsset(
                index=index,
                error_code=event.code,
                error_message=event.message,
            )
        elif kind == "completed":
            usage = event.usage
            request_id = event.request_id or request_id
            created = event.created or created
        elif kind == "error":
            http_code = str((event.error or {}).get("http_code", "") or "")
            if http_code.isdigit():
                raise_for_error(
                    int(http_code),
                    {"error": event.error, "request_id": event.request_id},
                )
            raise MiniMaxError(
                f"流式生成失败: {(event.error or {}).get('message', 'unknown error')}"
            )

    ordered = [assets[i] for i in sorted(assets)]
    return ImageResult(
        created=created,
        assets=ordered,
        output_format=output_format,
        usage=usage,
        request_id=request_id,
    )


# ── 落盘 ─────────────────────────────────────────────────────
def save_assets(
    result: ImageResult,
    out_dir: Any,
    stem: str,
    transport: MiniMaxTransport,
) -> List[Path]:
    """把成功的图片下载/解码到本地，返回本地路径列表（失败项跳过）"""
    directory = Path(str(out_dir))
    directory.mkdir(parents=True, exist_ok=True)
    ext = _EXT_BY_FORMAT.get((result.output_format or "jpeg").lower(), ".jpg")

    saved: List[Path] = []
    for asset in result.ok_assets:
        dst = directory / f"{stem}_{asset.index}{ext}"
        if asset.url:
            transport.download(asset.url, dst)
        else:
            dst.write_bytes(base64.b64decode(asset.b64_json))
        saved.append(dst)
    return saved


def save_first(
    result: ImageResult,
    out_dir: Any,
    stem: str,
    transport: MiniMaxTransport,
) -> Path:
    """只保存第一张成功的图片（框架默认每项素材只要 1 张）"""
    paths = save_assets(result, out_dir, stem, transport)
    if not paths:
        raise MiniMaxError("没有可保存的图片（全部失败或未通过内容安全检查）")
    return paths[0]


__all__ = [
    "IMAGE_MODEL",
    "IMAGE_MODEL_HIGHSPEED",
    "ImageAsset",
    "ImageResult",
    "ImageStreamEvent",
    "PromptEnhancement",
    "build_generation_payload",
    "build_edit_payload",
    "text_to_image",
    "edit_image",
    "enhance_prompt",
    "stream_text_to_image",
    "stream_edit_image",
    "collect_stream",
    "save_assets",
    "save_first",
]
