# Hermes Visual Plugin

This repository includes a local Hermes-friendly plugin template at:

```text
plugins/codegen-dashboard
```

It provides:

- a Hermes skill for visual codegen inspection prompts;
- an MCP config that points at the existing `codegen_orchestrator` MCP server;
- a local dashboard server;
- a browser dashboard at `http://127.0.0.1:8765`.

This is meant to give Hermes users a visible control surface instead of only seeing `mcp codegen codegen handle` in the background.

## Run The Dashboard

From the repository root:

```powershell
python plugins\codegen-dashboard\scripts\dashboard_server.py
```

Open:

```text
http://127.0.0.1:8765
```

If the port is busy:

```powershell
python plugins\codegen-dashboard\scripts\dashboard_server.py --port 8766
```

## Hermes Prompts

After installing or loading the plugin, try:

```text
打开 codegen 可视化面板
```

```text
检查 codegen dashboard 状态
```

```text
查看 codegen 最近 7 天统计
```

## Privacy

The dashboard does not show API keys, OAuth tokens, prompts, or generated code. It displays only configuration status and aggregate accounting stats.
