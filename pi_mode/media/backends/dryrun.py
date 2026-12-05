#!/usr/bin/env python3
"""媒体骨架 - dry-run 后端（默认）：只打印将要发起的调用与参数，不产生任何费用"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional


class DryRunBackend:
    name = "dryrun"

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    def _record(self, op: str, **payload: Any) -> None:
        entry = {"op": op, **payload}
        self.calls.append(entry)
        print(f"  [dryrun] {op}: {payload}")

    def generate_image(
        self,
        prompt: str,
        *,
        aspect_ratio: str,
        area: str,
        references: Optional[List[str]] = None,
    ) -> Path:
        self._record(
            "generate_image",
            aspect_ratio=aspect_ratio,
            area=area,
            references=references or [],
            prompt=prompt[:80],
        )
        raise NotImplementedError("dryrun 不产生文件")

    def remove_background(self, src: Path) -> Path:
        self._record("remove_background", src=str(src))
        raise NotImplementedError("dryrun 不产生文件")

    def upscale(self, src: Path) -> Path:
        self._record("upscale", src=str(src))
        raise NotImplementedError("dryrun 不产生文件")

    def image_to_video(
        self,
        first_frame: Path,
        prompt: str,
        *,
        model: str,
        duration: int,
        resolution: str,
    ) -> str:
        self._record(
            "image_to_video",
            first_frame=str(first_frame),
            model=model,
            duration=duration,
            resolution=resolution,
            prompt=prompt[:80],
        )
        raise NotImplementedError("dryrun 不产生任务")

    def query_video(self, task_id: str, model: str) -> Dict[str, Any]:
        self._record("query_video", task_id=task_id, model=model)
        return {"status": "dryrun"}

    def generate_music(self, prompt: str, *, instrumental: bool = True) -> Path:
        self._record("generate_music", instrumental=instrumental, prompt=prompt[:80])
        raise NotImplementedError("dryrun 不产生文件")

    def describe_image(self, src: Path, question: str) -> str:
        self._record("describe_image", src=str(src), question=question[:60])
        return "(dryrun)"
