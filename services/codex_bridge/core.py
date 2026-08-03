"""generate_code 核心 — interfaces.md §3。

流程:
  1. 解析后端 (mock 强制 / 显式 / auto 链路)
  2. 调用后端 (429/5xx 按 §0.5 重试 1 次, 退避 5s)
  3. 截断检测 (§3.4); policy=retry_once 时以 max_tokens×1.5 重试一次
  4. 提取 code + language (§3.2)
  5. JSONL 记账 (§6, 默认不记代码内容)

返回:
  {code, language, raw_response, truncated,
   metadata: {request_id, backend, model, latency_ms,
              input_tokens, output_tokens, estimated, attempts}}
失败: 抛 CodexBridgeError 子类 (orchestrator 捕获后走 fallback_to_deepseek)。
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Optional

from .backends import build_backend, resolve_backend_name
from .config import CodexBridgeConfig, load_config
from .errors import CodexBridgeError, CodexRateLimitError, CodexTimeoutError, CodexUpstreamError
from .extract import extract_code
from .logging_utils import log_generate_event
from .truncation import detect_truncated


def generate_code(
    prompt: str,
    context: dict | None = None,
    backend: str | None = None,
    options: dict | None = None,
    request_id: str | None = None,
    config: CodexBridgeConfig | None = None,
) -> dict:
    """把提示词发送给 Codex/GPT, 取回代码。见模块 docstring 与 interfaces.md §3。

    context:  {"cwd", "repo", "files", "language_hint"}
    options:  {"max_tokens", "timeout_s", "sandbox", "git_dir", "model", "temperature"}
    """
    cfg = config or load_config()
    rid = request_id or uuid.uuid4().hex[:12]
    opts = dict(options or {})
    opts.setdefault("max_tokens", cfg.max_tokens)
    opts.setdefault("timeout_s", cfg.timeout_s)

    backend_name = resolve_backend_name(backend, cfg)
    inst = build_backend(backend_name, cfg)

    start = time.monotonic()
    attempts = 0
    truncated = False
    last_result = None
    last_err: CodexBridgeError | None = None

    # §0.5: 重试 1 次 (429/5xx), 退避 5s; 截断重试走 max_tokens×1.5
    for attempt in range(cfg.max_retries + 1):
        attempts = attempt + 1
        attempt_opts = dict(opts)
        if attempt > 0 and truncated:  # 截断重试: 放大预算
            attempt_opts["max_tokens"] = int(opts["max_tokens"] * 1.5)
        try:
            result = inst.generate(prompt, context, attempt_opts)
            last_result = result
            truncated = detect_truncated(
                result.raw_response,
                code=extract_code(result.raw_response, _hint(context))[0],
                max_tokens=attempt_opts.get("max_tokens"),
                finish_reason=result.finish_reason,
                stop_reason=result.stop_reason,
            )
            if not truncated:
                break
            # 截断: 重试一次 (policy=retry_once), 仍截断则以 truncated=true 继续 (§3.4)
            if cfg.truncated_policy != "retry_once" or attempt >= cfg.max_retries:
                break
            if attempt < cfg.max_retries:
                _backoff(cfg, attempt)
                continue
        except CodexBridgeError as e:
            last_err = e
            if not _should_retry(e, cfg) or attempt >= cfg.max_retries:
                raise _with_request_id(e, rid)
            _backoff(cfg, attempt)

    assert last_result is not None  # 循环必然产生结果或已抛出

    latency_ms = int((time.monotonic() - start) * 1000)
    code, language = extract_code(last_result.raw_response, _hint(context))

    # 空 code: 视为不可用输出 — 若未截断则按上游错误处理
    if not code.strip() and not truncated:
        raise _with_request_id(
            CodexUpstreamError(
                "后端返回了文本但未提取到任何代码 (raw_response 无代码围栏)",
                retryable=False,
            ),
            rid,
        )

    metadata = {
        "request_id": rid,
        "backend": backend_name,
        "model": last_result.model,
        "latency_ms": latency_ms,
        "input_tokens": last_result.input_tokens,
        "output_tokens": last_result.output_tokens,
        "estimated": bool(last_result.estimated),
        "attempts": attempts,
    }
    log_generate_event(
        cfg,
        event={
            "request_id": rid,
            "backend": backend_name,
            "model": last_result.model,
            "latency_ms": latency_ms,
            "input_tokens": last_result.input_tokens,
            "output_tokens": last_result.output_tokens,
            "estimated": last_result.estimated,
            "truncated": truncated,
            "attempts": attempts,
            "status": "ok",
            "prompt": prompt if cfg.debug_log else None,
        },
    )

    return {
        "code": code,
        "language": language,
        "raw_response": last_result.raw_response,
        "truncated": truncated,
        "metadata": metadata,
    }


def _hint(context: dict | None) -> str | None:
    if not context:
        return None
    return context.get("language_hint")


def _should_retry(e: CodexBridgeError, cfg: CodexBridgeConfig) -> bool:
    if e.retryable:
        return True
    if isinstance(e, CodexTimeoutError) and cfg.retry_on_timeout:
        return True
    return False


def _backoff(cfg: CodexBridgeConfig, attempt: int) -> None:
    delay = cfg.retry_delay_s
    if delay > 0:
        time.sleep(delay)


def _with_request_id(e: CodexBridgeError, rid: str) -> CodexBridgeError:
    e.request_id = e.request_id or rid
    return e
