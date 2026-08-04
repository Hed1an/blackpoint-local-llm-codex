"""配置加载。

优先级（低 → 高）：
  1. 内置默认值（与设计文档 config.example.env 一致）
  2. 环境文件 ~/.hermes/codegen.env（存在时）
  3. 环境文件 <cwd>/codegen.env（存在时）
  4. 进程环境变量（最高）

.env 格式：KEY=VALUE 每行一条，# 注释，支持 export 前缀与行尾注释。
"""

import os
from pathlib import Path

# 内置默认值（2026-08-03 实测：Ollama :11434 已加载 qwen3-vl:latest）
DEFAULTS = {
    "LOCAL_LLM_BASE_URL": "http://127.0.0.1:11434/v1",
    "LOCAL_LLM_MODEL": "qwen3-vl:4b",
    "LOCAL_LLM_API_KEY": "local-dummy",
    "LOCAL_LLM_SERVICE_PORT": "8321",
    "LOCAL_LLM_TIMEOUT_S": "60",          # rewrite 60s / polish 90s（接口级覆盖）
    "LOCAL_LLM_MAX_TOKENS": "2048",       # qwen3-vl 是推理模型：预算要含 reasoning+正文
    "LOCAL_LLM_THINK": "false",           # true=保留思维链输出（仅读 content），false=关闭思考加速
    "LOCAL_LLM_REWRITE_TEMPERATURE": "0.1",
    "LOCAL_LLM_POLISH_TEMPERATURE": "0.4",
    "LOCAL_LLM_API_STYLE": "openai",      # openai=/v1/chat/completions（默认，兼容 vLLM/LM Studio）
                                          # ollama_chat=/api/chat 原生端点（Ollama 专用，think 参数才生效）
    "CODEGEN_TOKEN_ACCOUNTING": "true",
    "CODEGEN_DEBUG_LOG": "false",         # true 时 JSONL 记账会写入改写后的 prompt（默认关，隐私）
    "ORCH_LOG_DIR": "~/.hermes/logs/codegen",
}


def _parse_env_file(path):
    """解析 .env 文件 → dict。格式宽松：KEY=VALUE、# 注释、export 前缀、行尾注释。"""
    result = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return result
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        # 去行尾注释（# 前至少留一个空格，避免切掉值里的 #）
        if " #" in line:
            line = line.split(" #", 1)[0].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        # 去掉可选引号
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            result[key] = value
    return result


def _candidate_env_files():
    home = Path(os.path.expanduser("~"))
    return [home / ".hermes" / "codegen.env", Path.cwd() / "codegen.env"]


def load_config(overrides=None):
    """返回全量配置 dict（字符串值）。overrides 为最高优先级的键值对。"""
    cfg = dict(DEFAULTS)
    for path in _candidate_env_files():
        if path.exists():
            cfg.update(_parse_env_file(path))
    # 进程环境变量覆盖 .env 文件
    for key in DEFAULTS:
        if key in os.environ and os.environ[key] != "":
            cfg[key] = os.environ[key]
    # 显式调用方覆盖（CLI --base-url 等 / 测试注入）
    if overrides:
        cfg.update({k: str(v) for k, v in overrides.items()})
    return cfg


class Config:
    """强类型访问壳：把字符串配置转成服务用到的具体类型。"""

    def __init__(self, cfg=None):
        raw = cfg if cfg is not None else load_config()
        self.raw = raw
        self.base_url = raw["LOCAL_LLM_BASE_URL"].rstrip("/")
        self.model = raw["LOCAL_LLM_MODEL"]
        self.api_key = raw["LOCAL_LLM_API_KEY"]
        self.port = int(raw["LOCAL_LLM_SERVICE_PORT"])
        self.timeout_s = float(raw["LOCAL_LLM_TIMEOUT_S"])
        self.max_tokens = int(raw["LOCAL_LLM_MAX_TOKENS"])
        self.think = str(raw.get("LOCAL_LLM_THINK", "false")).lower() in ("1", "true", "yes")
        self.rewrite_temperature = float(raw.get("LOCAL_LLM_REWRITE_TEMPERATURE", "0.1"))
        self.polish_temperature = float(raw.get("LOCAL_LLM_POLISH_TEMPERATURE", "0.4"))
        self.keep_alive = str(raw.get("LOCAL_LLM_KEEP_ALIVE", "8760h")).strip() or None
        self.api_style = str(raw.get("LOCAL_LLM_API_STYLE", "openai")).lower().strip()
        if self.api_style not in ("openai", "ollama_chat"):
            self.api_style = "openai"
        self.token_accounting = str(raw.get("CODEGEN_TOKEN_ACCOUNTING", "true")).lower() in (
            "1",
            "true",
            "yes",
        )
        self.debug_log = str(raw.get("CODEGEN_DEBUG_LOG", "false")).lower() in ("1", "true", "yes")
        log_dir = str(raw.get("ORCH_LOG_DIR", "~/.hermes/logs/codegen"))
        self.log_dir = os.path.expanduser(log_dir)


