"""截断检测 — interfaces.md §3.4 的 4 条启发式规则。

规则:
  1. 代码围栏配对: raw_response 中 ``` 数量为奇数 → 截断。
  2. 尾部标记: 输出以未闭合围栏/半个单词/省略号结尾。
  3. token 用尽: 上游 finish_reason == "length" (openai_chat) 或异常 stop_reason。
  4. 长度信号: 提取出的 code 长度接近 max_tokens 上限。
"""

from __future__ import annotations

import re

TRUNCATED_FINISH_REASONS = {"length"}


def detect_truncated(
    raw_response: str,
    *,
    code: str | None = None,
    max_tokens: int | None = None,
    finish_reason: str | None = None,
    stop_reason: str | None = None,
) -> bool:
    """返回 True 表示输出疑似被截断。"""
    raw = raw_response or ""

    # 规则 1: 围栏配对 (偶数个 ``` 才闭合)
    fence_count = raw.count("```")
    if fence_count % 2 == 1:
        return True

    # 规则 2: 尾部标记 — 文本以"未闭合的开围栏"结尾
    #   (合法结尾是 ``` 闭合围栏; 若最后一个围栏后紧跟语言名/内容, 则是开围栏, 未闭合)
    if fence_count > 0:
        last_idx = raw.rfind("```")
        after = raw[last_idx + 3 :]
        if re.match(r"^[\w+#.\-]", after):
            return True
    # 尾部省略号 (启发式, 只对末尾生效, 避免误伤合法 "...")
    tail = raw[-40:].strip()
    if tail.endswith("…"):
        return True

    # 规则 3: token 用尽
    if finish_reason and str(finish_reason).lower() in TRUNCATED_FINISH_REASONS:
        return True
    if stop_reason and "length" in str(stop_reason).lower():
        return True

    # 规则 4: 长度信号 — code 字符数接近 max_tokens (粗估, 保守阈值 0.9)
    if code and max_tokens:
        # 中英混合平均 ~1 字符/token, 用 0.9 阈值保守标记
        if len(code) > max_tokens * 0.9:
            return True

    return False
