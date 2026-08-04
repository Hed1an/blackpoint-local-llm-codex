# local-llm-codex

> 本地 LLM 编排 → Codex/GPT 生成代码 → 本地 LLM 润色 → Hermes 展示;**DeepSeek 仅兜底**。最大化节省云端 token。

中文编程请求在 Hermes 中提问时,不再全部交给云端大模型处理,而是走一条"本地免费模型做语言工作、Codex 做代码生成"的流水线:

```
用户在 Hermes 提问(编程类)
  → ① 本地 qwen3-vl / 任意 OpenAI 兼容本地模型(免费)把需求改写成 Codex 提示词
  → ② Codex CLI / GPT 生成代码、创建项目
  → ③ 本地模型把代码整理成带解释的中文回复
  → Hermes 展示
  → 任一环节失败 → DeepSeek v4 flash 自动兜底(这是唯一消耗 DeepSeek token 的场景)
```

## 为什么省 token

| 环节 | 承担模型 | 成本 |
|---|---|---|
| 语言整理(改写/润色) | 本地模型(Ollama / vLLM / LM Studio / llama.cpp…) | 免费 |
| 代码生成 | Codex / GPT(订阅额度) | 不消耗 DeepSeek |
| 兜底(仅故障时) | DeepSeek v4 flash | 才花 token |

## 支持任意本地模型

全部通过 OpenAI 兼容的 `LOCAL_LLM_BASE_URL` 接入,实测默认值 `http://127.0.0.1:11434/v1`(Ollama)。

| 本地引擎 | 设置 |
|---|---|
| Ollama | `LOCAL_LLM_BASE_URL=http://127.0.0.1:11434/v1` |
| vLLM | `LOCAL_LLM_BASE_URL=http://127.0.0.1:8000/v1` |
| LM Studio | `LOCAL_LLM_BASE_URL=http://127.0.0.1:1234/v1` |
| llama.cpp server | `LOCAL_LLM_BASE_URL=http://127.0.0.1:8080/v1` |

> ⚠️ 注意推理模型(如 qwen3-vl / deepseek-r1 系列):先输出 `reasoning` 再输出 `content`,`max_tokens` 预算不足会 `finish_reason=length` 且 `content` 为空。客户端已做容错(只读 content、预算留余量、截断自动放大重试)。

## 快速开始

```bash
# 1. 配置(复制后按需修改)
cp config.example.env codegen.env   # 或 ~/.hermes/codegen.env

# 2. 本地模型服务(qwen3-vl 语言整理)
cd services/local_llm && ./qwen-vl serve --port 8321

# 3. 直接走流水线(CLI)
codegen "写一个 Python 脚本:统计目录下所有 .md 文件的字数"

# 4. 起 Hermes gateway 后,编程请求由 codegen 工具自动接管
hermes gateway start
```

## 模型路由(默认 direct_codex 快模式)

| 请求类型 | 路由 |
|---|---|
| 编程类(写代码/改bug/脚本/算法/API集成/正则/重构/测试) | **直连 Codex 生成**(~30s-1min)→ 输出封装回 Hermes |
| 非编程类(闲聊/知识问答/写作) | Hermes 默认模型直接回答 |
| Codex 不可用/超时/限流 | 自动回退 DeepSeek v4 flash |
| 总开关 `CODEGEN_ORCHESTRATOR_ENABLED=false` | 完全旁路,行为与原生一致 |

> 想更省 token、能接受更慢?切 `CODEGEN_ROUTE_MODE=qwen_codex`:本地 LLM(免费)改写/润色 + Codex 生成,DeepSeek 零消耗(耗时 5-8 分钟)。一个环境变量切换。

## 目录结构

```
local-llm-codex/
├── docs/                  # 设计文档(架构/接口/路由/环境实测)
├── services/
│   ├── local_llm/         # qwen3-vl 语言整理服务(rewrite_prompt / polish_response)
│   └── codex_bridge/      # Codex 代码生成通道(四后端 + mock)
├── orchestrator/
│   └── codegen_orchestrator/  # 流水线编排 + 分类 + 兜底 + token 记账 + CLI + MCP
├── skill/                 # Hermes Agent skill(可直接安装复用)
├── tests/                 # 集成测试(成功/qwen失败/codex失败/双失败)
└── config.example.env
```

## 测试

```bash
python -m pytest tests/ -q
```

## Hermes Visual Plugin

The repository includes a Hermes-friendly visual plugin template:

```text
plugins/codegen-dashboard
```

Start the local dashboard from the repository root:

```powershell
python plugins\codegen-dashboard\scripts\dashboard_server.py
```

Open `http://127.0.0.1:8765` to inspect route mode, local model, Codex model, reasoning effort, fallback readiness, and aggregate request stats. See `docs/hermes-visual-plugin.md` for details.

## Execution Paths

Default fast path:

```text
Hermes input -> codegen -> Codex -> Hermes response
```

Local LLM assisted path:

```text
Hermes input -> local LLM rewrite -> Codex -> local LLM polish -> Hermes response
```

The default `direct_codex` path is faster and lets Codex receive the user's original coding request directly. The optional `qwen_codex` path uses a local OpenAI-compatible model to rewrite casual input into a clearer Codex prompt, then polish the final result for Hermes. See `docs/execution-paths.md` for the full diagrams and tradeoffs.

## License

MIT
