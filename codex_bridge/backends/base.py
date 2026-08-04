"""后端基类与统一结果结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from ..errors import CodexBridgeError


@dataclass
class BackendResult:
    """后端返回的统一结果 (generate_code 内部使用)。"""

    raw_response: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated: bool = False          # True = token 为估算值 (CLI 无 usage 时)
    finish_reason: str | None = None  # openai_chat 的 choices[0].finish_reason
    stop_reason: str | None = None    # codex CLI 的 turn 状态
    extra: dict = field(default_factory=dict)  # 排障附加信息 (不计入响应)


class Backend:
    """后端抽象基类。generate() 抛 CodexBridgeError 表示失败。"""

    name: str = "base"

    def __init__(self, config):
        self.config = config

    def generate(self, prompt: str, context: dict | None, options: dict) -> BackendResult:
        raise NotImplementedError

    def check_ready(self) -> None:
        """调用前快速自检 (凭证/二进制存在性); 失败抛对应 CodexBridgeError。"""

    # ── 工具 ──────────────────────────────────────────────
    def _merge_options(self, options: dict | None) -> dict:
        options = dict(options or {})
        options.setdefault("max_tokens", self.config.max_tokens)
        options.setdefault("timeout_s", self.config.timeout_s)
        options.setdefault("sandbox", self.config.sandbox)
        options.setdefault("model", getattr(self.config, "model", None))
        options.setdefault("reasoning_effort", getattr(self.config, "reasoning_effort", None))
        return options


def estimate_tokens(text: str) -> int:
    """无 usage 时的粗估: 中英混合 ~1.3 字符/token。"""
    if not text:
        return 0
    return max(1, int(len(text) / 1.3))
