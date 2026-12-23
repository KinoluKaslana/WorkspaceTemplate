# Workspace 环境与工具登记表

> 本文件只维护实测环境事实和 `AGENT_RULES.md` 明确引用的执行配置。通用政策、授权和完成标准只由 `AGENT_RULES.md` 决定。
> 环境尚未完成首次初始化；初始化入口见 `AGENT_RULES.md` §0。新版工作区 Python 可选，旧路径的运行时按用户选择登记。

---

## 0. 导读

- Python 运行时：读 §2。
- MCP 服务/运行时：读 §3。
- 引入用户给出的 skills 目录：读 §4 与 `skills/REGISTRY.md`。
- 长期经验索引：读 §5。
- 新工具登记格式和维护规则：读 §6/§7。

任务模式只读与当前步骤相关的条目；不为了形式合规把全部工具手册载入上下文。

## 1. Workspace 与宿主环境

| 项 | 实测值 |
|---|---|
| Workspace 根目录 | 首次启动时填写规范绝对路径 |
| 操作系统/执行环境 | 待核验 |
| Shell/文件工具 | 待核验 |
| 网络与审批模式 | 以当前平台实际提供为准，待记录 |
| 环境事实核验日期 | 未初始化 |

### 1.1 客户端治理 hook（Codex / Claude Code）

模板随仓库分发客户端写前守门 hook（对应 `AGENT_RULES.md` §13）：Codex CLI / Claude Code 项目级 hook，把「先读治理文件、再写工作区文件」落到客户端层。文件与指纹（模板层锁定，随 `TEMPLATE_FILES` 哈希锁定）：

| 文件 | SHA-256 |
|---|---|
| `.workspace/hooks/osnorm_loader.py` | `d452ed3d537de928d08817dd39267fdb45b9a04970d1aee19566ad4502d64dab` |
| `.workspace/hooks/hook.py` | `42b480fe7ba541efc040748693ea9d4dc320a99110a10ea67d1d7ba16e98a109` |
| `.workspace/hooks/gate_core.py` | `98c4a068b2117b772bfabed1219fa6c37d1520a4214771e3fe8ea2f0b16ee9a4` |
| `.workspace/hooks/wtarget.py` | `5dc87f762c08cb37546f2348056285f1908cf0d49174823274748305eec40b95` |
| `.workspace/hooks/authz.py` | `6730e6be82b70ac73aedd383d7ecd2baf3272de4087f4e432864238ea3c3c6ab` |
| `.workspace/hooks/cc_transcript.py` | `6226a2ee2e698576087d11f943262cab79144c6fdaf4dc14ead890716b57cffd` |
| `.workspace/hooks/template_anchor.py` | `19cc3202f1fdd0de4c2b1c1cb987293e91f5c3b894bb5b4726ab5724373ec3d4` |
| `.workspace/hooks/delegations.py` | `6c05c761fdf2a5e4d899c38dc80272b372fabdc1aa11a0f3fa9d8a942473613a` |
| `.codex/hooks.json` | `0f5576327ed4373884115a9483d578283887894af391336a55d2744fc0972f68` |
| `.claude/settings.json` | `dce37de09847d24e0e505146058726864281bfd9a30586d49183ced26329e7aa` |

| 客户端 | 订阅事件 |
|---|---|
| Codex | `SessionStart` / `UserPromptSubmit` / `PreToolUse(^Bash$, apply_patch)` / `PostToolUse(^Bash$, apply_patch)` / `Stop` / `SessionEnd` |
| Claude Code | `SessionStart` / `UserPromptSubmit` / `PreToolUse(Write\|Edit)` / `PostToolUse(Read, Write\|Edit)` / `Stop` / `SessionEnd`（**无 Bash**） |

覆盖面真值表：

| 写路径 | Codex | Claude Code |
|---|---|---|
| `apply_patch` / `Write`/`Edit` | 受拦 + 审计 | 受拦 + 审计 |
| Bash 静态可判写（`>`/`>>`/`tee`/`sed -i` 等） | 受拦（未读 deny）/ 审计 | 不拦截；**事后转录回放归因**（`cc-bash-write`，含 `would_deny`） |
| Bash 解释器/包装类（`python*`/`sh`/`bash`/…） | 受拦（未读 B′ deny） | 不拦截；事后复算 `would_deny`（`class=interpreter_wrapper`） |
| Bash 其余不可判形态 | 只审计（`unresolved-command`） | 不拦截；记 `cc-bash-gap(unresolved-command)` |

