from __future__ import annotations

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
