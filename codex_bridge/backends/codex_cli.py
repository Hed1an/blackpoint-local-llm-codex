"""codex_cli 后端 — 子进程调用官方 Codex CLI (interfaces.md §3.3)。

命令 (实测 2026-08-03, codex-cli 0.146.0):
    codex exec --json --color never --sandbox <sandbox> --ephemeral [flags] "<prompt>"

- --json 输出 JSONL 事件: thread.started / turn.started / item.completed
  (agent_message.text) / turn.completed (usage) / turn.failed
- workspace-write 沙箱下用 -c 'approval_policy="untrusted"' 自动批准沙箱内写入
  (实测可创建文件); danger-full-access 需 --dangerously-bypass-approvals-and-sandbox。
- 必须在 git 仓库内运行: 未提供目录时自动创建临时 git 仓库 (§3.5)。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..errors import (
    CodexAuthError,
    CodexBridgeError,
    CodexNoRepoError,
    CodexNotInstalledError,
    CodexRateLimitError,
    CodexTimeoutError,
    CodexUpstreamError,
)
from .base import Backend, BackendResult


def _is_git_repo(path: Path) -> bool:
    if (path / ".git").exists():
        return True
    try:
        r = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--git-dir"],
            capture_output=True, text=True, timeout=10,
        )
        return r.returncode == 0
    except Exception:
        return False


# 追加到 codex_cli prompt 末尾，强制输出代码围栏（E2E 联调发现，t_c9b1c609）：
# agentic Codex 对需求清单式 prompt 会追问澄清或写文件不贴码，导致提取不到代码。
_CODE_OUTPUT_INSTRUCTION = (
    "IMPORTANT OUTPUT REQUIREMENT:\n"
    "- Write the complete code now. Do NOT ask clarifying questions — make "
    "reasonable assumptions for anything unspecified and proceed.\n"
    "- Put the FULL code inside a single markdown fenced code block with a "
    "language tag (e.g. ```python). Do not split it into fragments.\n"
    "- Do not merely describe the approach; the code block is mandatory.\n"
    "- Keep any explanation brief and outside the code block."
)


class CodexCliBackend(Backend):
    name = "codex_cli"

    def __init__(self, config):
        super().__init__(config)
        self._cached_bin: str | None = None

    # ── 自检 ──────────────────────────────────────────────
    def check_ready(self) -> None:
        if not self._find_codex():
            raise CodexNotInstalledError(
                "codex CLI 未安装。执行 `npm install -g @openai/codex` 后重试, "
                "或用 backend=chatgpt_codex / openai_chat / mock。",
                request_id=None,
            )

    def _find_codex(self) -> str | None:
        if self._cached_bin:
            return self._cached_bin
        bin_path = shutil.which(self.config.codex_bin)
        self._cached_bin = bin_path or ""
        return bin_path or None

    # ── 工作目录 ──────────────────────────────────────────
    def _resolve_workdir(self, context: dict | None, options: dict) -> Path:
        ctx = context or {}
        git_dir = options.get("git_dir") or ctx.get("repo") or ctx.get("cwd")
        if git_dir:
            p = Path(git_dir).expanduser().resolve()
            if not p.is_dir():
                raise CodexNoRepoError(f"git_dir 不存在: {p}")
            if not _is_git_repo(p):
                raise CodexNoRepoError(
                    f"codex_cli 需要在 git 仓库内运行, 但 {p} 不是 git 仓库"
                    "(先 `git init`, 或使用 backend=chatgpt_codex)。"
                )
            return p
        # 纯问答: 临时 git 目录 (§3.5), 不碰用户目录
        tmp = Path(tempfile.mkdtemp(prefix="codex-bridge-"))
        subprocess.run(["git", "init", "-q", str(tmp)], capture_output=True, timeout=15)
        return tmp

    # ── 生成 ──────────────────────────────────────────────
    def generate(self, prompt: str, context: dict | None, options: dict) -> BackendResult:
        opts = self._merge_options(options)
        self.check_ready()

        workdir = self._resolve_workdir(context, opts)
        self._last_workdir = str(workdir)
        timeout_s = min(int(opts["timeout_s"]), 600)  # §0.5: codex_cli 后台最多 600s
        sandbox = opts.get("sandbox", self.config.sandbox)

        # agentic Codex 对「需求清单式」prompt 容易只问问题/写文件不贴码
        # （E2E 实测 t_c9b1c609）→ 显式要求贴代码围栏，避免澄清追问。
        prompt = prompt + "\n\n" + _CODE_OUTPUT_INSTRUCTION

        cmd = [
            self._find_codex(), "exec",
            "--json", "--color", "never",
            "--sandbox", sandbox,
            "--ephemeral",
        ]
        if sandbox in ("workspace-write", "read-only"):
            cmd += ["-c", 'approval_policy="untrusted"']
        if sandbox == "danger-full-access":
            cmd += ["--dangerously-bypass-approvals-and-sandbox"]
        if opts.get("model"):
            cmd += ["-m", str(opts["model"])]
        if opts.get("reasoning_effort"):
            effort = str(opts["reasoning_effort"]).strip().lower()
            if effort not in ("minimal", "low", "medium", "high"):
                raise CodexBridgeError(
                    "CODE_X_REASONING_EFFORT must be one of: minimal, low, medium, high",
                    code="ERR_CODEX_UPSTREAM",
                    retryable=False,
                )
            cmd += ["-c", f'model_reasoning_effort="{effort}"']
        cmd += ["--", prompt]

        env = dict(os.environ)
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workdir),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            raise CodexTimeoutError(
                f"codex exec 超时 ({timeout_s}s)", retryable=True
            ) from None
        except OSError as e:
            raise CodexUpstreamError(f"无法启动 codex 进程: {e}", retryable=True) from e

        if proc.returncode != 0:
            self._raise_for_exit(proc)

        return self._parse_jsonl(proc.stdout, opts, timeout_s)

    def _raise_for_exit(self, proc: subprocess.CompletedProcess) -> None:
        stderr = (proc.stderr or "")[:2000]
        joined = stderr.lower()
        if any(k in joined for k in ("401", "authentication", "auth failed", "unauthorized", "login")):
            raise CodexAuthError(f"codex CLI 鉴权失败: {stderr.strip()[:300]}")
        if any(k in joined for k in ("429", "rate limit", "ratelimit", "too many requests")):
            raise CodexRateLimitError(f"codex CLI 限流: {stderr.strip()[:300]}")
        # 解析 stdout 中可能的失败事件
        failed_msg = self._find_failed_event(proc.stdout)
        raise CodexUpstreamError(
            f"codex exec 退出码 {proc.returncode}: {failed_msg or stderr.strip()[:300]}",
            retryable=proc.returncode >= 2,
        )

    def _read_changed_files(self, paths: list[str]) -> list[str]:
        """读取 codex 写入的文件，转成 ```lang 围栏块（失败/非文本文件跳过）。"""
        blocks: list[str] = []
        for p in paths:
            try:
                content = Path(p).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if not content.strip():
                continue
            lang = Path(p).suffix.lstrip(".").lower()
            if lang == "py":
                lang = "python"
            elif lang in ("sh",):
                lang = "bash"
            blocks.append(f"```{lang}\n{content.rstrip()}\n```")
        return blocks

    @staticmethod
    def _find_failed_event(stdout: str) -> str | None:
        for line in stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") in ("turn.failed", "response.failed"):
                return str(ev.get("error") or ev.get("reason") or ev)[:300]
        return None

    def _parse_jsonl(self, stdout: str, opts: dict, timeout_s: int) -> BackendResult:
        texts: list[str] = []
        changed_files: list[str] = []
        usage: dict | None = None
        failed: str | None = None
        for line in stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = ev.get("type")
            if t == "item.completed":
                item = ev.get("item") or {}
                if item.get("type") == "agent_message":
                    text = item.get("text")
                    if text:
                        texts.append(text)
                elif item.get("type") == "file_change":
                    # agentic Codex 把代码写进文件而不是贴围栏（实测 2026-08-03）
                    for ch in item.get("changes") or []:
                        p = ch.get("path")
                        if p and p not in changed_files:
                            changed_files.append(p)
            elif t == "turn.completed":
                usage = ev.get("usage")
            elif t in ("turn.failed", "response.failed"):
                failed = str(ev.get("error") or ev.get("reason") or ev)[:400]

        raw = "\n\n".join(texts).strip()
        if failed and not raw:
            raise CodexUpstreamError(f"codex 生成失败: {failed}", retryable=True)
        if not raw:
            raise CodexUpstreamError(
                "codex exec 未返回任何文本 (可能被沙箱/审批策略拦截)",
                retryable=True,
            )

        # agentic Codex 把代码写进文件、回复里只有叙述（含用法示例等干扰围栏）。
        # 有 file_change 时，文件内容才是交付物：raw 直接取文件围栏块，
        # 丢弃叙述（下游 polish 用 code + 原始请求，不需要叙述）。
        # （E2E 联调发现，t_c9b1c609：workspace-write 沙箱下实测 codex 写文件而非贴码）
        if changed_files:
            blocks = self._read_changed_files(changed_files)
            if blocks:
                raw = "\n\n".join(blocks)

        input_tokens = None
        output_tokens = None
        estimated = False
        if isinstance(usage, dict):
            input_tokens = usage.get("input_tokens")
            output_tokens = usage.get("output_tokens")
        if input_tokens is None or output_tokens is None:
            # CLI 无 usage 时按长度估算并标记 (§6.1)
            input_tokens = max(1, int(len(opts.get("prompt") or "") / 1.3))
            output_tokens = max(1, int(len(raw) / 1.3))
            estimated = True

        return BackendResult(
            raw_response=raw,
            model=opts.get("model") or "codex-cli (config default)",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated=estimated,
            finish_reason=None,
            stop_reason=None,
            extra={"exit_code": 0, "workdir": getattr(self, "_last_workdir", "")},
        )
