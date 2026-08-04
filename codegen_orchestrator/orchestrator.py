"""托管编排 — handle_request()（routing.md §1 / interfaces.md §0-§6 契约）。

流程（route_mode=auto）：
  用户请求 → 分类（关键字，0 token）
    ├─ 非编程类 → handled=false（交由 Hermes 默认模型，不过链）
    └─ 编程类 → ① rewrite_prompt(qwen3-vl) → ② generate_code(Codex/GPT)
                  → ③ polish_response(qwen3-vl) → 回复给 Hermes 展示
  任一环节失败/超时 → fallback_to_deepseek(原始请求)，DeepSeek v4 flash 兜底；
  兜底再失败 → 返回 error（绝不静默吞掉）。

降级策略（routing.md §4）：
  - rewrite 失败：REWRITE_FALLBACK=full_chain（默认，整链回退）| raw_to_codex（原文进 Codex）
  - polish 失败/不完整：POLISH_FAILED_POLICY=show_raw（默认，展示原始代码，不浪费已生成代码）
    | full_chain（整链回退）
  - 用户可见降级提示：CODEGEN_SHOW_DEGRADE_HINT=true 时回复开头附「⚠️ 已自动降级…」
"""

from __future__ import annotations

import json
import time
import urllib.request
import uuid

from .accounting import write_accounting_line
from .classifier import is_coding_request
from .config import Config
from .deepseek import fallback_to_deepseek
from .errors import OrchestratorError, bad_request


# ── 本地 qwen3-vl 适配层 ────────────────────────────────────────────

def _import_local_llm(cfg: Config):
    """进程内 import local_llm.service；失败抛 OrchestratorError（等价 ERR_LLM_CONNECTION）。"""
    cfg.ensure_local_llm_importable()
    try:
        import local_llm.service as svc  # noqa: WPS433 — 运行时导入，包路径可配

        return svc
    except ImportError as e:
        raise OrchestratorError(
            f"local_llm 包不可用（LOCAL_LLM_PACKAGE_DIR={cfg.local_llm_package_dir}）：{e}",
            code="ERR_LLM_CONNECTION",
        )


def _local_http(cfg: Config, endpoint: str, body: dict) -> dict:
    """走 local_llm HTTP 服务（LOCAL_LLM_USE_SERVICE=true 时）。"""
    url = f"http://127.0.0.1:{cfg.local_llm_port}{endpoint}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=cfg.local_llm_timeout_s + 30) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        raise OrchestratorError(
            f"local_llm 服务 HTTP {e.code}：{e.read().decode('utf-8', errors='replace')[:300]}",
            code="ERR_LLM_CONNECTION",
        )
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise OrchestratorError(f"local_llm 服务不可达：{e}", code="ERR_LLM_CONNECTION")


def _rewrite(user_message, context, cfg: Config, request_id: str) -> dict:
    """阶段 ①。返回 {"prompt", "language_hint", "metadata"}。"""
    opts = {"request_id": request_id, "temperature": 0.3, "timeout_s": cfg.local_llm_timeout_s}
    if cfg.local_llm_use_service:
        resp = _local_http(cfg, "/rewrite_prompt", {"user_message": user_message, "context": context or {}, "options": opts})
        return {"prompt": resp["prompt"], "language_hint": resp.get("language_hint"), "metadata": resp.get("metadata", {})}
    svc = _import_local_llm(cfg)
    resp = svc.rewrite_prompt(user_message, context=context, options=opts, cfg=_local_llm_cfg(cfg))
    return {"prompt": resp["prompt"], "language_hint": resp.get("language_hint"), "metadata": resp.get("metadata", {})}


def _polish(code, user_message, language, cfg: Config, request_id: str) -> dict:
    """阶段 ③。返回 {"message", "code_blocks", "complete", "metadata"}。"""
    opts = {"request_id": request_id, "temperature": 0.4, "timeout_s": max(90, cfg.local_llm_timeout_s), "language": "zh"}
    if cfg.local_llm_use_service:
        resp = _local_http(cfg, "/polish_response", {"code": code, "language": language, "user_message": user_message, "options": opts})
        return resp
    svc = _import_local_llm(cfg)
    return svc.polish_response(code, user_message, language=language, options=opts, cfg=_local_llm_cfg(cfg))


