from __future__ import annotations

import os
from pathlib import Path

import pytest


_ENV_KEYS = [
    "CODEGEN_ORCHESTRATOR_ENABLED",
    "CODEGEN_ROUTE_MODE",
    "CODEGEN_KEYWORDS",
    "CODEGEN_CLASSIFY_LOCAL",
    "CODEGEN_TOKEN_ACCOUNTING",
    "CODEGEN_DEBUG_LOG",
    "CODEGEN_SHOW_DEGRADE_HINT",
    "CODE_X_BACKEND",
    "CODE_X_MODE",
    "FALLBACK_PROVIDER",
    "FALLBACK_DEEPSEEK_API_KEY",
    "DEEPSEEK_API_KEY",
    "LOCAL_LLM_PACKAGE_DIR",
    "LOCAL_LLM_USE_SERVICE",
]


@pytest.fixture(autouse=True)
def isolate_codegen_env(monkeypatch):
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def pytest_configure(config):
    test_home = Path.cwd() / "work" / "pytest-home"
    test_home.mkdir(parents=True, exist_ok=True)
    os.environ["HERMES_HOME"] = str(test_home)