审计与状态落在 `.workspace/.hook-state/<scope>/`（按机器分片）（`audit-<client>.jsonl`、`authz.json`、`cc-transcript-<session>.json` 偏移；已 gitignore）。

CC 的 Bash 归因走**转录回放**（`cc_transcript.py`）：只读 platform payload 给出的 `transcript_path`，先校验 project slug == cwd 拉平值、文件名 == session_id，否则记 `cc-bash-gap` 并拒读；**不遍历 `~/.claude/projects/**`**（避免读入其他项目与会话）。命令原文默认不落盘，需 `.workspace/gate.custom.json` 的 `audit_command_text=true`。事后归因不等于拦截。

信任步骤：Codex 首次需 `/hooks` 逐条信任（当前 8 个 definition），definition 变更即需重审；Claude Code `-p` 免信任但仓库自带 hook 会被执行，交互式需 workspace trust；hook 超时/加载失败为客户端 fail-open。

核验日期 2026-10-22。实测仅覆盖 Codex 0.163.0 / Claude Code 2.1.87-dev，Windows 原生未验证。

### 工具链检查与绑定

模板随附的 `scripts/toolchain.py --check --json` 检查当前设备的工具需求。
`scripts/toolchain_write.py` 提供首次启用、激活和绑定的预览及受控写入。
两者随模板分发，版本与校验指纹随模板清单核对，使用宿主 Python 和标准库。
新版检查不执行被查工具，不发送业务数据。写入前的用户确认、操作范围和复检见
[初始化指引](.workspace/skills/workspace-init/SKILL.md)。本机路径、服务连接配置和凭据不写入共享声明。

## 2. Python 运行时

**当前状态：`unconfigured`。** 与 `.workspace/bootstrap.json` 保持一致，不在用户选择前预创建 venv 或假定 MCP 工具存在。

### 2.1 本地版本化 venv（仅当本机 `mode=local-venv`）

| venv | Python | 基础解释器 | 用途 | 依赖基线 | 核验日期 |
|---|---|---|---|---|---|
| 待用户选择后初始化 | — | — | — | 初始只包含 venv/pip 自带基线 | — |

初始化后把完整调用写成：

```bash
<workspace-root>/.venv-<major><minor>/bin/python <script.py>          # Windows: .venv-<mm>\Scripts\python.exe
<workspace-root>/.venv-<major><minor>/bin/python -m pip install <required-package>   # Windows 同上
```

只在当前任务需要时新增兼容依赖；不直接用系统 Python 运行任务脚本，不向系统 site-packages 安装。

### 2.2 MCP Python（仅当本机 `mode=mcp`）

| 项 | 实测值 |
|---|---|
| MCP provider/server | 待用户选择与实际发现 |
| Python tool 名 | — |
| Python 版本 | — |
| 本地文件可见性 | — |
| 网络能力 | — |
| 依赖/状态持久性 | — |
| 输入/输出限制 | — |
| 核验日期 | — |

MCP 模式下不用 shell `python` 伪装成 MCP 环境。MCP 若不能访问 Workspace 文件，仅用于纯计算；文件修改由 Agent 的文件工具完成。

## 3. MCP 与外部服务登记

| 名称 | 工具/server | 作用 | 身份/数据边界 | 主要副作用 | 核验日期 |
|---|---|---|---|---|---|
| — | — | 尚未登记 | — | — | — |

工具在当前会话可见不等于已获授权访问任意账户/数据。调用会写第三方状态、发消息、发布或上传数据时，必须同时满足用户范围和当前平台审批。

## 4. Skills 目录引入

### 4.1 路由登记

- 人工可读路由：`skills/REGISTRY.md`。
- 引入政策：`AGENT_RULES.md` §4。
- `.workspace/bootstrap.json` 仅保存已登记 root 的精简标识，不复制全量触发词或 revision。

### 4.2 `inspect_skills.py` — skills 目录只读盘点

