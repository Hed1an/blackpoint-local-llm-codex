"""统一记账 — interfaces.md §6。

每用户请求一行 JSON，追加到 ~/.hermes/logs/codegen/YYYY-MM-DD.jsonl：
  {request_id, ts, route, fallback, stages: [...], deepseek_avoided_tokens_est, fallback_reason}

隐私：默认只记 token 与阶段状态，不记代码内容（CODEGEN_DEBUG_LOG=true 时才记改写后的 prompt）。

deepseek_avoided_tokens_est（§6.1 公式）：
  input_est  ≈ len(user_message 字符) × 0.7
  output_est ≈ (Σ各阶段 output_tokens) × 0.85
  total      = input_est + output_est
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path


def _ts() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def estimate_deepseek_tokens(user_message: str, stages_output_tokens: list) -> dict:
    """§6.1 估算「若直接交给 DeepSeek 会消耗的 token」。"""
    input_est = max(len(user_message or ""), 1) * 0.7
    output_sum = sum(
        int(t) for t in stages_output_tokens if isinstance(t, (int, float)) and t
    )
    output_est = output_sum * 0.85
    total = int(input_est + output_est)
    return {"input_est": int(input_est), "output_est": int(output_est), "total": total}


def write_accounting_line(
    cfg,
    *,
    request_id: str,
    route: str,
    fallback: bool,
    stages: list[dict],
    user_message: str = "",
    fallback_reason: dict | None = None,
    debug_prompt: str | None = None,
) -> dict:
    """写一行 JSONL 记账；返回 deepseek_avoided_tokens_est 明细。失败不抛（不影响主流程）。"""
    try:
        from .config import Config

        if not isinstance(cfg, Config):
            cfg = Config(cfg)
    except Exception:
        pass

    if not getattr(cfg, "token_accounting", True):
        return {"input_est": 0, "output_est": 0, "total": 0}

    stage_outputs = [s.get("output_tokens") for s in stages if s.get("output_tokens")]
    est = estimate_deepseek_tokens(user_message, stage_outputs)

    line = {
        "request_id": request_id,
        "ts": _ts(),
        "route": route,
        "fallback": bool(fallback),
        "stages": stages,
        "deepseek_avoided_tokens_est": est["total"],
        "fallback_reason": fallback_reason,
    }
    if getattr(cfg, "debug_log", False) and debug_prompt:
        line["debug_prompt"] = debug_prompt  # 隐私开关，默认关

    try:
        path = Path(getattr(cfg, "log_path_today", None) or cfg.log_dir)
        if not str(path).endswith(".jsonl"):
            path = Path(cfg.log_dir) / f"{datetime.date.today():%Y-%m-%d}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return est


def read_accounting(cfg, since_days: int | None = None) -> list[dict]:
    """读取全部记账行（可选按天数过滤）。文件损坏的行跳过。"""
    log_dir = Path(cfg.log_dir)
    if not log_dir.is_dir():
        return []
    lines = []
    cutoff = None
    if since_days:
        cutoff = datetime.datetime.now() - datetime.timedelta(days=since_days)
    for path in sorted(log_dir.glob("*.jsonl")):
        if cutoff is not None:
            try:
                mtime = datetime.datetime.fromtimestamp(path.stat().st_mtime)
                if mtime < cutoff:
                    continue
            except OSError:
                pass
        try:
            for raw in path.read_text(encoding="utf-8").splitlines():
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    lines.append(json.loads(raw))
                except json.JSONDecodeError:
                    continue
        except OSError:
            continue
    return lines


def summarize_accounting(cfg, since_days: int | None = None) -> dict:
    """§6.2 codegen stats 汇总。"""
    rows = read_accounting(cfg, since_days)
    total = len(rows)
    fallback_rows = [r for r in rows if r.get("fallback")]
    chain_rows = [r for r in rows if r.get("route") == "qwen_codex" and not r.get("fallback")]

    def _avg(key: str, default=0.0) -> float:
        vals = [s.get(key) for r in rows for s in r.get("stages", []) if isinstance(s.get(key), (int, float))]
        return round(sum(vals) / len(vals), 1) if vals else default

    return {
        "requests": total,
        "chain_ok": len(chain_rows),
        "fallback_count": len(fallback_rows),
        "chain_ratio": round(len(chain_rows) / total, 3) if total else 0.0,
        "fallback_ratio": round(len(fallback_rows) / total, 3) if total else 0.0,
        "avg_stage_latency_ms": _avg("latency_ms"),
        "deepseek_tokens_saved": sum(r.get("deepseek_avoided_tokens_est", 0) for r in rows),
        "since_days": since_days,
    }
