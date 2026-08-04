"""请求分类器 — routing.md §2 的关键字规则（0 延迟、0 token）。

命中任一正则即「编程类请求」→ 走 qwen3-vl + Codex 链路；
未命中 → 交由 Hermes 默认模型（DeepSeek）直接回答。
"""

from __future__ import annotations

import re

# routing.md §2 默认规则
CODE_REQUEST_PATTERNS = [
    r"写.{0,8}(代码|脚本|程序|函数|类|模块|爬虫)",
    r"(实现|编写|生成|创建).{0,10}(函数|脚本|程序|接口|api)",
    r"(修|修复|debug|解决|排查).{0,10}(bug|报错|错误|异常|问题)",
    r"(代码|脚本|编程|coding|代码生成|算法|正则|regex|单元测试|测试用例)",
    r"(重构|refactor|性能优化|优化).{0,6}(代码|函数|程序)",
    r"怎么(用|调用).{0,10}(api|库|包|模块|库函数)",
    r"deploy|部署|dockerfile|shell|bash|powershell|cmd",
]


def build_rules(extra_keywords: list[str] | None = None) -> list[re.Pattern]:
    """组装完整正则列表（默认规则 + 配置追加的关键字，追加项做转义全词匹配）。"""
    rules = [re.compile(p, re.IGNORECASE) for p in CODE_REQUEST_PATTERNS]
    for kw in extra_keywords or []:
        if not kw:
            continue
        rules.append(re.compile(re.escape(kw), re.IGNORECASE))
    return rules


def is_coding_request(message: str, extra_keywords: list[str] | None = None) -> tuple[bool, str | None]:
    """判断请求是否为编程类。返回 (是否编程, 命中的规则原文/None)。"""
    if not isinstance(message, str) or not message.strip():
        return False, None
    for rule in build_rules(extra_keywords):
        if rule.search(message):
            return True, rule.pattern
    return False, None
