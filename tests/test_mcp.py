"""MCP 服务器协议测试 — 以子进程方式启动 mcp_server.py，走真实 stdio JSON-RPC。

覆盖：initialize 握手 → notifications/initialized → tools/list → tools/call
（codegen_classify 离线可跑；codegen_handle 用 mock 兜底配置的临时 codegen.env）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO_DIR = HERE.parent
ORCH_DIR = REPO_DIR / "orchestrator"
SERVICES_DIR = REPO_DIR / "services"
SERVER = ORCH_DIR / "codegen_orchestrator" / "mcp_server.py"


class McpClient:
    """极简 MCP stdio 客户端（测试用）。读响应带超时，防止挂死的服务器拖垮测试。"""

    def __init__(self, env_extra: dict | None = None):
        env = dict(os.environ)
        env["PYTHONPATH"] = (
            str(ORCH_DIR) + os.pathsep + str(SERVICES_DIR) + os.pathsep + env.get("PYTHONPATH", "")
        )
        if env_extra:
            env.update(env_extra)
        self.proc = subprocess.Popen(
            [sys.executable, str(SERVER)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, text=True, encoding="utf-8",
        )
        self._next_id = 0

    def send(self, method: str, params: dict | None = None, notify: bool = False,
             timeout: float = 30.0) -> dict | None:
        self._next_id += 1
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            msg["id"] = self._next_id
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        if notify:
            return None
        return self._read_line(timeout)

    def _read_line(self, timeout: float) -> dict:
        import queue
        import threading

        q: queue.Queue = queue.Queue()

        def reader():
            try:
                line = self.proc.stdout.readline()
                q.put(line if line else None)
            except Exception:
                q.put(None)

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            self.proc.kill()
            raise TimeoutError(f"MCP 服务器 {timeout}s 无响应")
        line = q.get()
        if line is None:
            raise EOFError("MCP 服务器 stdout 已关闭")
        return json.loads(line)

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


@pytest.fixture
def mcp(tmp_path):
    client = McpClient(env_extra={
        "CODEGEN_TOKEN_ACCOUNTING": "false",
        "FALLBACK_PROVIDER": "mock",
        "LOCAL_LLM_BASE_URL": "http://127.0.0.1:1",  # 不可达 → 快速走兜底，不真调 Ollama
        "LOCAL_LLM_TIMEOUT_S": "5",
        "ORCH_LOG_DIR": str(tmp_path / "logs"),
    })
    yield client
    client.close()


def test_handshake_and_tools_list(mcp):
    r = mcp.send("initialize", {"protocolVersion": "2024-11-05",
                                "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
    assert r["result"]["serverInfo"]["name"] == "codegen-orchestrator"
    assert "tools" in r["result"]["capabilities"]
    mcp.send("notifications/initialized", notify=True)
    r = mcp.send("tools/list")
    names = [t["name"] for t in r["result"]["tools"]]
    assert names == ["codegen_handle", "codegen_classify", "codegen_stats", "codegen_health"]


def test_ping(mcp):
    r = mcp.send("ping")
    assert r["result"] == {}


def test_tools_call_classify(mcp):
    r = mcp.send("tools/call", {"name": "codegen_classify",
                                "arguments": {"message": "写一个python脚本压缩图片"}})
    assert r["result"]["isError"] is False
    payload = json.loads(r["result"]["content"][0]["text"])
    assert payload["coding"] is True


def test_tools_call_classify_non_coding(mcp):
    r = mcp.send("tools/call", {"name": "codegen_classify",
                                "arguments": {"message": "今天天气怎么样"}})
    payload = json.loads(r["result"]["content"][0]["text"])
    assert payload["coding"] is False


def test_tools_call_handle_mock(mcp):
    """handle 在本地 LLM 不可达时自动兜底（FALLBACK_PROVIDER=mock），必须有 handled 结果。"""
    r = mcp.send("tools/call", {"name": "codegen_handle",
                                "arguments": {"user_message": "写一个脚本"}})
    payload = json.loads(r["result"]["content"][0]["text"])
    assert payload["handled"] is True
    assert payload["fallback"] is True
    assert payload["reply"] is not None


def test_unknown_tool_error(mcp):
    r = mcp.send("tools/call", {"name": "no_such_tool", "arguments": {}})
    assert r["error"]["code"] == -32602


def test_bad_args_error(mcp):
    r = mcp.send("tools/call", {"name": "codegen_classify", "arguments": {}})
    assert r["result"]["isError"] is True


def test_unknown_method_error(mcp):
    r = mcp.send("whatever/method")
    assert r["error"]["code"] == -32601
