"""配置加载 — routing.md §3 的环境变量清单（全部可选，缺省有默认值）。

优先级（低 → 高）：
  1. 内置默认值（与 config.example.env 一致）
  2. 环境文件 ~/.hermes/codegen.env（存在时；local_llm / codex_bridge 也会读同一文件）
  3. 进程环境变量（最高）

.env 格式：KEY=VALUE 每行一条，# 注释，支持 export 前缀与行尾注释。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_HERMES_HOME = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))

# Default source-tree location for the local_llm package.
_DEFAULT_LOCAL_LLM_DIR = "./services"

DEFAULTS = {
    # ── 总开关 / 路由 ─────────────────────────────────────────────
    "CODEGEN_ORCHESTRATOR_ENABLED": "true",   # false=完全旁路，走 Hermes 默认模型
    "CODEGEN_ROUTE_MODE": "auto",             # auto | qwen_codex | direct_codex(快) | direct_deepseek
    # ── 本地 qwen3-vl（透传给 local_llm；local_llm 自己也读）────────
    "LOCAL_LLM_BASE_URL": "http://127.0.0.1:11434/v1",
    "LOCAL_LLM_MODEL": "qwen3-vl:latest",
    "LOCAL_LLM_API_KEY": "local-dummy",
    "LOCAL_LLM_SERVICE_PORT": "8321",
    "LOCAL_LLM_TIMEOUT_S": "180",             # 实测单次 30~50s（CPU 推理），留足余量
    "LOCAL_LLM_MAX_TOKENS": "2048",
    "LOCAL_LLM_THINK": "false",
    "LOCAL_LLM_API_STYLE": "ollama_chat",     # Ollama 原生 /api/chat（think 参数才生效）
    "LOCAL_LLM_PACKAGE_DIR": _DEFAULT_LOCAL_LLM_DIR,  # 进程内 import local_llm 的路径
    "LOCAL_LLM_USE_SERVICE": "false",         # true=走 HTTP 服务(8321) 而非进程内 import
    # ── Codex（透传给 codex_bridge；codex_bridge 自己也读）────────
    "CODE_X_BACKEND": "auto",                 # codex_cli | openai_chat | chatgpt_codex | mock | auto
    "CODE_X_MODE": "live",                    # live | mock
    "CODE_X_MAX_TOKENS": "8192",
    "CODE_X_TIMEOUT_S": "300",
    "CODE_X_TRUNCATED_POLICY": "retry_once",
    "CODE_X_MODEL": "gpt-5.5",
    "CODE_X_REASONING_EFFORT": "medium",
    # ── 回退（本编排器实现）────────────────────────────────────────
    "FALLBACK_PROVIDER": "deepseek",          # deepseek | mock（mock=离线测试用）
    "FALLBACK_MODEL_PROVIDER": "deepseek",
    "FALLBACK_MODEL": "deepseek-v4-flash",
    "FALLBACK_BASE_URL": "https://api.deepseek.com/v1",
    "FALLBACK_TIMEOUT_S": "120",
    "FALLBACK_MAX_TOKENS": "4096",
    "FALLBACK_TEMPERATURE": "0.7",
    "REWRITE_FALLBACK": "full_chain",         # full_chain | raw_to_codex
    "POLISH_FAILED_POLICY": "show_raw",       # show_raw | full_chain
    "CODEGEN_SHOW_DEGRADE_HINT": "true",      # 兜底回复开头提示降级原因
    # ── 分类 / 记账 / 日志 ─────────────────────────────────────────
    "CODEGEN_KEYWORDS": "",                   # 追加关键字，逗号分隔（追加进正则）
    "CODEGEN_CLASSIFY_LOCAL": "false",        # true=用本地 qwen3-vl 分类（默认关）
    "CODEGEN_TOKEN_ACCOUNTING": "true",
    "CODEGEN_DEBUG_LOG": "false",             # true 时 JSONL 记录改写后的 prompt（慎开）
    "ORCH_LOG_DIR": "~/.hermes/logs/codegen",
}


def _parse_env_file(path: Path) -> dict:
    result = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return result
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if " #" in line:
            line = line.split(" #", 1)[0].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            result[key] = value
    return result


def load_config(overrides: dict | None = None) -> dict:
    """返回全量配置 dict（字符串值）。overrides 优先级最高（测试注入用）。"""
    cfg = dict(DEFAULTS)
    env_file = _HERMES_HOME / "codegen.env"
    if env_file.exists():
        cfg.update(_parse_env_file(env_file))
    cwd_file = Path.cwd() / "codegen.env"
    if cwd_file.exists():
        cfg.update(_parse_env_file(cwd_file))
    # 进程环境变量覆盖 .env 文件（仅认 DEFAULTS 里声明过的键）
    for key in DEFAULTS:
        if key in os.environ and os.environ[key] != "":
            cfg[key] = os.environ[key]
    if overrides:
        cfg.update({k: str(v) for k, v in overrides.items()})
    return cfg


def _as_bool(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


class Config:
    """强类型访问壳。"""

    def __init__(self, cfg: dict | None = None, *, _env: dict | None = None):
        raw = cfg if cfg is not None else load_config()
        if _env is not None:  # 测试注入：把 _env 当作进程环境
            for k in DEFAULTS:
                if k in _env and _env[k] != "":
                    raw[k] = _env[k]
        self.raw = raw

        self.enabled = _as_bool(raw["CODEGEN_ORCHESTRATOR_ENABLED"])
        self.route_mode = str(raw["CODEGEN_ROUTE_MODE"]).strip().lower()
        if self.route_mode not in ("auto", "qwen_codex", "direct_codex", "direct_deepseek"):
            self.route_mode = "auto"

        # 本地 qwen
        self.local_llm_base_url = raw["LOCAL_LLM_BASE_URL"].rstrip("/")
        self.local_llm_model = raw["LOCAL_LLM_MODEL"]
        self.local_llm_api_key = raw["LOCAL_LLM_API_KEY"]
        self.local_llm_port = int(raw["LOCAL_LLM_SERVICE_PORT"])
        self.local_llm_timeout_s = float(raw["LOCAL_LLM_TIMEOUT_S"])
        self.local_llm_max_tokens = int(raw["LOCAL_LLM_MAX_TOKENS"])
        self.local_llm_think = _as_bool(raw["LOCAL_LLM_THINK"])
        self.local_llm_api_style = str(raw["LOCAL_LLM_API_STYLE"]).strip().lower()
        self.local_llm_package_dir = str(raw["LOCAL_LLM_PACKAGE_DIR"])
        self.local_llm_use_service = _as_bool(raw["LOCAL_LLM_USE_SERVICE"])

        # 回退
        self.fallback_provider = str(raw["FALLBACK_PROVIDER"]).strip().lower()
        self.fallback_model = raw["FALLBACK_MODEL"]
        self.fallback_base_url = raw["FALLBACK_BASE_URL"].rstrip("/")
        self.fallback_timeout_s = float(raw["FALLBACK_TIMEOUT_S"])
        self.fallback_max_tokens = int(raw["FALLBACK_MAX_TOKENS"])
        self.fallback_temperature = float(raw["FALLBACK_TEMPERATURE"])
        self.rewrite_fallback = str(raw["REWRITE_FALLBACK"]).strip().lower()
        self.polish_failed_policy = str(raw["POLISH_FAILED_POLICY"]).strip().lower()
        self.show_degrade_hint = _as_bool(raw["CODEGEN_SHOW_DEGRADE_HINT"])

        # 分类 / 记账
        extra = [k.strip() for k in str(raw.get("CODEGEN_KEYWORDS", "")).split(",") if k.strip()]
        self.extra_keywords = extra
        self.classify_local = _as_bool(raw.get("CODEGEN_CLASSIFY_LOCAL", "false"))
        self.token_accounting = _as_bool(raw.get("CODEGEN_TOKEN_ACCOUNTING", "true"))
        self.debug_log = _as_bool(raw.get("CODEGEN_DEBUG_LOG", "false"))
        self.log_dir = os.path.expanduser(str(raw.get("ORCH_LOG_DIR", "~/.hermes/logs/codegen")))

    # ── 便捷 ──────────────────────────────────────────────────────
    @property
    def auth_json(self) -> Path:
        return Path.home() / ".hermes" / "auth.json"

    def ensure_local_llm_importable(self) -> None:
        """把 local_llm 包目录加入 sys.path（若未安装）。幂等。"""
        pkg_dir = os.path.expanduser(self.local_llm_package_dir)
        if pkg_dir and pkg_dir not in sys.path and Path(pkg_dir).is_dir():
            sys.path.insert(0, pkg_dir)

    @property
    def log_path_today(self) -> Path:
        import datetime

        return Path(self.log_dir) / f"{datetime.date.today():%Y-%m-%d}.jsonl"
