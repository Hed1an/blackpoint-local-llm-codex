# 模型路由配置

目标：**qwen3-vl 优先做语言整理（免费本地）→ Codex/GPT 做代码生成（GPT Plus）→ DeepSeek v4 flash 仅兜底**。
全部通过 env / 配置文件切换，不动 Hermes 内核。

## 1. 路由决策表（auto 模式）

| 输入请求类型 | 路由 | 说明 |
|---|---|---|
| 编程类（写代码/改 bug/脚本/算法/API 集成/正则/重构/测试） | **qwen3-vl 改写 → Codex 生成 → qwen3-vl 润色** | 主链路，DeepSeek 0 消耗 |
| 非编程类（闲聊/知识问答/文本写作/总结） | Hermes 默认模型（DeepSeek v4 flash） | 不过链，避免无谓延迟 |
| 编程类但 qwen3-vl 不可用（连接失败） | 降级：原始消息直接进 Codex（`rewrite_fallback=raw_to_codex`）或整链回退 DeepSeek | 默认整链回退（体验优先）；降级策略可配 |
| 编程类但 Codex 不可用/超时/限流 | **fallback_to_deepseek(原始请求)** | 核心兜底场景 |
| 编程类但润色失败 | 重试一次 → 仍失败则原样展示代码 + 降级说明 | 不整链回退（代码已生成，别浪费） |
| 双失败（qwen + Codex 都挂） | **fallback_to_deepseek**；再失败 → 原始错误上报 | 最终兜底 |
| 总开关关闭（`CODEGEN_ORCHESTRATOR_ENABLED=false`） | 全部走 Hermes 默认模型 | 旁路模式，零开销 |

## 2. 请求分类规则（classifier）

**默认关键字规则（0 延迟、0 token）**，正则命中任一即编程类：

```python
CODE_REQUESTS = [
    r"写.{0,8}(代码|脚本|程序|函数|类|模块|爬虫)",
    r"(实现|编写|生成|创建).{0,10}(函数|脚本|程序|接口|api)",
    r"(修|修复|debug|解决|排查).{0,10}(bug|报错|错误|异常|问题)",
    r"(代码|脚本|编程|coding|代码生成|算法|正则|regex|单元测试|测试用例)",
    r"(重构|refactor|性能优化|优化).{0,6}(代码|函数|程序)",
    r"怎么(用|调用).{0,10}(api|库|包|模块|库函数)",
    r"deploy|部署|dockerfile|shell|bash|powershell|cmd",
]
```
- 关键词可配置：env `CODEGEN_KEYWORDS`（逗号分隔，追加进规则）。
- 可选 `CODEGEN_CLASSIFY_LOCAL=true`：用本地 qwen3-vl 做分类（免费但 +~1s 延迟），默认关。

## 3. 环境变量清单（全部可选，缺省有默认值）

```dotenv
# ── 总开关 ─────────────────────────────────────────────
CODEGEN_ORCHESTRATOR_ENABLED=true          # false=完全旁路，走默认模型
CODEGEN_ROUTE_MODE=auto                    # auto | qwen_codex | direct_deepseek

# ── 本地 qwen3-vl（t_d2ff1be1 用）────────────────────
LOCAL_LLM_BASE_URL=http://127.0.0.1:11434/v1   # 实测: Ollama 兼容端点
LOCAL_LLM_MODEL=qwen3-vl:latest                # 实测: Ollama 已加载
LOCAL_LLM_API_KEY=local-dummy                  # 本地无鉴权，占位
LOCAL_LLM_SERVICE_PORT=8321                    # local_llm HTTP 服务端口
LOCAL_LLM_TIMEOUT_S=60
LOCAL_LLM_MAX_TOKENS=2048

# ── Codex Bridge（t_85c3cee2 用）─────────────────────
CODE_X_BACKEND=codex_cli        # codex_cli | openai_chat | chatgpt_codex | mock
CODE_X_MODE=live                # live | mock（mock 强制返回示例代码，无需凭证）
CODE_X_MAX_TOKENS=8192
CODE_X_TIMEOUT_S=300
CODE_X_TRUNCATED_POLICY=retry_once
# openai_chat 凭证源：OPENAI_API_KEY 或 ~/.codex/auth.json(OAuth) 自动探测

# ── 回退（t_f4740f9a 用）──────────────────────────────
FALLBACK_MODEL_PROVIDER=deepseek
FALLBACK_MODEL=deepseek-v4-flash
REWRITE_FALLBACK=full_chain      # full_chain | raw_to_codex
POLISH_FAILED_POLICY=show_raw    # show_raw | full_chain
CODEGEN_SHOW_DEGRADE_HINT=true   # 兜底回复开头提示降级原因

# ── 分类 / 记账 / 日志 ─────────────────────────────────
CODEGEN_KEYWORDS=               # 追加关键字，逗号分隔
CODEGEN_CLASSIFY_LOCAL=false
CODEGEN_TOKEN_ACCOUNTING=true
CODEGEN_DEBUG_LOG=false         # true 时 JSONL 记录改写后的 prompt（含代码，慎开）
ORCH_LOG_DIR=~/.hermes/logs/codegen
```

