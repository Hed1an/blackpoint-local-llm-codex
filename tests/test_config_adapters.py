from __future__ import annotations

from pathlib import Path

from codex_bridge.config import CodexBridgeConfig
from codegen_orchestrator.config import Config, load_config


def test_orchestrator_defaults_are_public_and_generic():
    cfg = Config(load_config({"HERMES_HOME": ""}))

    assert cfg.local_llm_package_dir == "./services"
    assert cfg.raw["CODE_X_MODEL"] == "gpt-5.5"
    assert cfg.raw["CODE_X_REASONING_EFFORT"] == "medium"


def test_codex_model_and_reasoning_are_configurable():
    cfg = CodexBridgeConfig.from_env({
        "CODE_X_MODEL": "gpt-5.5",
        "CODE_X_REASONING_EFFORT": "high",
    })

    assert cfg.model == "gpt-5.5"
    assert cfg.reasoning_effort == "high"
    assert cfg.chatgpt_codex_model == "gpt-5.5"
    assert cfg.openai_chat_model == "gpt-5.5"


def test_execution_paths_are_documented():
    docs = Path("docs/execution-paths.md").read_text(encoding="utf-8")
    readme = Path("README.md").read_text(encoding="utf-8")

    assert "CODEGEN_ROUTE_MODE=direct_codex" in docs
    assert "CODEGEN_ROUTE_MODE=qwen_codex" in docs
    assert "local LLM rewrites the request" in docs
    assert "local_llm.polish_response" in docs
    assert "Codex receives the original request" in docs
    assert "Hermes input -> codegen -> Codex -> Hermes response" in readme
