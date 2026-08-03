"""后端注册表与解析。"""

from __future__ import annotations

from ..config import CodexBridgeConfig
from ..errors import CodexAuthError, CodexBridgeError
from .base import Backend
from .chatgpt_codex import ChatgptCodexBackend
from .codex_cli import CodexCliBackend
from .mock_backend import MockBackend
from .openai_chat import OpenAIChatBackend

_REGISTRY: dict[str, type[Backend]] = {
    "codex_cli": CodexCliBackend,
    "openai_chat": OpenAIChatBackend,
    "chatgpt_codex": ChatgptCodexBackend,
    "mock": MockBackend,
}

VALID_BACKENDS = tuple(_REGISTRY)


def build_backend(name: str, config: CodexBridgeConfig) -> Backend:
    if name not in _REGISTRY:
        raise CodexBridgeError(f"未知后端: {name!r} (可选: {', '.join(VALID_BACKENDS)})")
    return _REGISTRY[name](config)


def resolve_backend_name(
    backend: str | None,
    config: CodexBridgeConfig,
) -> str:
    """确定实际使用的后端名。

    规则:
      - CODE_X_MODE=mock 或 backend=='mock' → mock (强制, 无需凭证)
      - backend 参数/env 显式指定 → 严格使用 (不做自动切换)
      - backend 未指定或 == 'auto' → 按 auto_chain 顺序选第一个可用后端
        (实测环境: codex_cli 已装 → chatgpt_codex (OAuth) → openai_chat (需 API key))
    """
    # mock 模式强制
    if config.mode == "mock" or backend == "mock":
        return "mock"

    chosen = backend or config.backend or "auto"
    if chosen != "auto":
        if chosen not in _REGISTRY:
            raise CodexBridgeError(f"未知后端: {chosen!r}")
        return chosen

    # auto 链路: 可用性探测
    from ..credentials import credential_available

    for name in config.auto_chain:
        if name in _REGISTRY and credential_available(name, config):
            return name
    raise CodexAuthError(
        "没有任何可用后端: codex CLI 未装且无 OAuth/API key。"
        "请运行 `npm install -g @openai/codex` + `codex login`, "
        "或设置 OPENAI_API_KEY, 或使用 backend=mock。"
    )
