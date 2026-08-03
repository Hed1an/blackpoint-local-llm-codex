# 模块接口规范

本文定义编排链路的**全部接口**，是实现任务（t_d2ff1be1 / t_85c3cee2 / t_f4740f9a）的契约。
四大核心接口：`rewrite_prompt`、`generate_code`、`polish_response`、`fallback_to_deepseek`。

## 0. 通用约定

### 0.1 传输与编码
- 所有 HTTP 接口：`application/json`，UTF-8。
- `local_llm` 服务只监听 `127.0.0.1`，无鉴权（本地模型）。端口默认 `8321`（env `LOCAL_LLM_SERVICE_PORT`）。
- `codex_bridge` 是**进程内库 + CLI**，不强制 HTTP（避免再起服务）；若做成 HTTP 端口默认 `8322`。

### 0.2 request_id 与日志
- 每次用户请求由 orchestrator 生成 `request_id`（uuid4），贯穿所有阶段，写入每个请求/响应体与 JSONL 日志。
- 所有响应携带 `metadata.request_id`；错误响应携带 `error.request_id`。
- 统一 JSONL 记账日志：`~/.hermes/logs/codegen/YYYY-MM-DD.jsonl`（interfaces.md §6）。

### 0.3 元数据块（所有成功响应必带）
```json
"metadata": {
  "request_id": "b1f2...",
  "model": "qwen3-vl:latest",
  "backend": null,
  "latency_ms": 1234,
  "input_tokens": 320,
  "output_tokens": 180,
  "attempts": 1
}
```

### 0.4 错误响应统一形状（所有接口）
```json
{
  "error": {
    "code": "ERR_LLM_TIMEOUT",
    "message": "本地模型超时（60s）",
    "retryable": true,
    "request_id": "b1f2..."
  }
}
```
HTTP 状态码：4xx=客户端错误（请求/凭证/上下文问题，不重试），5xx=服务端/上游问题（可重试）。

### 0.5 超时与重试总表

| 接口 | 超时 | 重试次数 | 退避 | 重试条件 | 幂等 |
|---|---|---|---|---|---|
| rewrite_prompt | 60s | 2 | 1s / 2s | 连接失败、5xx | 是（纯函数） |
| generate_code | 300s（codex_cli 后台最多 600s） | 1 | 5s | 429、5xx、截断（重试一次） | 否（有副作用，见 §3.5） |
| polish_response | 90s | 2 | 1s / 2s | 连接失败、5xx、`complete=false` 重试一次 | 是 |
| fallback_to_deepseek | 120s | 0 | — | 不重试（最后一层） | 否 |

重试实现统一走 `retry(fn, max_attempts, delay)`，指数退避；**同一 request_id 的 attempts 累计计数**。

### 0.6 错误码总表

| code | 含义 | retryable | 触发接口 |
|---|---|---|---|
| `ERR_LLM_CONNECTION` | 连不上本地模型（Ollama 未启动/端口不通） | 是 | rewrite/polish |
| `ERR_LLM_TIMEOUT` | 本地模型响应超时 | 是 | rewrite/polish |
| `ERR_LLM_SCHEMA` | 返回内容无法解析为约定 JSON（含围栏剥离后仍失败） | 否* | rewrite/polish |
| `ERR_LLM_CONTEXT_OVERRUN` | 输入超过模型上下文（Ollama 返回 400/context length） | 否 | rewrite/polish |
| `ERR_CODEX_NOT_INSTALLED` | 选中 codex_cli 后端但 CLI 不在 PATH | 否 | generate |
| `ERR_CODEX_AUTH` | 无凭证 / OAuth 失效（401/403） | 否 | generate |
| `ERR_CODEX_NO_REPO` | codex_cli 要求 git 仓库但未提供 | 否 | generate |
| `ERR_CODEX_TIMEOUT` | 生成超时 | 是 | generate |
| `ERR_CODEX_RATE_LIMIT` | 429 限流 | 是（退避后） | generate |
| `ERR_CODEX_TRUNCATED` | 输出被截断（`truncated=true` 属正常响应，不算错误；此处指重试后仍截断） | 否 | generate |
| `ERR_POLISH_INCOMPLETE` | 润色后代码块不完整（围栏不配对），重试一次仍失败 | 否（降级展示 raw） | polish |
| `ERR_FALLBACK_FAILED` | DeepSeek 兜底也失败 | 否（最终错误） | fallback |

\* `ERR_LLM_SCHEMA` 默认不重试（重试大概率同样失败）；可配 `retry_on_schema=true` 时重试 1 次。

---

