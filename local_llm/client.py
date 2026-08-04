"""OpenAI 兼容 chat/completions 客户端（纯标准库，零依赖）。

只调一次上游；重试 / 退避 / 错误映射由上层 service.py 负责。
关键约定（interfaces.md §2.3）：
  - qwen3-vl 是推理模型：只取 choices[0].message.content，忽略 reasoning 字段；
  - max_tokens 按「推理 + 正文」预算，正文预算建议 512~1024；
  - 若 finish_reason == "length" 且 content 为空/不可用，上层应放大 max_tokens 重试。
"""

import http.client
import json
import socket
import urllib.error
import urllib.request

from .errors import (
    llm_bad_request,
    llm_connection,
    llm_context_overrun,
    llm_timeout,
    llm_upstream,
)

_CONTEXT_HINTS = ("context", "maximum context", "too large", "exceeds", "窗口", "上下文")


def chat_completion(
    messages,
    *,
    base_url,
    model,
    api_key,
    max_tokens,
    temperature,
    timeout_s,
    think=None,
    keep_alive=None,
    api_style="openai",
):
    """调用一次上游 chat/completions。

    api_style:
      - "openai"（默认）：OpenAI 兼容 /v1/chat/completions（vLLM / LM Studio / Ollama）
      - "ollama_chat"：Ollama 原生 /api/chat。qwen3-vl 走 /v1 时 `think` 参数会被忽略、
        永远输出长 reasoning（实测 3~4k 字符）；原生端点可传 think:false 直接关闭思考，
        改写类任务快 2~3 倍（实测 33s / reasoning=0）。

    返回：{"content", "finish_reason", "model", "usage", "http_status"}
      usage: {"input": int|None, "output": int|None}
    失败：抛 LLMError（错误码见 errors.py）。
    """
    if api_style == "ollama_chat":
        url = _ollama_chat_url(base_url)
        body = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {"num_predict": max_tokens, "temperature": temperature},
        }
        if think is not None:
            body["think"] = think
        if keep_alive is not None:
            body["keep_alive"] = keep_alive
    else:
        url = f"{base_url}/chat/completions"
        body = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if think is not None:
            body["think"] = think

    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8", errors="replace")
    except socket.timeout:
        raise llm_timeout(timeout_s)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        status = e.code
        detail = _clean_upstream_error(raw)
        if status >= 500:
            raise llm_upstream(status, detail)
        if status == 400 and _looks_like_context_error(detail):
            raise llm_context_overrun(detail)
        raise llm_bad_request(status, detail)
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", None)
        raise llm_connection(str(reason) if reason else e)
    except http.client.HTTPException as e:
        # BadStatusLine / 空响应等连接级协议错误 → 按连接失败处理（可重试）
        raise llm_connection(f"上游连接异常：{e}")
    except (ConnectionError, OSError) as e:
        raise llm_connection(str(e))

    if not status:
        raise llm_connection("上游返回空响应（无状态行）")

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise llm_upstream(status, f"上游返回非 JSON：{raw[:200]}")

    if api_style == "ollama_chat":
        return _parse_ollama_chat(data, model)
    return _parse_openai_chat(data, model, status)


def _parse_openai_chat(data, model, status):
    try:
        choice = data["choices"][0]
        message = choice.get("message") or {}
        content = message.get("content") or ""
        finish_reason = choice.get("finish_reason")
        up_model = data.get("model") or model
        usage_raw = data.get("usage") or {}
        usage = {
            "input": usage_raw.get("prompt_tokens"),
            "output": usage_raw.get("completion_tokens"),
        }
    except (KeyError, IndexError, TypeError):
        raise llm_upstream(status, f"上游响应缺少 choices 字段：{raw_display(data)}")
    return {
        "content": content,
        "finish_reason": finish_reason,
        "model": up_model,
        "usage": usage,
        "http_status": status,
    }


def _parse_ollama_chat(data, model):
    try:
        message = data.get("message") or {}
        content = message.get("content") or ""
        done_reason = data.get("done_reason")
        finish_reason = "stop" if done_reason == "stop" else (done_reason or "stop")
        up_model = data.get("model") or model
        usage = {
            "input": data.get("prompt_eval_count"),
            "output": data.get("eval_count"),
        }
    except (AttributeError, TypeError):
        raise llm_upstream(200, f"Ollama 响应缺少 message 字段：{raw_display(data)}")
    return {
        "content": content,
        "finish_reason": finish_reason,
        "model": up_model,
        "usage": usage,
        "http_status": 200,
    }


def _ollama_chat_url(base_url):
    url = base_url.rstrip("/")
    if url.endswith("/v1"):
        url = url[: -len("/v1")]
    return url + "/api/chat"


def raw_display(data):
    s = json.dumps(data, ensure_ascii=False)
    return s[:200]


def _clean_upstream_error(raw):
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return raw[:300]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return err["message"]
        if isinstance(err, str) and err:
            return err
        return raw[:300]
    return raw[:300]


def _looks_like_context_error(detail):
    d = detail.lower()
    return any(h in d for h in _CONTEXT_HINTS)
