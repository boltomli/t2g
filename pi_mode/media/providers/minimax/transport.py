#!/usr/bin/env python3
"""
MiniMax provider - HTTP 传输层（薄封装）

- Bearer 鉴权、JSON 请求、错误体解析
- SSE 迭代（图片流式输出；忽略 `: keepalive` 注释行）
- 产物下载（先写 .part 再原子替换）

**不做自动重试**：图片接口不幂等，客户端超时或断开后服务端仍会完成生成并计费。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterator, Mapping, Optional

from pi_mode.media.providers.minimax.config import MiniMaxConfig
from pi_mode.media.providers.minimax.errors import (
    MiniMaxAPIError,
    MiniMaxConfigError,
    MiniMaxError,
    api_error_from_base_resp,
    raise_for_error,
)

try:  # 依赖已在 pyproject 中声明
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]


class MiniMaxTransport:
    """无状态（除 session 复用）HTTP 客户端"""

    def __init__(
        self,
        config: Optional[MiniMaxConfig] = None,
        session: Any = None,
    ) -> None:
        if requests is None:
            raise MiniMaxConfigError("缺少依赖 requests，请先安装项目依赖")
        self.config = config or MiniMaxConfig.from_env()
        self._session = session if session is not None else requests.Session()

    # ── 基础 ──────────────────────────────────────────────────
    def url(self, path: str) -> str:
        return f"{self.config.base_url.rstrip('/')}/{str(path).lstrip('/')}"

    def headers(self, *, json_body: bool = True) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.config.require_key()}",
            "Accept": "application/json",
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    @staticmethod
    def _json_or_none(resp: Any) -> Any:
        try:
            return resp.json()
        except Exception:  # noqa: BLE001 - 非 JSON 响应（网关错误页等）
            return None

    def _parse(self, resp: Any) -> Dict[str, Any]:
        body = self._json_or_none(resp)
        if int(resp.status_code) >= 400:
            raise_for_error(int(resp.status_code), body, fallback_text=getattr(resp, "text", ""))
        if not isinstance(body, dict):
            raise MiniMaxAPIError(
                status_code=int(resp.status_code),
                message="响应不是 JSON 对象",
                body=body,
            )
        base_error = api_error_from_base_resp(body.get("base_resp"))
        if base_error is not None:
            raise base_error
        return body

    # ── JSON 请求 ────────────────────────────────────────────
    def request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[Dict[str, Any]] = None,
        params: Optional[Mapping[str, Any]] = None,
        files: Any = None,
        data: Optional[Mapping[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """发起一次请求并返回 JSON 对象。

        `files` 非空时走 multipart/form-data（此时不设置 Content-Type，由 requests 生成 boundary）。
        """
        is_json = files is None
        try:
            resp = self._session.request(
                str(method).upper(),
                self.url(path),
                headers=self.headers(json_body=is_json),
                json=json_body if is_json else None,
                params=dict(params) if params else None,
                files=files,
                data=dict(data) if data else None,
                timeout=timeout or self.config.query_timeout,
            )
        except Exception as exc:  # noqa: BLE001 - 网络层异常统一包装
            raise MiniMaxError(f"请求 {method} {path} 失败: {exc}") from exc
        return self._parse(resp)

    # ── SSE ──────────────────────────────────────────────────
    def iter_sse(
        self,
        method: str,
        path: str,
        *,
        json_body: Dict[str, Any],
        timeout: Optional[float] = None,
    ) -> Iterator[Dict[str, Any]]:
        """逐个产出 SSE 事件的 `data` JSON。

        响应头返回前的错误仍以 HTTP 错误返回；之后一张都没成功时会有 `type=error` 事件。
        """
        try:
            resp = self._session.request(
                str(method).upper(),
                self.url(path),
                headers=self.headers(),
                json=json_body,
                stream=True,
                timeout=timeout or self.config.image_timeout,
            )
        except Exception as exc:  # noqa: BLE001
            raise MiniMaxError(f"请求 {method} {path} 失败: {exc}") from exc

        if int(resp.status_code) >= 400:
            body = self._json_or_none(resp)
            text = getattr(resp, "text", "")
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass
            raise_for_error(int(resp.status_code), body, fallback_text=text)

        with resp:
            for raw in resp.iter_lines(decode_unicode=True):
                if not raw:
                    continue
                line = str(raw).strip()
                if not line or line.startswith(":"):  # ": keepalive"
                    continue
                if not line.startswith("data:"):
                    continue
                payload = line[len("data:"):].strip()
                if not payload or payload == "[DONE]":
                    continue
                try:
                    event = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict):
                    yield event

    # ── 下载 ─────────────────────────────────────────────────
    def download(
        self,
        url: str,
        dst: Path,
        *,
        timeout: Optional[float] = None,
    ) -> Path:
        """下载产物到本地（图片链接 24 小时有效、视频链接有时效，需及时转存）"""
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        try:
            with self._session.get(
                url,
                stream=True,
                timeout=timeout or self.config.download_timeout,
            ) as resp:
                if int(resp.status_code) >= 400:
                    raise MiniMaxError(f"下载失败 HTTP {resp.status_code}: {url}")
                with open(tmp, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=1 << 20):
                        if chunk:
                            fh.write(chunk)
        except MiniMaxError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise MiniMaxError(f"下载失败 {url}: {exc}") from exc
        tmp.replace(dst)
        return dst
