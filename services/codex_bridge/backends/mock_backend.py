"""mock 后端 — 返回内置示例代码, 不发起真实调用。

验收要求: 无凭证环境下 generate_code(..., backend='mock') 必须可用。
"""

from __future__ import annotations

from .base import Backend, BackendResult, estimate_tokens

SAMPLES: dict[str, str] = {
    "python": (
        "from PIL import Image\n"
        "import os\n"
        "import glob\n\n"
        "def compress_jpg_folder(folder, max_kb=200):\n"
        "    \"\"\"Compress all JPG images in a folder to under max_kb each.\"\"\"\n"
        "    for path in glob.glob(os.path.join(folder, '*.jpg')):\n"
        "        img = Image.open(path)\n"
        "        img.save(path, 'JPEG', quality=85)\n"
        "        while os.path.getsize(path) > max_kb * 1024:\n"
        "            q = max(10, 85 - 10)\n"
        "            img.save(path, 'JPEG', quality=q)\n"
        "        print(f'compressed: {path}')\n\n"
        "if __name__ == '__main__':\n"
        "    compress_jpg_folder('.')\n"
    ),
    "javascript": (
        "// Compress all JPG images in a folder (Node.js + sharp)\n"
        "const sharp = require('sharp');\n"
        "const fs = require('fs');\n"
        "const path = require('path');\n\n"
        "async function compressFolder(folder, maxBytes = 200 * 1024) {\n"
        "  for (const file of fs.readdirSync(folder)) {\n"
        "    if (!file.endsWith('.jpg')) continue;\n"
        "    const p = path.join(folder, file);\n"
        "    await sharp(p).jpeg({ quality: 85 }).toFile(p + '.tmp.jpg');\n"
        "    fs.renameSync(p + '.tmp.jpg', p);\n"
        "    console.log('compressed:', p);\n"
        "  }\n"
        "}\n\n"
        "compressFolder('.');\n"
    ),
    "bash": (
        "#!/usr/bin/env bash\n"
        "# Compress all JPG images in a folder\n"
        "for img in \"$1\"/*.jpg; do\n"
        "  convert \"$img\" -quality 85 \"$img\"\n"
        "  echo \"compressed: $img\"\n"
        "done\n"
    ),
    "html": (
        "<!DOCTYPE html>\n"
        "<html lang=\"zh-CN\">\n"
        "<head><meta charset=\"utf-8\"><title>示例</title></head>\n"
        "<body><h1>Hello from codex_bridge mock</h1></body>\n"
        "</html>\n"
    ),
    "sql": (
        "-- Example: find large tables\n"
        "SELECT table_name, table_rows\n"
        "FROM information_schema.tables\n"
        "WHERE table_schema = DATABASE()\n"
        "ORDER BY table_rows DESC\n"
        "LIMIT 10;\n"
    ),
}

FALLBACK = SAMPLES["python"]


class MockBackend(Backend):
    name = "mock"

    def generate(self, prompt: str, context: dict | None, options: dict) -> BackendResult:
        ctx = context or {}
        hint = (ctx.get("language_hint") or "").lower()
        if hint in ("py", "python"):
            lang = "python"
        elif hint in ("js", "javascript", "node"):
            lang = "javascript"
        elif hint in ("sh", "bash", "shell", "zsh"):
            lang = "bash"
        elif hint in ("html", "htm"):
            lang = "html"
        elif hint in ("sql",):
            lang = "sql"
        else:
            lang = "python"

        code = SAMPLES.get(lang, FALLBACK)
        raw = (
            "Here is the requested code (mock backend, no real LLM call):\n\n"
            f"```{lang}\n{code}```\n"
        )
        return BackendResult(
            raw_response=raw,
            model="mock",
            input_tokens=estimate_tokens(prompt),
            output_tokens=estimate_tokens(code),
            estimated=True,
            finish_reason="stop",
            extra={"mock": True},
        )