def _local_llm_cfg(cfg: Config):
    """把编排器配置转成 local_llm 的 Config（复用同一份 codegen.env 语义）。"""
    from . import config as orch_config

    try:
        import local_llm.config as llm_config  # noqa: WPS433

        return llm_config.Config(orch_config.load_config())
    except (ImportError, Exception):
        return None  # 让 local_llm 用自己的默认配置


def _generate(prompt, context, cfg: Config, request_id: str, options: dict | None = None) -> dict:
    """阶段 ②。返回 {"code", "language", "raw_response", "truncated", "metadata"}。"""
    try:
        from codex_bridge import generate_code  # noqa: WPS433 — pip 包，运行时导入
    except ImportError as e:
        raise OrchestratorError(f"codex_bridge 包不可用：{e}", code="ERR_CODEX_UPSTREAM")
    gen_opts = {
        "max_tokens": int(cfg.raw.get("CODE_X_MAX_TOKENS", "8192")),
        "timeout_s": int(cfg.raw.get("CODE_X_TIMEOUT_S", "300")),
    }
    if cfg.raw.get("CODE_X_MODEL"):
        gen_opts["model"] = cfg.raw["CODE_X_MODEL"]
    if cfg.raw.get("CODE_X_REASONING_EFFORT"):
        gen_opts["reasoning_effort"] = cfg.raw["CODE_X_REASONING_EFFORT"]
    backend_arg = None
    if options:
        backend_arg = options.pop("backend", None)  # backend 是独立参数，不进 options
        gen_opts.update(options)
    return generate_code(
        prompt,
        context=context,
        backend=backend_arg,  # None → 由 CODE_X_BACKEND env / auto 链路决定
        options=gen_opts,
        request_id=request_id,
    )


def _show_raw_reply(raw_response: str, code: str, language: str | None) -> str:
    """polish 降级（show_raw）：直接展示原始代码，不浪费已生成内容。"""
    lang = language or "text"
    return (
        "（润色服务暂不可用，直接展示生成的代码）\n\n"
        f"```{lang}\n{code}\n```\n\n"
        "说明：以上代码由 Codex/GPT 生成；如需中文讲解，可稍后重试。"
    )


def _stage_meta(meta: dict | None) -> dict:
    meta = meta or {}
    return {
        "input_tokens": meta.get("input_tokens"),
        "output_tokens": meta.get("output_tokens"),
        "latency_ms": meta.get("latency_ms"),
        "attempts": meta.get("attempts"),
    }


# ── 主入口 ──────────────────────────────────────────────────────────

