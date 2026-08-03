"""CLI 入口（interfaces.md §2.6 / §4.7 验收形态）。

用法：
  qwen-vl rewrite "写一个python脚本，压缩文件夹里的jpg" [--context-dir DIR] [--repo PATH] [--json]
  qwen-vl polish --code "print('hi')" --language python "写个脚本" [--json]
  qwen-vl serve [--port 8321]
  qwen-vl health

退出码：0=成功；2=用法错误；3=LLM/服务错误（错误 JSON 打到 stderr）。
"""

import argparse
import json
import os
import sys
from pathlib import Path

from .config import Config, load_config
from .errors import LLMError
from .service import health, polish_response, rewrite_prompt
from .server import serve


def _emit(obj, as_json):
    if as_json:
        print(json.dumps(obj, ensure_ascii=False))
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=2))


def _recent_files(directory, limit=10, exts=(".py", ".js", ".ts", ".tsx", ".jsx", ".md", ".sh", ".go", ".rs", ".java")):
    """从 context-dir 里取最近修改的代码/文档文件（相对路径），给改写作背景。"""
    try:
        entries = []
        for p in Path(directory).iterdir():
            if p.is_file() and p.suffix.lower() in exts:
                entries.append((p.stat().st_mtime, p.name))
        entries.sort(reverse=True)
        return [name for _, name in entries[:limit]]
    except OSError:
        return []


def cmd_rewrite(args):
    ctx = {}
    if args.context_dir:
        ctx["cwd"] = str(Path(args.context_dir).resolve())
        ctx["recent_files"] = _recent_files(args.context_dir)
    if args.repo:
        ctx["repo"] = str(Path(args.repo).resolve())
    options = {}
    if args.max_tokens:
        options["max_tokens"] = args.max_tokens
    if args.temperature is not None:
        options["temperature"] = args.temperature
    cfg = Config(load_config())
    result = rewrite_prompt(args.user_message, context=ctx, options=options, cfg=cfg)
    _emit(result, args.json)


def cmd_polish(args):
    if args.code is None:
        raise LLMError("ERR_BAD_REQUEST", "polish 需要 --code（代码文本或 @文件路径）", http_status=2)
    code = args.code
    if code.startswith("@"):
        code = Path(code[1:]).read_text(encoding="utf-8")
    options = {}
    if args.max_tokens:
        options["max_tokens"] = args.max_tokens
    if args.temperature is not None:
        options["temperature"] = args.temperature
    cfg = Config(load_config())
    result = polish_response(
        code,
        args.user_message,
        language=args.language,
        options=options,
        cfg=cfg,
    )
    _emit(result, args.json)


def cmd_serve(args):
    overrides = {}
    if args.port:
        overrides["LOCAL_LLM_SERVICE_PORT"] = args.port
    cfg = Config(load_config(overrides))
    httpd, port = serve(cfg)
    print(f"[local_llm] listening on http://127.0.0.1:{port} (model={cfg.model})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[local_llm] stopped")


def cmd_health(args):
    cfg = Config(load_config())
    _emit(health(cfg), args.json)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="qwen-vl",
        description="本地 Qwen3-VL 语言整理服务：rewrite_prompt / polish_response",
    )
    parser.add_argument("--json", action="store_true", help="输出单行紧凑 JSON（默认缩进 JSON）")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_json(sp):
        sp.add_argument("--json", action="store_true", help="单行紧凑 JSON")

    p_rewrite = sub.add_parser("rewrite", help="用户请求 → Codex 提示词")
    add_json(p_rewrite)
    p_rewrite.add_argument("user_message", help="用户原始请求（中文/混合语言）")
    p_rewrite.add_argument("--context-dir", help="工作目录（用于采集 recent_files 背景）")
    p_rewrite.add_argument("--repo", help="仓库路径（背景信息）")
    p_rewrite.add_argument("--max-tokens", type=int, help="默认 2048")
    p_rewrite.add_argument("--temperature", type=float, help="默认 0.3")
    p_rewrite.set_defaults(func=cmd_rewrite)

    p_polish = sub.add_parser("polish", help="Codex 代码 → 中文回复")
    add_json(p_polish)
    p_polish.add_argument("user_message", help="用户原始请求")
    p_polish.add_argument("--code", help="代码文本；@文件路径 表示从文件读取")
    p_polish.add_argument("--language", default="text", help="围栏标注语言，默认 text")
    p_polish.add_argument("--max-tokens", type=int, help="默认 2048")
    p_polish.add_argument("--temperature", type=float, help="默认 0.4")
    p_polish.set_defaults(func=cmd_polish)

    p_serve = sub.add_parser("serve", help="启动 HTTP 服务")
    add_json(p_serve)
    p_serve.add_argument("--port", type=int, help="默认取 LOCAL_LLM_SERVICE_PORT(8321)")
    p_serve.set_defaults(func=cmd_serve)

    p_health = sub.add_parser("health", help="健康检查（含上游探测）")
    add_json(p_health)
    p_health.set_defaults(func=cmd_health)

    args = parser.parse_args(argv)
    try:
        args.func(args)
    except LLMError as e:
        sys.stderr.write(json.dumps(e.to_dict(None), ensure_ascii=False, indent=2) + "\n")
        return 2 if e.http_status == 2 else 3  # 2=用法错误（http_status 标记），3=LLM/服务错误
    except OSError as e:
        sys.stderr.write(json.dumps(
            {"error": {"code": "ERR_IO", "message": str(e), "retryable": False}}, ensure_ascii=False) + "\n")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