## 1. 接口速览

| 接口 | 归属 | 形态 | 职责 |
|---|---|---|---|
| `rewrite_prompt` | local_llm 服务 | HTTP POST `/rewrite_prompt` + CLI | 用户意图 → Codex 提示词 |
| `generate_code` | codex_bridge | 库函数/CLI（可选 HTTP） | 提示词 → 代码 |
| `polish_response` | local_llm 服务 | HTTP POST `/polish_response` + CLI | 代码 → 中文回复 |
| `fallback_to_deepseek` | orchestrator | 库函数（Hermes 进程内） | 原始请求 → DeepSeek 回复 |

---

## 2. rewrite_prompt

**职责**：把用户的中文/混合自然语言编程请求，改写为精炼、结构化的**英文代码生成提示词**（适合 Codex），同时给出语言/技术栈提示。

**调用方**：orchestrator（阶段 ①）。

### 2.1 请求
```
POST http://127.0.0.1:8321/rewrite_prompt
```
```json
{
  "user_message": "写一个python脚本，把文件夹里所有jpg图片压缩到200kb以内",
  "context": {
    "cwd": null,
    "repo": null,
    "recent_files": [],
    "language": "zh"
  },
  "options": {
    "max_tokens": 1024,
    "temperature": 0.3
  }
}
```
| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| user_message | string | 是 | 用户原始请求（原样透传，不加工） |
| context.cwd / repo / recent_files | string/array | 否 | 工作目录、仓库路径、相关文件列表（给 Codex 用，改写时只作为背景） |
| options.max_tokens | int | 否 | 默认 1024 |
| options.temperature | float | 否 | 默认 0.3（改写任务要稳定，低温） |

### 2.2 响应（200）
```json
{
  "prompt": "Write a Python script that compresses all JPG images in a folder to under 200 KB each. Requirements: 1) walk the given directory recursively; 2) use Pillow; 3) keep quality acceptable; 4) print per-file result. Return only the script with brief usage instructions.",
  "language_hint": "python",
  "rewritten": true,
  "metadata": { "...": "见 0.3" }
}
```
| 字段 | 类型 | 说明 |
|---|---|---|
| prompt | string | **必须**：英文、结构化（编号需求、明确输入输出、明确约束），可直接喂给 Codex |
| language_hint | string\|null | 推测的语言/技术栈，如 `python`、`javascript`、`bash`，不确定为 null |
| rewritten | bool | 是否真的发生了改写（true=改写；false=原样透传，当用户请求已经是英文技术 prompt 时） |

### 2.3 超时 / 重试
- 超时 60s；重试 2 次（1s/2s），仅连接失败与 5xx；400 不重试。
- qwen3-vl 是推理模型，先出 reasoning 再出 content：**客户端只取 `choices[0].message.content`**，忽略 `reasoning` 字段；max_tokens 按「推理+正文」预算，正文预算建议 512~1024。

