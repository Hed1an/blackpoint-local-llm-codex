"""codex-bridge CLI — interfaces.md §3.7 验收形态。

    codex-bridge generate "Write a python script..." [--backend mock] [--json]
    codex-bridge auth-status
    codex-bridge backends
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid

from . import __version__
from .config import load_config
from .core import generate_code
from .credentials import credential_available, load_codex_auth


def _print_json(obj: dict, compact: bool) -> None:
    if compact:
        print(json.dumps(obj, ensure_ascii=False))
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=2))


def _arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="codex-bridge", description="Codex/GPT 代码生成通道")
    p.add_argument("--version", action="version", version=f"codex-bridge {__version__}")
    sub = p.add_subparsers(dest="command")

    g = sub.add_parser("generate", help="发送提示词并取回代码")
    g.add_argument("prompt", help="(改写后的) 代码生成提示词")
    g.add_argument("--backend", choices=["codex_cli", "openai_chat", "chatgpt_codex", "mock", "auto"],
                   help="后端 (缺省读 CODE_X_BACKEND, 默认 auto 链路)")
    g.add_argument("--mode", choices=["live", "mock"], help="强制 mock 模式")
    g.add_argument("--context-dir", help="工作目录 (codex_cli 需 git 仓库)")
    g.add_argument("--repo", help="git 仓库路径 (codex_cli)")
    g.add_argument("--language-hint", help="语言提示, 如 python")
    g.add_argument("--max-tokens", type=int, help="输出预算 (默认 8192)")
    g.add_argument("--timeout", type=int, help="超时秒数 (默认 300)")
    g.add_argument("--sandbox", choices=["read-only", "workspace-write", "danger-full-access"],
                   help="codex_cli 沙箱 (默认 workspace-write)")
    g.add_argument("--model", help="模型覆盖 (如 gpt-5.5)")
    g.add_argument("--reasoning-effort", choices=["minimal", "low", "medium", "high"],
                   help="Codex 推理强度覆盖")
    g.add_argument("--request-id", help="自定义 request_id (默认随机)")
    g.add_argument("--json", action="store_true", help="单行紧凑 JSON 输出")

    s = sub.add_parser("auth-status", help="检查各后端凭证就绪状态")
    a = sub.add_parser("backends", help="列出后端与可用性")
    return p


def _cmd_generate(args) -> int:
    context = {}
    if args.context_dir:
        context["cwd"] = args.context_dir
    if args.repo:
        context["repo"] = args.repo
    if args.language_hint:
        context["language_hint"] = args.language_hint

    options = {}
    if args.max_tokens:
        options["max_tokens"] = args.max_tokens
    if args.timeout:
        options["timeout_s"] = args.timeout
    if args.sandbox:
        options["sandbox"] = args.sandbox
    if args.model:
        options["model"] = args.model
    if args.reasoning_effort:
        options["reasoning_effort"] = args.reasoning_effort

    cfg = load_config()
    if args.mode:
        cfg.mode = args.mode

    try:
        result = generate_code(
            args.prompt,
            context=context or None,
            backend=args.backend,
            options=options or None,
            request_id=args.request_id,
            config=cfg,
        )
    except Exception as e:  # CodexBridgeError 或意外异常 → §0.4 错误体
        if hasattr(e, "to_dict"):
            err = e.to_dict()
        else:
            err = {"error": {"code": "ERR_CODEX_UPSTREAM", "message": str(e),
                             "retryable": False, "request_id": args.request_id}}
        _print_json(err, args.json)
        return 1

    _print_json(result, args.json)
    return 0


def _cmd_auth_status(args) -> int:
    cfg = load_config()
    import shutil

    info = {"codex_cli": {}, "openai_chat": {}, "chatgpt_codex": {}, "mock": {}}
    info["codex_cli"] = {
        "installed": shutil.which(cfg.codex_bin) is not None,
        "auth_file_exists": cfg.auth_file.exists(),
    }
    auth = load_codex_auth(cfg)
    info["codex_cli"]["oauth_valid"] = bool(auth and auth.usable)
    info["openai_chat"] = {"api_key_set": bool(os.environ.get("OPENAI_API_KEY"))}
    info["chatgpt_codex"] = {
        "oauth_valid": bool(auth and auth.usable),
        "last_refresh": auth.last_refresh if auth else None,
        "model": cfg.chatgpt_codex_model,
    }
    info["mock"] = {"always_available": True}
    info["available_backends"] = [
        b for b in ("codex_cli", "chatgpt_codex", "openai_chat", "mock")
        if credential_available(b, cfg)
    ]
    info["config"] = {"backend": cfg.backend, "mode": cfg.mode,
                      "max_tokens": cfg.max_tokens, "timeout_s": cfg.timeout_s}
    _print_json(info, args.json if hasattr(args, "json") else False)
    return 0


def _cmd_backends(args) -> int:
    cfg = load_config()
    rows = []
    for name in ("codex_cli", "openai_chat", "chatgpt_codex", "mock"):
        try:
            ok = credential_available(name, cfg)
        except Exception as e:
            ok = False
        rows.append({"backend": name, "available": ok})
    _print_json({"backends": rows, "default": cfg.backend}, args.json if hasattr(args, "json") else False)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _arg_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        return _cmd_generate(args)
    if args.command == "auth-status":
        return _cmd_auth_status(args)
    if args.command == "backends":
        return _cmd_backends(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
