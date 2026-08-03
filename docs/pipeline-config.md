# codegen pipeline — 配置参考与命令手册

## 环境变量(全部可选,括号为默认值)

```dotenv
# ── 总开关 / 路由 ─────────────────────────────────────────────
CODEGEN_ORCHESTRATOR_ENABLED=true          # false=完全旁路,走 Hermes 默认模型
CODEGEN_ROUTE_MODE=direct_codex            # direct_codex(快,默认)| qwen_codex(省token)| direct_deepseek | auto

# ── 本地 LLM(local_llm 服务;qwen_codex 模式才需要)────────────
LOCAL_LLM_BASE_URL=http://127.0.0.1:11434/v1   # Ollama OpenAI 兼容端点
LOCAL_LLM_MODEL=qwen3-vl:latest
LOCAL_LLM_API_KEY=local-dummy
LOCAL_LLM_SERVICE_PORT=8321
LOCAL_LLM_TIMEOUT_S=180                     # 本机实测单次 30~50s,留足余量
LOCAL_LLM_MAX_TOKENS=2048                   # 推理模型:预算要含 reasoning+正文(健康检查 ≥512)
LOCAL_LLM_API_STYLE=ollama_chat             # ollama_chat 原生 /api/chat(think 参数生效)| openai
LOCAL_LLM_THINK=false                       # false=关闭思考加速(实测 113s→41s)
LOCAL_LLM_KEEP_ALIVE=8760h                  # 模型常驻防卸载(/api/chat 不接受裸 -1)

# ── Codex bridge ──────────────────────────────────────────────
CODE_X_BACKEND=codex_cli                    # codex_cli | openai_chat | chatgpt_codex | mock
CODE_X_MODE=live                            # live | mock(mock=示例代码,无需凭证)
CODE_X_MAX_TOKENS=8192
CODE_X_TIMEOUT_S=300
CODE_X_TRUNCATED_POLICY=retry_once

# ── 兜底 ──────────────────────────────────────────────────────
FALLBACK_MODEL_PROVIDER=deepseek
FALLBACK_MODEL=deepseek-v4-flash
REWRITE_FALLBACK=full_chain                 # full_chain | raw_to_codex
POLISH_FAILED_POLICY=show_raw
CODEGEN_SHOW_DEGRADE_HINT=true

# ── 分类 / 记账 / 日志 ────────────────────────────────────────
CODEGEN_KEYWORDS=                           # 追加分类关键字,逗号分隔
CODEGEN_CLASSIFY_LOCAL=false                # true=用本地模型分类(+~1s)
CODEGEN_TOKEN_ACCOUNTING=true
CODEGEN_DEBUG_LOG=false                     # true 会写改写后的 prompt(含代码,慎开)
ORCH_LOG_DIR=~/.hermes/logs/codegen
```

配置文件读取位置:`$HERMES_HOME/codegen.env`(本机 codex profile 与基础 home 各一份)。
进程环境变量 > codegen.env > 内置默认值。

## 分类关键字(内置,0 token)

命中任一正则即编程类请求:写/实现/生成代码、修 bug、重构、算法、正则、API 集成、
部署/dockerfile/shell、测试用例。可用 `CODEGEN_KEYWORDS` 追加。

## DeepSeek key 解析顺序(deepseek.py)

1. 进程环境变量 `DEEPSEEK_API_KEY`
2. codegen.env `FALLBACK_DEEPSEEK_API_KEY`
3. codegen.env `DEEPSEEK_API_KEY`
4. auth.json `credential_pool.deepseek[]` 的明文 `secret`/`api_key` 字段
   (本机条目只有 fingerprint → 第 4 步永远解析不到 → 依赖 1-3)

## Codex 后端对比(本机实测)

| 后端 | 方式 | 本机状态 |
|---|---|---|
| codex_cli | 子进程 `codex exec`(需 git 仓库;gateway 场景加 `--sandbox danger-full-access`) | ✅ CLI 0.146.0 |
| openai_chat | 直连 chat.completions(OAuth token) | ❌ 403(凭证是 chatgpt 模式) |
| chatgpt_codex | GPT Plus 网页会话(gpt-5.5) | ✅ |
| mock | 示例代码,无需凭证 | ✅ |

## 常用命令

```bash
codegen "写一个 Python 脚本..."                       # 完整流水线(默认 direct_codex)
codegen --help
codegen classify "请求"                               # 是否编程类(0 token)
codegen stats --since 7                               # 节约的 DeepSeek token 汇总
codegen health                                        # 链路健康检查

# 单组件
codegen-bridge generate "Write hello world in python" --backend mock   # bridge 单独用
qwen-vl rewrite "..."                                 # local_llm CLI(rewrite/polish)
./qwen-vl serve                                       # local_llm HTTP 服务

# kanban
hermes kanban create "<task>" --assignee <profile> [--workspace dir:/abs/path] [--parent <id>]
hermes kanban list / show <id> / runs <id> / log <id> --tail 3000
hermes kanban watch                                   # 看板实时事件
hermes kanban dispatch --dry-run                      # 预览一次派工
hermes gateway start                                  # 调度器宿主(60s 一次)
```

## E2E 验收清单

1. Ollama + local_llm 就绪 → 编程请求返回本地模型润色的中文回复(含完整代码块)
2. 杀掉 Ollama → 自动兜底 DeepSeek,记账 `fallback=true`
3. `CODE_X_MODE=mock`(或删凭证)→ 自动兜底
4. `CODEGEN_ORCHESTRATOR_ENABLED=false` → 与原生 Hermes 行为完全一致(旁路)
5. 跑 5 类请求 → `codegen stats` / 记账 JSONL 对比 → 节约报告
   (实测单请求走链 ≈ 节约 3547 DeepSeek token)
