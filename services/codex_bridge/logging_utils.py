"""JSONL 记账日志 — interfaces.md §6。

每阶段一行, 追加到 ORCH_LOG_DIR/YYYY-MM-DD.jsonl。
隐私: 默认只记 token 与状态, 不记代码/prompt 内容 (§6.3);
CODEGEN_DEBUG_LOG=true 时才记录 prompt。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _log_path(config) -> Path:
    log_dir = Path(config.log_dir).expanduser()
    log_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    return log_dir / f"{today}.jsonl"


def log_generate_event(config, *, event: dict[str, Any]) -> None:
    """写一条 generate 阶段记账 (status=ok 或 error)。

    event 字段 (调用方构造, 本函数只负责落盘与隐私剥离):
      request_id, backend, model, latency_ms, input_tokens, output_tokens,
      estimated(bool), truncated(bool), attempts(int), status('ok'|'error'),
      error_code(可选), error_message(可选), prompt(可选, 仅 debug_log 时保留)
    """
    if not config.token_accounting:
        return

    line = {
        "ts": datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds"),
        "stage": "generate",
    }
    for key in (
        "request_id", "backend", "model", "latency_ms", "input_tokens", "output_tokens",
        "estimated", "truncated", "attempts", "status", "error_code", "error_message",
    ):
        if key in event and event[key] is not None:
            line[key] = event[key]

    if config.debug_log and event.get("prompt"):
        line["prompt"] = event["prompt"]

    try:
        with open(_log_path(config), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass  # 记账失败不影响主流程


def log_dir_path(config) -> Path:
    return _log_path(config).parent
