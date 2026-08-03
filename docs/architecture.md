# 总体架构

## 1. 分层与职责

```
┌─────────────────────────────────────────────────────────────────────┐
│  L4 展示层    Hermes Agent（CLI / 桌面 / 消息平台）                  │
│               展示最终中文回复；非编程请求直接走默认模型             │
├─────────────────────────────────────────────────────────────────────┤
│  L3 编排层    orchestrator（Hermes 工具 codegen）                    │
│               请求分类 → 调用流水线 → 失败回退 → token 记账          │
├─────────────────────────────────────────────────────────────────────┤
│  L2 服务层    local_llm 服务  +  codex_bridge                        │
│               (rewrite/polish)        (generate_code)               │
├─────────────────────────────────────────────────────────────────────┤
│  L1 模型层    Ollama(qwen3-vl)  |  Codex CLI / OpenAI  |  DeepSeek   │
└─────────────────────────────────────────────────────────────────────┘
```

| 层 | 组件 | 实现任务 | 运行位置 |
|---|---|---|---|
| L2 | `local_llm`（HTTP 服务 + CLI，包装 qwen3-vl） | t_d2ff1be1 | 本机（与 Ollama 同机） |
| L2 | `codex_bridge`（三后端 + mock） | t_85c3cee2 | 本机（或被 Hermes 进程内调用） |
| L3 | `orchestrator`（Hermes 工具 + fallback + 记账） | t_f4740f9a | Hermes 进程内 |

## 2. 数据流

### 2.1 主链路（快乐路径）

```
用户（中文/混合自然语言编程请求）
  │
  ▼
[Hermes Agent] 收到消息，判定为编程类请求 → 调用 codegen 工具
  │
  ├── ① rewrite_prompt(user_message, context)
  │        ▼
  │  [本地 qwen3-vl @ Ollama :11434]
  │        将用户意图改写为「适合 Codex 的结构化英文代码生成提示词」
  │        ──▶ {prompt, language_hint, rewritten, metadata}
  │        ▼
  │ ② generate_code(prompt, context)
  │        ▼
  │  [codex_bridge]
  │        codex_cli（优先，需装 CLI）| openai_chat（走 OAuth）| chatgpt_codex
  │        ──▶ {code, language, raw_response, truncated, metadata}
  │        ▼
  │ ③ polish_response(code, user_message)
  │        ▼
  │  [本地 qwen3-vl @ Ollama :11434]
  │        把代码整理成带解释的中文回复（保留完整代码块）
  │        ──▶ {message, code_blocks, complete, metadata}
  │        ▼
  ▼        ▼
[Hermes] 展示中文回复；token 记账写入 JSONL（本次节约的 DeepSeek token）
```

### 2.2 失败回退（Fallback 链路）

```
任一环节失败/超时（rewrite / generate / polish 任意一步）
  │
  ▼
fallback_to_deepseek(original_request, reason)
  │
  ▼
[DeepSeek v4 flash]（Hermes 默认模型，直接处理原始请求）
  │
  ├── 成功 ──▶ 展示回复；记账：fallback=true, saved_tokens=0
  │
  └── 失败 ──▶ 返回原始错误（带 error_code + request_id），记录日志
```

回退策略可配置（routing.md §4 回退矩阵），默认：**任一环节失败即整链回退**，保证用户体验不劣化。

### 2.3 Mermaid 时序图（可在支持 Mermaid 的查看器中渲染）

```mermaid
sequenceDiagram
    participant U as 用户
    participant H as Hermes (orchestrator)
    participant Q as 本地 qwen3-vl (Ollama)
    participant C as Codex Bridge
    participant D as DeepSeek v4 flash

    U->>H: 中文编程请求
    alt 非编程请求
        H->>D: 直接默认模型
        D-->>U: 回复
    else 编程请求
        H->>Q: rewrite_prompt(user_message, context)
        Q-->>H: {prompt, language_hint}
        H->>C: generate_code(prompt, context)
        C-->>H: {code, language, raw_response}
        H->>Q: polish_response(code, user_message)
        Q-->>H: {message, code_blocks, complete}
        H-->>U: 中文回复（含代码块）
    end
    Note over H: token 记账: 各阶段 usage 汇总, 估算 saved_tokens
    alt rewrite 或 polish 失败
        H->>D: fallback_to_deepseek(original, reason)
        D-->>U: 兜底回复
    end
```

## 3. 部署拓扑

```
┌─────────────────────────────┐
│ 本机 (Windows)              │
│                             │
│  ┌───────────────┐  :11434  │
│  │ Ollama        │◀───────┐ │
│  │ qwen3-vl:latest│       │ │
│  └───────────────┘        │ │
│                           │ │ HTTP /v1/chat/completions
│  ┌─────────────────────┐  │ │
│  │ local_llm 服务       │──┘ │   FastAPI + CLI（t_d2ff1be1）
│  │ rewrite_prompt       │    │
│  │ polish_response      │    │
│  └──────────┬──────────┘    │
│             │ 进程内/子进程调用   │
│  ┌──────────▼──────────┐    │
│  │ codex_bridge        │    │   codex_cli 子进程（PTY）
│  │ generate_code       │──▶ Codex CLI / OpenAI OAuth / mock
│  └──────────┬──────────┘    │
│             │               │
│  ┌──────────▼──────────┐    │
│  │ orchestrator        │    │   在 Hermes 进程内注册为工具 codegen
│  │ 分类/编排/回退/记账  │    │
│  └─────────────────────┘    │
└─────────────────────────────┘
```

