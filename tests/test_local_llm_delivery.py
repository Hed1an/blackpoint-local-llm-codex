from __future__ import annotations

from local_llm.config import Config, load_config
from local_llm import service


def test_local_llm_defaults_use_4b_and_configurable_temperatures():
    cfg = Config(load_config())

    assert cfg.model == "qwen3-vl:4b"
    assert cfg.rewrite_temperature == 0.1
    assert cfg.polish_temperature == 0.4


def test_parse_required_json_retries_non_length_schema_failure_at_low_temperature(monkeypatch):
    cfg = Config(load_config())
    temperatures = []

    def fake_retry_call(messages, cfg, *, timeout_s, max_tokens, temperature, retries, backoff=(1, 2), think=None):
        temperatures.append(temperature)
        return '{"prompt": "Do the task", "language_hint": "python", "rewritten": true}', "stop", "mock", {}, 1

    monkeypatch.setattr(service, "_retry_call", fake_retry_call)

    parsed, model, usage, attempts, final_max_tokens = service._parse_required_json(
        "not json",
        "stop",
        cfg,
        field_hint="rewrite_prompt",
        max_tokens=256,
        temperature=0.7,
        timeout_s=30,
        messages_template=lambda mt: [{"role": "user", "content": f"max={mt}"}],
    )

    assert parsed["prompt"] == "Do the task"
    assert model == "mock"
    assert usage == {}
    assert attempts == 2
    assert final_max_tokens == 256
    assert temperatures == [0.0]
