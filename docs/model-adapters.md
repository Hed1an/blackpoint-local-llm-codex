# Model Adapters

This project is not tied to one local model. The local LLM layer talks to an OpenAI-compatible chat endpoint, with an Ollama-native mode available when you want `think:false` and `keep_alive`.

## Local LLM Templates

Use one of these blocks in `codegen.env`, then set `LOCAL_LLM_MODEL` to your actual model name.

### Ollama

```env
LOCAL_LLM_BASE_URL=http://127.0.0.1:11434/v1
LOCAL_LLM_MODEL=qwen3-vl:latest
LOCAL_LLM_API_STYLE=ollama_chat
LOCAL_LLM_THINK=false
LOCAL_LLM_KEEP_ALIVE=8760h
```

Good alternatives:

```env
LOCAL_LLM_MODEL=qwen2.5-coder:7b
LOCAL_LLM_MODEL=deepseek-coder-v2:latest
LOCAL_LLM_MODEL=llama3.1:8b
```

### vLLM

```env
LOCAL_LLM_BASE_URL=http://127.0.0.1:8000/v1
LOCAL_LLM_MODEL=Qwen/Qwen2.5-Coder-7B-Instruct
LOCAL_LLM_API_STYLE=openai
LOCAL_LLM_API_KEY=local-dummy
```

### LM Studio

```env
LOCAL_LLM_BASE_URL=http://127.0.0.1:1234/v1
LOCAL_LLM_MODEL=local-model
LOCAL_LLM_API_STYLE=openai
LOCAL_LLM_API_KEY=lm-studio
```

### llama.cpp server

```env
LOCAL_LLM_BASE_URL=http://127.0.0.1:8080/v1
LOCAL_LLM_MODEL=local-model
LOCAL_LLM_API_STYLE=openai
LOCAL_LLM_API_KEY=local-dummy
```

## Prompt Contract For Local Models

The local model is used for language-side work, not final code generation:

- `rewrite_prompt`: convert the user's coding request into a concise, structured English prompt for Codex.
- `polish_response`: turn generated code into a Chinese explanation while preserving full code blocks.

For weaker local models, prefer `CODEGEN_ROUTE_MODE=direct_codex` first. Switch to `qwen_codex` only after `codegen doctor` and a mock/live smoke test pass.

## Codex Model And Reasoning

The Codex CLI backend reads these settings:

```env
CODE_X_MODEL=gpt-5.5
CODE_X_REASONING_EFFORT=medium
```

`CODE_X_REASONING_EFFORT` accepts:

```text
minimal | low | medium | high
```

The default is `gpt-5.5` with `medium` reasoning. Increase to `high` for harder refactors and debugging; lower to `low` for small scripts where speed matters.
