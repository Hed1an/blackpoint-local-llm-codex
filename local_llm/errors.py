"""错误码与异常类型。

设计文档 interfaces.md §0.6 定义的错误码（本服务涉及部分）：
  ERR_LLM_CONNECTION / ERR_LLM_TIMEOUT / ERR_LLM_SCHEMA / ERR_LLM_CONTEXT_OVERRUN
  ERR_POLISH_INCOMPLETE（本服务以 200 + complete=false 优雅降级返回，见 service.py）

超出文档集合的扩展码（README 中有说明，编排层可按 retryable 与 http_status 处理）：
  ERR_LLM_UPSTREAM      上游返回 5xx（可重试）
  ERR_LLM_BAD_REQUEST   上游返回意料之外的 4xx（如模型不存在 / 凭证错误）
  ERR_BAD_REQUEST       发给本服务的请求本身不合法（缺字段 / 类型错）
  ERR_NOT_FOUND         HTTP 路由不存在
"""


class LLMError(Exception):
    """本地模型链路错误。所有错误都带 code / message / retryable / http_status。"""

    def __init__(self, code, message, retryable=False, http_status=500):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.http_status = http_status

    def to_dict(self, request_id):
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": self.retryable,
                "request_id": request_id,
            }
        }


# —— 便捷构造器 ---------------------------------------------------------------

def llm_connection(detail=""):
    msg = "连不上本地模型（Ollama 未启动 / 端口不通）"
    if detail:
        msg += f"：{detail}"
    return LLMError("ERR_LLM_CONNECTION", msg, retryable=True, http_status=502)


def llm_timeout(seconds):
    return LLMError(
        "ERR_LLM_TIMEOUT",
        f"本地模型响应超时（{seconds}s）",
        retryable=True,
        http_status=504,
    )


def llm_schema(detail="返回内容无法解析为约定 JSON"):
    return LLMError("ERR_LLM_SCHEMA", detail, retryable=False, http_status=422)


def llm_context_overrun(detail=""):
    msg = "输入超过模型上下文长度"
    if detail:
        msg += f"（{detail}）"
    return LLMError("ERR_LLM_CONTEXT_OVERRUN", msg, retryable=False, http_status=400)


def llm_upstream(status, detail=""):
    return LLMError(
        "ERR_LLM_UPSTREAM",
        f"上游模型服务返回 {status}：{detail or '服务端错误'}",
        retryable=True,
        http_status=502,
    )


def llm_bad_request(status, detail=""):
    return LLMError(
        "ERR_LLM_BAD_REQUEST",
        f"上游模型服务返回 {status}：{detail or '客户端错误'}",
        retryable=False,
        http_status=400,
    )


def bad_request(detail):
    return LLMError("ERR_BAD_REQUEST", detail, retryable=False, http_status=400)


def not_found(path):
    return LLMError("ERR_NOT_FOUND", f"未知路由：{path}", retryable=False, http_status=404)