| 项 | 内容 |
|---|---|
| **类型** | Python 标准库 CLI |
| **作用** | 发现 `SKILL.md`、提取最小 frontmatter、检测根路由/重名、查 Git 来源并计算入口清单指纹 |
| **位置** | `scripts/inspect_skills.py` |
| **SHA-256** | `7b6bf9c6fe0316edeb3b0886b1aabcc79f0114bdbcab64886b5db095e52f1fb1` |
| **运行时** | 使用 §2 中已配置且能访问 Workspace 文件的 Python；无第三方 Python 依赖 |
| **Python 最低版本** | 3.10（使用现代类型语法） |
| **来源与信任边界** | 模板内置、本 Workspace 维护；产出仅是待父 Agent 审查的路由候选 |
| **副作用/数据外发** | 只读元数据与文件哈希，以无 shell `git` 子进程查本地 revision，只输出 stdout；不写被检目录、不联网、不执行 skill |
| **模板核验日期** | 2026-08-11 |

```bash
<configured-python> scripts/inspect_skills.py <skills-dir>
<configured-python> scripts/inspect_skills.py <skills-dir> --format markdown
<configured-python> scripts/inspect_skills.py <approved-branch> --include-nested
```

存在根 `SKILL.md` 时默认只盘点根路由。先完整读路由器，再决定是否需要对它允许的分支显式扩展。

### 4.3 workspace-skills（工作区自维护技能）

