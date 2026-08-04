# Quickstart

This project routes coding requests through Codex, with an optional local LLM rewrite/polish stage. DeepSeek or another fallback provider is used only as a fallback.

## Execution paths

Default fast path:

```text
Hermes input -> codegen -> Codex -> Hermes response
```

Local LLM assisted path:

```text
Hermes input -> local LLM rewrite -> Codex -> local LLM polish -> Hermes response
```

For the full route diagrams and tradeoffs, see [`execution-paths.md`](execution-paths.md).

## 1. Create a virtual environment

```bash
python -m venv .venv
.venv\Scripts\activate  # Windows PowerShell
python -m pip install -e ".[dev]"
```

On macOS/Linux:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

## 2. Create config

```bash
codegen init
```

This writes `codegen.env` in the current directory without overwriting an existing file.

## 3. Check readiness

```bash
codegen doctor
codex-bridge auth-status
```

`codegen doctor` checks the local LLM settings, fallback credentials, Codex backend selection, log path, and importability of the local packages.

For non-Ollama local models and Codex model/reasoning settings, see [`model-adapters.md`](model-adapters.md).

## 4. Run offline smoke tests

```bash
python -m pytest
codegen handle "write a python function that adds two numbers" --backend mock --json
```

## 5. Run with live services

Start your local OpenAI-compatible model service, for example Ollama:

```bash
ollama serve
ollama pull qwen3-vl:latest
```

Then edit `codegen.env` and run:

```bash
codegen handle "write a python script to compress jpg files under 500kb"
```

## Windows encoding note

All source files are UTF-8. If Chinese text looks garbled in PowerShell, run:

```powershell
chcp 65001
$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::UTF8
```
