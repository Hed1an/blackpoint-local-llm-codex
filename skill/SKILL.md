---
name: local-llm-codex
description: "Use when 用户提出编程类请求(写代码/改bug/脚本/算法/API集成/正则/重构):走 本地LLM改写→Codex生成→本地LLM润色 流水线,DeepSeek 仅兜底,节省 token。"
version: 1.0.0
author: Hed1an
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [codegen, llm-routing, codex, token-saving, local-llm]
---

# local-llm-codex — 编程请求 token 节省流水线

## 触发条件

- 用户的请求属于**编程类**(写代码、改 bug、脚本、算法、API 集成、正则、重构、单元测试、部署脚本)
- 目标:**能用本地模型 + Codex 完成的工作,绝不消耗 DeepSeek token**

## 架构(两种模式,一个开关切换)

```
快模式(默认,CODEGEN_ROUTE_MODE=direct_codex):
  用户编程请求 → Codex CLI 直接生成(可在仓库内创建文件)→ 提取代码封装回 Hermes
  → 生成失败 → DeepSeek v4 flash 兜底        [耗时 ~30s-1min]

省 token 模式(CODEGEN_ROUTE_MODE=qwen_codex):
  用户编程请求 → ① 本地 LLM(免费)改写 → ② Codex 生成 → ③ 本地 LLM 润色 → 展示
  → 任一环节失败 → DeepSeek 兜底              [耗时 5-8min,本地模型慢]
```

## 调用方式

### CLI(主路径,不依赖 Hermes 重启)

```bash
codegen "用户的原始编程请求"            # 走完整流水线
codegen --raw "..."                    # 跳过改写,原文直进 Codex
codegen --mode direct_deepseek "..."   # 强制 DeepSeek(旁路)
```

### 工具/MCP(重启 Hermes 桌面端后生效)

- `codegen_orchestrator/mcp_server.py` 注册为 MCP server,暴露 4 个工具:
  `rewrite_prompt` / `generate_code` / `polish_response` / `fallback_to_deepseek`
- 注册命令:`hermes mcp add codegen --command python --args <path>/mcp_server.py`

## 配置

配置文件:`~/.hermes/codegen.env`(或仓库根 `codegen.env`,进程 env 优先)

| 变量 | 默认 | 说明 |
|---|---|---|
| `CODEGEN_ORCHESTRATOR_ENABLED` | `true` | 总开关,false=完全旁路 |
| `CODEGEN_ROUTE_MODE` | `direct_codex` | `direct_codex`(快,默认)/ `qwen_codex`(省token) / `direct_deepseek` / `auto` |
| `CODE_X_BACKEND` | `codex_cli` | `codex_cli` / `openai_chat` / `chatgpt_codex` / `mock` |
| `CODE_X_MODE` | `live` | `mock` 强制返回示例代码 |
| `LOCAL_LLM_BASE_URL` | `http://127.0.0.1:11434/v1` | qwen_codex 模式才需要本地模型 |
| `LOCAL_LLM_MODEL` | `qwen3-vl:latest` | 本地模型名 |
| `FALLBACK_DEEPSEEK_API_KEY` | — | DeepSeek 兜底 key(也可用环境变量 `DEEPSEEK_API_KEY`) |
| `CODEGEN_TOKEN_ACCOUNTING` | `true` | JSONL 记账 saved_tokens |

> ⚠️ `codex_cli` 后端要求 cwd 是 **git 仓库**(Codex 会在仓库里创建文件);
> 传非仓库目录会报 `ERR_CODEX_NO_REPO`,可先 `git init` 或改用 `chatgpt_codex` 后端。

## 兜底矩阵(故障 → 动作)

| 故障 | 动作 |
|---|---|
| 本地 LLM 连不上 | 重试 2 次 → 整链回退 DeepSeek |
| 本地 LLM 输出非 JSON | 重试 1 次 → 回退 |
| Codex CLI 未装 | 自动切 `openai_chat` → 否则回退 |
| 429 限流 | 退避 5s 重试 1 次 → 回退 |
| 代码截断 | 重试一次(max_tokens×1.5)→ 带 truncated 继续 |
| **推理模型空 content**(`finish_reason=length` 且 content 为空) | **检测后放大 max_tokens(≥16384)重试** |

## 故障排查

> 📚 完整实战踩坑记录(11 条,含修复方案)见仓库 **`docs/实战踩坑.md`**;配置手册见 **`docs/pipeline-config.md`**。

1. **`ERR_LLM_SCHEMA` / 空 content** → 本地模型是推理模型:调大 `LOCAL_LLM_MAX_TOKENS`,确认客户端只取 `content` 字段
2. **`ERR_CODEX_NOT_INSTALLED`** → `npm install -g @openai/codex`;gateway 场景加 `--sandbox danger-full-access`
3. **`ERR_FALLBACK_FAILED`** → 检查 `DEEPSEEK_API_KEY` 或 `FALLBACK_DEEPSEEK_API_KEY` 是否配置(Windows 下常见于注册表用户环境变量,需写入 codegen.env)
4. **DeepSeek 兜底返回空** → deepseek-v4-flash 也是推理模型,走 max_tokens 放大重试逻辑(已在 deepseek.py 处理)

## 验证

```bash
codegen "写一个 bash 脚本:批量重命名当前目录的 .jpg 为日期前缀"  # 应返回中文解释+完整代码
codegen --mode direct_deepseek "..."   # 对比:走 DeepSeek 的 token 消耗
# 记账查看:codegen stats 或看 ~/.hermes/logs/codegen/*.jsonl
```
