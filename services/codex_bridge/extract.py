"""代码提取 — 从 raw_response 提取纯代码与语言 (interfaces.md §3.2)。"""

from __future__ import annotations

import re
from typing import Optional, Tuple

# ```lang\n ... ``` 代码围栏 (允许 ``` 单独成行或内容紧随)
FENCE_BLOCK_RE = re.compile(
    r"```([\w+#.\-]*)[ \t]*\r?\n([\s\S]*?)(?:\r?\n)?```", re.MULTILINE
)
# 退化情形: 开围栏后内容紧贴 (无换行), 如 ```python print('x')```
FENCE_INLINE_RE = re.compile(r"```([\w+#.\-]*)[ \t]*([\s\S]*?)```")

KNOWN_LANGS = {
    "python", "py", "javascript", "js", "typescript", "ts", "bash", "sh", "shell",
    "powershell", "ps1", "cmd", "batch", "html", "css", "json", "yaml", "yml",
    "sql", "java", "go", "golang", "rust", "rs", "c", "cpp", "c++", "csharp", "cs",
    "ruby", "php", "swift", "kotlin", "dart", "lua", "perl", "r", "vue", "jsx",
    "tsx", "dockerfile", "makefile", "toml", "xml", "markdown", "md", "text",
}


def _normalize_lang(lang: str) -> str:
    lang = (lang or "").strip().lower()
    if lang in ("py",):
        return "python"
    if lang in ("js",):
        return "javascript"
    if lang in ("ts",):
        return "typescript"
    if lang in ("sh", "shell"):
        return "bash"
    return lang


def extract_code(
    raw_response: str, language_hint: str | None = None
) -> Tuple[str, str | None]:
    """从模型原始输出中提取纯代码与语言。

    - 优先取所有 ```lang 围栏块, 按出现顺序拼接 (块间空行分隔);
      语言取第一个围栏标注, 否则回退 language_hint。
    - 无围栏时: 若全文看起来是代码 (无自然语言痕迹), 整段作为代码;
      否则返回空 code 与 language_hint (由调用方决定是否报截断/空响应错误)。

    返回 (code, language)。code 可能为空字符串。
    """
    if not raw_response:
        return "", language_hint

    blocks = FENCE_BLOCK_RE.findall(raw_response)
    if not blocks:
        blocks = [(lang, content) for lang, content in FENCE_INLINE_RE.findall(raw_response)
                  if content.strip()]

    if blocks:
        code_parts: list[str] = []
        language: str | None = language_hint
        for lang, content in blocks:
            norm = _normalize_lang(lang)
            if norm and language is None:
                language = norm
            code_parts.append(content.rstrip())
        code = "\n\n".join(p for p in code_parts if p.strip())
        return code, language

    # 无围栏: 启发式判定整段即代码
    stripped = raw_response.strip()
    lines = stripped.splitlines()
    if len(lines) >= 1:
        code_like = _looks_like_code(stripped)
        if code_like:
            return stripped, language_hint
    return "", language_hint


def _looks_like_code(text: str) -> bool:
    """粗糙启发式: 整段是否更像代码而非自然语言说明。

    强信号 (行首关键字/标记) 命中 1 个即判代码; 弱信号 (函数调用/操作符/括号)
    需命中 2 个。覆盖无围栏的裸代码输出 (如 `print(42)`)。
    """
    if len(text) < 2:
        return False
    strong = [
        # 行首关键字
        r"^\s*(def|function|func|const|let|var|class|import|from|#include|using|namespace|package|public|private|static|void|int|str|print|return|echo|SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|REPLACE)\b",
        # 标记语言 / 脚本
        r"^\s*<[!?/]?[a-zA-Z]",
        r"^\s*(require|pip|npm|git|cd |ls |curl |wget |docker|#!/)",
    ]
    weak = [
        r"\b\w+\s*\(",           # 函数调用
        r"[;{}\[\]]",            # 代码括号/分号
        r"==|!=|<=|>=|=>|->",    # 操作符
        r"^\s*['\"`]",           # 引号开头
        r"\b(return|print|echo|console\.log|System\.out)\b",
    ]
    s = sum(1 for p in strong if re.search(p, text, re.MULTILINE))
    w = sum(1 for p in weak if re.search(p, text))
    return s >= 1 or w >= 2
