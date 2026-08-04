"""凭证解析 — routing.md §5 凭证接入。

openai_chat / chatgpt_codex 后端凭证源探测顺序:
  1. env OPENAI_API_KEY
  2. ~/.codex/auth.json (Codex CLI 凭证):
       auth_mode=chatgpt/oauth 时 tokens.access_token 有效;
       401 或 last_refresh 过久时可经 refresh_token 刷新 (auth.openai.com/oauth/token)。
  3. 都没有 → ERR_CODEX_AUTH。

安全: 本模块绝不把 token 写入日志/JSONL; auth.json 回写采用原子替换。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .config import CodexBridgeConfig
from .errors import CodexAuthError

# 实测: ChatGPT OAuth access_token 有效期约 30 天; 距 last_refresh 超过该阈值时主动刷新
ACCESS_TOKEN_MAX_AGE_S = 30 * 24 * 3600


@dataclass
class CodexAuth:
    """~/.codex/auth.json 的解析结果 (不含敏感值外传)。"""

    auth_mode: str | None
    has_api_key: bool
    has_access_token: bool
    has_refresh_token: bool
    last_refresh: str | None
    access_token: str | None = None
    refresh_token: str | None = None

    @property
    def usable(self) -> bool:
        return bool(self.access_token)


def load_codex_auth(config: CodexBridgeConfig | None = None) -> CodexAuth | None:
    """读取 ~/.codex/auth.json; 文件不存在返回 None。"""
    cfg = config or CodexBridgeConfig.from_env()
    path: Path = cfg.auth_file
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    tokens = raw.get("tokens") or {}
    return CodexAuth(
        auth_mode=raw.get("auth_mode"),
        has_api_key=bool(raw.get("OPENAI_API_KEY")),
        has_access_token=bool(tokens.get("access_token")),
        has_refresh_token=bool(tokens.get("refresh_token")),
        last_refresh=raw.get("last_refresh"),
        access_token=tokens.get("access_token"),
        refresh_token=tokens.get("refresh_token"),
    )


def resolve_credentials(config: CodexBridgeConfig | None = None) -> dict:
    """返回 {kind: 'api_key'|'oauth', token: str} 或抛出 CodexAuthError。

    kind='api_key'  → 可直接用于 api.openai.com (openai_chat 后端)。
    kind='oauth'    → 用于 chatgpt.com 后端 API (chatgpt_codex 后端);
                      用于 api.openai.com 会被 403 (实测, 见 README)。
    """
    cfg = config or CodexBridgeConfig.from_env()
    api_key = os.environ.get("OPENAI_API_KEY")
    if api_key:
        return {"kind": "api_key", "token": api_key}

    auth = load_codex_auth(cfg)
    if auth and auth.usable:
        return {"kind": "oauth", "token": auth.access_token}

    raise CodexAuthError(
        "未找到可用凭证: 请设置 OPENAI_API_KEY, 或确保 ~/.codex/auth.json 含有效 OAuth token"
        "(运行 `codex login` 生成; 或直接使用 codex_cli 后端由 CLI 自动处理凭证)。"
    )


def _parse_last_refresh(value: str | None) -> float | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def needs_refresh(auth: CodexAuth) -> bool:
    """access_token 是否已过期/接近过期 (基于 last_refresh 启发式)。"""
    ts = _parse_last_refresh(auth.last_refresh)
    if ts is None:
        return False  # 无法判断时交给 401 触发刷新
    return (time.time() - ts) > ACCESS_TOKEN_MAX_AGE_S


def refresh_access_token(
    config: CodexBridgeConfig | None = None,
    *,
    _http_post=None,
) -> dict:
    """用 refresh_token 刷新 OAuth token, 原子写回 auth.json。

    端点/客户端 ID 与官方 Codex CLI 一致 (auth.openai.com/oauth/token,
    client_id=app_EMoamEEZ73f0CkXaXp7hrann)。返回 {"kind":"oauth","token": <新 access_token>}。

    _http_post: 可注入的 POST 函数 (返回 (status, json)) 便于测试; 缺省用 urllib。
    """
    cfg = config or CodexBridgeConfig.from_env()
    auth = load_codex_auth(cfg)
    if not auth or not auth.refresh_token:
        raise CodexAuthError("无 refresh_token, 无法刷新 OAuth 凭证; 请运行 `codex login` 重新登录。")

    body = json.dumps(
        {
            "grant_type": "refresh_token",
            "refresh_token": auth.refresh_token,
            "client_id": cfg.oauth_client_id,
        }
    ).encode("utf-8")

    if _http_post is None:
        req = urllib.request.Request(cfg.refresh_token_url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                status = resp.status
        except urllib.error.HTTPError as e:
            raise CodexAuthError(f"OAuth 刷新失败 (HTTP {e.code})") from e
        except urllib.error.URLError as e:
            raise CodexAuthError(f"OAuth 刷新网络错误: {e.reason}") from e
    else:
        status, data = _http_post(cfg.refresh_token_url, body)

    if status not in (200, 201) or not data.get("access_token"):
        raise CodexAuthError(f"OAuth 刷新失败 (HTTP {status}): {str(data)[:120]}")

    # 原子回写 auth.json (保留其余字段)
    path: Path = cfg.auth_file
    try:
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        tokens = raw.setdefault("tokens", {})
        tokens["access_token"] = data["access_token"]
        if data.get("refresh_token"):
            tokens["refresh_token"] = data["refresh_token"]
        if data.get("id_token"):
            tokens["id_token"] = data["id_token"]
        raw["last_refresh"] = datetime.now(timezone.utc).isoformat()
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(raw, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:  # 写不回去不影响本次调用, 但提示
        raise CodexAuthError(f"OAuth 刷新成功但无法写回 auth.json: {e}") from e

    return {"kind": "oauth", "token": data["access_token"]}


def ensure_oauth_token(
    config: CodexBridgeConfig | None = None, *, _http_post=None
) -> str:
    """返回可用的 OAuth access_token; 过期则先刷新, 再失败抛 ERR_CODEX_AUTH。"""
    cfg = config or CodexBridgeConfig.from_env()
    auth = load_codex_auth(cfg)
    if not auth or not auth.usable:
        raise CodexAuthError("~/.codex/auth.json 无有效 OAuth token; 请运行 `codex login`。")
    if needs_refresh(auth):
        return refresh_access_token(cfg, _http_post=_http_post)["token"]
    return auth.access_token


def credential_available(backend: str, config: CodexBridgeConfig | None = None) -> bool:
    """auto 链路探测: 某后端在当前机器上是否可用。"""
    cfg = config or CodexBridgeConfig.from_env()
    if backend == "codex_cli":
        import shutil

        return shutil.which(cfg.codex_bin) is not None and load_codex_auth(cfg) is not None
    if backend == "openai_chat":
        return bool(os.environ.get("OPENAI_API_KEY"))
    if backend == "chatgpt_codex":
        auth = load_codex_auth(cfg)
        return bool(auth and auth.usable)
    if backend == "mock":
        return True
    return False
