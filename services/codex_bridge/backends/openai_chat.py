"""openai_chat 后端 — OpenAI chat.completions HTTP (interfaces.md §3.3)。

凭证: 仅接受 env OPENAI_API_KEY (平台 API key)。
注意 (实测 2026-08-03): ~/.codex/auth.json 的 OAuth token 用于
api.openai.com 会被 403 (作用域仅限 chatgpt.com 后端 API) —
无 API key 时请用 chatgpt_codex / codex_cli 后端。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from ..credentials import resolve_credentials
from ..errors import (
    CodexAuthError,
    CodexTimeoutError,
    map_http_error,
)
from .base import Backend, BackendResult


class OpenAIChatBackend(Backend):
    name = "openai_chat"

    def check_ready(self) -> None:
        cred = resolve_credentials(self.config)
        if cred["kind"] != "api_key":
            raise CodexAuthError(
                "openai_chat 后端需要 OPENAI_API_KEY (平台 API key); "
                "检测到的是 OAuth token, 它只能访问 chatgpt.com 后端 API — "
                "请改用 backend=chatgpt_codex (走现有 OAuth) 或 codex_cli。"
            )

    def generate(self, prompt: str, context: dict | None, options: dict) -> BackendResult:
        opts = self._merge_options(options)
        cred = resolve_credentials(self.config)
        if cred["kind"] != "api_key":
            self.check_ready()  # 抛带提示的 ERR_CODEX_AUTH

        model = opts.get("model") or self.config.openai_chat_model
        body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": int(opts["max_tokens"]),
        }
        if opts.get("temperature") is not None:
            body["temperature"] = opts["temperature"]

        url = f"{self.config.openai_api_base.rstrip('/')}/chat/completions"
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {cred['token']}")

        try:
            with urllib.request.urlopen(req, timeout=int(opts["timeout_s"])) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
            except Exception:
                pass
            raise map_http_error(
                e.code, detail=detail or None, request_id=None,
                hint="OAuth token 无法访问 api.openai.com, 需平台 API key",
            ) from e
        except urllib.error.URLError as e:
            raise CodexTimeoutError(f"无法连接 OpenAI API: {e.reason}", retryable=True) from e
        except TimeoutError:
            raise CodexTimeoutError(f"OpenAI API 超时 ({opts['timeout_s']}s)", retryable=True) from None

        try:
            choice = data["choices"][0]
            content = (choice.get("message") or {}).get("content") or ""
            finish = choice.get("finish_reason")
            usage = data.get("usage") or {}
        except (KeyError, IndexError, TypeError) as e:
            raise CodexAuthError(f"OpenAI API 返回异常结构: {str(data)[:200]}") from e

        return BackendResult(
            raw_response=content.strip(),
            model=data.get("model") or model,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            estimated=False,
            finish_reason=finish,
            extra={},
        )
