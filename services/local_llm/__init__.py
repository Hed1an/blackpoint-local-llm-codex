"""local_llm — 本地 Qwen3-VL 语言整理服务（HTTP + CLI）。

把本地 qwen3-vl（Ollama / vLLM / LM Studio 的 OpenAI 兼容 /v1/chat/completions）
封装为独立服务，供编排层调用。核心接口：
  - rewrite_prompt(user_message, context)  用户中文/混合请求 → 英文结构化 Codex 提示词
  - polish_response(code, user_message)    Codex 代码 → 带解释的中文回复（保留完整代码块）

对外形态：
  - 库：  from local_llm.service import rewrite_prompt, polish_response
  - HTTP：POST http://127.0.0.1:8321/rewrite_prompt | /polish_response
  - CLI： qwen-vl rewrite "..." / qwen-vl polish --code "..." "..."

接口契约遵循编排设计文档 interfaces.md（错误码 / 超时重试 / 元数据 / JSONL 记账）。
"""

__version__ = "0.1.0"
