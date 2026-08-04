"""chatgpt_codex 后端 — 直连 ChatGPT/Codex 后端 API (routing.md §5 入口 3)。

使用 ~/.codex/auth.json 的 OAuth access_token 直接调用
POST https://chatgpt.com/backend-api/codex/responses (SSE 流式)。

实测 (2026-08-03, gpt-5.5 + ChatGPT 账号):
    body = {"model": "gpt-5.5",
            "input": [{"type":"message","role":"user",
                       "content":[{"type":"input_text","text": prompt}]}],
            "store": false, "stream": true}
    SSE 事件: response.created / response.output_item.added /
              response.output_text.delta / response.output_text.done /
              response.completed (含 usage) / response.failed

401 时自动用 refresh_token 刷新一次并重试 (凭证轮换写回 auth.json)。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Iterator

from ..credentials import ensure_oauth_token, refresh_access_token
from ..errors import (
    CodexAuthError,
    CodexTimeoutError,
    CodexUpstreamError,
    map_http_error,
)
from .base import Backend, BackendResult


def iter_sse_events(lines: Iterator[str]) -> Iterator[dict]:
    """解析 SSE 流: 以 'data: ' 开头的行, 逐行产出 JSON 事件。

    兼容 urllib 返回的 bytes 行 (真实响应按行迭代得到 bytes)。
    """
    for line in lines:
        if isinstance(line, (bytes, bytearray)):
            line = line.decode("utf-8", "replace")
        line = (line or "").strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            yield json.loads(payload)
        except json.JSONDecodeError:
            continue


def parse_codex_sse(events: Iterator[dict]) -> dict:
    """聚合 SSE 事件 → {text, usage, failed}。

    - output_text 按 item_id 去重: delta 累积, done 事件以权威全文覆盖。
    - 多个 output_text item 按首次出现顺序拼接。
    """
    item_order: list[str] = []
    texts: dict[str, str] = {}
    usage: dict | None = None
    failed: str | None = None
    completed = False

    for ev in events:
        t = ev.get("type")
        if t == "response.output_text.delta":
            iid = ev.get("item_id")
            if iid:
                if iid not in texts:
                    item_order.append(iid)
                    texts[iid] = ""
                texts[iid] += ev.get("delta") or ""
        elif t == "response.output_text.done":
            iid = ev.get("item_id")
            if iid:
                if iid not in texts:
                    item_order.append(iid)
                texts[iid] = ev.get("text") or ""
        elif t == "response.completed":
            completed = True
            resp = ev.get("response") or ev
            usage = resp.get("usage") if isinstance(resp, dict) else None
        elif t == "response.failed":
            err = ev.get("error") or ev
            failed = str(err.get("message") or err)[:400]
        elif t == "error":
            failed = str(ev.get("message") or ev)[:400]

    text = "\n\n".join(texts[i] for i in item_order if texts.get(i)).strip()
    return {"text": text, "usage": usage, "failed": failed, "completed": completed}


class ChatgptCodexBackend(Backend):
    name = "chatgpt_codex"

    def check_ready(self) -> None:
        ensure_oauth_token(self.config)  # 抛 ERR_CODEX_AUTH

    def generate(self, prompt: str, context: dict | None, options: dict) -> BackendResult:
        opts = self._merge_options(options)
        model = opts.get("model") or self.config.chatgpt_codex_model

        last_err: CodexAuthError | None = None
        for attempt in range(2):  # 第一次 + 401 刷新后重试一次
            try:
                return self._call_once(prompt, model, opts)
            except CodexAuthError as e:
                last_err = e
                # 仅 401/凭证类错误刷新一次后重试
                if attempt == 0 and _auth_retryable(e):
                    refresh_access_token(self.config)
                    continue
                raise

        raise last_err  # pragma: no cover

    def _call_once(self, prompt: str, model: str, opts: dict) -> BackendResult:
        token = ensure_oauth_token(self.config)
        body = {
            "model": model,
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": prompt}],
                }
            ],
            "store": False,
            "stream": True,
        }
        req = urllib.request.Request(
            self.config.codex_responses_url, data=json.dumps(body).encode("utf-8"), method="POST"
        )
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {token}")

        try:
            with urllib.request.urlopen(req, timeout=int(opts["timeout_s"])) as resp:
                events = iter_sse_events(resp)  # resp 可迭代行
                result = parse_codex_sse(events)
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                parsed = json.loads(e.read().decode("utf-8"))
                detail = parsed.get("detail") or parsed.get("error", {}).get("message", "") or ""
            except Exception:
                detail = ""
            if e.code == 401:
                raise CodexAuthError(
                    f"OAuth token 失效 (HTTP 401): {detail}".strip(), request_id=None
                ) from e
            raise map_http_error(
                e.code, detail=detail or None,
                hint="chatgpt.com 后端 API (OAuth); 若为 400 请检查 CHATGPT_CODEX_MODEL",
            ) from e
        except urllib.error.URLError as e:
            raise CodexUpstreamError(f"无法连接 ChatGPT 后端: {e.reason}", retryable=True) from e
        except TimeoutError:
            raise CodexTimeoutError(f"ChatGPT 后端超时 ({opts['timeout_s']}s)", retryable=True) from None

        if result["failed"]:
            raise CodexUpstreamError(f"ChatGPT 后端生成失败: {result['failed']}", retryable=True)
        text = result["text"]
        if not text:
            raise CodexUpstreamError("ChatGPT 后端返回空文本", retryable=True)

        usage = result.get("usage") or {}
        input_tokens = usage.get("input_tokens")
        output_tokens = usage.get("output_tokens")

        return BackendResult(
            raw_response=text,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated=input_tokens is None or output_tokens is None,
            finish_reason=None,
            stop_reason="completed" if result["completed"] else None,
            extra={},
        )


def _auth_retryable(e: CodexAuthError) -> bool:
    """仅 401 (token 失效) 允许刷新后重试; 403/无凭证等不重试。"""
    return "401" in str(e)
