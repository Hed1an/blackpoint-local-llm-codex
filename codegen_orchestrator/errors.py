"""统一错误模型 — 编排器自身错误（interfaces.md §0.4 / §0.6 的 fallback 部分）。

上游（local_llm / codex_bridge）错误原样冒泡：orchestrator 捕获后决定重试或回退，
不吞错。本模块只定义编排器自身的错误：兜底失败 / 凭证缺失 / 参数错误。
"""

from __future__ import annotations

ERROR_CODES = {
    "ERR_FALLBACK_FAILED": ("DeepSeek 兜底也失败（上游故障/超时/网络）", False, 502),
    "ERR_FALLBACK_CREDENTIALS": ("DeepSeek API key 未配置（需 DEEPSEEK_API_KEY 环境变量）", False, 401),
    "ERR_ORCHESTRATOR_DISABLED": ("编排器已关闭（CODEGEN_ORCHESTRATOR_ENABLED=false）", False, 400),
    "ERR_BAD_REQUEST": ("请求参数错误", False, 400),
    "ERR_POLISH_DEGRADED": ("润色不完整，已按 show_raw 策略降级展示原始代码", False, 200),
}


class OrchestratorError(Exception):
    """编排器统一错误基类。"""

    code: str = "ERR_BAD_REQUEST"

    def __init__(self, message: str | None = None, *, code: str | None = None,
                 request_id: str | None = None, cause: Exception | None = None):
        default_msg, _, _ = ERROR_CODES.get(self.code, ("未知错误", False, 500))
        self.message = message or default_msg
        if code:
            self.code = code
        self.request_id = request_id
        self.cause = cause
        super().__init__(self.message)

    def to_dict(self) -> dict:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": False,
                "request_id": self.request_id,
            }
        }

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


class FallbackFailedError(OrchestratorError):
    code = "ERR_FALLBACK_FAILED"


class FallbackCredentialsError(OrchestratorError):
    code = "ERR_FALLBACK_CREDENTIALS"


class OrchestratorDisabledError(OrchestratorError):
    code = "ERR_ORCHESTRATOR_DISABLED"


def bad_request(message: str) -> OrchestratorError:
    return OrchestratorError(message, code="ERR_BAD_REQUEST")
