"""codegen CLI — 编排器命令行入口。

用法：
  codegen handle "写一个python脚本…" [--context-dir DIR] [--backend mock] [--json|--plain]
  codegen classify "写个脚本…"                # → {"coding": true, "matched_rule": "…"}
  codegen direct "写个脚本…"                  # 强制直连 DeepSeek（route_mode=direct_deepseek）
  codegen fallback "写个脚本…" --reason '{"stage":"generate","error_code":"ERR_CODEX_AUTH"}'
  codegen stats [--since 7]                   # 记账汇总
  codegen health                              # 链路健康检查

--plain 输出人类可读文本（默认）；--json 输出完整 JSON。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path


def _load():
    # 让本包在任何 cwd 下都能被 import（脚本入口由 launcher 传路径）
    from .config import Config, load_config

    return Config(load_config())


def _print_result(result: dict, plain: bool) -> None:
    if not plain:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if result.get("error"):
        e = result["error"]
        print(f"[{e['code']}] {e['message']}  (request_id={e.get('request_id')})", file=sys.stderr)
        return
    if not result.get("handled"):
        print("（非编程类请求 / 编排器旁路：请用 Hermes 默认模型回答）")
        return
    hint = result.get("degrade_hint")
    if hint:
        print(hint)
    reply = result.get("reply")
    if reply:
        print(reply)
    else:
        print("（无回复）")
    route = result.get("route")
    saved = result.get("saved_tokens_est", 0)
    if route == "qwen_codex":
        print(f"\n[route=qwen_codex  saved DeepSeek tokens ≈ {saved}]")
    elif route == "fallback":
        print(f"\n[route=fallback  原因: {(result.get('fallback_reason') or {}).get('error_code')}]")


def cmd_handle(args) -> int:
    cfg = _load()
    from .orchestrator import handle_request

    context = {}
    if args.context_dir:
        context["cwd"] = args.context_dir
    options = {}
    if args.backend:
        options["backend"] = args.backend
    result = handle_request(args.message, context=context, options=options, cfg=cfg)
    _print_result(result, plain=not args.json)
    return 1 if result.get("error") else 0


def cmd_classify(args) -> int:
    cfg = _load()
    from .classifier import is_coding_request

    coding, matched = is_coding_request(args.message, cfg.extra_keywords)
    print(json.dumps({"coding": coding, "matched_rule": matched}, ensure_ascii=False))
    return 0


def cmd_direct(args) -> int:
    cfg = _load()
    from .deepseek import fallback_to_deepseek

    fb = fallback_to_deepseek(args.message, reason=None, options={"show_degrade_hint": False}, cfg=cfg)
    print(fb["message"] if not args.json else json.dumps(fb, ensure_ascii=False, indent=2))
    return 0


def cmd_fallback(args) -> int:
    cfg = _load()
    from .deepseek import fallback_to_deepseek

    reason = json.loads(args.reason) if args.reason else None
    fb = fallback_to_deepseek(args.message, reason=reason, cfg=cfg)
    if fb.get("degrade_hint"):
        print(fb["degrade_hint"])
    print(fb["message"] if not args.json else json.dumps(fb, ensure_ascii=False, indent=2))
    return 0


def cmd_stats(args) -> int:
    cfg = _load()
    from .accounting import summarize_accounting

    print(json.dumps(summarize_accounting(cfg, since_days=args.since), ensure_ascii=False, indent=2))
    return 0


def cmd_health(args) -> int:
    cfg = _load()
    from .deepseek import resolve_deepseek_api_key

    health = {
        "orchestrator_enabled": cfg.enabled,
        "route_mode": cfg.route_mode,
        "fallback_provider": cfg.fallback_provider,
        "fallback_model": cfg.fallback_model,
        "deepseek_configured": resolve_deepseek_api_key(cfg) is not None,
        "local_llm": _probe_local_llm(cfg),
        "codex_backend": cfg.raw.get("CODE_X_BACKEND", "auto"),
    }
    print(json.dumps(health, ensure_ascii=False, indent=2))
    return 0


def cmd_init(args) -> int:
    target = Path(args.path or "codegen.env").expanduser()
    if target.exists() and not args.force:
        print(f"{target} already exists; use --force to overwrite.", file=sys.stderr)
        return 1
    source = Path(__file__).resolve().parents[2] / "config.example.env"
    if not source.exists():
        source = Path.cwd() / "config.example.env"
    if not source.exists():
        print("config.example.env was not found.", file=sys.stderr)
        return 1
    target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"Wrote {target}")
    return 0


def cmd_doctor(args) -> int:
    cfg = _load()
    from .deepseek import resolve_deepseek_api_key

    checks = []

    def add(name, ok, detail=None):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("python", sys.version_info >= (3, 10), sys.version.split()[0])
    add("codex_cli", shutil.which(str(cfg.raw.get("CODEX_BIN", "codex"))) is not None,
        shutil.which(str(cfg.raw.get("CODEX_BIN", "codex"))) or "not found")
    add("git", shutil.which("git") is not None, shutil.which("git") or "not found")
    add("fallback_key", cfg.fallback_provider == "mock" or resolve_deepseek_api_key(cfg) is not None,
        f"provider={cfg.fallback_provider}")
    add("log_dir", _writable_dir(Path(cfg.log_dir).expanduser()), str(Path(cfg.log_dir).expanduser()))
    add("local_llm_import", _probe_local_llm(cfg).get("available"), _probe_local_llm(cfg))

    result = {
        "ok": all(c["ok"] for c in checks if c["name"] != "codex_cli"),
        "checks": checks,
        "config": {
            "enabled": cfg.enabled,
            "route_mode": cfg.route_mode,
            "local_llm_base_url": cfg.local_llm_base_url,
            "local_llm_model": cfg.local_llm_model,
            "codex_backend": cfg.raw.get("CODE_X_BACKEND", "auto"),
            "fallback_provider": cfg.fallback_provider,
        },
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def _writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _probe_local_llm(cfg) -> dict:
    try:
        from .orchestrator import _import_local_llm

        svc = _import_local_llm(cfg)
        return {"available": True, "model": cfg.local_llm_model, "mode": "service" if cfg.local_llm_use_service else "in-process"}
    except Exception as e:
        return {"available": False, "error": str(e)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="codegen", description="Qwen3-VL × Codex 托管编排器（DeepSeek 兜底）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_handle = sub.add_parser("handle", help="处理一条编程请求（完整链路 + 自动兜底）")
    p_handle.add_argument("message")
    p_handle.add_argument("--context-dir", default=None)
    p_handle.add_argument("--backend", default=None, help="codex 后端覆盖（mock 等）")
    p_handle.add_argument("--json", action="store_true")
    p_handle.set_defaults(fn=cmd_handle)

    p_cls = sub.add_parser("classify", help="判断请求是否编程类")
    p_cls.add_argument("message")
    p_cls.set_defaults(fn=cmd_classify)

    p_dir = sub.add_parser("direct", help="强制直连 DeepSeek（旁路链路）")
    p_dir.add_argument("message")
    p_dir.add_argument("--json", action="store_true")
    p_dir.set_defaults(fn=cmd_direct)

    p_fb = sub.add_parser("fallback", help="测试兜底（DeepSeek 处理原始请求）")
    p_fb.add_argument("message")
    p_fb.add_argument("--reason", default=None)
    p_fb.add_argument("--json", action="store_true")
    p_fb.set_defaults(fn=cmd_fallback)

    p_st = sub.add_parser("stats", help="记账汇总")
    p_st.add_argument("--since", type=int, default=None)
    p_st.set_defaults(fn=cmd_stats)

    p_he = sub.add_parser("health", help="链路健康检查")
    p_he.set_defaults(fn=cmd_health)

    p_init = sub.add_parser("init", help="生成 codegen.env 配置文件")
    p_init.add_argument("--path", default="codegen.env")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(fn=cmd_init)

    p_doc = sub.add_parser("doctor", help="检查本地依赖、配置和日志目录")
    p_doc.set_defaults(fn=cmd_doctor)

    args = parser.parse_args(argv)
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # 顶层兜底：任何错误以明确形状打印，不静默
        code = getattr(e, "code", "ERR_UNKNOWN")
        msg = getattr(e, "message", str(e))
        print(json.dumps({"error": {"code": code, "message": msg}}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
