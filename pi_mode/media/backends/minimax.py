#!/usr/bin/env python3
"""
媒体骨架 - minimax 后端（MiniMax 开放平台）

把 pi_mode.media.providers.minimax 适配到现有 MediaBackend 协议：
    generate_image   文生图 / 图片编辑（带参考图时）→ 下载到本地
    image_to_video   首帧（可选尾帧 / 参考素材）+ prompt → 提交任务，返回 task_id
    query_video      查询任务状态
    fetch_video      成功后下载成片

音乐**不走 MiniMax**（其文档只覆盖图像与视频）：仓库已有本地 mrt-toolkit 链路
（pi_mode/audio.py → audio/plan.json → python -m mrtlib.batch），执行层会自动把
音乐任务路由过去并给出生产命令，见 pi_mode/media/music.py。

抠图走 pi_mode.media.matting（本地 ffmpeg 色键）；超分与图片问答仍未实现。

安全：不做自动重试（图片接口不幂等，重试会重复生成并计费）。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from pi_mode.media.backends.base import BackendNotAvailable

MUSIC_NOT_SUPPORTED = (
    "音乐不走 MiniMax：仓库已有本地 mrt-toolkit 链路（pi_mode/audio.py → audio/plan.json → "
    "python -m mrtlib.batch）；执行层会自动路由音乐任务并给出生产命令，"
    "也可用 placeholder-audio 合成占位 BGM"
)
IMAGE_POST_NOT_IMPLEMENTED = (
    "MiniMax-H3-Image 不支持透明背景/局部编辑，抠图与超分请走 --backend external"
)
DESCRIBE_NOT_IMPLEMENTED = "minimax 后端本期不实现图片问答"


class MiniMaxBackend:
    name = "minimax"

    def __init__(
        self,
        *,
        config: Any = None,
        transport: Any = None,
        work_dir: Any = None,
    ) -> None:
        try:
            from pi_mode.media.providers.minimax.config import MiniMaxConfig
            from pi_mode.media.providers.minimax.transport import MiniMaxTransport
        except Exception as exc:  # noqa: BLE001 - 依赖缺失等
            raise BackendNotAvailable(f"minimax provider 不可用: {exc}") from exc

        self.config = config or MiniMaxConfig.from_env()
        if not self.config.api_key:
            raise BackendNotAvailable(
                "未配置 MINIMAX_API_KEY；请在 .env 或环境变量中设置后再用 --backend minimax"
            )
        try:
            self.transport = transport or MiniMaxTransport(self.config)
        except Exception as exc:  # noqa: BLE001
            raise BackendNotAvailable(f"minimax 传输层初始化失败: {exc}") from exc

        raw_dir = work_dir or os.getenv("MEDIA_WORK_DIR", "") or "_media_work"
        self.work_dir = Path(str(raw_dir))
        self.work_dir.mkdir(parents=True, exist_ok=True)

    # ── 图片 ──────────────────────────────────────────────────
    def generate_image(
        self,
        prompt: str,
        *,
        aspect_ratio: str = "auto",
        area: str = "2K",
        references: Optional[List[str]] = None,
        model: Optional[str] = None,
        n: int = 1,
        size: Optional[str] = None,
        output_format: str = "png",
        response_format: str = "url",
        disable_prompt_enhanced: bool = False,
        stem: Optional[str] = None,
        solid_background: bool = False,
        key_color: str = "auto",
        **_ignored: Any,
    ) -> Path:
        """生成一张图并下载到 work_dir，返回本地路径。

        - `size`（宽x高）与 `aspect_ratio` / `area` 二选一：给了 size 就不再传后两者
        - 带 `references` 时走图片编辑接口（始终开启 Prompt 增强）
        - `solid_background=True`（立绘）：H3-Image 不支持透明背景，所以改为在 prompt 末尾
          追加"均匀纯色色键背景"硬约束，并把实际色键写进旁注文件，供本地抠图兜底
        """
        from pi_mode.media.providers.minimax import files as mm_files
        from pi_mode.media.providers.minimax import images as mm_images

        model = model or self.config.image_model
        if size:
            aspect_ratio, area = None, None  # type: ignore[assignment]

        stem = stem or f"image_{int(time.time())}"
        resolved_key = ""
        if solid_background:
            from pi_mode.media import matting

            resolved_key = matting.pick_key_color(prompt, key_color)
            prompt = matting.with_solid_background(prompt, resolved_key)
        refs = [
            mm_files.resolve_reference(
                self.transport, ref, purpose=mm_files.PURPOSE_IMAGE
            )
            for ref in (references or [])
        ]

        if refs:
            result = mm_images.edit_image(
                self.transport,
                prompt,
                refs,
                model=model,
                n=n,
                size=size,
                aspect_ratio=aspect_ratio,
                area=area,
                output_format=output_format,
                response_format=response_format,
            )
        else:
            result = mm_images.text_to_image(
                self.transport,
                prompt,
                model=model,
                n=n,
                size=size,
                aspect_ratio=aspect_ratio,
                area=area,
                output_format=output_format,
                response_format=response_format,
                disable_prompt_enhanced=disable_prompt_enhanced,
            )

        dst = mm_images.save_first(result, self.work_dir, stem, self.transport)
        if solid_background:
            from pi_mode.media import matting

            matting.write_key_sidecar(dst, resolved_key, model=model, prompt=prompt)
        return dst

    def remove_background(self, src: Path) -> Path:
        raise BackendNotAvailable(IMAGE_POST_NOT_IMPLEMENTED)

    def upscale(self, src: Path) -> Path:
        raise BackendNotAvailable(IMAGE_POST_NOT_IMPLEMENTED)

    def describe_image(self, src: Path, question: str) -> str:
        raise BackendNotAvailable(DESCRIBE_NOT_IMPLEMENTED)

    # ── 视频 ──────────────────────────────────────────────────
    def image_to_video(
        self,
        first_frame: Path,
        prompt: str,
        *,
        model: Optional[str] = None,
        duration: Optional[int] = None,
        resolution: Optional[str] = None,
        ratio: Optional[str] = None,
        generate_audio: bool = False,
        last_frame: Optional[Path] = None,
        reference_images: Optional[List[str]] = None,
        reference_videos: Optional[List[str]] = None,
        reference_audios: Optional[List[str]] = None,
        prompt_expansion_mode: Optional[str] = None,
        **_ignored: Any,
    ) -> str:
        """提交视频生成任务，返回 task_id（**不等待**、不下载）。

        默认 `generate_audio=False`：运行时 BGM 独立，且既有转码会剥离音轨。
        """
        from pi_mode.media.providers.minimax import videos as mm_videos

        if duration is None or resolution is None:
            raise BackendNotAvailable("视频必须显式指定 duration 与 resolution")

        content = mm_videos.build_content(
            prompt,
            transport=self.transport,
            first_frame=first_frame,
            last_frame=last_frame,
            reference_images=reference_images,
            reference_videos=reference_videos,
            reference_audios=reference_audios,
        )
        return mm_videos.create_task(
            self.transport,
            content=content,
            resolution=resolution,
            duration=int(duration),
            model=model or self.config.video_model,
            ratio=ratio,
            generate_audio=generate_audio,
            prompt_expansion_mode=prompt_expansion_mode,
        )

    def query_video(self, task_id: str, model: Optional[str] = None) -> Dict[str, Any]:
        """查询任务状态（model 参数仅为兼容协议，H3 查询不需要）"""
        from pi_mode.media.providers.minimax import videos as mm_videos

        return mm_videos.query_task(self.transport, task_id).to_dict()

    def fetch_video(self, task_id: str, dst: Optional[Path] = None) -> Path:
        """查询并在成功后下载成片到 work_dir（默认 `video_<task_id>.mp4`）"""
        from pi_mode.media.providers.minimax import videos as mm_videos

        task = mm_videos.query_task(self.transport, task_id)
        target = Path(str(dst)) if dst else self.work_dir / f"video_{task.id or task_id}.mp4"
        return mm_videos.download_task_video(self.transport, task, target)

    def wait_video(
        self,
        task_id: str,
        *,
        interval: float = 10.0,
        timeout: float = 1800.0,
        on_update: Any = None,
    ) -> Dict[str, Any]:
        """轮询到终态（成功返回任务字典，失败/取消抛异常）"""
        from pi_mode.media.providers.minimax import videos as mm_videos

        task = mm_videos.wait_for_task(
            self.transport, task_id, interval=interval, timeout=timeout, on_update=on_update
        )
        return task.to_dict()

    def cancel_video(self, task_id: str) -> Dict[str, Any]:
        from pi_mode.media.providers.minimax import videos as mm_videos

        return mm_videos.cancel_or_delete(self.transport, task_id)

    def list_videos(self, **kwargs: Any):
        from pi_mode.media.providers.minimax import videos as mm_videos

        return mm_videos.list_tasks(self.transport, **kwargs)

    # ── Prompt 增强（可选辅助）────────────────────────────────
    def enhance_image_prompt(
        self,
        prompt: str,
        *,
        images: Optional[List[str]] = None,
        aspect_ratio: Optional[str] = None,
        area: Optional[str] = None,
        size: Optional[str] = None,
    ) -> str:
        """只取增强后的图片 prompt（不生成图片，不产生图片费用）"""
        from pi_mode.media.providers.minimax import images as mm_images

        result = mm_images.enhance_prompt(
            self.transport,
            prompt,
            images=images,
            size=size,
            aspect_ratio=aspect_ratio,
            area=area,
        )
        return result.revised_prompt

    # ── 音乐 ──────────────────────────────────────────────────
    def generate_music(self, prompt: str, *, instrumental: bool = True) -> Path:
        """音乐不经 MiniMax：执行层在到达这里之前就已路由到本地 mrt-toolkit"""
        raise BackendNotAvailable(MUSIC_NOT_SUPPORTED)


__all__ = ["MiniMaxBackend", "MUSIC_NOT_SUPPORTED"]
