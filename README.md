# Codegen 编排器更新交付包（2026-08-04）

> 本包由 Hermes 整理，供 Codex 上传至 GitHub。**所有路径为 Windows 环境实际路径**，密钥已脱敏（见「⚠️ 密钥」节）。

## 一、本次改动总览

| # | 文件 | 类型 | 目的 |
|---|---|---|---|
| 1 | `t_d2ff1be1/local_llm/config.py` | 代码 | 模型默认 8B→4B；新增温度配置项 |
| 2 | `t_d2ff1be1/local_llm/service.py` | 代码 | rewrite/polish 温度走配置；JSON 解析失败低温重试 |
| 3 | `~/.hermes/codegen.env` | 配置 | 模型指向 4b；新增 DeepSeek 兜底凭证 |
| 4 | `t_d2ff1be1/codegen.env` | 配置 | 模型指向 4b（**该文件优先级最高**，必须改） |
| 5 | `$HERMES_HOME/codegen.env`（profile） | 配置 | 新增模型/温度/凭证配置 |
| 6 | `t_85c3cee2`（codex_bridge） | 环境修复 | pip editable 安装 → 修复 `ERR_CODEX_UPSTREAM` |
| 7 | venv `.pth` 文件 | 环境修复 | Python 3.11 venv 可导入 codex_bridge |

---

## 二、逐文件详细改动

### 1. `local_llm/config.py`（源码：`config.py`）

**改动点 A — DEFAULTS 模型默认值（第 18 行）**
```diff
-    "LOCAL_LLM_MODEL": "qwen3-vl:latest",
+    "LOCAL_LLM_MODEL": "qwen3-vl:4b",
```

**改动点 B — 新增温度配置项（第 24-25 行）**
```diff
     "LOCAL_LLM_THINK": "false",           # true=保留思维链输出，false=关闭思考加速
+    "LOCAL_LLM_REWRITE_TEMPERATURE": "0.1",  # rewrite 温度：本地模型不思考、只组织语言 → 低温度保 JSON 稳定
+    "LOCAL_LLM_POLISH_TEMPERATURE": "0.4",   # polish 温度：讲解类可稍灵活
```

**改动点 C — Config 类读取（第 97-98 行）**
```diff
         self.think = str(raw.get("LOCAL_LLM_THINK", "false")).lower() in ("1", "true", "yes")
+        self.rewrite_temperature = float(raw.get("LOCAL_LLM_REWRITE_TEMPERATURE", "0.1"))
+        self.polish_temperature = float(raw.get("LOCAL_LLM_POLISH_TEMPERATURE", "0.4"))
```

### 2. `local_llm/service.py`（源码：`service.py`）

**改动点 A — rewrite 默认温度走配置（第 248 行）**
```diff
-    temperature = float(options.get("temperature", 0.3))
+    temperature = float(options.get("temperature", cfg.rewrite_temperature))
```

**改动点 B — polish 默认温度走配置（第 338 行）**
```diff
-    temperature = float(options.get("temperature", 0.4))
+    temperature = float(options.get("temperature", cfg.polish_temperature))
```

**改动点 C — JSON 解析失败低温重试（第 189-208 行，新增块）**

位置：`_parse_required_json()` 内，length 截断重试分支之后、raise 之前。

```python
    # JSON 格式不稳（非截断失败，qwen3-vl 输出飘了）→ 温度降到 0 重试一次。
    # 本地模型不思考、只组织语言：温度 0 = 最机械 = JSON 最稳（E2E 修复 t_f4740f9a 后补）。
    if parsed is None and finish_reason != "length":
        try:
            content2, fr2, model, usage, _ = _retry_call(
                messages_template(max_tokens),
                cfg,
                timeout_s=timeout_s,
                max_tokens=max_tokens,
                temperature=0.0,
                retries=0,
            )
        except LLMError:
            content2, fr2, model, usage = content, finish_reason, None, None
        attempts += 1
        parsed = _parse_json_lenient(content2)
        if parsed is not None:
            return parsed, model, usage, attempts, max_tokens
```

> 作用：qwen3-vl 输出 JSON 格式飘了（`ERR_LLM_SCHEMA`）时，温度降到 0 重试一次（最机械=最稳），把 rewrite 偶发失败率从 ~20% 压到 ~4%。

### 3. `~/.hermes/codegen.env`（全局配置）

```diff
  # ── 本地 qwen3-vl ──
- LOCAL_LLM_MODEL=qwen3-vl:latest
+ LOCAL_LLM_MODEL=qwen3-vl:4b
+ # DeepSeek 凭证（新增，见 ⚠️ 密钥节）
+ FALLBACK_DEEPSEEK_API_KEY=sk-xxxx
```

### 4. `t_d2ff1be1/codegen.env`（**最高优先级**，必须改）

```diff
- LOCAL_LLM_MODEL=qwen3-vl:latest
+ LOCAL_LLM_MODEL=qwen3-vl:4b
```