| 项 | 内容 |
|---|---|
| **命名空间** | `workspace-skills`（`.workspace/skills/`，无路由器，逐 skill 登记） |
| **template-update** | 同步 WorkspaceTemplate 最新版到本工作区，并只读报告 `runtime_migration` 待办。入口 `.workspace/skills/template-update/SKILL.md`（v3.2.2）；配套只读判定脚本 `check_template.py`（SHA-256 见下）。触发：用户要求同步模板，或检测到 bootstrap `template.current_policy_version` 落后于模板仓库 |
| **workspace-init** | 初始化/接管老版本模板工作区（九步：盘点→模板源→差异判定→pre-v2.0 迁移→venv→git 抹除与决策→登记→验证→报告）。入口 `.workspace/skills/workspace-init/SKILL.md`（v1.3.1）。旧 `bootstrap.python`/gate 只识别，迁移需用户放行走 `--migrate-init`（默认 dry-run），本 skill 不自动迁移。触发：用户要求初始化，或检测到无 template 血缘/无条款标记/.git 指向模板库 |
| **git-init** | 为工作区创建 git 仓库并登记 bootstrap git 节（五步：决策→建仓→gitignore 核验→bootstrap 登记→验证）。入口 `.workspace/skills/git-init/SKILL.md`（v1.0.0）。触发："建 git 仓库"或 bootstrap git.status=declined 翻转 |
| **delivery-closure** | 交付闭环六步（产物清点→note 判定→索引回写→外部动作与机械验证→完成声明格式）。入口 `.workspace/skills/delivery-closure/SKILL.md`（v1.0.0）。触发：任务模式产物落盘、准备声明完成 |
| **legacy-workspace-upgrade** | 入口 `.workspace/skills/legacy-workspace-upgrade/SKILL.md`（v1.1.0）。旧版本工作区自举升级，含 R5 运行时迁移入口（默认 dry-run、显式 apply/rollback、用户放行）；触发见其 frontmatter description |
| **docs-retrieval-maintenance** | 维护 `docs/` 检索链路（索引/别名表/命中报告）。入口 `.workspace/skills/docs-retrieval-maintenance/SKILL.md`（v1.1.0）。配套 `scripts/docs_index.py`（build/check/query）、`scripts/docs_hit_report.py`（判据集命中）、`scripts/docs_alias_audit.py`（死指针/指纹/来源合规/留一验证/`--restore`）、判据集 `tests/docs_probe.json`、缺口日志 `docs/.miss-log.jsonl`。触发：docs 改动、`check` 报 stale/unindexed、标题改名、命中低于阈值、用户报搜不到 |
| **workspace-repo-sync** | 跨设备同步工作区自身仓库。入口 `.workspace/skills/workspace-repo-sync/SKILL.md`（v1.1.2）；机械入口 `python3 scripts/workspace_preflight.py [--json] [--strict]` 核验登记项（host/bootstrap_schema/根路径/python/gate/template_clone/skills/template_files/notes_index/docs_index/git/readme，条目以 `--json` 为准）。触发：换设备、另端改了 notes/TOOLS、疑似工具失效 |
| **workspace-skill-authoring** | 把用户要的能力落成**工作区级（本地）skill**：缺口证据 → 重叠检查 → kebab 命名 → `_drafts/` 草稿 → 8 维契约 → 辅助层登记与锁、TOOLS 及 bootstrap 根记录→ 审批与试用。入口 `.workspace/skills/workspace-skill-authoring/SKILL.md`（v1.0.0）。触发：用户明确要求新建/修改本地 skill |
| **release** | 模板发版机械闭环（dev-only，不进 `TEMPLATE_FILES`）。开发账本与正式账本独立。用 `scripts/release.py --dev --round <n> [--epoch <X.Y.Z>] --dry-run` 核对轮次与版本，正式发版同步 dev 后用 `scripts/epoch_start.py --epoch <X.Y.Z> --apply` 登记新 epoch 头。 |
| **commit-gate** | 提交前质量门：入口 `.workspace/skills/commit-gate/SKILL.md`（v1.1.0），机械入口 `scripts/check_all.py`（纯 stdlib，阶段表固定 1–17；`--fix` / `--check` / `--full` / `--json` / `--only`；只调度，不 commit/push、不改判据；全部阶段跑完后若有未推送提交且 dev 账本非空，打一行「尚未由用户放行」WARN，**不改退出码**）。强制顺序：`--fix` → `--check` → `--full`。触发：任何 `git commit` 之前、`release.py --apply` 之后、合并 main 之前 |
| **gate-profile** | 工作区自有 gate profile 自更新：入口 `.workspace/skills/gate-profile/SKILL.md`（v1.0.0），机械入口 `scripts/gate_profile.py`（`diagnose` / `generate` / `validate` / `offline` / `gate-status`；stdlib-only helper，仅原子写工作区 `gate.clients/<id>.json`，stdout JSON 不含正文）。本地 profile 用 `extends` 继承内置、`tools` 新增/整规则覆盖；Codex `exec`（顶层 content-block 数组→`serialized_envelope`）与 `exec_command`（`structured`）经同一 `normalize_response`。触发：`gate_status` 失败、写被拦但已完整读、`tool_response` 形态未识别；需要新解包器/核心改动时停止出产品任务包。不改 Template 核心/内置 profiles/`TEMPLATE_FILES` |
| **skill-registry** | 三层登记与校验，入口 `.workspace/skills/skill-registry/SKILL.md`（v1.0.0）。机械入口 `scripts/skill_audit.py register/get/validate/allow`，显式登记更新表与锁，获取消费一次性放行。外部根只读 |
| **skills 健康检查** | `scripts/skill_audit.py --strict` 核验三层 REGISTER/LOCK、目录、外部 manifest、此处的事实登记及审批。TOOLS 记录来源、revision、摘要和信任，路由由所属层 REGISTER 提供 |
| **template-update（分支同步）** | v3.2.2 起同步报告 `runtime_migration`：入口仍是 `.workspace/skills/template-update/SKILL.md`；机械入口 `scripts/template_sync.py --workspace . --branch <main|dev|alpha> [--apply --verify]`（dry-run 默认；用 `git worktree` 取目标提交快照，不动模板克隆工作树；不自动迁移运行时） |
| **check_template.py SHA-256** | `bbfa379269a3a3982a3d65997f9dac31f30b0cb939167e98cdc09959bfccd489` |
| **来源与信任边界** | 模板内置（正主在 WorkspaceTemplate 仓库 `.workspace/skills/`，随模板版本化）；本地副本由同步流程自举刷新，分叉以模板为准 |
| **副作用/数据外发** | 只读判定 + 本地文件合并与备份（`.workspace/backup-<date>/`）；不联网（模板克隆已存在时），临时克隆仅在用户指定时 |
| **核验日期** | 2026-08-31 |

### 4.4 规则条款标记与校验工具

