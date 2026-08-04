"""fallback_to_deepseek — 整链兜底（interfaces.md §5）。

任一阶段失败/超时 → 用 DeepSeek v4 flash 直接处理**原始请求**（不是改写后的 prompt），
保证用户在任何故障下都能拿到可用回复；同时记录失败原因与 token 消耗。

凭证解析顺序（运行时）：
  1. 环境变量 DEEPSEEK_API_KEY（Hermes 正常运行环境即此来源，hermes auth 已注册）
  2. ~/.hermes/codegen.env 的 FALLBACK_DEEPSEEK_API_KEY / DEEPSEEK_API_KEY
  3. Hermes auth.json credential_pool.deepseek 的 secret（若未来版本落盘）
  4. FALLBACK_PROVIDER=mock → 离线测试用固定回复，不调用真实 API

失败：抛 FallbackFailedError（ERR_FALLBACK_FAILED）或
      FallbackCredentialsError（ERR_FALLBACK_CREDENTIALS，凭证缺失时给出明确指引）。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid

from .config import Config
from .errors import FallbackCredentialsError, FallbackFailedError

_MOCK_REPLY = (
    "（mock 兜底回复）这是 DeepSeek 兜底的固定测试回复：链路故障已触发回退，"
    "但由于 FALLBACK_PROVIDER=mock，未调用真实 DeepSeek API。"
)


class _ReasoningBudgetExhausted(Exception):
    """内部信号：deepseek-v4-flash 推理预算耗尽（content 空、finish_reason=length）。"""


def resolve_deepseek_api_key(cfg: Config | None = None) -> str | None:
    """按凭证解析顺序查找 DeepSeek API key；找不到返回 None（不抛错）。"""
    cfg = cfg or Config()
    candidates = [
        os.environ.get("DEEPSEEK_API_KEY"),
        cfg.raw.get("FALLBACK_DEEPSEEK_API_KEY"),
        cfg.raw.get("DEEPSEEK_API_KEY"),
    ]
    for c in candidates:
        if isinstance(c, str) and c.strip() and not c.strip().startswith("${"):
            return c.strip()
    # 3. Hermes auth.json credential_pool（deepseek 条目若带 secret）
    try:
        data = json.loads(cfg.auth_json.read_text(encoding="utf-8"))
        pool = (data.get("credential_pool") or {}).get("deepseek") or []
        for entry in pool:
            if entry.get("secret"):
                return str(entry["secret"])
            if entry.get("api_key"):
                return str(entry["api_key"])
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    return None


def fallback_to_deepseek(
    original_request: str,
    reason: dict | None = None,
    options: dict | None = None,
    cfg: Config | None = None,
) -> dict:
    """interfaces.md §5：整链兜底。

    reason: {"stage", "error_code", "message", "attempts"} — 触发回退的阶段与原因
    options: {"max_tokens", "temperature", "model", "show_degrade_hint"}
    返回：
      {"message", "used_tokens": {"input","output"},
       "saved_tokens": {"estimated", "stages_completed"},
       "degrade_hint": str|None, "metadata": {...}}
    """
    if not isinstance(original_request, str) or not original_request.strip():
        raise FallbackFailedError("original_request 必填且不能为空字符串", code="ERR_BAD_REQUEST")
    cfg = cfg or Config()
    options = options or {}
    request_id = options.get("request_id") or uuid.uuid4().hex[:12]
    reason = reason or {}
    model = options.get("model") or cfg.fallback_model
    max_tokens = int(options.get("max_tokens") or cfg.fallback_max_tokens)
    temperature = float(options.get("temperature", cfg.fallback_temperature))
    timeout_s = float(options.get("timeout_s") or cfg.fallback_timeout_s)
    show_hint = bool(options.get("show_degrade_hint", cfg.show_degrade_hint))

    stages_completed = int(reason.get("stages_completed", 0) or 0)
    started = time.monotonic()

    if cfg.fallback_provider == "mock":
        used = {"input": 0, "output": 0}
        message = _MOCK_REPLY
        model = f"{model} (mock)"
    else:
        api_key = resolve_deepseek_api_key(cfg)
        if not api_key:
            raise FallbackCredentialsError(
                "DeepSeek API key 未配置：请在运行环境中设置 DEEPSEEK_API_KEY"
                "（或在 ~/.hermes/codegen.env 写 FALLBACK_DEEPSEEK_API_KEY=sk-...）。",
                request_id=request_id,
            )
        try:
            message, used = _call_deepseek(
                original_request, api_key, model, max_tokens, temperature, timeout_s, cfg
            )
        except _ReasoningBudgetExhausted as e:
            # deepseek-v4-flash 是推理模型：复杂请求可能把 max_tokens 全耗在
            # reasoning_content 上（finish_reason=length、content 为空）。
            # 放大预算重试一次；仍失败才上报（E2E 联调发现，t_c9b1c609）。
            if max_tokens >= 16384:
                raise FallbackFailedError(
                    f"DeepSeek 推理预算耗尽仍无正文（max_tokens={max_tokens}）：{e}",
                    request_id=request_id,
                )
            message, used = _call_deepseek(
                original_request, api_key, model,
                max(16384, max_tokens * 2), temperature, timeout_s, cfg,
            )
        except FallbackFailedError:
            raise
        except Exception as e:  # 最后一层：任何异常都归为兜底失败，绝不静默
            raise FallbackFailedError(
                f"DeepSeek 兜底调用异常：{e}", request_id=request_id, cause=e
            )

    latency_ms = int((time.monotonic() - started) * 1000)
    degrade_hint = None
    if show_hint and reason.get("error_code"):
        degrade_hint = (
            f"⚠️ 已自动降级到默认模型（{model}），原因：{reason.get('error_code')}"
        )

    metadata = {
        "request_id": request_id,
        "model": model,
        "backend": "deepseek" if cfg.fallback_provider != "mock" else "mock",
        "latency_ms": latency_ms,
        "input_tokens": used.get("input"),
        "output_tokens": used.get("output"),
        "attempts": 1,
        "fallback": True,
        "fallback_reason": reason,
    }

    return {
        "message": message,
        "used_tokens": used,
        "saved_tokens": {"estimated": 0, "stages_completed": stages_completed},
        "degrade_hint": degrade_hint,
        "metadata": metadata,
    }


def _call_deepseek(
    user_message: str,
    api_key: str,
    model: str,
    max_tokens: int,
    temperature: float,
    timeout_s: float,
    cfg: Config,
) -> tuple[str, dict]:
    """调用 DeepSeek OpenAI 兼容 chat/completions。返回 (回复文本, usage)。"""
    url = f"{cfg.fallback_base_url}/chat/completions"
    body = {
        "model": model,
        "messages": [{"role": "user", "content": user_message}],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as e:
        detail = _clean_error(e.read().decode("utf-8", errors="replace"))
        raise FallbackFailedError(f"DeepSeek 上游 HTTP {e.code}：{detail}")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FallbackFailedError(f"DeepSeek 上游不可达：{e}")
    if status != 200:
        raise FallbackFailedError(f"DeepSeek 上游返回 HTTP {status}")
    try:
        data = json.loads(raw)
        choice = data["choices"][0]
        message_obj = choice.get("message") or {}
        content = message_obj.get("content")
        finish_reason = choice.get("finish_reason")
        reasoning = message_obj.get("reasoning_content") or ""
        usage_raw = data.get("usage") or {}
        used = {
            "input": usage_raw.get("prompt_tokens"),
            "output": usage_raw.get("completion_tokens"),
        }
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
        raise FallbackFailedError(f"DeepSeek 响应解析失败：{e}")
    if not content:
        # 推理模型把预算全花在 reasoning_content 上 → content 空
        if finish_reason == "length" and reasoning:
            raise _ReasoningBudgetExhausted(
                f"finish_reason=length, reasoning_tokens={used.get('output')}"
            )
        raise FallbackFailedError("DeepSeek 返回空内容")
    return content, used


def _clean_error(raw: str) -> str:
    try:
        data = json.loads(raw)
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:300]
        if isinstance(err, str) and err:
            return err[:300]
    except (json.JSONDecodeError, AttributeError):
        pass
    return raw[:300]
