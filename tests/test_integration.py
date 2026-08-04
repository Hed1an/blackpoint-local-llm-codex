"""集成测试 — 覆盖任务要求的四种场景 + 旁路/非编程/降级策略/记账/HTTP 级兜底。

场景矩阵（任务验收要求）：
  1. 成功链路：rewrite ok → generate ok → polish ok → 回复来自 qwen3-vl 润色
  2. qwen 失败：rewrite 抛错 → 自动回退 DeepSeek（fallback=true, stages_completed=0）
  3. codex 失败：generate 抛错 → 自动回退 DeepSeek（stages_completed=1）
  4. 同时失败：rewrite 抛错 且 DeepSeek 兜底也失败 → error=ERR_FALLBACK_FAILED（绝不静默）

全部离线：阶段函数用 monkeypatch 注入，DeepSeek 用 FALLBACK_PROVIDER=mock 或本地 HTTP 桩。
"""

from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from pathlib import Path

import pytest

import codegen_orchestrator.orchestrator as orch
from codegen_orchestrator.accounting import (
    estimate_deepseek_tokens,
    read_accounting,
    summarize_accounting,
    write_accounting_line,
)
from codegen_orchestrator.classifier import is_coding_request
from codegen_orchestrator.config import Config, load_config
from codegen_orchestrator.deepseek import (
    _call_deepseek,
    fallback_to_deepseek,
    resolve_deepseek_api_key,
)
from codegen_orchestrator.errors import FallbackFailedError

REQ = "写一个python脚本，把文件夹里所有jpg图片压缩到200kb以内"


def make_cfg(tmp_path, **overrides):
    base = {
        "ORCH_LOG_DIR": str(Path(tmp_path) / "logs"),
        "CODEGEN_TOKEN_ACCOUNTING": "true",
        "FALLBACK_PROVIDER": "mock",  # 离线测试默认 mock
        "LOCAL_LLM_PACKAGE_DIR": str(Path(tmp_path) / "nope"),  # 阶段函数被注入，无需真实包
    }
    base.update(overrides)
    return Config(load_config(base))


# ── 注入用阶段桩 ────────────────────────────────────────────────────

def stub_rewrite(prompt_out="Write a Python script...", language_hint="python",
                 err=None, meta=None):
    def _fn(user_message, context, cfg, request_id):
        if err is not None:
            raise err
        return {"prompt": prompt_out, "language_hint": language_hint,
                "metadata": meta or {"input_tokens": 320, "output_tokens": 180,
                                     "latency_ms": 1000, "attempts": 1}}
    return _fn


def stub_generate(code="print('hello')", language="python", raw="```python\nprint('hello')\n```",
                  err=None, truncated=False):
    def _fn(prompt, context, cfg, request_id, options=None):
        if err is not None:
            raise err
        return {"code": code, "language": language, "raw_response": raw,
                "truncated": truncated,
                "metadata": {"backend": "mock", "model": "gpt-mock",
                             "input_tokens": 900, "output_tokens": 40,
                             "latency_ms": 2000, "attempts": 1}}
    return _fn


def stub_polish(message="已为你写好：\n```python\nprint('hello')\n```", complete=True,
                err=None, meta=None):
    def _fn(code, user_message, language, cfg, request_id):
        if err is not None:
            raise err
        return {"message": message, "code_blocks": [{"language": language, "content": code}],
                "complete": complete, "metadata": meta or {"input_tokens": 100, "output_tokens": 60,
                                                            "latency_ms": 3000, "attempts": 1}}
    return _fn


@pytest.fixture
def patched(monkeypatch, tmp_path):
    """把三个阶段函数替换为桩；默认成功链路。"""
    monkeypatch.setattr(orch, "_rewrite", stub_rewrite())
    monkeypatch.setattr(orch, "_generate", stub_generate())
    monkeypatch.setattr(orch, "_polish", stub_polish())
    return {"tmp_path": tmp_path}


# ── 场景 1：成功链路 ────────────────────────────────────────────────

