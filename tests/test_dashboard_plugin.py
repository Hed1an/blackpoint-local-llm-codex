from __future__ import annotations

import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "codegen-dashboard"


def test_dashboard_plugin_manifest_and_files_exist():
    manifest = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))

    assert manifest["name"] == "codegen-dashboard"
    assert manifest["version"] == "0.1.0"
    assert manifest["skills"] == "./skills/"
    assert manifest["mcpServers"] == "./.mcp.json"
    assert "打开 codegen 可视化面板" in manifest["interface"]["defaultPrompt"]

    assert (PLUGIN / ".mcp.json").is_file()
    assert (PLUGIN / "skills" / "codegen-dashboard" / "SKILL.md").is_file()
    assert (PLUGIN / "scripts" / "dashboard_server.py").is_file()
    assert (PLUGIN / "assets" / "dashboard.html").is_file()


def test_dashboard_health_uses_generic_model_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("FALLBACK_PROVIDER", "mock")
    monkeypatch.setenv("ORCH_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("CODE_X_MODEL", "gpt-5.5")
    monkeypatch.setenv("CODE_X_REASONING_EFFORT", "medium")

    module_path = PLUGIN / "scripts" / "dashboard_server.py"
    spec = importlib.util.spec_from_file_location("dashboard_server_test", module_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    health = module._health()

    assert health["ok"] is True
    assert health["config"]["fallback_configured"] is True
    assert health["config"]["codex_model"] == "gpt-5.5"
    assert health["config"]["codex_reasoning_effort"] == "medium"
    assert health["config"]["log_dir"] == str(tmp_path)
