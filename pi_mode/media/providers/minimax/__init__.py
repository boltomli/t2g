#!/usr/bin/env python3
"""
MiniMax 开放平台 provider（MiniMax-H3-Image / MiniMax-H3）

文档：
    https://platform.minimax.cn/docs/guides/image-generation
    https://platform.minimax.cn/docs/guides/video-generation

本包只做请求构造、参数预检、响应解析与产物落盘；**不做自动重试**
（图片接口不幂等，重试会重复生成并计费）。
"""

from pi_mode.media.providers.minimax.config import MiniMaxConfig
from pi_mode.media.providers.minimax.errors import (
    MiniMaxAPIError,
    MiniMaxAuthError,
    MiniMaxBadRequestError,
    MiniMaxConfigError,
    MiniMaxContentSafetyError,
    MiniMaxError,
    MiniMaxInsufficientBalanceError,
    MiniMaxRateLimitError,
    MiniMaxServerError,
    MiniMaxTaskFailed,
    MiniMaxValidationError,
)
from pi_mode.media.providers.minimax.transport import MiniMaxTransport

__all__ = [
    "MiniMaxConfig",
    "MiniMaxTransport",
    "MiniMaxError",
    "MiniMaxConfigError",
    "MiniMaxValidationError",
    "MiniMaxAPIError",
    "MiniMaxAuthError",
    "MiniMaxBadRequestError",
    "MiniMaxInsufficientBalanceError",
    "MiniMaxContentSafetyError",
    "MiniMaxRateLimitError",
    "MiniMaxServerError",
    "MiniMaxTaskFailed",
]