要点：
- `local_llm` 与 Ollama 同机部署，**只监听 127.0.0.1**（本地模型无鉴权，勿暴露公网）。
- `codex_bridge` 优先被 orchestrator 进程内调用；codex_cli 后端通过子进程（PTY）运行，`openai_chat` 后端走 HTTP。
- Hermes 通过工具（tool）调用 orchestrator，无需改动 Hermes 内核（见 §5）。

## 4. 流水线状态机

```
                    ┌──────────────┐
                    │ 收到请求      │
                    └──────┬───────┘
                           │ 分类
              ┌────────────┴─────────────┐
              │ 编程类                    │ 非编程类
              ▼                           ▼
        ┌───────────┐             ┌──────────────┐
        │ REWRITE   │             │ DIRECT_DEEP  │──▶ 展示
        └─────┬─────┘             └──────────────┘
        ok    │ fail ────────────────┐
              ▼                      │
        ┌───────────┐                │
        │ GENERATE  │ fail ──────────┤
        └─────┬─────┘                │
        ok    │ fail ────────────────┤
              ▼                      │
        ┌───────────┐                │
        │ POLISH    │ fail ──────────┤
        └─────┬─────┘                │
        ok    │                      ▼
              ▼              ┌───────────────┐
        ┌───────────┐        │ FALLBACK     │──▶ 展示(DeepSeek)
        │ 展示+记账  │        └───────┬───────┘
        └───────────┘                │ fail
                                     ▼
                              ┌───────────────┐
                              │ 原始错误上报   │
                              └───────────────┘
```

状态定义：
- `REWRITE`：qwen3-vl 改写提示词。失败可降级：直接拿原始消息当 prompt 进 `GENERATE`（策略 `rewrite_fallback=raw_to_codex`，默认关，默认整链回退）。
- `GENERATE`：Codex 生成。`ERR_CODEX_TRUNCATED` 特殊处理：重试一次（更大 max_tokens）或带 `truncated=true` 继续进 POLISH（策略 `truncated_policy=retry_once`）。
- `POLISH`：qwen3-vl 润色。`complete=false`（代码块不完整）时：重试一次；仍失败则把 `raw_response` 原样交给 Hermes 展示（策略 `polish_failed_policy=show_raw`）。
- `FALLBACK`：整链兜底，DeepSeek 处理原始请求。
- 每个状态产出写入同一份 JSONL 记账（interfaces.md §6）。

## 5. Hermes 集成方案（t_f4740f9a 实现依据）

### 5.1 方式 A（推荐）：注册自定义工具 `codegen`

在 Hermes 中注册一个自定义工具，系统提示词补充一句路由规则。工具规格：

```
工具名:   codegen
描述:     编程类请求专用。接收用户原始编程请求与上下文，
          自动执行「qwen3-vl 改写 → Codex 生成 → qwen3-vl 润色」流水线；
          失败时自动回退 Hermes 默认模型。非编程请求不要调用本工具。
输入:     { user_message: string, context?: {cwd?, repo?, files?: string[]} }
输出:     { message: string, code_blocks: [{language, content}],
            route: "qwen_codex"|"direct_deepseek"|"raw_codex",
            fallback: bool,
            saved_tokens_est: number,
            request_id: string }
```

Hermes Agent 侧的系统提示词规则（写入 AGENTS.md 或工具描述）：
> 当用户请求包含写代码/改 bug/脚本/算法/API 集成等编程意图时，调用 `codegen` 工具；
> 工具内部失败会自动兜底，无需再自行处理。非编程请求直接回答，不要调用。

### 5.2 方式 B：MCP server（备选）

将 orchestrator 暴露为 MCP server，提供 4 个工具（rewrite_prompt / generate_code / polish_response / fallback_to_deepseek）。
用户已有 agentchat MCP 集成先例（`hermes mcp add agentchat ...`），此路径熟，但比方式 A 多一层进程。

### 5.3 开关与切换

- 总开关：`CODEGEN_ORCHESTRATOR_ENABLED=true|false`（env）。关闭后所有请求走 Hermes 默认模型，链路完全旁路。
- 模式：`CODEGEN_ROUTE_MODE=auto|qwen_codex|direct_deepseek`（auto=按分类路由；qwen_codex=强制走流水线；direct_deepseek=强制走默认模型）。
- 无需改 Hermes 配置即可切换，全部走 env + 工具内逻辑。

## 6. 目标仓库布局（供落地任务对齐）

```
local-llm-codex/
├── docs/                     ← 本文档目录（设计产物，随任务附件归档）
├── services/
│   ├── local_llm/            ← t_d2ff1be1
│   │   ├── server.py         FastAPI: POST /rewrite_prompt /polish_response /health
│   │   ├── cli.py            CLI: qwen-vl rewrite/polish
│   │   ├── qwen_client.py    Ollama OpenAI 兼容调用 + JSON 容错解析
│   │   └── config.py
│   └── codex_bridge/         ← t_85c3cee2
│       ├── bridge.py         generate_code() 门面
│       ├── backends/
│       │   ├── codex_cli.py      子进程 codex exec（PTY）
│       │   ├── openai_chat.py    OAuth/API 直连
│       │   ├── chatgpt_codex.py  备用入口
│       │   └── mock.py           示例代码（无凭证可测）
│       └── config.py
├── orchestrator/             ← t_f4740f9a
│   ├── orchestrator.py       流水线编排 + 状态机
│   ├── classifier.py         请求分类（关键字规则）
│   ├── fallback.py           fallback_to_deepseek
│   ├── token_accounting.py   记账 + saved_tokens 估算
│   └── hermes_tool.py        codegen 工具注册
├── tests/                    集成测试（4 场景：成功/qwen 失败/codex 失败/双失败）
└── README.md                 ← t_c9b1c609
```