def handle_request(user_message, context=None, options=None, cfg: Config | None = None) -> dict:
    """处理一条用户消息（routing.md §1 / interfaces.md §0）。

    context: {"cwd", "repo", "files", "recent_files", "language"}（可选）
    options: {"request_id", "backend", "show_degrade_hint", "force_coding"}
    返回（统一形状）：
      {"handled", "reply", "route", "fallback", "fallback_reason",
       "saved_tokens_est", "degrade_hint", "stages", "metadata", "error"}
      handled=false → 调用方（Hermes）用自己的默认模型回答，本编排不介入。
    """
    if not isinstance(user_message, str) or not user_message.strip():
        raise bad_request("user_message 必填且不能为空字符串")
    cfg = cfg or Config()
    options = options or {}
    request_id = options.get("request_id") or uuid.uuid4().hex[:12]
    context = context or {}

    # ── 旁路：总开关关闭 / 强制直连 DeepSeek ─────────────────────
    if not cfg.enabled:
        return _result(handled=False, route="bypass", request_id=request_id)
    if cfg.route_mode == "direct_deepseek":
        fb = fallback_to_deepseek(
            user_message, reason=None,
            options={"request_id": request_id, "show_degrade_hint": False}, cfg=cfg,
        )
        return _result(
            handled=True, reply=fb["message"], route="direct_deepseek", fallback=False,
            request_id=request_id, stages=[], saved=0,
        )

    # ── 分类（关键字规则，0 token）───────────────────────────────
    coding = bool(options.get("force_coding"))
    matched = None
    if not coding:
        coding, matched = is_coding_request(user_message, cfg.extra_keywords)
    if not coding:
        return _result(handled=False, route="default", request_id=request_id)

    # ── 快模式：direct_codex(跳过本地 LLM,原文直进 Codex,输出原样封装回 Hermes)──
    if cfg.route_mode == "direct_codex":
        return _direct_codex(user_message, context, cfg, request_id, options)

    stages: list[dict] = []
    started_total = time.monotonic()

    # ── 阶段 ① rewrite ───────────────────────────────────────────
    prompt, language_hint = None, None
    rewrite_failed: dict | None = None
    try:
        rw = _rewrite(user_message, context, cfg, request_id)
        prompt = rw["prompt"]
        language_hint = rw.get("language_hint")
        stages.append({"stage": "rewrite", "status": "ok", **_stage_meta(rw.get("metadata"))})
    except Exception as e:
        # 上游 local_llm 抛 LLMError、HTTP 层抛 OrchestratorError……一律归一化
        code = getattr(e, "code", "ERR_LLM_CONNECTION")
        message = getattr(e, "message", str(e))
        rewrite_failed = {"stage": "rewrite", "error_code": code, "message": message, "attempts": 1}
        stages.append({"stage": "rewrite", "status": "error", "error_code": code})

    # rewrite 失败 → 按策略降级
    if rewrite_failed:
        if cfg.rewrite_fallback == "raw_to_codex":
            stages[-1]["status"] = "degraded"
            prompt = user_message  # 原始消息直接进 Codex（§1 降级策略）
            language_hint = None
        else:  # full_chain（默认）
            return _do_fallback(user_message, cfg, request_id, rewrite_failed, stages,
                                stages_completed=0)

    # ── 阶段 ② generate ──────────────────────────────────────────
    try:
        gen = _generate(
            prompt, {**context, "language_hint": language_hint},
            cfg, request_id, options={"backend": options.get("backend")} if options.get("backend") else None,
        )
        stages.append({
            "stage": "generate", "status": "ok",
            "truncated": bool(gen.get("truncated")),
            **_stage_meta(gen.get("metadata")),
        })
    except Exception as e:  # codex_bridge 的 CodexBridgeError 与 OrchestratorError 都算生成失败
        err = e
        code = getattr(err, "code", "ERR_CODEX_UPSTREAM")
        message = getattr(err, "message", str(err))
        gen_failed = {"stage": "generate", "error_code": code, "message": message, "attempts": 1}
        stages.append({"stage": "generate", "status": "error", "error_code": code})
        return _do_fallback(user_message, cfg, request_id, gen_failed, stages, stages_completed=1)

    code = gen["code"]
    language = gen.get("language") or language_hint

    # ── 阶段 ③ polish ─────────────────────────────────────────────
    message = None
    complete = True
    try:
        po = _polish(code, user_message, language, cfg, request_id)
        message = po["message"]
        complete = bool(po.get("complete"))
        stages.append({"stage": "polish", "status": "ok" if complete else "incomplete",
                       **_stage_meta(po.get("metadata"))})
    except Exception as e:
        code_polish = getattr(e, "code", "ERR_LLM_CONNECTION")
        msg = getattr(e, "message", str(e))
        polish_failed = {"stage": "polish", "error_code": code_polish, "message": msg, "attempts": 1}
        stages.append({"stage": "polish", "status": "error", "error_code": code_polish})
        complete = False
        if cfg.polish_failed_policy == "full_chain":
            return _do_fallback(user_message, cfg, request_id, polish_failed, stages, stages_completed=2)
        # show_raw（默认）：不浪费已生成代码
        stages[-1]["status"] = "degraded"
        message = _show_raw_reply(gen.get("raw_response", code), code, language)

    if not complete and stages[-1]["stage"] == "polish" and stages[-1]["status"] != "degraded":
        # complete=false 且未降级 → show_raw
        stages[-1]["status"] = "degraded"
        message = _show_raw_reply(gen.get("raw_response", code), code, language)

    latency_ms = int((time.monotonic() - started_total) * 1000)
    # 记账：估算本次为 DeepSeek 省下的 token
    est = write_accounting_line(
        cfg, request_id=request_id, route="qwen_codex", fallback=False,
        stages=stages, user_message=user_message,
        debug_prompt=prompt if cfg.debug_log else None,
    )

    return {
        "handled": True,
        "reply": message,
        "route": "qwen_codex",
        "fallback": False,
        "fallback_reason": None,
        "saved_tokens_est": est.get("total", 0),
        "degrade_hint": None,
        "stages": stages,
        "metadata": {
            "request_id": request_id,
            "latency_ms": latency_ms,
            "model": "qwen3-vl:latest + codex",
            "polish_complete": complete,
        },
        "error": None,
    }


