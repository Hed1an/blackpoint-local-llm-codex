from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[3]
SERVICES = ROOT / "services"
ORCHESTRATOR = ROOT / "orchestrator"
ASSETS = Path(__file__).resolve().parents[1] / "assets"

for path in (str(SERVICES), str(ORCHESTRATOR)):
    if path not in sys.path:
        sys.path.insert(0, path)


def _json_response(handler: BaseHTTPRequestHandler, payload: dict, status: int = 200) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def _file_response(handler: BaseHTTPRequestHandler, path: Path, content_type: str) -> None:
    data = path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def _health() -> dict:
    from codegen_orchestrator.config import Config, load_config
    from codegen_orchestrator.deepseek import resolve_deepseek_api_key

    cfg = Config(load_config())
    log_dir = Path(cfg.log_dir).expanduser()
    codex_bin = str(cfg.raw.get("CODEX_BIN", "codex"))
    return {
        "ok": True,
        "config": {
            "enabled": cfg.enabled,
            "route_mode": cfg.route_mode,
            "local_llm_base_url": cfg.local_llm_base_url,
            "local_llm_model": cfg.local_llm_model,
            "local_llm_api_style": cfg.local_llm_api_style,
            "codex_backend": cfg.raw.get("CODE_X_BACKEND", "auto"),
            "codex_model": cfg.raw.get("CODE_X_MODEL", "gpt-5.5"),
            "codex_reasoning_effort": cfg.raw.get("CODE_X_REASONING_EFFORT", "medium"),
            "fallback_provider": cfg.fallback_provider,
            "fallback_model": cfg.fallback_model,
            "fallback_configured": cfg.fallback_provider == "mock" or resolve_deepseek_api_key(cfg) is not None,
            "log_dir": str(log_dir),
        },
        "checks": {
            "python": sys.version.split()[0],
            "git": shutil.which("git") is not None,
            "codex_cli": shutil.which(codex_bin) is not None,
            "log_dir_exists": log_dir.exists(),
            "log_dir_writable_hint": str(log_dir),
        },
    }


def _stats() -> dict:
    from codegen_orchestrator.accounting import summarize_accounting
    from codegen_orchestrator.config import Config, load_config

    cfg = Config(load_config())
    return {
        "all": summarize_accounting(cfg),
        "last_7_days": summarize_accounting(cfg, since_days=7),
    }


class DashboardHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        route = urlparse(self.path).path
        if route in ("/", "/index.html"):
            return _file_response(self, ASSETS / "dashboard.html", "text/html; charset=utf-8")
        if route == "/api/health":
            return _json_response(self, _health())
        if route == "/api/stats":
            return _json_response(self, _stats())
        return _json_response(self, {"error": "not_found"}, status=404)

    def log_message(self, fmt: str, *args) -> None:
        if os.environ.get("CODEGEN_DASHBOARD_DEBUG"):
            super().log_message(fmt, *args)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the local-llm-codex dashboard.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)

    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    print(f"Codegen dashboard running at http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
