"""核心业务：rewrite_prompt / polish_response（interfaces.md §2 / §4）。

流程（两接口一致）：
  1. 组装内置提示词模板（§2.4 / §4.4）；
  2. 按接口超时/重试表调用上游（连接失败、5xx、timeout 可重试，指数退避）；
  3. 剥离 ```json 围栏 → 解析 JSON → 校验 schema；
  4. 组装响应（含 metadata 块 §0.3）并写 JSONL 记账（§6）。

qwen3-vl 特例（实测，父任务 t_ca9e6172 探测）：
  - 推理模型：先出 reasoning 再出 content，客户端只取 content；
  - finish_reason=length 且内容不可用 → 自动放大 max_tokens（×2，上限 3 倍）重试一次。
"""

import json
import re
import time
import uuid
from difflib import SequenceMatcher

from .accounting import log_stage
from .client import chat_completion
from .config import Config, load_config
from .errors import (
    LLMError,
    bad_request,
    llm_schema,
)

# ---------------------------------------------------------------- 提示词模板

REWRITE_TEMPLATE = """你是代码生成提示词工程师。把用户的编程请求改写成一段精炼、结构化的英文 prompt，供顶级代码生成模型使用。要求：
1. 用英文输出；2. 用编号列出需求；3. 明确输入、输出、约束、边界情况；4. 保留技术栈/语言线索；5. 不要写代码本身，只写提示词。
只输出 JSON：{{"prompt": "...", "language_hint": "...", "rewritten": true}}
用户请求：{user_message}"""

REWRITE_CONTEXT_BLOCK = """
背景上下文（仅作参考，不要重复到 prompt 里）：
{c}

注意：以上背景属于用户环境，若与请求无关可忽略。"""

POLISH_TEMPLATE = """你是代码讲解助手。把下面的代码整理成一段清晰的中文回复：先一句话说明它做什么，再给出完整代码块（```{language} 围栏），最后写使用说明和注意事项。代码必须完整保留，不要省略、不要写"省略"。
用户原始请求：{user_message}
代码：
{code}
只输出 JSON：{{"message": "...", "complete": true}}"""

