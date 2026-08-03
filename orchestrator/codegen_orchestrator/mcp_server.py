"""最小 MCP stdio 服务器 — 把 codegen_orchestrator 暴露为 Hermes 工具。

协议：MCP stdio transport = 换行分隔的 JSON-RPC 2.0（无 Content-Length 帧）。
纯标准库实现（Hermes venv 的 mcp SDK 在本机不可用，故不依赖）。

接入（hermes mcp add）：
  hermes mcp add codegen --command python --args "<本文件绝对路径>"
  # 或 --command codegen-mcp（若安装了 console script）

暴露工具（新会话生效，命名 mcp_codegen_<tool>）：
  codegen_handle(user_message, context?, backend?, force_coding?)  完整链路 + 自动兜底
  codegen_classify(message)                                         关键字分类
  codegen_stats(since_days?)                                        记账汇总
  codegen_health()                                                  链路健康检查

注意：stdout 只允许 JSON-RPC 帧；任何调试输出会破坏协议（用 stderr）。
"""

from __future__ import annotations

import json
import os
import sys
import traceback

# ── 路径准备：本包 + 上游包 ────────────────────────────────────────
_HERE = os.path.dirname(os.path.abspath(__file__))
_ORCH_DIR = os.path.dirname(_HERE)
for _p in (_ORCH_DIR,):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from codegen_orchestrator.config import Config, load_config  # noqa: E402
from codegen_orchestrator.errors import OrchestratorError  # noqa: E402

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "codegen-orchestrator", "version": "0.1.0"}

TOOLS = [
    {
        "name": "codegen_handle",
        "description": (
            "处理一条编程请求：本地 qwen3-vl 改写 → Codex/GPT 生成代码 → qwen3-vl 润色成中文回复。"
            "任一环节失败自动回退 DeepSeek。返回 {handled, reply, route, fallback, saved_tokens_est, degrade_hint, error}；"
            "handled=false 表示非编程类请求，应用默认模型回答。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "user_message": {"type": "string", "description": "用户原始请求"},
                "context": {"type": "object", "description": "可选 {cwd, repo, files, recent_files}"},
                "backend": {"type": "string", "description": "codex 后端覆盖：codex_cli|openai_chat|chatgpt_codex|mock"},
                "force_coding": {"type": "boolean", "description": "跳过分类，强制走编程链路"},
            },
            "required": ["user_message"],
        },
    },
    {
        "name": "codegen_classify",
        "description": "判断一条请求是否为编程类（关键字规则，0 token）。返回 {coding, matched_rule}。",
        "inputSchema": {
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
        },
    },
    {
        "name": "codegen_stats",
        "description": "codegen 记账汇总：请求数 / 走链比例 / fallback 比例 / 平均延迟 / 为 DeepSeek 节约的 token 估算。",
        "inputSchema": {
            "type": "object",
            "properties": {"since_days": {"type": "integer", "description": "只看最近 N 天（缺省全部）"}},
        },
    },
    {
        "name": "codegen_health",
        "description": "链路健康检查：总开关 / 路由模式 / qwen3-vl 可用性 / codex 后端 / DeepSeek 凭证是否配置。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _make_cfg():
    return Config(load_config())


def _handle(args: dict) -> dict:
    from codegen_orchestrator.orchestrator import handle_request

    msg = args.get("user_message")
    if not isinstance(msg, str) or not msg.strip():
        raise ValueError("user_message 必填且不能为空")
    return handle_request(
        msg,
        context=args.get("context") or {},
        options={
            "backend": args.get("backend"),
            "force_coding": bool(args.get("force_coding")),
        },
        cfg=_make_cfg(),
    )


def _classify(args: dict) -> dict:
    from codegen_orchestrator.classifier import is_coding_request

    message = args.get("message")
    if not isinstance(message, str) or not message.strip():
        raise ValueError("message 必填且不能为空")
    cfg = _make_cfg()
    coding, matched = is_coding_request(message, cfg.extra_keywords)
    return {"coding": coding, "matched_rule": matched}


def _stats(args: dict) -> dict:
    from codegen_orchestrator.accounting import summarize_accounting

    return summarize_accounting(_make_cfg(), since_days=args.get("since_days"))


def _health(_args: dict) -> dict:
    from codegen_orchestrator.deepseek import resolve_deepseek_api_key

    cfg = _make_cfg()
    llm = {"available": False}
    try:
        from codegen_orchestrator.orchestrator import _import_local_llm

        _import_local_llm(cfg)
        llm = {"available": True, "model": cfg.local_llm_model}
    except OrchestratorError as e:
        llm = {"available": False, "error": e.message}
    return {
        "orchestrator_enabled": cfg.enabled,
        "route_mode": cfg.route_mode,
        "fallback_provider": cfg.fallback_provider,
        "fallback_model": cfg.fallback_model,
        "deepseek_configured": resolve_deepseek_api_key(cfg) is not None,
        "local_llm": llm,
        "codex_backend": cfg.raw.get("CODE_X_BACKEND", "auto"),
    }


_HANDLERS = {
    "codegen_handle": _handle,
    "codegen_classify": _classify,
    "codegen_stats": _stats,
    "codegen_health": _health,
}


def _text_content(text: str) -> list:
    return [{"type": "text", "text": text}]


def _dispatch(req: dict) -> dict | None:
    """处理一条请求/通知。返回需要发送的响应（通知返回 None）。"""
    method = req.get("method")
    rid = req.get("id")
    params = req.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0", "id": rid,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name not in _HANDLERS:
            return _error(rid, -32602, f"未知工具: {name}")
        try:
            result = _HANDLERS[name](args)
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": _text_content(json.dumps(result, ensure_ascii=False)), "isError": False}}
        except OrchestratorError as e:
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": _text_content(json.dumps({"error": {"code": e.code, "message": e.message}}, ensure_ascii=False)), "isError": True}}
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            return {"jsonrpc": "2.0", "id": rid, "result": {"content": _text_content(json.dumps({"error": {"code": "ERR_INTERNAL", "message": str(e)}}, ensure_ascii=False)), "isError": True}}
    if rid is not None:
        return _error(rid, -32601, f"未知方法: {method}")
    return None


def _error(rid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def main() -> int:
    stdin = sys.stdin.buffer
    stdout = sys.stdout
    for raw in stdin:
        if not raw.strip():
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError:
            continue  # 忽略坏帧（避免进程崩溃）
        resp = _dispatch(req)
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
