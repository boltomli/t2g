#!/usr/bin/env python3
"""
媒体骨架 - external 后端：委托给"外部已自行实现"的能力（存在即复用）

探测 pi_mode.assets / pi_mode.audio 是否存在并暴露约定的函数；
不存在就明确报错，绝不静默产生空文件。
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any, Dict, List, Optional

from pi_mode.media import compat
from pi_mode.media.backends.base import BackendNotAvailable

# 外部实现若提供这些入口即可被复用（全部可选）
IMAGE_ENTRYPOINTS = ("generate_image", "generate_images", "make_image")
VIDEO_ENTRYPOINTS = ("image_to_video", "submit_video_generation", "generate_video")
MUSIC_ENTRYPOINTS = ("generate_music", "batch_text_to_music", "make_music")


class ExternalBackend:
    name = "external"

    def __init__(self) -> None:
        self._assets = self._try_import("pi_mode.assets")
        self._audio = self._try_import("pi_mode.audio")
        if self._assets is None and self._audio is None:
            raise BackendNotAvailable(
                "未探测到外部实现（pi_mode.assets / pi_mode.audio 均不存在）；"
                "请改用 --backend dryrun，或先提供外部模块"
            )

    @staticmethod
    def _try_import(name: str):
        if not compat.module_available(name):
            return None
        try:
            return importlib.import_module(name)
        except Exception:
            return None

    @staticmethod
    def _resolve(module, names) -> Optional[object]:
        if module is None:
            return None
        for n in names:
            fn = getattr(module, n, None)
            if callable(fn):
                return fn
        return None

    def _require(self, module, names, what: str):
        fn = self._resolve(module, names)
        if fn is None:
            raise BackendNotAvailable(f"外部实现未提供 {what} 入口（尝试过: {', '.join(names)}）")
        return fn

    # ── 图片 ──
    def generate_image(
        self,
        prompt: str,
        *,
        aspect_ratio: str,
        area: str,
        references: Optional[List[str]] = None,
    ) -> Path:
        fn = self._require(self._assets, IMAGE_ENTRYPOINTS, "生图")
        return Path(fn(prompt, aspect_ratio=aspect_ratio, area=area, references=references or []))

    def remove_background(self, src: Path) -> Path:
        fn = self._resolve(self._assets, ("remove_background", "remove_image_background"))
        if fn is None:
            raise BackendNotAvailable("外部实现未提供抠图入口")
        return Path(fn(src))

    def upscale(self, src: Path) -> Path:
        fn = self._resolve(self._assets, ("upscale", "enhance_image"))
        if fn is None:
            raise BackendNotAvailable("外部实现未提供超分入口")
        return Path(fn(src))

    # ── 视频 ──
    def image_to_video(
        self,
        first_frame: Path,
        prompt: str,
        *,
        model: str,
        duration: int,
        resolution: str,
    ) -> str:
        fn = self._require(self._assets, VIDEO_ENTRYPOINTS, "图生视频")
        return str(
            fn(first_frame, prompt, model=model, duration=duration, resolution=resolution)
        )

    def query_video(self, task_id: str, model: str) -> Dict[str, Any]:
        fn = self._resolve(self._assets, ("query_video", "query_video_generation"))
        if fn is None:
            raise BackendNotAvailable("外部实现未提供视频查询入口")
        result = fn(task_id, model=model)
        return result if isinstance(result, dict) else {"status": str(result)}

    # ── 音乐 ──
    # 注意：executor.run() 会先把音乐任务路由到本地 mrt-toolkit（pi_mode.media.music），
    # 正常流程不会走到这里；保留仅为直接调用后端时的显式报错。
    def generate_music(self, prompt: str, *, instrumental: bool = True) -> Path:
        fn = self._require(self._audio, MUSIC_ENTRYPOINTS, "音乐生成")
        return Path(fn(prompt, instrumental=instrumental))

    # ── 验收辅助 ──
    def describe_image(self, src: Path, question: str) -> str:
        fn = self._resolve(self._assets, ("describe_image", "describe_images"))
        if fn is None:
            raise BackendNotAvailable("外部实现未提供图片问答入口")
        return str(fn(src, question))