### 2.4 内部提示词模板（local_llm 内置，实现时可直接使用）
```
你是代码生成提示词工程师。把用户的编程请求改写成一段精炼、结构化的英文 prompt，供
顶级代码生成模型使用。要求：
1. 用英文输出；2. 用编号列出需求；3. 明确输入、输出、约束、边界情况；
4. 保留技术栈/语言线索；5. 不要写代码本身，只写提示词。
只输出 JSON：{"prompt": "...", "language_hint": "...", "rewritten": true}
用户请求：{user_message}
```
输出 JSON 可能带 ```json 围栏 → 剥离后解析；解析失败返回 `ERR_LLM_SCHEMA`。

### 2.5 错误
`ERR_LLM_CONNECTION` / `ERR_LLM_TIMEOUT` / `ERR_LLM_SCHEMA` / `ERR_LLM_CONTEXT_OVERRUN`。

### 2.6 CLI 形态（验收用）
```
qwen-vl rewrite "写一个python脚本，压缩文件夹里的jpg" [--context-dir .] [--json]
# → {"prompt": "...", "language_hint": "python", ...}
```

---

## 3. generate_code

**职责**：把（改写后的）提示词发送给 Codex/GPT，取回代码。支持三后端 + mock，通过 env 选择。

**调用方**：orchestrator（阶段 ②）。

### 3.1 请求（库函数签名 / CLI）
```
generate_code(prompt, context=None, backend=None, options=None)
# CLI: codex-bridge generate "prompt" [--backend codex_cli|openai_chat|chatgpt_codex|mock]
```
```json
{
  "prompt": "Write a Python script that compresses all JPG images...",
  "context": {
    "cwd": null,
    "repo": null,
    "files": [],
    "language_hint": "python"
  },
  "backend": "codex_cli",
  "options": {
    "max_tokens": 8192,
    "timeout_s": 300,
    "sandbox": "workspace-write",
    "git_dir": null
  }
}
```
| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| prompt | string | 是 | 改写后的提示词（或降级时的原始消息） |
| backend | string | 否 | `codex_cli`（默认）\| `openai_chat` \| `chatgpt_codex` \| `mock`；缺省读 env `CODE_X_BACKEND` |
| context.cwd / repo / files | — | 否 | codex_cli 需在 git 仓库内运行；`git_dir` 缺省取 cwd |
| options.max_tokens | int | 否 | 默认 8192 |
| options.timeout_s | int | 否 | 默认 300 |
| options.sandbox | string | 否 | codex_cli 用：`workspace-write`（推荐）\| `danger-full-access`（gateway 环境） |

### 3.2 响应
```json
{
  "code": "from PIL import Image\nimport os, glob\n...",
  "language": "python",
  "raw_response": "（codex 的完整原始输出，含解释文字，原样保留）",
  "truncated": false,
  "metadata": { "backend": "codex_cli", "model": "gpt-5-codex", "...": "见 0.3" }
}
```
| 字段 | 类型 | 说明 |
|---|---|---|
| code | string | **必须**：从 raw_response 提取的**纯代码**（合并多个代码块时按出现顺序拼接，块间空行分隔） |
| language | string\|null | 语言判定：优先取 raw_response 中第一个代码围栏的标注，否则 context.language_hint |
| raw_response | string | 完整原始输出（codex 的说明文字 + 代码块），polish 与排障都要用 |
| truncated | bool | 截断检测结果，见 §3.4 |

### 3.3 后端选择与凭证

| backend | 机制 | 前置条件 | 备注 |
|---|---|---|---|
| `codex_cli` | 子进程 `codex exec "<prompt>"`（PTY，`--sandbox workspace-write`） | `npm install -g @openai/codex`；`~/.codex/auth.json` OAuth 有效 | **当前机器 CLI 未装**，装上后为默认首选；必须 git 仓库 |
| `openai_chat` | HTTP 直连 OpenAI `chat.completions`，`Authorization: Bearer <token>` | 凭证源优先级：env `OPENAI_API_KEY` → `~/.codex/auth.json` 的 OAuth access_token（经刷新逻辑）→ Hermes `model.provider: openai-codex` | 无 API key 时用 OAuth token，注意 token 刷新与 401 处理（`ERR_CODEX_AUTH`） |
| `chatgpt_codex` | ChatGPT/Codex 网页会话入口（备用） | GPT Plus 会话可用 | 实现优先级最低；不可用直接报 `ERR_CODEX_AUTH` |
| `mock` | 返回内置示例代码，不发起真实调用 | 无 | `CODE_X_MODE=mock` 时强制生效，验收/离线测试用 |

凭证检测顺序（openai_chat）：`OPENAI_API_KEY` → `~/.codex/auth.json`（`auth_mode=oauth` 时用 access_token，过期先 refresh）→ 失败返回 `ERR_CODEX_AUTH`。

### 3.4 截断检测（关键）
检测 `raw_response` 是否被截断，置 `truncated`：
1. **代码围栏配对**：`raw_response` 中 ```` ``` ```` 数量为奇数 → 截断。
2. **尾部标记**：codex 输出以未闭合的代码块/半个单词/`...` 结尾（启发式：末尾 80 字符内出现 ` ``` ` 未闭合或恰好截断）。
3. **token 用尽**：上游 `finish_reason == "length"`（openai_chat 后端）或 `stop_reason` 异常。
4. **长度信号**：`len(code)` 接近 `max_tokens` 上限。

策略（`CODE_X_TRUNCATED_POLICY=retry_once`，默认）：`truncated=true` 时 orchestrator 重试一次（max_tokens × 1.5）；仍截断 → 以 `truncated=true` 继续进 polish（保底能展示已有代码），并在记账中标记。

### 3.5 副作用与幂等
codex_cli 后端**会修改工作目录文件**（若给了 git 仓库）。约定：
- 纯问答（无 repo）→ 在临时 git 目录运行（`mktemp -d && git init`），不碰用户目录。
- 有 repo → 运行前检查 `git status` 干净，结束后 `git diff` 留档到 `raw_response` 尾部，**不自动 commit**。
- 因此 generate_code **不幂等**：重试前确认副作用可接受（默认只在 429/5xx/截断时重试，不在 auth/NO_REPO 时重试）。

### 3.6 错误
`ERR_CODEX_NOT_INSTALLED` / `ERR_CODEX_AUTH` / `ERR_CODEX_NO_REPO` / `ERR_CODEX_TIMEOUT` / `ERR_CODEX_RATE_LIMIT` / `ERR_CODEX_TRUNCATED`（重试后）。

### 3.7 CLI 形态（验收用）
```
codex-bridge generate "Write a Python script..." --backend mock
# → {"code": "print('hello')", "language": "python", "raw_response": "...", "truncated": false, "metadata": {...}}
```

---

## 4. polish_response

**职责**：把 Codex 返回的代码整理成**带解释的中文回复**，保留完整代码块（可含多个），语言自然、结构清晰。

**调用方**：orchestrator（阶段 ③）。

### 4.1 请求
```
POST http://127.0.0.1:8321/polish_response
```
```json
{
  "code": "from PIL import Image\n...",
  "language": "python",
  "user_message": "写一个python脚本，把文件夹里所有jpg图片压缩到200kb以内",
  "options": {
    "max_tokens": 2048,
    "temperature": 0.4,
    "language": "zh"
  }
}
```
| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| code | string | 是 | generate_code 返回的纯代码（或 raw_response） |
| language | string | 否 | 语言提示，用于围栏标注 |
| user_message | string | 是 | 原始用户请求（润色要呼应原始意图） |
| options.language | string | 否 | 回复语言，默认 `zh` |

### 4.2 响应
```json
{
  "message": "已为你写好这个 Python 脚本，会把文件夹里所有 JPG 压缩到 200KB 以内：\n\n```python\nfrom PIL import Image\n...\n```\n\n使用说明：\n1. 安装依赖 `pip install Pillow`\n2. 运行 `python compress.py <文件夹路径>`\n3. 处理结果会逐文件打印。\n\n如果要保留原图，可以把输出目录改成子文件夹，需要我调整吗？",
  "code_blocks": [
    { "language": "python", "content": "from PIL import Image\n..." }
  ],
  "complete": true,
  "metadata": { "...": "见 0.3" }
}
```
| 字段 | 类型 | 说明 |
|---|---|---|
| message | string | **必须**：中文回复，含全部代码块（围栏标注语言）、使用说明、与用户意图呼应的解释 |
| code_blocks | array | 从 message 中**回读**出的代码块清单（`{language, content}`），供 Hermes 结构化展示；提取失败可为 `[]` |
| complete | bool | 完整性校验结果：message 中 ``` 围栏必须配对，且 code_blocks 内容与输入的 code 主体一致 |

