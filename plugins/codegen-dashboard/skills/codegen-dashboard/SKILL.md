---
name: codegen-dashboard
description: Use when the user wants to visually run, inspect, open, or monitor local-llm-codex/codegen inside Hermes.
---

# Codegen Dashboard

Use this skill when the user asks to open or inspect the local-llm-codex visual panel, dashboard, health view, stats view, or Hermes visual runner.

## What This Plugin Provides

- A local browser dashboard at `http://127.0.0.1:8765`.
- Read-only health checks for route mode, fallback readiness, local model settings, Codex backend, Codex model, and reasoning effort.
- Read-only accounting stats from the existing codegen JSONL logs.
- A visible Hermes workflow, so users do not only see an opaque `codegen handle` MCP call.

## Start The Dashboard

From the repository root:

```powershell
python plugins\codegen-dashboard\scripts\dashboard_server.py
```

Then open:

```text
http://127.0.0.1:8765
```

If port `8765` is busy:

```powershell
python plugins\codegen-dashboard\scripts\dashboard_server.py --port 8766
```

## Safety

The dashboard does not display API keys, OAuth tokens, prompts, or generated code. It only reads configuration status and aggregate accounting stats.

## Useful Hermes Prompts

- `打开 codegen 可视化面板`
- `检查 codegen dashboard 状态`
- `查看 codegen 最近 7 天统计`
- `用 codegen mock 跑一个脚本生成测试`