def test_success_chain(patched):
    cfg = make_cfg(patched["tmp_path"])
    res = orch.handle_request(REQ, cfg=cfg)
    assert res["handled"] is True
    assert res["route"] == "qwen_codex"
    assert res["fallback"] is False
    assert "已为你写好" in res["reply"]                      # 回复来自 qwen3-vl 润色
    assert res["error"] is None
    assert [s["stage"] for s in res["stages"]] == ["rewrite", "generate", "polish"]
    assert all(s["status"] == "ok" for s in res["stages"])
    assert res["saved_tokens_est"] > 0                       # 记账估算节约的 DeepSeek token
    # 记账落盘
    rows = read_accounting(cfg)
    assert len(rows) == 1
    assert rows[0]["route"] == "qwen_codex" and rows[0]["fallback"] is False
    assert rows[0]["deepseek_avoided_tokens_est"] == res["saved_tokens_est"]


def test_success_chain_preserves_language_hint(patched, monkeypatch):
    seen = {}
    def _gen(prompt, context, cfg, request_id, options=None):
        seen["hint"] = context.get("language_hint")
        return stub_generate()(prompt, context, cfg, request_id, options)
    monkeypatch.setattr(orch, "_generate", _gen)
    cfg = make_cfg(patched["tmp_path"])
    orch.handle_request(REQ, cfg=cfg)
    assert seen["hint"] == "python"


# ── 场景 2：qwen 失败 → 自动回退 DeepSeek ──────────────────────────

def test_qwen_failure_falls_back(patched, monkeypatch):
    from codegen_orchestrator.errors import OrchestratorError

    monkeypatch.setattr(orch, "_rewrite",
                        stub_rewrite(err=OrchestratorError("连不上 Ollama", code="ERR_LLM_CONNECTION")))
    cfg = make_cfg(patched["tmp_path"])
    res = orch.handle_request(REQ, cfg=cfg)
    assert res["handled"] is True
    assert res["route"] == "fallback"
    assert res["fallback"] is True
    assert res["reply"] is not None                            # DeepSeek(mock) 兜底回复
    assert res["fallback_reason"]["stage"] == "rewrite"
    assert res["fallback_reason"]["error_code"] == "ERR_LLM_CONNECTION"
    assert res["fallback_reason"]["stages_completed"] == 0     # rewrite 就挂了
    assert res["degrade_hint"] and "ERR_LLM_CONNECTION" in res["degrade_hint"]
    assert res["error"] is None
    rows = read_accounting(cfg)
    assert rows[0]["fallback"] is True


def test_real_llmerror_from_local_llm_is_normalized(patched, monkeypatch):
    """回归：上游 local_llm 抛的是 LLMError（非 OrchestratorError），必须照样触发回退。"""
    sys.path.insert(0, r"C:\Users\admin\AppData\Local\hermes\kanban\workspaces\t_d2ff1be1")
    from local_llm.errors import llm_connection

    monkeypatch.setattr(orch, "_rewrite", stub_rewrite(err=llm_connection("端口不通")))
    cfg = make_cfg(patched["tmp_path"])
    res = orch.handle_request(REQ, cfg=cfg)
    assert res["fallback"] is True
    assert res["fallback_reason"]["error_code"] == "ERR_LLM_CONNECTION"
    assert res["reply"] is not None


# ── 场景 3：codex 失败 → 自动回退 DeepSeek ─────────────────────────

def test_codex_failure_falls_back(patched, monkeypatch):
    from codegen_orchestrator.errors import OrchestratorError

    monkeypatch.setattr(orch, "_generate",
                        stub_generate(err=OrchestratorError("Codex OAuth 无效", code="ERR_CODEX_AUTH")))
    cfg = make_cfg(patched["tmp_path"])
    res = orch.handle_request(REQ, cfg=cfg)
    assert res["fallback"] is True
    assert res["fallback_reason"]["stage"] == "generate"
    assert res["fallback_reason"]["error_code"] == "ERR_CODEX_AUTH"
    assert res["fallback_reason"]["stages_completed"] == 1     # rewrite 已成功
    assert res["reply"] is not None
    # rewrite 阶段已记账 ok
    assert res["stages"][0]["status"] == "ok"
    assert res["stages"][1]["status"] == "error"


# ── 场景 4：同时失败 → ERR_FALLBACK_FAILED，绝不静默 ───────────────