### 4.3 完整性校验（实现要点）
1. `message` 中 ```` ``` ```` 计数为偶数，否则 `complete=false`。
2. `code_blocks` 由正则 `` /```(\w*)\n([\s\S]*?)```/ `` 提取；提取出的代码块拼接后与输入 `code` 做**归一化比对**（去空白），严重缺失 → `complete=false`。
3. `complete=false` 时：orchestrator 重试一次（temperature 提到 0.6）；仍失败 → 降级：直接把 raw 代码放进统一模板回给用户（策略 `polish_failed_policy=show_raw`），并记账标记。

### 4.4 内部提示词模板（local_llm 内置）
```
你是代码讲解助手。把下面的代码整理成一段清晰的中文回复：先一句话说明它做什么，
再给出完整代码块（```{language} 围栏），最后写使用说明和注意事项。代码必须完整保留，
不要省略、不要写"省略"。
用户原始请求：{user_message}
代码：{code}
只输出 JSON：{"message": "...", "complete": true}
```

### 4.5 超时 / 重试
- 超时 90s（长代码输出慢）；重试 2 次（1s/2s），连接失败/5xx；`complete=false` 重试一次（提高 temperature）。

### 4.6 错误
`ERR_LLM_CONNECTION` / `ERR_LLM_TIMEOUT` / `ERR_LLM_SCHEMA` / `ERR_LLM_CONTEXT_OVERRUN` / `ERR_POLISH_INCOMPLETE`。

### 4.7 CLI 形态（验收用）
```
qwen-vl polish --code "print('hi')" --language python "写一个脚本"
# → {"message": "已为你写好：...", "code_blocks": [...], "complete": true, ...}
```

---

## 5. fallback_to_deepseek

**职责**：整链兜底——用 Hermes 默认模型（DeepSeek v4 flash）直接处理**原始请求**，保证用户在任何故障下都能拿到可用回复；同时记录失败原因与 token 消耗。