| 项 | 内容 |
|---|---|
| **mark_rules.py** | 给治理文件条款打稳定 ID（`<!-- id:Rn -->`）并生成注册表 `.workspace/rule-clauses.json`。ID 只增不重用（高水位），见脚本 docstring |
| **verify_rules.py** | 双级校验：文件级（sha256 vs 注册表）+ 条款级（增/删/改/乱序/重复 ID）+ custom 引用（overrides/extends 失效检测）；`--vs-template` 权威字节比对 + git 信任锚（需 git） |
| **用法** | `python3 scripts/mark_rules.py mark AGENT_RULES.md`；`python3 scripts/verify_rules.py --workspace .`；`python3 scripts/verify_rules.py --workspace . --vs-template ~/Github/WorkspaceTemplate` |
| **来源/副作用** | 模板内置；mark 写入目标 md 与注册表，verify 只读（`--json` 落盘报告） |
| **核验日期** | 2026-08-31 |

### 4.5 `gate_status.py` — harness 接线自检（只读）

| 项 | 内容 |
|---|---|
| **类型** | Python 标准库 CLI |
| **作用** | 判「现在到底有没有 gate 在跑」：`cc`/`codex` 看 `.workspace/.hook-state/<scope>/gate.log` 的 `client=`；`hermes` 看 `$HERMES_HOME/logs/workspace-gate-plugin.log` 的 `workspace-gate active`（机器级，不绑工作区）；`dsh` **必须同时**有 `.dsh-gate.log` 中同一工作区的新鲜 `apply` 事件与有效的 `.hook-state/<scope>/dsh-<sid>.json`；`--require` 缺证据 → 退出码 1 |
| **位置** | `scripts/gate_status.py` |
| **SHA-256** | `c78b534978b044c82f5b960784051e3931d72ec00c7cd57e7fa2996c300ebdc2` |
| **运行时** | §2 中已配置的 Python；无第三方依赖 |
| **来源与信任边界** | 模板内置、只读日志与状态文件；证据是**运行期**的，插件没加载就没有证据——这正是要判的东西 |
| **副作用/数据外发** | 默认只读 + stdout；`--record` **会写** 本机状态 `.workspace/.hook-state/<scope>/gate.json`（原子替换）；`--migrate-legacy` 写本机历史快照并清理共享旧字段，均不联网 |
| **核验日期** | 2026-11-26 |

为什么需要：dsh **没有项目级自动发现**，不带 `--patch` 启动等于完全没有 gate（读证据、写前拦截、事后审计都不发生）；`cc`/`codex` 依赖项目受信，`hermes` 依赖 env + config 双开关。克隆下来文件齐全 ≠ 已经受管。

```bash
<configured-python> scripts/gate_status.py --ttl-minutes 30
<configured-python> scripts/gate_status.py --require dsh,cc --ttl-minutes 30 --json
```

### 4.6 `sequence_check.py` — 计划侧 ↔ 账本互校（只读）

| 项 | 内容 |
|---|---|
| **类型** | Python 标准库 CLI |
| **作用** | S1–S13 对账计划、账本、历史和远端，报告 PASS / FAIL / SKIP / DEGRADED / WARN。 |
| **位置** | `scripts/sequence_check.py`、`scripts/plan_data.py`、`scripts/plan_check.py`、`scripts/plan_history.py`、`scripts/dev_version.py`、`scripts/epoch_start.py` 与 `.workspace/plan.schema.json`。 |
| **用法** | `python3 scripts/sequence_check.py [--check\|--fix] [--json] [--worklist PATH]`。默认检查 Markdown 视图的生成字节。 |
| **来源与副作用** | 模板内置，标准库及本地 Git。检查只读，修复仅写生成视图，无网络访问。 |
| **版本与核验** | R54，schema v1，2026-12-05。模板文件指纹见 `.workspace/rule-clauses.json`。 |

