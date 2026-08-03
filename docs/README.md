# 本地 LLM × Codex 编排架构 — 设计文档

> 目标：为「本地 Qwen3-VL 整理语言 → Codex/GPT 生成代码 → Qwen3-VL 在 Hermes 中整理答案」链路建立可执行设计，
> 减少 DeepSeek v4 flash 的 token 消耗。本文档是后续所有实现任务的唯一设计依据（spec）。

- 根任务：t_c6d2c7b6「本地LLM连接codex」
- 本文档来源：设计任务 t_ca9e6172
- 日期：2026-08-03

## 文档索引

| 文档 | 内容 |
|---|---|
| [architecture.md](./architecture.md) | 总体架构、数据流图（ASCII + Mermaid）、部署拓扑、流水线状态机、Hermes 集成方案 |
| [interfaces.md](./interfaces.md) | **四大核心接口规范**：rewrite_prompt / generate_code / polish_response / fallback_to_deepseek，含 JSON Schema、超时、重试、错误码、截断处理 |
| [routing.md](./routing.md) | 模型路由配置、env 清单、开关、请求分类规则、回退矩阵、环境实测数据 |
| [config.example.env](./config.example.env) | 可直接复制的示例环境变量文件 |

## 一句话架构

> **Hermes 收到编程类请求 → 本地 qwen3-vl（免费）改写为 Codex 提示词 → Codex/GPT（GPT Plus 订阅）生成代码 → 本地 qwen3-vl 润色为中文回复 → Hermes 展示；任一环节失败自动回退 DeepSeek v4 flash 兜底，并记录全程 token 消耗。**

模型分工（成本最优）：

| 环节 | 承担模型 | 为什么 |
|---|---|---|
| 语言整理（改写/润色） | 本地 qwen3-vl（Ollama，免费） | 语言任务不需要旗舰模型，本地跑省 token |
| 代码生成 | Codex/GPT（已购 GPT Plus，走 OAuth 凭证） | 代码质量由 Codex 保证，不再消耗 DeepSeek |
| 兜底 | DeepSeek v4 flash（Hermes 默认模型） | 只在本地模型或 Codex 不可用时兜底 |

## 环境实测（2026-08-03 探测，实现时以此为准）

| 项目 | 实测结果 | 结论 |
|---|---|---|
| 本地模型端点 | `http://127.0.0.1:11434/v1`（Ollama）响应 200 | **默认 base_url 定为 `http://127.0.0.1:11434/v1`**，模型名 `qwen3-vl:latest` |
| OpenAI 兼容 | `/v1/chat/completions` 可用，返回标准 `usage`（prompt/completion tokens） | token 记账有真实数据来源 |
| 单次延迟 | 极小请求 ~0.8s | 可接受；首次加载/长输出时需留足超时 |
| qwen3-vl 输出特点 | 先输出 `reasoning` 字段再输出 `content`；`max_tokens` 过小会 `finish_reason=length` 导致 content 为空 | **客户端必须只取 `content` 字段、预算充足 max_tokens、容错 JSON 解析** |
| Codex CLI | 未安装（PATH 中无 `codex`） | codex_cli 后端需 `npm install -g @openai/codex`；在此之前可用 openai_chat / mock 后端 |
| Codex 凭证 | `~/.codex/auth.json` 存在，`auth_mode=oauth`（GPT Plus OAuth，含 access/refresh token），无 `OPENAI_API_KEY` | 走 OAuth 而非 API key；见 routing.md §5 凭证接入 |

## 任务对照（本设计 → 下游实现任务）

| 下游任务 | 依据章节 | 交付物 |
|---|---|---|
| t_d2ff1be1 封装本地 Qwen3-VL 语言整理服务 | architecture.md §2、interfaces.md §2/§4、routing.md §2 | local_llm 服务（rewrite_prompt + polish_response） |
| t_85c3cee2 接入 Codex/GPT 代码生成通道 | interfaces.md §3、routing.md §5 | codex_bridge（generate_code，三后端 + mock） |
| t_f4740f9a Hermes 集成与 DeepSeek fallback | architecture.md §5、interfaces.md §5、routing.md §4/§6 | orchestrator + fallback + token 记账 + 集成测试 |
| t_c9b1c609 端到端联调与 token 节约验证 | routing.md §7、interfaces.md §6 | README + 节约报告 |

## 验收对照

| 验收项 | 位置 |
|---|---|
| 数据流：Hermes→改写→Codex→润色→展示 | architecture.md §2 数据流图 |
| rewrite_prompt 定义 | interfaces.md §2 |
| generate_code 定义 | interfaces.md §3 |
| polish_response 定义 | interfaces.md §4 |
| fallback_to_deepseek 定义 | interfaces.md §5 |
| 模型路由配置（qwen 优先语言 / Codex 生成 / DeepSeek 兜底） | routing.md §1 路由表 + §3 env 清单 |
