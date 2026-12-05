#!/usr/bin/env python3
"""
媒体骨架 - 后端接口（可插拔）

S0 只实现 dryrun；external 负责委托给"外部已自行实现"的能力；
mcode / openai 需要接入第三方 API，本期**只有占位**（不实现、不验收）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable


@runtime_checkable
class MediaBackend(Protocol):
    """后端协议：所有方法都应把产物落到本地并返回路径"""

    name: str

    def generate_image(
        self,
        prompt: str,
        *,
        aspect_ratio: str,
        area: str,
        references: Optional[List[str]] = None,
    ) -> Path: ...

    def remove_background(self, src: Path) -> Path: ...

    def upscale(self, src: Path) -> Path: ...

    def image_to_video(
        self,
        first_frame: Path,
        prompt: str,
        *,
        model: str,
        duration: int,
        resolution: str,
    ) -> str: ...

    def query_video(self, task_id: str, model: str) -> Dict[str, Any]: ...

    def generate_music(self, prompt: str, *, instrumental: bool = True) -> Path: ...

    def describe_image(self, src: Path, question: str) -> str: ...


class BackendNotAvailable(RuntimeError):
    """后端未实现 / 未配置 / 需要第三方 API"""


def get_backend(name: str) -> MediaBackend:
    """按名字取后端；未知或未实现时抛 BackendNotAvailable（绝不静默降级）"""
    key = (name or "dryrun").strip().lower()
    if key == "dryrun":
        from pi_mode.media.backends.dryrun import DryRunBackend

        return DryRunBackend()
    if key == "external":
        from pi_mode.media.backends.external import ExternalBackend

        return ExternalBackend()
    if key in ("mcode", "openai"):
        from pi_mode.media.backends import mcode, openai as openai_backend

        module = mcode if key == "mcode" else openai_backend
        raise BackendNotAvailable(getattr(module, "NOT_IMPLEMENTED_REASON", "未实现"))
    raise BackendNotAvailable(f"未知后端: {name}（可选: dryrun | external | mcode | openai）")


__all__ = ["MediaBackend", "BackendNotAvailable", "get_backend"]