**调用方**：orchestrator（任一阶段失败时）；实现于 Hermes 进程内（t_f4740f9a）。

### 5.1 请求（库函数签名）
```
fallback_to_deepseek(original_request, reason=None, options=None)
```
```json
{
  "original_request": "写一个python脚本，把文件夹里所有jpg图片压缩到200kb以内",
  "reason": {
    "stage": "generate_code",
    "error_code": "ERR_CODEX_AUTH",
    "message": "Codex OAuth 凭证无效",
    "attempts": 1
  },
  "options": {
    "max_tokens": 4096,
    "temperature": 0.7,
    "model": "deepseek-v4-flash"
  }
}
```
| 字段 | 类型 | 说明 |
|---|---|---|
| original_request | string | **必须**：用户原始消息（**不是**改写后的 prompt） |
| reason | object\|null | 触发回退的阶段 + 错误码 + 说明，用于日志与用户可见的降级提示 |
| options.model | string | 默认 `deepseek-v4-flash`（env `FALLBACK_MODEL`），provider 默认 deepseek |

### 5.2 响应
```json
{
  "message": "（DeepSeek 对原始请求的直接回复）",
  "used_tokens": { "input": 520, "output": 810 },
  "saved_tokens": { "estimated": 0, "stages_completed": 2 },
  "metadata": { "model": "deepseek-v4-flash", "...": "见 0.3" }
}
```
| 字段 | 类型 | 说明 |
|---|---|---|
| message | string | 兜底回复，直接展示 |
| used_tokens | object | DeepSeek 实际消耗（从上游 usage 读取） |
| saved_tokens | object | 本次节约估算：失败链路为 0；`stages_completed` 记录失败前完成到第几个阶段（0=rewrite 就挂了） |

### 5.3 实现要点
- 复用 Hermes 现有模型调用（`model.provider=deepseek` / `model.default=deepseek-v4-flash`），**不改 Hermes 配置**，进程内调 API。
- 实现上等价于「让 Hermes 以默认模型回答原始请求」，但需**绕过 codegen 工具**防止递归（fallback 内部绝不再触发编排）。
- 用户可见降级提示：回复开头可附一行「⚠ 已自动降级到默认模型（原因：{error_code}）」，默认开，env `CODEGEN_SHOW_DEGRADE_HINT=true`。

### 5.4 错误
`ERR_FALLBACK_FAILED`：DeepSeek 也失败（上游故障/超时）→ 返回原始错误 + request_id，Hermes 按普通错误处理，绝不静默吞掉。

### 5.5 CLI 形态（验收用）
```
orchestrator fallback "写一个python脚本..." --reason '{"stage":"generate_code","error_code":"ERR_CODEX_AUTH"}'
```

---

## 6. 统一记账（token 节约验证的数据源，t_c9b1c609 依赖）

### 6.1 日志格式
每用户请求一行 JSON，追加到 `~/.hermes/logs/codegen/YYYY-MM-DD.jsonl`：
```json
{
  "request_id": "b1f2...",
  "ts": "2026-08-03T10:31:00+08:00",
  "route": "qwen_codex",
  "fallback": false,
  "stages": [
    {"stage": "rewrite",      "status": "ok",   "latency_ms": 1234, "input_tokens": 320,  "output_tokens": 180},
    {"stage": "generate",     "status": "ok",   "latency_ms": 45210,"input_tokens": 900,  "output_tokens": 2400},
    {"stage": "polish",       "status": "ok",   "latency_ms": 8900, "input_tokens": 2600, "output_tokens": 700}
  ],
  "deepseek_avoided_tokens_est": 6200,
  "fallback_reason": null
}
```
- 每阶段 `input_tokens/output_tokens` 从上游 usage 直读（Ollama 与 OpenAI 都返回）；codex_cli 后端无 usage → 用 `len(raw_response)` 估算并标 `estimated: true`。
- `deepseek_avoided_tokens_est`：估算「若直接交给 DeepSeek 会消耗的 token」。公式（初始版，t_c9b1c609 用 A/B 实测校准）：
  `input_est ≈ len(user_message 字符) × 0.7；output_est ≈ (Σ各阶段 output_tokens) × 0.85；total = input_est + output_est`。

### 6.2 周报/摘要
orchestrator 提供 `codegen stats [--since 7d]` 汇总：请求数、走链比例、fallback 比例、平均延迟、DeepSeek 节约 token 总数。

### 6.3 隐私
记账只记 token 与阶段状态，**不记代码内容**；如需排障日志可开 `CODEGEN_DEBUG_LOG=true`（会写入改写后的 prompt，默认关）。