def test_both_fail_returns_error(patched, monkeypatch):
    from codegen_orchestrator.errors import OrchestratorError

    monkeypatch.setattr(orch, "_rewrite",
                        stub_rewrite(err=OrchestratorError("连不上 Ollama", code="ERR_LLM_CONNECTION")))
    monkeypatch.setattr(orch, "fallback_to_deepseek",
                        lambda *a, **k: (_ for _ in ()).throw(FallbackFailedError("DeepSeek 上游挂了")))
    cfg = make_cfg(patched["tmp_path"])
    res = orch.handle_request(REQ, cfg=cfg)
    assert res["handled"] is True
    assert res["fallback"] is True
    assert res["reply"] is None
    assert res["error"] is not None
    assert res["error"]["code"] == "ERR_FALLBACK_FAILED"       # 错误上报，不吞
    assert res["error"]["request_id"] is not None


# ── 旁路 / 路由模式 ────────────────────────────────────────────────

def test_bypass_when_disabled(patched):
    cfg = make_cfg(patched["tmp_path"], CODEGEN_ORCHESTRATOR_ENABLED="false")
    res = orch.handle_request(REQ, cfg=cfg)
    assert res["handled"] is False and res["route"] == "bypass"
    assert res["reply"] is None


def test_non_coding_request_not_handled(patched):
    cfg = make_cfg(patched["tmp_path"])
    res = orch.handle_request("今天天气怎么样？", cfg=cfg)
    assert res["handled"] is False and res["route"] == "default"


def test_force_coding_overrides_classifier(patched):
    cfg = make_cfg(patched["tmp_path"])
    res = orch.handle_request("今天天气怎么样？", options={"force_coding": True}, cfg=cfg)
    assert res["handled"] is True and res["route"] == "qwen_codex"


def test_direct_deepseek_mode(patched):
    cfg = make_cfg(patched["tmp_path"], CODEGEN_ROUTE_MODE="direct_deepseek")
    res = orch.handle_request(REQ, cfg=cfg)
    assert res["handled"] is True
    assert res["route"] == "direct_deepseek"
    assert res["fallback"] is False
    assert "mock 兜底" in res["reply"]
    assert res["stages"] == []                                  # 不过链


# ── 降级策略 ───────────────────────────────────────────────────────

def test_rewrite_fallback_raw_to_codex(patched, monkeypatch):
    """rewrite 失败 + REWRITE_FALLBACK=raw_to_codex → 原始消息直接进 Codex。"""
    from codegen_orchestrator.errors import OrchestratorError

    monkeypatch.setattr(orch, "_rewrite",
                        stub_rewrite(err=OrchestratorError("Ollama 未启动", code="ERR_LLM_CONNECTION")))
    seen = {}

    def _gen(prompt, context, cfg, request_id, options=None):
        seen["prompt"] = prompt
        return stub_generate()(prompt, context, cfg, request_id, options)
    monkeypatch.setattr(orch, "_generate", _gen)
    cfg = make_cfg(patched["tmp_path"], REWRITE_FALLBACK="raw_to_codex")
    res = orch.handle_request(REQ, cfg=cfg)
    assert seen["prompt"] == REQ                                # 原文透传给 Codex
    assert res["fallback"] is False                             # 没整链回退，链路继续
    assert res["stages"][0]["status"] == "degraded"
    assert "已为你写好" in res["reply"]


def test_polish_failure_show_raw(patched, monkeypatch):
    from codegen_orchestrator.errors import OrchestratorError

    monkeypatch.setattr(orch, "_polish",
                        stub_polish(err=OrchestratorError("润色超时", code="ERR_LLM_TIMEOUT")))
    cfg = make_cfg(patched["tmp_path"], POLISH_FAILED_POLICY="show_raw")
    res = orch.handle_request(REQ, cfg=cfg)
    assert res["fallback"] is False                             # 不整链回退，展示原始代码
    assert "print('hello')" in res["reply"]
    assert res["stages"][2]["status"] == "degraded"


def test_polish_incomplete_show_raw(patched, monkeypatch):
    """complete=false（代码块缺失）→ show_raw 降级展示。"""
    monkeypatch.setattr(orch, "_polish", stub_polish(message="没有代码块", complete=False))
    cfg = make_cfg(patched["tmp_path"], POLISH_FAILED_POLICY="show_raw")
    res = orch.handle_request(REQ, cfg=cfg)
    assert res["fallback"] is False
    assert "print('hello')" in res["reply"]


