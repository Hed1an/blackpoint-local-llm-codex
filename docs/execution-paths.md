# Execution Paths

`local-llm-codex` has two main coding-request paths. Both start from Hermes and both use Codex for the actual code-generation work, but they differ in whether the local LLM is used before and after Codex.

## Path A: Fast Path, `direct_codex`

This is the default path.

```text
Hermes user input
  -> codegen classifier
  -> Codex / GPT code generation
  -> codegen result wrapper
  -> Hermes response
```

Equivalent internal flow:

```text
Hermes
  -> codegen_handle
  -> codegen_orchestrator.handle_request
  -> codex_bridge.generate_code
  -> _format_direct_reply
  -> Hermes
```

Use this path when:

- you want the fastest coding workflow;
- your local LLM is not installed yet;
- your local LLM is weaker or unstable;
- you want Codex to receive the user's original intent directly.

Advantages:

- Fewer moving parts: no local rewrite or polish stage.
- Lower latency: it skips two local LLM calls.
- Better for precise code changes: Codex receives the original request and repository context directly, which reduces the chance that a weak local model rewrites away important details.
- Easier onboarding: new users only need Codex credentials/backend working first.

Configure it with:

```env
CODEGEN_ROUTE_MODE=direct_codex
```

## Path B: Local LLM Assisted Path, `qwen_codex`

This path uses a local OpenAI-compatible model before and after Codex.

```text
Hermes user input
  -> codegen classifier
  -> local LLM rewrites the request into a structured Codex prompt
  -> Codex / GPT code generation
  -> local LLM polishes the result for Hermes
  -> Hermes response
```

Equivalent internal flow:

```text
Hermes
  -> codegen_handle
  -> local_llm.rewrite_prompt
  -> codex_bridge.generate_code
  -> local_llm.polish_response
  -> Hermes
```

Use this path when:

- you want Chinese or mixed-language requests normalized before they reach Codex;
- you want the final response polished into a more readable Hermes-facing explanation;
- you want local models to handle language cleanup work without spending fallback-provider tokens;
- your local model is reliable enough for rewrite and polish tasks.

Advantages:

- Better prompt structure: the local LLM can turn casual user input into clearer requirements, constraints, files, and expected output for Codex.
- Better final presentation: the local LLM can organize generated code into a cleaner Chinese explanation for Hermes.
- Token isolation: language cleanup happens locally; DeepSeek or another fallback provider is used only when the main chain fails.
- Model flexibility: the local LLM only needs an OpenAI-compatible chat endpoint, so users can use Ollama, vLLM, LM Studio, llama.cpp server, or another compatible local model.

Configure it with:

```env
CODEGEN_ROUTE_MODE=qwen_codex
LOCAL_LLM_BASE_URL=http://127.0.0.1:11434/v1
LOCAL_LLM_MODEL=qwen3-vl:latest
```

`LOCAL_LLM_MODEL` can be changed to any compatible local model name.

## Fallback Path

If the selected coding path fails, the orchestrator can fall back to the configured fallback provider.

```text
main path fails
  -> fallback provider, for example DeepSeek
  -> Hermes response
```

Fallback is for reliability, not the normal path. Configure the fallback credentials separately from the Hermes desktop model settings.

## Which Path Should Users Start With?

Start with `direct_codex`. It has the fewest dependencies and lets Codex handle code changes with maximum fidelity to the user's request.

Switch to `qwen_codex` after `codegen doctor` passes and your local model is stable. That gives a more polished Hermes experience while keeping language-processing work local.
