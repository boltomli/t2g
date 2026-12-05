#!/usr/bin/env python3
"""
媒体骨架 - openai 后端占位

接入第三方 API（OpenAI 兼容 /images/generations）属于 S2 阶段，
本期**不实现、不验收**。
"""

NOT_IMPLEMENTED_REASON = (
    "openai 后端需要接入第三方 API（/images/generations），本期不实现；"
    "请使用 --backend dryrun 验证管线"
)


class OpenAIBackend:  # pragma: no cover - 占位
    name = "openai"

    def __init__(self, *args, **kwargs) -> None:
        raise NotImplementedError(NOT_IMPLEMENTED_REASON)
