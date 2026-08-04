"""统一错误模型 — interfaces.md §0.4/§0.6 的 generate_code 部分。

所有 CodexBridgeError 子类携带:
  code       错误码 (interfaces.md §0.6 表格 + 一个扩展码 ERR_CODEX_UPSTREAM)
  message    人类可读信息 (中文)
  retryable  是否可安全重试 (供 orchestrator 决策)
  request_id 贯穿整链的请求 ID
  status_hint 建议的 HTTP 状态码归类 (4xx 客户端 / 5xx 上游)
"""

from __future__ import annotations

# ── 错误码总表 (interfaces.md §0.6, generate 相关) ──────────────────────────
ERROR_CODES = {
    # codex 相关
    "ERR_CODEX_NOT_INSTALLED": ("codex CLI 不在 PATH 中", False, 500),
    "ERR_CODEX_AUTH": ("Codex/GPT 凭证缺失或无效 (401/403)", False, 401),
    "ERR_CODEX_NO_REPO": ("codex_cli 需要 git 仓库但未提供或不是仓库", False, 400),
    "ERR_CODEX_TIMEOUT": ("代码生成超时", True, 504),
    "ERR_CODEX_RATE_LIMIT": ("上游限流 (429)", True, 429),
    "ERR_CODEX_TRUNCATED": ("输出截断, 重试后仍截断", False, 500),
    # 扩展码 (不在设计文档 12 码表中, 文档化于 README):
    "ERR_CODEX_UPSTREAM": ("上游错误/网络错误 (5xx 或连接失败)", True, 502),
}

# 客户端错误 (不重试) vs 服务端错误 (可重试) — §0.4
CLIENT_ERROR_CODES = {
    "ERR_CODEX_NOT_INSTALLED",
    "ERR_CODEX_AUTH",
    "ERR_CODEX_NO_REPO",
}


def error_codes() -> list[str]:
    """导出全部错误码 (供 CLI/文档使用)."""
    return list(ERROR_CODES)


class CodexBridgeError(Exception):
    """codex_bridge 统一错误基类。"""

    code: str = "ERR_CODEX_UPSTREAM"

    def __init__(
        self,
        message: str | None = None,
        *,
        retryable: bool | None = None,
        request_id: str | None = None,
        cause: Exception | None = None,
    ):
        default_msg, default_retry, _ = ERROR_CODES.get(self.code, ("未知错误", False, 500))
        self.message = message or default_msg
        self.retryable = default_retry if retryable is None else retryable
        self.request_id = request_id
        self.cause = cause
        super().__init__(self.message)

    @property
    def status_hint(self) -> int:
        return ERROR_CODES.get(self.code, (None, None, 500))[2]

    def to_dict(self) -> dict:
        """§0.4 统一错误响应体。"""
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": self.retryable,
                "request_id": self.request_id,
            }
        }

    def __str__(self) -> str:  # pragma: no cover - trivial
        extra = f" (retryable={self.retryable})" if self.retryable else ""
        return f"[{self.code}] {self.message}{extra}"


class CodexNotInstalledError(CodexBridgeError):
    code = "ERR_CODEX_NOT_INSTALLED"


class CodexAuthError(CodexBridgeError):
    code = "ERR_CODEX_AUTH"


class CodexNoRepoError(CodexBridgeError):
    code = "ERR_CODEX_NO_REPO"


class CodexTimeoutError(CodexBridgeError):
    code = "ERR_CODEX_TIMEOUT"


class CodexRateLimitError(CodexBridgeError):
    code = "ERR_CODEX_RATE_LIMIT"


class CodexTruncatedError(CodexBridgeError):
    code = "ERR_CODEX_TRUNCATED"


class CodexUpstreamError(CodexBridgeError):
    code = "ERR_CODEX_UPSTREAM"


def map_http_error(
    status: int,
    *,
    request_id: str | None = None,
    detail: str | None = None,
    hint: str | None = None,
) -> CodexBridgeError:
    """按 HTTP 状态码归类上游错误 (§0.4: 4xx 客户端不重试, 5xx 可重试)。"""
    msg = detail or ""
    if hint:
        msg = f"{msg} {hint}".strip()
    if status in (401, 403):
        return CodexAuthError(msg or "上游返回 401/403, 凭证无效或已过期", request_id=request_id)
    if status == 429:
        return CodexRateLimitError(msg or "上游限流 (429)", request_id=request_id)
    if 500 <= status < 600:
        return CodexUpstreamError(
            msg or f"上游服务错误 (HTTP {status})", retryable=True, request_id=request_id
        )
    # 400 等客户端请求错误
    return CodexUpstreamError(
        msg or f"上游拒绝请求 (HTTP {status})", retryable=False, request_id=request_id
    )
