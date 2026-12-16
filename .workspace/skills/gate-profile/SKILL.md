---
name: gate-profile
description: "Use when gate_status fails, a write is denied even though the file was fully read, or a client tool_response shape is unrecognized/unrecorded. 诊断并生成工作区自有 gate profile（不自动放宽、不改核心、不落正文）。"
version: 1.0.0
---

# gate-profile — 工作区自有 gate profile 自更新

当某个客户端/工具的真实响应形态尚未被内置 profile 识别时，用本 skill 安全地生成或更新**工作区自有** profile，让读证据恢复。Template 核心代码、内置 profiles 与 `TEMPLATE_FILES` 不由本 skill 修改。

## 职责边界

- **归本 skill**：诊断脱敏 fixture/观察 → 生成或修改工作区自有 profile（`.workspace` 下 `gate.clients/<id>.json`，由 helper 原子写）→ 离线复现（旧失败、新通过）→ `gate_status`/门禁验证 → 记录口径（由父 Agent 或唯一集成 Agent 写 `TOOLS.md` 本地 profile 记录与一条 note）。
- **不归**：修改 Template 核心/内置 profiles/`scripts/verify_rules.py`/`TEMPLATE_FILES`/`.workspace/hooks/clients.py`/`.workspace/hooks/hook.py`/`docs/`/`AGENT_RULES.md`/`.codex/hooks.json`；修改 `gate_core`、matcher 或写侧；替用户改政策/放宽 gate。
- **转交**：需要新解包器、新核心能力或无法用现有 transport/schema 表达时，停止并产出产品任务包（脱敏 fixture、期望行为、失败证据、建议核心变更），交回模板仓；不自行加核心能力。
- **不动**：`.workspace/skills/REGISTRY.md` 与 `TOOLS.md` 由主 Agent/唯一集成 Agent 串行修改；本 skill 只提供诊断、profile 文档与验证命令。

## 触发条件

- 进入：`scripts/gate_status.py --require <harness> --ttl-minutes 30` 失败；写被拦截（deny）但工具结果正文已完整读取；`tool_response`/工具形态未识别、读证账本为空或 `post_read not recorded`；同类工具（如 Codex 0.177 `exec`/`exec_command`）在真实回合中未记读。
- **误触发例**：只是未读 `AGENT_RULES.md`（应完整读取后再写，无需 profile）；gate 未接线（按 `AGENT_RULES.md` §15 报告并接线）；写入目标是工作区外（守门不适用）；需要改核心/新解包器（直接走产品任务包，不写 profile）。
- **漏触发例**：真实 payload 已完整读到正文但写仍被拒；新工具名/`cmd` 输入字段/顶层 content-block 数组未在有效 profile 中声明；生效 profile 解析失败（本地 profile 非法时 fail-closed，不回落内置）。

## 前置事实（先读，不可跳过）

1. 已选 Python 运行时（本机状态 `runtime.json` 的 `mode`）与解释器路径，从 `TOOLS.md` 取；本 skill 全部命令使用**该解释器**的绝对路径，不用裸 `python3`。
2. 当前工作区有 `.workspace/hooks/clients.py`、内置 profile 目录 `.workspace/hooks/clients/` 与 `scripts/gate_status.py`；模板层 `scripts/gate_profile.py` 可用。缺失 → **阻塞**并报告，不手写替代实现。
3. 已获得至少一份**脱敏** fixture/观察（工具名、`tool_input` 字段名、`tool_response` 形态；不含真实凭据或敏感正文）。无 fixture → **阻塞**先采集脱敏形态；不得凭工具名猜正文。
4. 事实不成立时：**阻塞**（缺失核心文件/无脱敏 fixture/无用户授权写本地 profile 时只做诊断）；不得降级为改核心或自动放宽。

## 输入输出契约