def _direct_codex(user_message, context, cfg: Config, request_id: str, options: dict) -> dict:
    """快模式（route_mode=direct_codex）：不调用本地 LLM。

    用户请求原文直进 Codex 生成代码，输出提取后原样封装回 Hermes 展示；
    生成失败 → 整链回退 DeepSeek。省掉 rewrite/polish 两次本地模型调用。
    """
    stages: list[dict] = []
    started_total = time.monotonic()
    gen_opts = {"backend": options.get("backend")} if options.get("backend") else None
    try:
        gen = _generate(user_message, context, cfg, request_id, options=gen_opts)
        stages.append({
            "stage": "generate", "status": "ok",
            "truncated": bool(gen.get("truncated")),
            **_stage_meta(gen.get("metadata")),
        })
    except Exception as e:
        code = getattr(e, "code", "ERR_CODEX_UPSTREAM")
        message = getattr(e, "message", str(e))
        gen_failed = {"stage": "generate", "error_code": code, "message": message, "attempts": 1}
        stages.append({"stage": "generate", "status": "error", "error_code": code})
        return _do_fallback(user_message, cfg, request_id, gen_failed, stages, stages_completed=0)

    code = gen["code"]
    language = gen.get("language")
    reply = _package_codex_reply(gen, code, language)
    latency_ms = int((time.monotonic() - started_total) * 1000)
    est = write_accounting_line(
        cfg, request_id=request_id, route="direct_codex", fallback=False,
        stages=stages, user_message=user_message,
        debug_prompt=user_message if cfg.debug_log else None,
    )
    return {
        "handled": True,
        "reply": reply,
        "route": "direct_codex",
        "fallback": False,
        "fallback_reason": None,
        "saved_tokens_est": est.get("total", 0),
        "degrade_hint": None,
        "stages": stages,
        "metadata": {
            "request_id": request_id,
            "latency_ms": latency_ms,
            "model": "codex (direct)",
        },
        "error": None,
    }


def _package_codex_reply(gen: dict, code: str, language: str | None) -> str:
    """把 Codex 输出封装成给 Hermes 展示的回复：提取的代码块 + 原始输出节选。"""
    lang = language or "text"
    raw = (gen.get("raw_response") or "").strip()
    reply = f"以下是 Codex 生成的代码：\n\n```{lang}\n{code}\n```"
    if raw and raw != code:
        reply += f"\n\n> Codex 原始输出（节选）：\n\n{raw[:600]}"
    if gen.get("truncated"):
        reply += "\n\n⚠️ 输出可能不完整（truncated）"
    return reply


def _do_fallback(user_message, cfg, request_id, reason, stages, stages_completed: int):
    """整链回退：DeepSeek 处理原始请求。兜底再失败 → 返回 error，绝不静默。"""
    reason = dict(reason or {})
    reason["stages_completed"] = stages_completed
    try:
        fb = fallback_to_deepseek(
            user_message, reason=reason,
            options={"request_id": request_id}, cfg=cfg,
        )
    except OrchestratorError as e:
        # 兜底也失败（ERR_FALLBACK_FAILED / ERR_FALLBACK_CREDENTIALS）→ 上报错误
        write_accounting_line(
            cfg, request_id=request_id, route="fallback", fallback=True,
            stages=stages, user_message=user_message, fallback_reason=reason,
        )
        return {
            "handled": True,
            "reply": None,
            "route": "fallback",
            "fallback": True,
            "fallback_reason": reason,
            "saved_tokens_est": 0,
            "degrade_hint": None,
            "stages": stages,
            "metadata": {"request_id": request_id},
            "error": {"code": e.code, "message": e.message, "request_id": request_id},
        }
    write_accounting_line(
        cfg, request_id=request_id, route="fallback", fallback=True,
        stages=stages, user_message=user_message, fallback_reason=reason,
    )
    return {
        "handled": True,
        "reply": fb["message"],
        "route": "fallback",
        "fallback": True,
        "fallback_reason": reason,
        "saved_tokens_est": 0,
        "degrade_hint": fb.get("degrade_hint"),
        "stages": stages,
        "metadata": fb.get("metadata", {}),
        "error": None,
    }


def _result(*, handled, route, request_id, reply=None, fallback=False, stages=None,
            saved=0, error=None) -> dict:
    return {
        "handled": handled,
        "reply": reply,
        "route": route,
        "fallback": fallback,
        "fallback_reason": None,
        "saved_tokens_est": saved,
        "degrade_hint": None,
        "stages": stages or [],
        "metadata": {"request_id": request_id},
        "error": error,
    }
