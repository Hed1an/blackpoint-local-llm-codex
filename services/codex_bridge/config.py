"""配置解析 — 全部通过环境变量, 缺省有默认值 (routing.md §3 / config.example.env)。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"  # 本地 Ollama (实测 2026-08-03)

BACKENDS = ("codex_cli", "openai_chat", "chatgpt_codex", "mock")


@dataclass
class CodexBridgeConfig:
    """codex_bridge 运行配置。"""

    # 后端选择: codex_cli | openai_chat | chatgpt_codex | mock | auto(自动链路)
    backend: str = "auto"
    # live | mock — mock 强制返回示例代码, 不需要任何凭证
    mode: str = "live"
    max_tokens: int = 8192
    timeout_s: int = 300
    # retry_once | none — 截断后的处理策略 (§3.4)
    truncated_policy: str = "retry_once"
    # codex_cli 沙箱: workspace-write(推荐) | danger-full-access | read-only
    sandbox: str = "workspace-write"
    # 429/5xx 重试次数 (§0.5: 1 次), 截断重试同样计入
    max_retries: int = 1
    retry_delay_s: float = 5.0
    # 超时是否重试 (§0.5 重试条件默认不含超时; 可开)
    retry_on_timeout: bool = False
    model: str | None = "gpt-5.5"
    reasoning_effort: str | None = "medium"

    # ── 凭证 / 端点 ─────────────────────────────────────────
    openai_api_base: str = "https://api.openai.com/v1"
    openai_chat_model: str = "gpt-4o"          # openai_chat 后端默认模型 (有 API key 时)
    codex_responses_url: str = "https://chatgpt.com/backend-api/codex/responses"
    chatgpt_codex_model: str = "gpt-5.5"       # ChatGPT 账号可用模型 (实测 2026-08-03)
    codex_auth_path: str = "~/.codex/auth.json"  # Codex CLI 凭证文件
    refresh_token_url: str = "https://auth.openai.com/oauth/token"
    oauth_client_id: str = "app_EMoamEEZ73f0CkXaXp7hrann"  # codex CLI OAuth client id
    codex_bin: str = "codex"                   # codex CLI 可执行名

    # ── 日志 / 记账 ─────────────────────────────────────────
    log_dir: str = "~/.hermes/logs/codegen"    # JSONL 记账目录 (interfaces.md §6)
    token_accounting: bool = True
    debug_log: bool = False                    # true 时 JSONL 记录 prompt (含代码, 慎开)

    # 显式指定为 auto 链路时, 尝试的后端顺序
    auto_chain: tuple = ("codex_cli", "chatgpt_codex", "openai_chat")

    @classmethod
    def from_env(cls, env: dict | None = None) -> "CodexBridgeConfig":
        env = os.environ if env is None else env

        def _get(name: str, default: str) -> str:
            return env.get(name, default)

        def _bool(name: str, default: bool) -> bool:
            v = env.get(name)
            if v is None:
                return default
            return v.strip().lower() in ("1", "true", "yes", "on")

        def _int(name: str, default: int) -> int:
            v = env.get(name)
            if v is None:
                return default
            try:
                return int(v)
            except ValueError:
                return default

        def _float(name: str, default: float) -> float:
            v = env.get(name)
            if v is None:
                return default
            try:
                return float(v)
            except ValueError:
                return default

        chain = tuple(
            x.strip()
            for x in _get("CODE_X_AUTO_CHAIN", "codex_cli,chatgpt_codex,openai_chat").split(",")
            if x.strip()
        )
        return cls(
            backend=_get("CODE_X_BACKEND", "auto"),
            mode=_get("CODE_X_MODE", "live"),
            max_tokens=_int("CODE_X_MAX_TOKENS", 8192),
            timeout_s=_int("CODE_X_TIMEOUT_S", 300),
            truncated_policy=_get("CODE_X_TRUNCATED_POLICY", "retry_once"),
            sandbox=_get("CODE_X_SANDBOX", "workspace-write"),
            max_retries=_int("CODE_X_MAX_RETRIES", 1),
            retry_delay_s=_float("CODE_X_RETRY_DELAY_S", 5.0),
            retry_on_timeout=_bool("CODE_X_RETRY_ON_TIMEOUT", False),
            model=_get("CODE_X_MODEL", "gpt-5.5") or None,
            reasoning_effort=_get("CODE_X_REASONING_EFFORT", "medium") or None,
            openai_api_base=_get("OPENAI_API_BASE", "https://api.openai.com/v1"),
            openai_chat_model=_get("OPENAI_CHAT_MODEL", _get("CODE_X_MODEL", "gpt-5.5")),
            codex_responses_url=_get(
                "CHATGPT_CODEX_RESPONSES_URL", "https://chatgpt.com/backend-api/codex/responses"
            ),
            chatgpt_codex_model=_get("CHATGPT_CODEX_MODEL", _get("CODE_X_MODEL", "gpt-5.5")),
            codex_auth_path=_get("CODEX_AUTH_PATH", "~/.codex/auth.json"),
            refresh_token_url=_get(
                "CODEX_REFRESH_TOKEN_URL_OVERRIDE", "https://auth.openai.com/oauth/token"
            ),
            oauth_client_id=_get("CODEX_OAUTH_CLIENT_ID", "app_EMoamEEZ73f0CkXaXp7hrann"),
            codex_bin=_get("CODEX_BIN", "codex"),
            log_dir=_get("ORCH_LOG_DIR", "~/.hermes/logs/codegen"),
            token_accounting=_bool("CODEGEN_TOKEN_ACCOUNTING", True),
            debug_log=_bool("CODEGEN_DEBUG_LOG", False),
            auto_chain=chain,
        )

    # ── 便捷访问 ────────────────────────────────────────────
    @property
    def auth_file(self) -> Path:
        return Path(self.codex_auth_path).expanduser()

    @property
    def log_dir_path(self) -> Path:
        return Path(self.log_dir).expanduser()


def load_config() -> CodexBridgeConfig:
    """读取 ~/.hermes/codegen.env (若存在), 再叠加进程 env 覆盖。"""
    env = dict(os.environ)
    dotenv = Path("~/.hermes/codegen.env").expanduser()
    if dotenv.exists():
        for line in dotenv.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            # 去行尾注释（# 前至少留一个空格，避免切掉值里的 #）— 与 local_llm/orchestrator 一致
            if " #" in line:
                line = line.split(" #", 1)[0].strip()
            if "=" not in line:
                continue
            k, _, v = line.partition("=")
            env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return CodexBridgeConfig.from_env(env)
