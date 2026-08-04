"""统一 JSONL 记账（interfaces.md §6）。

每阶段（rewrite / polish）追加一行到 ~/.hermes/logs/codegen/YYYY-MM-DD.jsonl，
行格式与 §6.1 对齐（writer=local_llm_service 标记来源；编排层可聚合/合并）。
隐私：默认只记 token 与阶段状态，不记内容；CODEGEN_DEBUG_LOG=true 时才写入改写后的 prompt。
"""

import json
import os
import time
from datetime import datetime

from .config import Config


def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _estimate_deepseek_saved(user_message_len, stage_output_tokens):
    """§6.1 初始公式：input_est ≈ len(字符)×0.7；output_est ≈ Σ output×0.85。"""
    input_est = int(user_message_len * 0.7)
    output_est = int(stage_output_tokens * 0.85)
    return input_est + output_est


def log_stage(
    *,
    cfg,
    request_id,
    stage,
    status,
    latency_ms,
    user_message_len=0,
    input_tokens=None,
    output_tokens=None,
    prompt_debug=None,
):
    """追加一行阶段记账。cfg 可为 Config 实例或 dict（仅用 token_accounting/log_dir/debug_log）。"""
    if isinstance(cfg, Config):
        enabled = cfg.token_accounting
        log_dir = cfg.log_dir
        debug = cfg.debug_log
    else:
        raw = cfg if isinstance(cfg, dict) else {}
        enabled = str(raw.get("CODEGEN_TOKEN_ACCOUNTING", "true")).lower() in ("1", "true", "yes")
        log_dir = os.path.expanduser(str(raw.get("ORCH_LOG_DIR", "~/.hermes/logs/codegen")))
        debug = str(raw.get("CODEGEN_DEBUG_LOG", "false")).lower() in ("1", "true", "yes")

    if not enabled:
        return None

    os.makedirs(log_dir, exist_ok=True)
    fname = datetime.now().strftime("%Y-%m-%d") + ".jsonl"
    path = os.path.join(log_dir, fname)

    row = {
        "request_id": request_id,
        "ts": _now_iso(),
        "route": "qwen_codex",
        "fallback": False,
        "stages": [
            {
                "stage": stage,
                "status": status,
                "latency_ms": latency_ms,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
            }
        ],
        "deepseek_avoided_tokens_est": _estimate_deepseek_saved(
            user_message_len, output_tokens or 0
        ),
        "fallback_reason": None,
        "writer": "local_llm_service",
    }
    if debug and prompt_debug:
        row["debug_prompt"] = prompt_debug

    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path