# ---------------------------------------------------------------- 工具函数

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?([\s\S]*?)\n?```\s*$")
_CODEBLOCK_RE = re.compile(r"```(\w*)\n([\s\S]*?)```", re.MULTILINE)
_NORM_RE = re.compile(r"\s+")


def _new_request_id(body_request_id=None):
    if body_request_id and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", str(body_request_id)):
        return str(body_request_id)
    return uuid.uuid4().hex


def _strip_fences(text):
    text = text.strip()
    m = _FENCE_RE.match(text)
    return m.group(1).strip() if m else text


def _parse_json_lenient(text):
    """剥离围栏后解析 JSON；失败返回 None（由调用方决定重试或报 ERR_LLM_SCHEMA）。"""
    stripped = _strip_fences(text)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def _extract_code_blocks(message):
    """从 message 中回读 ```lang\n...``` 代码块清单。"""
    blocks = []
    for m in _CODEBLOCK_RE.finditer(message):
        lang = m.group(1).strip() or None
        blocks.append({"language": lang, "content": m.group(2)})
    return blocks


def _normalize(s):
    return _NORM_RE.sub("", s or "")


def _completeness(code_blocks, code):
    """§4.3 完整性校验：围栏配对 + 归一化比对（严重缺失 → False）。"""
    extracted = "\n".join(b["content"] for b in code_blocks)
    if not extracted.strip():
        return False
    a, b = _normalize(extracted), _normalize(code)
    if not b:
        return False
    ratio = SequenceMatcher(None, a, b).ratio()
    length_ok = len(a) >= len(b) * 0.7
    return ratio >= 0.8 and length_ok


def _build_metadata(request_id, model, latency_ms, usage, attempts, extra=None):
    meta = {
        "request_id": request_id,
        "model": model,
        "backend": None,  # 本地模型服务无独立后端，由上游 model 字段标识
        "latency_ms": latency_ms,
        "input_tokens": usage.get("input") if usage else None,
        "output_tokens": usage.get("output") if usage else None,
        "attempts": attempts,
    }
    if extra:
        meta.update(extra)
    return meta


# ---------------------------------------------------------------- 底层调用

def _call_llm(messages, cfg, *, timeout_s, max_tokens, temperature, think=None):
    return chat_completion(
        messages,
        base_url=cfg.base_url,
        model=cfg.model,
        api_key=cfg.api_key,
        max_tokens=max_tokens,
        temperature=temperature,
        timeout_s=timeout_s,
        think=cfg.think if think is None else think,
        keep_alive=getattr(cfg, "keep_alive", None),
        api_style=cfg.api_style,
    )


def _retry_call(messages, cfg, *, timeout_s, max_tokens, temperature, retries, backoff=(1, 2),
                think=None):
    """带重试的上游调用。仅重试连接失败 / 5xx / 超时；400 等客户端错误不重试。

    返回 (content, finish_reason, model, usage, attempts)。
    """
    attempts = 0
    last_err = None
    for i in range(retries + 1):
        attempts += 1
        try:
            resp = _call_llm(
                messages, cfg,
                timeout_s=timeout_s, max_tokens=max_tokens,
                temperature=temperature, think=think,
            )
            return resp["content"], resp["finish_reason"], resp["model"], resp["usage"], attempts
        except LLMError as e:
            last_err = e
            if not e.retryable or i >= retries:
                raise
            time.sleep(backoff[i] if i < len(backoff) else backoff[-1])
    raise last_err  # pragma: no cover


def _parse_required_json(content, finish_reason, cfg, *, field_hint, max_tokens, temperature,
                         timeout_s, messages_template):
    """解析模型返回 JSON；处理 qwen3-vl 的 length 截断特例（放大 max_tokens 重试一次）。

    返回 (parsed, model, usage, attempts, final_max_tokens)。
    """
    attempts = 1
    parsed = _parse_json_lenient(content)
    if parsed is not None:
        return parsed, None, None, attempts, max_tokens

    # finish_reason=length → 大概率是推理吃光了预算：放大到至少 6144 一次性重试
    # （实测 qwen3-vl:latest 推理常达 3~4k 字符；×2 的保守翻倍不够，会二次截断）
    if finish_reason == "length" and max_tokens < cfg.max_tokens * 4:
        bigger = min(max(max_tokens * 2, 6144), cfg.max_tokens * 4)
        try:
            content2, fr2, model, usage, _ = _retry_call(
                messages_template(bigger),
                cfg,
                timeout_s=timeout_s,
                max_tokens=bigger,
                temperature=temperature,
                retries=0,
            )
        except LLMError:
            content2, fr2, model, usage = content, finish_reason, None, None
        attempts += 1
        parsed = _parse_json_lenient(content2)
        if parsed is not None:
            return parsed, model, usage, attempts, bigger

    if finish_reason != "length":
        try:
            content2, _fr2, model, usage, _ = _retry_call(
                messages_template(max_tokens),
                cfg,
                timeout_s=timeout_s,
                max_tokens=max_tokens,
                temperature=0.0,
                retries=0,
            )
        except LLMError:
            content2, model, usage = content, None, None
        attempts += 1
        parsed = _parse_json_lenient(content2)
        if parsed is not None:
            return parsed, model, usage, attempts, max_tokens

    raise llm_schema(
        f"{field_hint}返回内容无法解析为约定 JSON"
        f"（finish_reason={finish_reason!r}，前 200 字符：{content[:200]!r}）"
    )


def _log(cfg, request_id, stage, status, latency_ms, user_message_len, usage, attempts, debug=None):
    try:
        log_stage(
            cfg=cfg,
            request_id=request_id,
            stage=stage,
            status=status,
            latency_ms=latency_ms,
            user_message_len=user_message_len,
            input_tokens=usage.get("input") if usage else None,
            output_tokens=usage.get("output") if usage else None,
            prompt_debug=debug,
        )
    except OSError:
        pass  # 记账失败不影响主流程


# ---------------------------------------------------------------- 公共接口

def rewrite_prompt(user_message, context=None, options=None, cfg=None):
    """阶段 ①：用户意图 → Codex 提示词（interfaces.md §2）。

    context: {"cwd", "repo", "recent_files", "language"}（可选，仅作背景）
    options: {"max_tokens", "temperature", "request_id"}
    返回：{"prompt", "language_hint", "rewritten", "metadata"}
    """
    if not isinstance(user_message, str) or not user_message.strip():
        raise bad_request("user_message 必填且不能为空字符串")
    cfg = cfg or Config()
    context = context or {}
    options = options or {}

    request_id = _new_request_id(options.get("request_id"))
    max_tokens = int(options.get("max_tokens") or cfg.max_tokens)
    temperature = float(options.get("temperature", cfg.rewrite_temperature))
    timeout_s = float(options.get("timeout_s") or cfg.timeout_s)

    # 组装系统消息（§2.4 模板 + 可选背景）
    prompt = REWRITE_TEMPLATE.format(user_message=user_message)
    ctx_lines = []
    if context.get("cwd"):
        ctx_lines.append(f"- cwd: {context['cwd']}")
    if context.get("repo"):
        ctx_lines.append(f"- repo: {context['repo']}")
    recent = context.get("recent_files") or []
    if recent:
        ctx_lines.append(f"- recent_files: {', '.join(str(x) for x in recent[:10])}")
    if ctx_lines:
        prompt += REWRITE_CONTEXT_BLOCK.format(c="\n".join(ctx_lines))

    messages = [{"role": "user", "content": prompt}]

    started = time.monotonic()
    content, finish_reason, model, usage, attempts = _retry_call(
        messages, cfg,
        timeout_s=timeout_s, max_tokens=max_tokens, temperature=temperature,
        retries=2, backoff=(1, 2),
    )

    parsed, model2, usage2, attempts2, used_max = _parse_required_json(
        content, finish_reason, cfg,
        field_hint="rewrite_prompt",
        max_tokens=max_tokens, temperature=temperature,
        timeout_s=timeout_s,
        messages_template=lambda mt: [{"role": "user", "content": prompt}],
    )
    # _parse_required_json 放大重试后返回新的 model/usage
    model = model2 or model
    usage = usage2 or usage
    attempts = attempts + attempts2 - 1 if attempts2 > 1 else attempts

    latency_ms = int((time.monotonic() - started) * 1000)
    _log(cfg, request_id, "rewrite", "ok", latency_ms, len(user_message), usage, attempts)

    prompt_text = parsed.get("prompt")
    if not isinstance(prompt_text, str) or not prompt_text.strip():
        raise llm_schema("rewrite_prompt 返回 JSON 缺少非空 prompt 字段")

    language_hint = parsed.get("language_hint")
    if not isinstance(language_hint, str) or not language_hint.strip():
        language_hint = None
    rewritten = bool(parsed.get("rewritten", True))

    return {
        "prompt": prompt_text,
        "language_hint": language_hint,
        "rewritten": rewritten,
        "metadata": _build_metadata(request_id, model, latency_ms, usage, attempts),
    }


def polish_response(code, user_message, language=None, options=None, cfg=None):
    """阶段 ③：Codex 代码 → 带解释的中文回复（interfaces.md §4）。

    code: 纯代码（或 raw_response）
    language: 围栏标注语言（如 python），缺省自动探测/空
    options: {"max_tokens", "temperature", "language"(回复语言), "request_id"}
    返回：{"message", "code_blocks", "complete", "metadata"}
      complete=false 表示模型输出不完整（服务端已按 §4.5 提高温度重试一次），
      调用方按 polish_failed_policy=show_raw 降级；不抛 ERR_POLISH_INCOMPLETE。
    """
    if not isinstance(code, str) or not code.strip():
        raise bad_request("code 必填且不能为空字符串")
    if not isinstance(user_message, str) or not user_message.strip():
        raise bad_request("user_message 必填且不能为空字符串")
    cfg = cfg or Config()
    options = options or {}

    request_id = _new_request_id(options.get("request_id"))
    max_tokens = int(options.get("max_tokens") or cfg.max_tokens)
    temperature = float(options.get("temperature", cfg.polish_temperature))
    # §0.5 超时表：polish 默认 90s（长代码输出慢）；若全局配置更高则跟随配置
    timeout_s = float(options.get("timeout_s") or max(90, cfg.timeout_s))
    reply_language = options.get("language", "zh")
    language = language or "text"

    messages = [
        {
            "role": "user",
            "content": POLISH_TEMPLATE.format(
                language=language, user_message=user_message, code=code
            ),
        }
    ]

    started = time.monotonic()
    content, finish_reason, model, usage, attempts = _retry_call(
        messages, cfg,
        timeout_s=timeout_s, max_tokens=max_tokens, temperature=temperature,
        retries=2, backoff=(1, 2),
    )

    parsed, model2, usage2, attempts2, used_max = _parse_required_json(
        content, finish_reason, cfg,
        field_hint="polish_response",
        max_tokens=max_tokens, temperature=temperature,
        timeout_s=timeout_s,
        messages_template=lambda mt: [
            {"role": "user", "content": POLISH_TEMPLATE.format(
                language=language, user_message=user_message, code=code)}
        ],
    )
    model = model2 or model
    usage = usage2 or usage
    attempts = attempts + attempts2 - 1 if attempts2 > 1 else attempts

    message = parsed.get("message")
    if not isinstance(message, str) or not message.strip():
        raise llm_schema("polish_response 返回 JSON 缺少非空 message 字段")

    code_blocks = _extract_code_blocks(message)
    complete = _completeness(code_blocks, code)

    # §4.5：complete=false → 提高温度（0.6）重试一次
    if not complete:
        try:
            content2, _, model3, usage3, _ = _retry_call(
                messages, cfg,
                timeout_s=timeout_s, max_tokens=used_max, temperature=0.6,
                retries=0,
            )
        except LLMError:
            content2 = None
        if content2:
            attempts += 1
            parsed2 = _parse_json_lenient(content2)
            if parsed2 and isinstance(parsed2.get("message"), str) and parsed2["message"].strip():
                message = parsed2["message"]
                model = model3 or model
                usage = usage3 or usage
                code_blocks = _extract_code_blocks(message)
                complete = _completeness(code_blocks, code)

    latency_ms = int((time.monotonic() - started) * 1000)
    extra = {}
    if not complete:
        extra["polish_incomplete"] = True
        extra["polish_policy"] = "show_raw"  # 调用方按此降级
    _log(cfg, request_id, "polish", "ok" if complete else "incomplete",
         latency_ms, len(user_message), usage, attempts)

    return {
        "message": message,
        "code_blocks": code_blocks,
        "complete": complete,
        "metadata": _build_metadata(request_id, model, latency_ms, usage, attempts, extra),
    }


def health(cfg=None):
    """服务健康检查：轻量探测上游连通性（interfaces.md 服务自检用）。

    注意：qwen3-vl 是推理模型，max_tokens 太小会把全部预算烧在 reasoning 上
    导致 content 为空（finish_reason=length）——这里用 512 并放宽超时到 30s。
    """
    cfg = cfg or Config()
    try:
        _call_llm(
            [{"role": "user", "content": "ping"}],
            cfg,
            timeout_s=min(cfg.timeout_s, 30),
            max_tokens=512,
            temperature=0.0,
        )
        return {"status": "ok", "model": cfg.model, "base_url": cfg.base_url}
    except LLMError as e:
        return {"status": "degraded", "model": cfg.model, "base_url": cfg.base_url,
                "error": e.to_dict(None)["error"]}