- 读：脱敏 fixture（`tests/fixtures/codex-0177-exec.json` 等）；`gate.clients/<id>.json`（本地 profile，若存在）；`.workspace/hooks/clients.py` 与内置 profiles；`gate_status.py` 输出；`gate.log`/`audit-*.jsonl` 的路径/摘要/事件（不读正文）。
- 写（逐项，仅这些）：
  - `.workspace` 下 `gate.clients/<id>.json`（由 `scripts/gate_profile.py generate` 原子写；`--dry-run` 不写）；
  - 记录由父 Agent/唯一集成 Agent 串行写：`TOOLS.md` 的本地 profile 记录（类型/路径/摘要/核验日期，不写正文/凭据）与 **一条** note（`notes/`，按 `notes/_TEMPLATE.md`）；
  - 不写 Template 核心、内置 profiles、`TEMPLATE_FILES`、`scripts/verify_rules.py`、`docs/`、`AGENT_RULES.md` 或任何 `.git` 操作。
- 报告：机器可读 JSON（`action/ok/client/tool/profile_path/changed/written/offline` 等）+ 人读摘要；记录只含类型、路径、摘要/不可逆指纹，不落 payload 正文/命令值/凭据。

## 标准流程（5 步，顺序固定）

### 第 1 步：诊断（只读，脱敏）

```bash
<venv-python> scripts/gate_profile.py diagnose --workspace . --fixture <脱敏fixture.json>
```

期望：`ok=true`、`safe_to_generate=true`、`suggested_rule` 只含字段路径/transport；stdout 不含正文。`safe_to_generate=false` 或出现 `product_task_package` → 停在第 5 步停止条件。

### 第 2 步：生成/修改本地 profile

```bash
<venv-python> scripts/gate_profile.py generate --workspace . --fixture <脱敏fixture.json> --dry-run
# 核对 dry-run 输出后：
<venv-python> scripts/gate_profile.py generate --workspace . --fixture <脱敏fixture.json>
```

- 目标文件：工作区自有 `gate.clients/<id>.json`（`extends` 只指向内置 profile；本地 `tools` 新增/整规则覆盖，同名工具已有不同规则时必须显式 `--replace-tool`）。
- 只允许已注册 transport 与解包器（`content_blocks`/既有序列化 schema）；不引入 Python/正则/shell；不改已有其它工具规则。
- 生成器先用与 hook 相同的解码器校验实际待发布字节（含换行，含 64 KiB 上限），再在 fixture 上离线验证。验证失败时原有文件保持原字节。

### 第 3 步：离线复现（旧失败 → 新通过）

```bash
<venv-python> scripts/gate_profile.py offline --workspace . --fixture <脱敏fixture.json>
```

期望：`baseline.recorded=false`、`effective.recorded=true`、`effective.body_matches_expected=true`（fixture 带期望正文时），rc=0；不输出正文。`exec` fixture 走顶层 content-block 数组 → `serialized_envelope` 同一 `normalize_response`；`exec_command` 走 `structured` dict。

工作区内事件使用原事件的绝对 cwd 和 workdir（`cwd_mode=event`）。相对命令由 hook 的解析逻辑在事件目录中定位，读取结果在内存中锚定到实际治理文件。

采集 cwd 位于所选工作区外的归档 fixture 使用显式 `--replay-cwd`（`cwd_mode=replay`）。该目录可以是绝对路径或相对于 `--workspace` 根的路径，解析后须为工作区内已存在的目录。参数原文和解析后的目录路径均须无 C0、DEL、C1 控制字符。先核对采集事件的 workdir 是绝对路径、无控制字符（含 DEL），且 realpath 与采集 cwd 相同，再用重放目录解析相对读命令。绝对命令保留其原目标。重放同样使用磁盘上的治理文件做内容锚定。

```bash
<venv-python> scripts/gate_profile.py generate --workspace <正文匹配的临时工作区> --fixture <归档fixture.json> --replay-cwd . --dry-run
<venv-python> scripts/gate_profile.py offline --workspace <正文匹配的临时工作区> --fixture <归档fixture.json> --replay-cwd .
```

### 第 4 步：校验与门禁

```bash
<venv-python> scripts/gate_profile.py validate --workspace . --client <id>
<venv-python> scripts/gate_status.py --require <harness> --ttl-minutes 30
<venv-python> scripts/verify_rules.py --workspace .
<venv-python> scripts/check_all.py --check
```

