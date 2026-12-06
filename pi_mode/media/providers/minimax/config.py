#!/usr/bin/env python3
"""
MiniMax provider - 配置

全部来自环境变量（由 pi_mode.shared.load_env 统一加载 .env）。
未配置 API Key 时不报错，只有真正发起请求时才要求。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Optional

from pi_mode.media.providers.minimax.errors import MiniMaxConfigError

DEFAULT_BASE_URL = "https://api.minimax.cn"

IMAGE_MODEL = "MiniMax-H3-Image"
IMAGE_MODEL_HIGHSPEED = "MiniMax-H3-Image-Highspeed"
VIDEO_MODEL = "MiniMax-H3"

# 服务端最长等待 600 秒，建议客户端超时不低于 600
DEFAULT_IMAGE_TIMEOUT = 660.0
DEFAULT_VIDEO_TIMEOUT = 120.0
DEFAULT_QUERY_TIMEOUT = 60.0
DEFAULT_DOWNLOAD_TIMEOUT = 600.0
DEFAULT_UPLOAD_TIMEOUT = 300.0


def _env_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = str(env.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


@dataclass(frozen=True)
class MiniMaxConfig:
    """一次会话内不变的连接配置"""

    api_key: str = ""
    base_url: str = DEFAULT_BASE_URL
    image_model: str = IMAGE_MODEL
    video_model: str = VIDEO_MODEL
    image_timeout: float = DEFAULT_IMAGE_TIMEOUT
    video_timeout: float = DEFAULT_VIDEO_TIMEOUT
    query_timeout: float = DEFAULT_QUERY_TIMEOUT
    download_timeout: float = DEFAULT_DOWNLOAD_TIMEOUT
    upload_timeout: float = DEFAULT_UPLOAD_TIMEOUT

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "MiniMaxConfig":
        env = env if env is not None else os.environ
        return cls(
            api_key=str(env.get("MINIMAX_API_KEY", "") or "").strip(),
            base_url=str(env.get("MINIMAX_BASE_URL", "") or DEFAULT_BASE_URL).strip().rstrip("/"),
            image_model=str(env.get("MINIMAX_IMAGE_MODEL", "") or IMAGE_MODEL).strip(),
            video_model=str(env.get("MINIMAX_VIDEO_MODEL", "") or VIDEO_MODEL).strip(),
            image_timeout=_env_float(env, "MINIMAX_IMAGE_TIMEOUT", DEFAULT_IMAGE_TIMEOUT),
            video_timeout=_env_float(env, "MINIMAX_VIDEO_TIMEOUT", DEFAULT_VIDEO_TIMEOUT),
            query_timeout=_env_float(env, "MINIMAX_QUERY_TIMEOUT", DEFAULT_QUERY_TIMEOUT),
            download_timeout=_env_float(env, "MINIMAX_DOWNLOAD_TIMEOUT", DEFAULT_DOWNLOAD_TIMEOUT),
            upload_timeout=_env_float(env, "MINIMAX_UPLOAD_TIMEOUT", DEFAULT_UPLOAD_TIMEOUT),
        )

    def require_key(self) -> str:
        if not self.api_key:
            raise MiniMaxConfigError(
                "未配置 MINIMAX_API_KEY；请在 .env 或环境变量中设置后再使用 --backend minimax"
            )
        return self.api_key
