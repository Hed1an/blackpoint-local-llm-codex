"""codex_bridge — Codex/GPT 代码生成通道 (kanban t_85c3cee2).

把 (qwen3-vl 改写后的) 提示词发送给 Codex/GPT 并取回代码。
支持四后端, 通过 env 或参数选择:
  codex_cli     子进程 codex exec (推荐, 需 npm install -g @openai/codex)
  openai_chat   OpenAI chat.completions HTTP (需 OPENAI_API_KEY)
  chatgpt_codex ChatGPT/Codex 后端 API (使用 ~/.codex/auth.json 的 OAuth, 无需 CLI)
  mock          内置示例代码, 离线验收/测试用

用法:
    from codex_bridge import generate_code
    result = generate_code("Write a python script ...", backend="mock")
    # -> {"code": ..., "language": ..., "raw_response": ..., "truncated": ...,
    #     "metadata": {request_id, backend, model, latency_ms, input/output_tokens, ...}}
"""

from .config import CodexBridgeConfig, load_config
from .core import generate_code
from .errors import (
    CodexAuthError,
    CodexBridgeError,
    CodexNoRepoError,
    CodexNotInstalledError,
    CodexRateLimitError,
    CodexTimeoutError,
    CodexTruncatedError,
    CodexUpstreamError,
    error_codes,
)

__version__ = "0.1.0"

__all__ = [
    "generate_code",
    "CodexBridgeError",
    "CodexNotInstalledError",
    "CodexAuthError",
    "CodexNoRepoError",
    "CodexTimeoutError",
    "CodexRateLimitError",
    "CodexTruncatedError",
    "CodexUpstreamError",
    "error_codes",
    "CodexBridgeConfig",
    "load_config",
    "__version__",
]