期望：validate `ok=true`；目标 harness 有证据；`verify_rules` clean；生成物重建零 diff。若本地 profile 非法，hook 必须 fail-closed（无读证、不回落内置）。

### 第 5 步：记录或停止

- 成功：由父 Agent/唯一集成 Agent 在 `TOOLS.md` 记录本地 profile（路径、id、工具、摘要/指纹、来源、核验日期），并写 **一条** note（不落正文/凭据）；不修改模板核心。
- 停止条件：需要新解包器/新 transport 无声明/核心改动、fixture 形态无法安全推断、本地 profile 无法通过校验、或用户未授权写本地 profile → 停止，输出产品任务包（脱敏 fixture、期望行为、失败证据、建议核心变更），**不写核心、不自动放宽**。

## 失败与回滚

| 失败特征（exit code / 输出特征） | 处置（回滚 + 自验） |
|---|---|
| `diagnose`/`offline` 返回 `product_task_package` 或 rc=1 | 不写任何 profile；把脱敏 fixture + 期望 + 失败证据交回产品任务包 |
| `generate` 报 profile 非法/工具已有不同规则 | 不写盘；修 fixture/参数；已有本地 profile 不变；重跑 `offline` 应保持旧状态 |
| `validate`/`offline` 失败或 hook 仍无读证 | 删除/恢复本次新建的 `gate.clients/<id>.json`（原子写前的备份或 `--dry-run` 方案）；重跑 `<venv-python> scripts/gate_profile.py offline --workspace . --fixture <...>` 必须回到基线；不得改核心绕过 |
| 记录错误/越界写入 | 回退 `TOOLS.md`/note 到原状态（由唯一集成 Agent 处理）；核对 `git status` 只含允许的本地 profile 与记录；重跑 `scripts/verify_rules.py --workspace .` 与 `scripts/check_all.py --check` 必须绿 |
| 需要新解包器/核心能力 | 立即停止；不修改 `clients.py`/`hook.py`/`TEMPLATE_FILES`；产出产品任务包 |

## 验收（命令 + 期望输出，可被他人复跑）

```bash
<venv-python> scripts/gate_profile.py diagnose --workspace . --fixture tests/fixtures/codex-0177-exec.json   # 期望 ok=true, 无正文
<venv-python> scripts/gate_profile.py offline --workspace <匹配夹具正文的临时工作区> --fixture tests/fixtures/codex-0177-exec.json --replay-cwd .   # 生成前：baseline.recorded=false；生成后：effective.recorded=true
<venv-python> scripts/gate_profile.py validate --workspace . --client codex                               # 期望 ok=true
<venv-python> scripts/skill_audit.py --strict                                                             # 期望 0 findings
<venv-python> scripts/check_all.py --full                                                                 # 期望 15/15 全 [ok]
```

安全自检：运行 `generate` 后，`scripts/verify_rules.py --workspace .` 的受比文件集合与内容不变；`TEMPLATE_FILES`/内置 profiles/`.workspace/hooks/clients.py`/`hook.py` 零 diff；stdout/记录不含正文或凭据；0 品牌名（grep 传输层厂商名模板仓 0 命中）。

## 维护

- 改本 skill 后：`<venv-python> scripts/skill_audit.py --strict`（含 `.workspace/skills/REGISTRY.md` 与 `TOOLS.md` 双登记与计数自洽）；需要重排用 `--sync-registry`；
- 版本语义：PATCH=措辞/示例；MINOR=新增 helper 能力/诊断维度（不改变权限边界）；MAJOR=改变权限边界/自动写范围/验收口径；
- 同步登记：`.workspace/skills/REGISTRY.md`、`TOOLS.md`、`docs/skills.md`、`docs/tools.md` 与生成物（`policy_facts --write`、`docs_index build`、`mark_rules registry`）；
- 若 helper 增加新解包器或核心能力调用：属于 MAJOR，且必须走产品任务包，不在本 skill 内自行放宽。