`scripts/plan_migrate.py --check` 使用本地 Git 截点重建迁移清单，可转换绑定的旧 WORKLIST。
`scripts/plan_cutover.py --check` 独立比对固定旧检查器的完整影子输出。`--rollback-patch` 生成同仓切换提交的反向二进制补丁。
`scripts/dev_version.py --check` 核对当前/指定轮次（含 `--epoch`）政策头、计划、账本、变更日志与发布试算；`scripts/epoch_start.py` 在正式发版同步 dev 后写入新 epoch 头。
`scripts/main_boundary.py --check` 按 dev-only 路径清单检查 main。两个检查均由 `check_all.py --check` 调度。
这些工具使用 Python 标准库和本地 Git，检查只读，可选导出仅写指定位置。核验日期 2026-12-06。

### 4.7 本地 gate profile（工作区自有）

- 位置：工作区 `.workspace/gate.clients/<id>.json`，**不进 `TEMPLATE_FILES`**；`extends` 只能指向内置 profile（内置目录 `.workspace/hooks/clients/`），本地 `tools` 在继承结果上新增/整规则覆盖同名工具；非法/缺失 extends/重复成员/超 64 KiB → fail-closed（不回落内置）。
- 记录口径：由父 Agent/唯一集成 Agent 在 `TOOLS.md` 登记（id、路径、extends、工具名、SHA-256、来源、核验日期），并写一条 note；只记类型/路径/摘要/不可逆指纹，不写 payload 正文、命令值或凭据。
- 工具：`scripts/gate_profile.py`（`diagnose`/`generate`/`validate`/`offline`/`gate-status`）；skill `.workspace/skills/gate-profile/SKILL.md`。需要新解包器/核心能力时停止并产出产品任务包。

## 5. Notes 索引

| 项 | 内容 |
|---|---|
| 入口 | `notes/INDEX.md`（紧凑路由）+ `notes/_INVERTED.md`（倒排索引/关联图，按需加载） |
| 模板 | `notes/_TEMPLATE.md` |
| 重建 | `<configured-python> notes/rebuild_index.py` |
| 依赖 | Python 标准库；脚本只支持模板文档中定义的最小 YAML-like frontmatter 子集 |
| Python 最低版本 | 3.10 |
| 重建脚本 SHA-256 | `ab58ae0cfef26b282f998274db3f8199713cc29f99198a80d1f05946b2a561e8` |
| 来源/副作用 | 模板内置、本 Workspace 维护；只读 note frontmatter 与 `.workspace/bootstrap.json`，覆写自动生成的 `notes/INDEX.md` 与 `notes/_INVERTED.md`，不联网 |
| 策展状态 | 每次重建输出策展状态行；阈值/间隔/上次策展日期在 `.workspace/bootstrap.json` 的 `notes.curation` |

`notes/INDEX.md` 是自动索引，不手改。MCP Python 不可访问本地文件时，按 `AGENT_RULES.md` §9 记录限制并使用 Agent 文件工具维护确定性索引。

## 6. 新工具登记格式

新登记或完整重写的独立工具条目至少包含：工具名、类型、作用、位置/工具标识、版本/revision/哈希、来源与信任边界、副作用/数据外发、使用方式和核验日期。

~~~~markdown
## <N>. <工具名> — <一句话作用>

| 项 | 内容 |
|---|---|
| **类型** | CLI / 脚本 / Python 包 / MCP / 服务 |
| **作用** | <解决什么问题> |
| **位置/标识** | <路径或 tool/server 名> |
| **版本 / revision / SHA-256** | <实测值> |
| **来源与信任边界** | <本地/第三方/跨系统与核验要求> |
| **副作用与数据外发** | <写文件/联网/上传/改变状态> |
| **核验日期** | YYYY-MM-DD |

### 使用方式
```bash
<可复现的最小示例>
```
~~~~

## 7. 登记维护规则

1. 先核对已登记路径、版本/指纹、信任来源、适用性和副作用，再复用工具。
2. 新安装的包/CLI、下载二进制、新接入 MCP/服务和新生成的可复用脚本在最终答复前登记；一次性小脚本可跳过。
3. 失效条目标记原因和日期，不静默删除。事实变化不需改 `AGENT_RULES.md`。
4. `TOOLS.md`、`skills/REGISTRY.md` 和 `.workspace/bootstrap.json` 由父 Agent 或唯一集成 Agent 串行更新。
5. 任何工具条目都不是对外部写入、联网、上传、提权或破坏性动作的预授权。