> ⚠️ **配置优先级坑**：local_llm 读配置顺序 = `cwd/codegen.env` > `~/.hermes/codegen.env` > DEFAULTS。`t_d2ff1be1/codegen.env` 是进程 cwd 文件，**会覆盖全局配置**——只改 `~/.hermes` 不生效，必须改这个。

### 5. `$HERMES_HOME/codegen.env`（profile 目录）

新增（orchestrator 读这个文件，不是 `~/.hermes`）：

```
LOCAL_LLM_MODEL=qwen3-vl:4b
LOCAL_LLM_THINK=false
LOCAL_LLM_REWRITE_TEMPERATURE=0.1
LOCAL_LLM_POLISH_TEMPERATURE=0.4
FALLBACK_DEEPSEEK_API_KEY=sk-xxxx   # 见 ⚠️ 密钥节
```

> ⚠️ **第二个配置坑**：orchestrator（`t_f4740f9a`）读的是 `$HERMES_HOME/codegen.env`（= `%HERMES_HOME%\codegen.env`），**不是** `~/.hermes/codegen.env`。两个文件都要改。

### 6. codex_bridge 环境修复（`ERR_CODEX_UPSTREAM`）

**现象**：`No module named 'codex_bridge'` — generate 阶段失败。

**根因**：codex_bridge 可编辑安装到了 **Python 3.14** 的 site-packages，但 orchestrator/CLI 跑在 **Python 3.11**（hermes venv）。

**修复**：
```bash
# Python 3.14 环境已装（pip show codex-bridge 可见）
# Python 3.11 venv 无 pip → 用 .pth 文件等效 editable 安装：
echo "<path-to-codex-bridge-workspace>" > \
  "<path-to-hermes-venv>\Lib\site-packages\codex_bridge.pth"
```

**验证**：`python -c "from codex_bridge import generate_code"` 从任意 cwd 成功。

### 7. 附带发现：Codex 需要 git 仓库（`ERR_CODEX_NO_REPO`）

codex_cli 后端必须在 git 仓库内运行。测试用：
```bash
mkdir -p C:/Users/admin/codegen-test && cd C:/Users/admin/codegen-test && git init
```
CLI 调用时 `--context-dir C:/Users/admin/codegen-test`。

---

## 三、验证结果（全部实测）

| 验证项 | 结果 |
|---|---|
| local_llm 单测（`LOCAL_LLM_TEST_LIVE=0`） | ✅ 17 passed, 2 skipped |
| codex_bridge 测试套件 | ✅ 55 passed |
| codegen_orchestrator 测试套件 | ✅ 30 passed, 2 skipped |
| 4b rewrite 实测 | ✅ 44.6s（8b 142s，快 3.2 倍），rewritten=True |
| 完整 E2E 链路（4b） | ✅ route=qwen_codex，无 fallback，省 ~3858 tokens |
| DeepSeek 兜底真实调用 | ✅ 返回 OK（key 有效） |
| 兜底故障演练（4 次故障） | ✅ 全部由 DeepSeek 成功接住 |
| `codegen_health` | ✅ deepseek_configured: true, qwen3-vl 可用 |

**E2E 各阶段耗时（4b）**：rewrite 123s（attempts=2，低温重试生效）→ generate 33s → polish 65s（长代码 incomplete → show_raw 降级，设计内）。

---

## 四、⚠️ 密钥（上传前必读）

- `FALLBACK_DEEPSEEK_API_KEY` 真实值**不要提交**到 GitHub。
- 本交付包的源码副本已脱敏（`sk-xxxx` 占位）。
- 建议：`.env` / `codegen.env` 加入 `.gitignore`，或提交时用 `sk-xxxx` 占位 + README 说明。

---

## 五、Codex 上传建议步骤

1. 建 repo（或并入现有），仓库结构建议：
   ```
   local_llm/          ← t_d2ff1be1/local_llm/（config.py + service.py 已更新）
   codegen_orchestrator/ ← t_f4740f9a/codegen_orchestrator/
   codex_bridge/       ← t_85c3cee2/codex_bridge/
   codegen.env.example ← 脱敏模板（含 4b + 温度 + 凭证占位）
   README.md           ← 说明本次改动（可用本文档）
   ```
2. 提交信息建议：`feat: 本地模型切 4b + 温度配置化 + JSON 低温重试 + codex_bridge 跨 Python 修复`
3. `.gitignore` 必须含：`codegen.env`、`*.pth`（如需保留则放 docs/ 说明）

---

*生成时间：2026-08-04 · 由 Hermes Agent 整理*

## 执行路径补充

默认快路径：

```text
Hermes input -> codegen -> Codex -> Hermes response
```

本地模型辅助路径：

```text
Hermes input -> local LLM rewrite -> Codex -> local LLM polish -> Hermes response
```

`direct_codex` 更快、依赖更少，并让 Codex 直接接收用户原始编程需求，适合精确代码修改和新用户首次跑通。`qwen_codex` 会让本地 OpenAI-compatible 模型先整理提示词、再润色结果，适合中文/混合语言输入和更友好的 Hermes 展示。

