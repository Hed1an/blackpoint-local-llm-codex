from __future__ import annotations

import json
from pathlib import Path

from codegen_orchestrator.cli import main


def test_init_writes_config(tmp_path, capsys):
    target = tmp_path / "codegen.env"

    rc = main(["init", "--path", str(target)])

    assert rc == 0
    assert target.exists()
    assert "LOCAL_LLM_BASE_URL" in target.read_text(encoding="utf-8")
    assert "Wrote" in capsys.readouterr().out


def test_init_does_not_overwrite_without_force(tmp_path):
    target = tmp_path / "codegen.env"
    target.write_text("KEEP=true\n", encoding="utf-8")

    rc = main(["init", "--path", str(target)])

    assert rc == 1
    assert target.read_text(encoding="utf-8") == "KEEP=true\n"


def test_doctor_outputs_json(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("FALLBACK_PROVIDER", "mock")
    monkeypatch.setenv("ORCH_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("LOCAL_LLM_PACKAGE_DIR", str(Path.cwd() / "services"))

    rc = main(["doctor"])

    data = json.loads(capsys.readouterr().out)
    assert rc in (0, 1)
    assert "checks" in data
    assert data["config"]["fallback_provider"] == "mock"
