#!/usr/bin/env python3
"""
媒体骨架 - mcode 后端占位

接入第三方 API（MCode connector：generate_image / submit_video_generation /
batch_text_to_music 等）属于 S2 阶段，本期**不实现、不验收**。
保留此文件只是为了让后端枚举与接口稳定，避免以后改 CLI。
"""

NOT_IMPLEMENTED_REASON = (
    "mcode 后端需要接入第三方 API（connector__matrix__*），本期不实现；"
    "请使用 --backend dryrun 验证管线，或由 Agent 技能发起生成后用 `register` 登记产物"
)


class McodeBackend:  # pragma: no cover - 占位
    name = "mcode"

    def __init__(self, *args, **kwargs) -> None:
        raise NotImplementedError(NOT_IMPLEMENTED_REASON)