def test_polish_failure_full_chain_fallback(patched, monkeypatch):
    from codegen_orchestrator.errors import OrchestratorError

    monkeypatch.setattr(orch, "_polish",
                        stub_polish(err=OrchestratorError("润色挂了", code="ERR_LLM_SCHEMA")))
    cfg = make_cfg(patched["tmp_path"], POLISH_FAILED_POLICY="full_chain")
    res = orch.handle_request(REQ, cfg=cfg)
    assert res["fallback"] is True
    assert res["fallback_reason"]["stages_completed"] == 2


# ── 兜底凭证 / HTTP 级 ─────────────────────────────────────────────

def test_fallback_credentials_error_when_no_key(patched):
    """FALLBACK_PROVIDER=deepseek 且无 key → ERR_FALLBACK_CREDENTIALS 明确指引。"""
    from codegen_orchestrator.errors import OrchestratorError

    import codegen_orchestrator.orchestrator as orch2

    orig_rewrite = orch2._rewrite
    orch2._rewrite = stub_rewrite(err=OrchestratorError("x", code="ERR_LLM_CONNECTION"))
    try:
        # 显式清空 key（含 env 文件里的 FALLBACK_DEEPSEEK_API_KEY），避免真实调用
        cfg = make_cfg(patched["tmp_path"], FALLBACK_PROVIDER="deepseek",
                       FALLBACK_DEEPSEEK_API_KEY="")
        import os
        old = os.environ.pop("DEEPSEEK_API_KEY", None)
        try:
            res = orch2.handle_request(REQ, cfg=cfg)
        finally:
            if old is not None:
                os.environ["DEEPSEEK_API_KEY"] = old
        assert res["error"] is not None
        assert res["error"]["code"] == "ERR_FALLBACK_CREDENTIALS"
    finally:
        orch2._rewrite = orig_rewrite


def test_resolve_api_key_from_env(monkeypatch):
    # 清掉 env 文件里的 FALLBACK_DEEPSEEK_API_KEY（HERMES_HOME 指向 AppData 下的 codegen.env）
    monkeypatch.setenv("DEEPSEEK_API_KEY", "***")
    cfg = make_cfg("/tmp", FALLBACK_PROVIDER="deepseek", FALLBACK_DEEPSEEK_API_KEY="")
    assert resolve_deepseek_api_key(cfg) == "***"
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert resolve_deepseek_api_key(cfg) is None


