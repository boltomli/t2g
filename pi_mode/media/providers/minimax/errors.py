#!/usr/bin/env python3
"""
MiniMax provider - 错误类型

HTTP 状态码语义（OpenAI 风格错误体 `{type, error:{type,message,http_code}, request_id}`）：
    400 参数错误 / 401 鉴权失败 / 402 余额不足 / 422 内容安全
    429 限流 / 500 服务端错误 / 529 过载
"""

from __future__ import annotations

from typing import Any, Optional


class MiniMaxError(RuntimeError):
    """provider 内所有异常的基类"""


class MiniMaxConfigError(MiniMaxError):
    """缺依赖 / 缺 API Key / 配置不合法"""


class MiniMaxValidationError(MiniMaxError):
    """本地预检不通过（对应服务端会返回的 400），发起请求前抛出，不产生费用"""


class MiniMaxAPIError(MiniMaxError):
    """服务端返回的错误响应"""

    def __init__(
        self,
        *,
        status_code: int,
        message: str = "",
        error_type: str = "",
        request_id: str = "",
        body: Any = None,
    ) -> None:
        self.status_code = int(status_code)
        self.error_type = str(error_type or "")
        self.message = str(message or "")
        self.request_id = str(request_id or "")
        self.body = body
        detail = f"HTTP {self.status_code}"
        if self.error_type:
            detail += f" {self.error_type}"
        if self.message:
            detail += f": {self.message}"
        if self.request_id:
            detail += f" (request_id={self.request_id})"
        super().__init__(detail)


class MiniMaxBadRequestError(MiniMaxAPIError):
    """400 参数错误"""


class MiniMaxAuthError(MiniMaxAPIError):
    """401 鉴权失败"""


class MiniMaxInsufficientBalanceError(MiniMaxAPIError):
    """402 余额或额度不足"""


class MiniMaxContentSafetyError(MiniMaxAPIError):
    """422 输入敏感 / 全部产物未通过内容安全检查"""


class MiniMaxRateLimitError(MiniMaxAPIError):
    """429 触发限流"""


class MiniMaxServerError(MiniMaxAPIError):
    """5xx 服务端错误 / 过载"""


class MiniMaxTaskFailed(MiniMaxError):
    """异步任务终态为 failed / cancelled"""

    def __init__(self, *, task_id: str, status: str, code: str = "", message: str = "") -> None:
        self.task_id = str(task_id or "")
        self.status = str(status or "")
        self.code = str(code or "")
        self.message = str(message or "")
        super().__init__(
            f"任务 {self.task_id} 终态 {self.status}"
            + (f" [{self.code}]" if self.code else "")
            + (f": {self.message}" if self.message else "")
        )


_STATUS_MAP = {
    400: MiniMaxBadRequestError,
    401: MiniMaxAuthError,
    402: MiniMaxInsufficientBalanceError,
    422: MiniMaxContentSafetyError,
    429: MiniMaxRateLimitError,
}


def error_class_for(status_code: int):
    cls = _STATUS_MAP.get(int(status_code))
    if cls is not None:
        return cls
    return MiniMaxServerError if int(status_code) >= 500 else MiniMaxAPIError


def raise_for_error(
    status_code: int,
    body: Any = None,
    *,
    fallback_text: str = "",
) -> None:
    """把错误响应体翻译成异常并抛出"""
    error_type = ""
    message = ""
    request_id = ""

    if isinstance(body, dict):
        request_id = str(body.get("request_id", "") or "")
        err = body.get("error")
        if isinstance(err, dict):
            error_type = str(err.get("type", "") or "")
            message = str(err.get("message", "") or "")
        elif isinstance(err, str):
            message = err
        if not message:
            message = str(body.get("message", "") or "")

    if not message:
        message = (fallback_text or "")[:500] or f"HTTP {status_code}"

    raise error_class_for(status_code)(
        status_code=status_code,
        message=message,
        error_type=error_type,
        request_id=request_id,
        body=body,
    )


def api_error_from_base_resp(base_resp: Optional[dict]) -> Optional[MiniMaxAPIError]:
    """文件上传等接口用 `base_resp.status_code` 表示业务错误（非 0 即失败）"""
    if not isinstance(base_resp, dict):
        return None
    code = base_resp.get("status_code")
    if code in (None, 0, "0"):
        return None
    return MiniMaxAPIError(
        status_code=400,
        error_type="base_resp",
        message=f"{base_resp.get('status_msg', 'unknown')} ({code})",
        body=base_resp,
    )