配置文件位置：`~/.hermes/codegen.env`（orchestrator 启动时读取；Hermes 侧 env 已存在则优先生效）。

## 4. 回退矩阵（故障 → 动作）

| 故障 | 检测 | 动作 | 用户可见性 |
|---|---|---|---|
| Ollama 未启动 | rewrite/polish 连接拒绝 → `ERR_LLM_CONNECTION` | 重试 2 次 → 整链回退 | 降级提示 |
| qwen3-vl 输出非 JSON | `ERR_LLM_SCHEMA` | 重试 1 次（可配）→ 整链回退 | 降级提示 |
| Codex CLI 未安装 | `ERR_CODEX_NOT_INSTALLED` | 自动切 `openai_chat`（若凭证可用）→ 否则回退 | 降级提示 |
| OAuth 失效 | `ERR_CODEX_AUTH` | 尝试 refresh → 回退 | 降级提示 |
| 429 限流 | `ERR_CODEX_RATE_LIMIT` | 退避 5s 重试 1 次 → 回退 | 降级提示 |
| 代码截断 | `truncated=true` | 重试一次（max_tokens×1.5）→ 带 truncated 继续润色 | 回复内提示「代码可能不完整」 |
| 润色不完整 | `complete=false` | 重试一次（temp 0.6）→ show_raw 降级 | 降级提示 |
| DeepSeek 也失败 | `ERR_FALLBACK_FAILED` | 原始错误 + request_id 上报 | 报错 |
| 全链路成功 | — | 正常展示 + 记账 saved_tokens | 无 |

## 5. 凭证接入说明（GPT Plus / Codex）

实测现状（2026-08-03）：
- `~/.codex/auth.json` 存在：`auth_mode=oauth`，含 access_token/refresh_token（GPT Plus Codex OAuth 会话），**无 OPENAI_API_KEY**。

三种可用入口，按优先级：

1. **codex_cli（推荐，装完即用）**
   ```
   npm install -g @openai/codex
   codex login   # 若 auth.json 已有效可跳过；codex 会读 ~/.codex/auth.json
   codex exec "test prompt"   # 验证连通
   ```
   注意（codex skill 要点）：必须在 git 仓库内运行；经 Hermes 调用时若 sandbox 报
   bubblewrap/uid 错误（gateway 场景），改用 `--sandbox danger-full-access`，以进程边界做安全层。

2. **openai_chat（无需装 CLI，直接用现有 OAuth）**
   - 凭证源探测顺序：`OPENAI_API_KEY` → `~/.codex/auth.json` 的 access_token（先检查 `last_refresh`，过期用 refresh_token 刷新）→ Hermes `model.provider: openai-codex`（`hermes auth add openai-codex`）。
   - 注意：Codex OAuth token 的作用域以 codex 服务为准，若 chat.completions 接口 403，降级为入口 1/3。

3. **chatgpt_codex（备用）**：GPT Plus 网页/App 会话入口，实现优先级最低；未接入时直接报 `ERR_CODEX_AUTH` 触发回退。

验证命令（t_85c3cee2 验收）：
```
codex-bridge generate "Write hello world in python" --backend mock        # mock 必须可用
codex-bridge generate "Write hello world in python" --backend codex_cli   # 真实连通
codex-bridge generate "Write hello world in python" --backend openai_chat
```

## 6. 本地模型配置要点（t_d2ff1be1）

- 端点实测可用：`POST http://127.0.0.1:11434/v1/chat/completions`，body 标准 OpenAI 格式，返回标准 `usage`。
- **qwen3-vl 是推理模型**：`choices[0].message` 含 `reasoning` 字段，正文在 `content`；`max_tokens` 预算不足会 `finish_reason=length` 且 content 为空 → 客户端必须：只读 content、max_tokens 预留推理余量、超时后以 `ERR_LLM_TIMEOUT`/`ERR_LLM_SCHEMA` 归类。
- 失败时的错误码返回（interfaces.md §0.4 统一错误体）。
- 服务自检：`GET /health` → `{"status":"ok","model":"qwen3-vl:latest","latency_ms":...}`（含一次最小探测调用，验证 Ollama 活着）。

## 7. 端到端验证清单（t_c9b1c609 用）

1. 起 Ollama（已运行）+ 起 local_llm 服务（`uvicorn services.local_llm.server:app --port 8321`）。
2. 配置 Codex 入口（装 CLI 或确认 OAuth）。
3. Hermes 中发起编程请求 → 期望回复来自 qwen3-vl 润色（回复含中文说明 + 完整代码块）。
4. `kill` Ollama 后发起请求 → 自动回退 DeepSeek，回复可用，记账 `fallback=true`。
5. 断开 Codex（`CODE_X_MODE=mock` 或删凭证）→ 自动回退 DeepSeek。
6. `CODEGEN_ORCHESTRATOR_ENABLED=false` → 行为与现状完全一致（旁路验证）。
7. 跑 5 类请求，汇总 `codegen stats --since 7d`，对比开关前后的 DeepSeek token 消耗，输出节约报告。