class _DeepSeekStubHandler(BaseHTTPRequestHandler):
    """本地 DeepSeek 桩：校验请求体，返回标准 usage。"""
    captured = {}
    scripted = None  # list of responses, consumed in order (测试用)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).captured = body
        if type(self).scripted:
            resp = type(self).scripted.pop(0)
        else:
            resp = {
                "id": "chatcmpl-stub",
                "model": body.get("model", "deepseek-v4-flash"),
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "这是 DeepSeek 桩的回复"}}],
                "usage": {"prompt_tokens": 123, "completion_tokens": 45, "total_tokens": 168},
            }
        data = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def deepseek_stub_server():
    server = HTTPServer(("127.0.0.1", 0), _DeepSeekStubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_deepseek_http_call(deepseek_stub_server):
    """真实 HTTP 层：请求格式 + usage 解析（无需真实 DeepSeek key）。"""
    cfg = make_cfg("/tmp", FALLBACK_BASE_URL=deepseek_stub_server, FALLBACK_PROVIDER="deepseek")
    msg, used = _call_deepseek("写个脚本", "sk-test", "deepseek-v4-flash",
                               4096, 0.7, 30, cfg)
    assert msg == "这是 DeepSeek 桩的回复"
    assert used == {"input": 123, "output": 45}
    assert _DeepSeekStubHandler.captured["model"] == "deepseek-v4-flash"
    assert _DeepSeekStubHandler.captured["messages"][0]["role"] == "user"


def test_fallback_via_stub_server(deepseek_stub_server, patched, monkeypatch):
    """端到端兜底走真实 HTTP 桩（FALLBACK_PROVIDER=deepseek + 本地桩）。"""
    from codegen_orchestrator.errors import OrchestratorError

    monkeypatch.setattr(orch, "_rewrite",
                        stub_rewrite(err=OrchestratorError("Ollama 挂了", code="ERR_LLM_CONNECTION")))
    cfg = make_cfg(patched["tmp_path"], FALLBACK_BASE_URL=deepseek_stub_server,
                   FALLBACK_PROVIDER="deepseek")
    import os
    old = os.environ.pop("DEEPSEEK_API_KEY", None)
    try:
        os.environ["DEEPSEEK_API_KEY"] = "sk-test-stub"
        res = orch.handle_request(REQ, cfg=cfg)
    finally:
        if old is not None:
            os.environ["DEEPSEEK_API_KEY"] = old
        else:
            os.environ.pop("DEEPSEEK_API_KEY", None)
    assert res["fallback"] is True
    assert res["reply"] == "这是 DeepSeek 桩的回复"


def test_reasoning_budget_exhaustion_retries_with_bigger_budget(deepseek_stub_server):
    """回归（E2E 联调发现，t_c9b1c609）：deepseek-v4-flash 推理预算耗尽
    （finish_reason=length、content 空、有 reasoning_content）→ 放大预算重试，
    不能直接报 ERR_FALLBACK_FAILED。"""
    _DeepSeekStubHandler.scripted = [
        {
            "id": "chatcmpl-stub-1",
            "model": "deepseek-v4-flash",
            "choices": [{"index": 0, "finish_reason": "length",
                         "message": {"role": "assistant", "content": "",
                                     "reasoning_content": "reasoning consumes all budget..."}}],
            "usage": {"prompt_tokens": 121, "completion_tokens": 4096, "total_tokens": 4217},
        },
        {
            "id": "chatcmpl-stub-2",
            "model": "deepseek-v4-flash",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "重试后的完整回复"}}],
            "usage": {"prompt_tokens": 121, "completion_tokens": 512, "total_tokens": 633},
        },
    ]
    try:
        cfg = make_cfg("/tmp", FALLBACK_BASE_URL=deepseek_stub_server,
                       FALLBACK_PROVIDER="deepseek", FALLBACK_DEEPSEEK_API_KEY="sk-test-stub")
        fb = fallback_to_deepseek("写个 bash 部署脚本", reason=None,
                                  options={"show_degrade_hint": False}, cfg=cfg)
        assert fb["message"] == "重试后的完整回复"
        # 第二次请求 max_tokens 应放大（>=16384）
        assert _DeepSeekStubHandler.captured["max_tokens"] >= 16384
        assert fb["used_tokens"] == {"input": 121, "output": 512}
    finally:
        _DeepSeekStubHandler.scripted = None


# ── 分类器 / 记账 ──────────────────────────────────────────────────

def test_classifier_extra_keywords():
    coding, matched = is_coding_request("帮我写个批处理", ["批处理"])
    assert coding is True and "批处理" in matched


def test_estimate_formula():
    est = estimate_deepseek_tokens("写个脚本" * 10, [100, 200, 300])
    assert est["input_est"] == int(len("写个脚本" * 10) * 0.7)
    assert est["output_est"] == int(600 * 0.85)
    assert est["total"] == est["input_est"] + est["output_est"]


def test_stats_summary(tmp_path):
    cfg = make_cfg(tmp_path)
    for i in range(3):
        write_accounting_line(cfg, request_id=f"r{i}", route="qwen_codex", fallback=False,
                              stages=[{"stage": "rewrite", "status": "ok", "latency_ms": 100, "output_tokens": 50}],
                              user_message="写个脚本")
    write_accounting_line(cfg, request_id="r9", route="fallback", fallback=True,
                          stages=[{"stage": "rewrite", "status": "error"}], user_message="写个脚本",
                          fallback_reason={"stage": "rewrite", "error_code": "ERR_LLM_CONNECTION"})
    s = summarize_accounting(cfg)
    assert s["requests"] == 4
    assert s["chain_ok"] == 3
    assert s["fallback_count"] == 1
    assert s["chain_ratio"] == pytest.approx(0.75)
    assert s["deepseek_tokens_saved"] > 0
    assert s["avg_stage_latency_ms"] == 100.0
