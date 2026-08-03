"""真实链路冒烟测试 — 需要本机 Ollama(qwen3-vl) 与可选 Codex，默认跳过。

运行：CODEGEN_LIVE=1 python -m pytest tests/test_live.py -v -s
场景：
  1. test_live_qwen_rewrite_polish — 真实 qwen3-vl 改写 + 润色（不调 Codex）
  2. test_live_full_chain_mock_codex — 真实 qwen 改写 + mock 生成 + 真实润色
  3. test_live_fallback_trigger — FALLBACK_PROVIDER=mock，断 Codex 后端 → 自动兜底
"""

from __future__ import annotations

import os

import pytest

LIVE = os.environ.get("CODEGEN_LIVE") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="CODEGEN_LIVE=1 才跑真实模型冒烟")


def test_live_qwen_rewrite_polish():
    from codegen_orchestrator.config import Config, load_config
    from codegen_orchestrator.orchestrator import _polish, _rewrite

    cfg = Config(load_config())
    rid = "live-smoke-1"
    rw = _rewrite("写一个python脚本，把文件夹里所有jpg图片压缩到200kb以内", {}, cfg, rid)
    print("\n[rewrite]", rw["prompt"][:200])
    assert rw["prompt"] and "compress" in rw["prompt"].lower()
    po = _polish("print('hello')", "写一个python脚本", "python", cfg, rid)
    print("\n[polish]", po["message"][:200])
    assert po["message"] and po["complete"] is True


def test_live_full_chain_mock_codex():
    from codegen_orchestrator.config import Config, load_config
    from codegen_orchestrator.orchestrator import handle_request

    cfg = Config(load_config({"CODE_X_BACKEND": "mock"}))
    res = handle_request("写一个python脚本，把文件夹里所有jpg图片压缩到200kb以内",
                         options={"backend": "mock"}, cfg=cfg)
    print("\n[chain]", res["route"], res["fallback"], res["stages"])
    assert res["handled"] is True
    assert res["route"] == "qwen_codex" or res["fallback"] is True
    if res["reply"]:
        print("\n[reply]", res["reply"][:400])
