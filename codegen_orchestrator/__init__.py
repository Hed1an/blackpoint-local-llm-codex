"""codegen_orchestrator — Hermes 编程请求托管编排器（kanban t_f4740f9a）。

把两个上游服务串成完整托管链路：
  ① rewrite_prompt  (local_llm / 本地 qwen3-vl)  用户意图 → 结构化英文 Codex prompt
  ② generate_code   (codex_bridge / Codex·GPT)   prompt → 代码
  ③ polish_response (local_llm / 本地 qwen3-vl)  代码 → 带解释的中文回复（Hermes 直接展示）

任一环节失败/超时 → fallback_to_deepseek(原始请求)，DeepSeek v4 flash 兜底，
并记录本次节约的 DeepSeek token 估算。总开关 / 路由模式 / 降级策略全部可配
（routing.md §3，环境变量见 config.py / config.example.env）。

对外形态：
  - 库：   from codegen_orchestrator import handle_request
  - CLI：  codegen handle|classify|stats|fallback|health
  - MCP：  python -m codegen_orchestrator.mcp_server  （Hermes 经 hermes mcp add 接入）

错误码：OrchestratorError.code（ERR_FALLBACK_FAILED / ERR_FALLBACK_CREDENTIALS 等），
接口契约遵循设计文档 interfaces.md / routing.md。
"""

__version__ = "0.1.0"

from .orchestrator import handle_request
from .classifier import is_coding_request
from .deepseek import fallback_to_deepseek
from .errors import OrchestratorError

__all__ = [
    "handle_request",
    "is_coding_request",
    "fallback_to_deepseek",
    "OrchestratorError",
    "__version__",
]
