<!-- gen:policy-facts:begin -->
<!-- doc-fact:skills-md-heading -->
# Workspace skills（12 个）
<!-- gen:policy-facts:end -->

> 实现说明，不构成政策。义务与判定标准见 [`AGENT_RULES.md`](../AGENT_RULES.md)；本页只讲**每个 skill 干什么、什么时候进、失败怎么办**。

## 0. 一览

| skill | 版本 | 一句话 | 进入条件 |
|---|---|---|---|
| [`template-update`](../.workspace/skills/template-update/SKILL.md) | 3.2.3 | 从**任意 ref**（分支/标签/提交）同步模板层，并报告运行时迁移待办 | 用户要同步模板；bootstrap 版本落后；`verify_rules` 报漂移 |
| [`workspace-repo-sync`](../.workspace/skills/workspace-repo-sync/SKILL.md) | 1.1.2 | 跨设备同步**工作区自身**仓库 | 换设备；别端改了 notes/TOOLS；工具疑似失效 |
| [`workspace-init`](../.workspace/skills/workspace-init/SKILL.md) | 1.3.2 | 初始化/接管老版本或半初始化工作区（不自动迁移运行时） | 无 bootstrap 血缘；无条款标记；全新实例化 |
| [`git-init`](../.workspace/skills/git-init/SKILL.md) | 1.2.0 | 为工作区建 git 仓库并登记 | `git.status=declined` 后用户改主意；"建 git 仓库" |
| [`delivery-closure`](../.workspace/skills/delivery-closure/SKILL.md) | 1.1.0 | 声明完成前的交付闭环 | 任务模式产物落盘、准备说"完成" |
| [`docs-retrieval-maintenance`](../.workspace/skills/docs-retrieval-maintenance/SKILL.md) | 1.3.0 | 维护 docs 索引与别名表 | docs 改动、`check` 报 stale、命中率下降 |
| [`workspace-skill-authoring`](../.workspace/skills/workspace-skill-authoring/SKILL.md) | 1.0.0 | 把用户要的能力落成**工作区级** skill（含 kebab 命名、审批证据、三处登记） | 用户明确要求新建/修改本地 skill |
| [`legacy-workspace-upgrade`](../.workspace/skills/legacy-workspace-upgrade/SKILL.md) | 1.1.1 | 旧版本工作区**自举**升级（缺现行 skill 时），含显式运行时迁移入口 | 工作区模板版本落后且没有 `template-update` 3.x / `template_sync.py` |
| [`release`](../.workspace/skills/release/SKILL.md) | 1.2.0 | 发版事务、tag 身份闭环、dev 四段版本账本与 epoch 启动（dev-only） | 升政策版本、打 tag、发版、记 dev 迭代版本（NN.X.Y.Z） |
| [`commit-gate`](../.workspace/skills/commit-gate/SKILL.md) | 1.1.0 | 提交前质量门（一条命令跑完全部格式修复与判据检查；阶段表 1–17，含 `sequence`） | 任何 `git commit` 之前、`release.py --apply` 之后、合并 main 之前 |
| [`gate-profile`](../.workspace/skills/gate-profile/SKILL.md) | 1.0.0 | 工作区自有 gate profile 自更新（本地 profile/extends 诊断、生成、离线复现与门禁验证；不改核心/不自动放宽） | `gate_status` 失败、写被拦但已完整读、`tool_response` 形态未识别 |
| [`skill-registry`](../.workspace/skills/skill-registry/SKILL.md) | 1.0.0 | 三层登记、锁校验和一次性放行 | 登记、获取、漂移或授权放行 |

**职责边界口诀**：`template-update` 管模板文件；`workspace-repo-sync` 管工作区仓库；`workspace-init`/`git-init` 管从零落地；`delivery-closure` 管收尾；`docs-retrieval-maintenance` 管检索。工作区自身仓库的**分支切换、迁移、历史改写**不在任何 skill 里——**用户自管**。

## 1. 8 维契约（所有 skill 必须齐）

新 skill 照 [`.workspace/skills/_TEMPLATE.md`](../.workspace/skills/_TEMPLATE.md) 写，`scripts/skill_audit.py` 会机械检查：

| 维度 | 要求 |
|---|---|
| 触发 | 进入条件 + 误触发例 + 漏触发例 |
| 前置 | 执行前必须成立的事实；不成立时 阻塞/降级/n.a. 三选一写明 |
| 契约 | 读什么、写什么（逐项路径）、报告哪些字段 |
| 边界 | 不做什么；转交给哪个 skill |
| 执行 | 命令可复制；参数来源明确 |
| 失败与回滚 | 失败特征（exit/输出）+ 回滚目标 + 回滚自验 |
| 验收 | 命令 + 期望输出，可被他人复跑 |
| 维护 | 版本语义、REGISTRY/TOOLS 双登记、`--sync-registry` |

`skill_audit.py` 缺任何一节 → `findings`；`--strict` 下 exit 1，可直接进验收链。

## 2. 各 skill 的细节

### 2.1 `template-update`

```bash
python3 scripts/template_sync.py --workspace . --list-refs        # 看有哪些分支/标签
python3 scripts/template_sync.py --workspace . --ref alpha        # dry-run
python3 scripts/template_sync.py --workspace . --ref alpha --apply --verify --json
```

- `--ref` 接受分支 / 标签 / commit；缺省按 `bootstrap.template.last_synced_ref/branch` → `main`。
- `--prune` 删除"上游已移除"的模板层文件（先备份；默认只报告）。
- 备份含 `MANIFEST.txt`；同步失败时，自动回滚按备份恢复同步前状态（放回旧文件并移除本次新增文件）。手动回滚按当前实例状态成对保留含登记数据或锁无效的表锁。
- 应用同步和手动回滚持有工作区登记互斥锁，独立登记等待当前操作及其自动回滚结束。无法取得锁时返回 `registry-lock-unavailable`，可在当前操作结束后重试。
- 登记互斥锁位于用户主目录的 `.local/state/workspace-template/registry-locks/`，同一工作区在不同 `TMPDIR` 下共用该锁。新版还按固定顺序持有兼容旧锁（POSIX 默认 `/tmp` 与当前有效临时目录中的 `skill-registry-<scope>.lock`，按解析路径去重）：不同 `TMPDIR` 的新进程由固定锁串行化，repair4/repair5 旧登记引擎在默认临时目录或同一有效临时目录下仍与新版互斥；任一锁获取失败返回 `registry-lock-unavailable`。
- 铁律：默认只改 `bootstrap.template.*`；同步补齐三层 skill 登记时，若缺失会在 `bootstrap.skills.registered_roots` 添加内部命名空间（如 `workspace-skills`）——这是唯一例外；**不动** `bootstrap` 的既有 `python`/`gate` 旧节（`python_mode_preserved` / `gate_preserved`）；运行时模式与 gate 结论在本机状态里，本来就不该同步。
- 同步后看 `runtime_migration.pending`：`legacy_bootstrap_python` / `legacy_bootstrap_gate` 仍在时只报告待办，`auto_migrate=false`；迁移要用户 dry-run 后显式 `--migrate-init --apply`。

### 2.2 `workspace-repo-sync`

```bash
python3 scripts/workspace_preflight.py            # 登记事实核验（条目以脚本输出为准）
git fetch --all --prune && git status -sb         # 只读看清差异
# 由用户决定：方向 / ff|merge|rebase / 冲突处置
```

- 无 `.git` 或 `git.status=declined` → **不做任何 git 步骤**，只做预检与记录。
- 冲突回滚：`merge --abort` / `rebase --abort`；`reset --hard` 仅在用户明确同意、工作树干净时。
- 拉后复验：`notes/rebuild_index.py` → `docs_index build`（有 docs 时）→ `verify_rules` → `skill_audit` → `selfcheck` → `preflight`。

### 2.3 `workspace-init`

- 检测版本：`grep -c 'id:R[0-9]' AGENT_RULES.md`（**全文件计数**；早期版本用 `head -20`，对现行模板必然误判）。
- 备份集必须 ⊇ 替换集（读 `TEMPLATE_FILES`），空备份即停。
- 新版检查工具链。必需项缺失时补齐，未知时核实，保存后复检。Python 三选一仅适用于未配置的旧运行时路径。
- 登记核验：内部表和锁与 `.workspace/skills/` 的递归入口集合对账，使用 `skill_audit --strict`。
- 新工作区以本机 `.local/v1/<context_id>/runtime.json` 为权威；旧 `bootstrap.python` / 旧 gate 只识别，不在初始化默认流程里迁移；用户放行后走 `--migrate-init` 显式序列。

### 2.4 `git-init`（1.2.0)

顺序固定：`git init` → `.gitignore` 核验 → bootstrap/TOOLS 登记 → **审查暂存清单** → 提交 → 核提交树。
撤销建仓：先导出 `git format-patch`，再 `rm -rf .git`，bootstrap 回写 `declined`。

### 2.5 `delivery-closure`

- 产物清点：有仓用 `git status --short`；**无仓必须改用文件时间戳列举**（`git status` 空 ≠ 无改动）。
- 第 5 步外部动作逐项机械验证；`docs/*.md` 改动走 `docs-retrieval-maintenance` 的五条验收。
- 三档口径：**完成**（全绿）/ **已交付带限制**（披露且用户接受）/ **阻塞**（P0 失败）。

### 2.6 `docs-retrieval-maintenance`

```bash
python3 scripts/docs_index.py build && python3 scripts/docs_index.py check
python3 scripts/docs_hit_report.py --min 9        # 判据集 tests/docs_probe.json
python3 scripts/docs_alias_audit.py --strict      # 死指针/指纹/来源/留一验证
```

- 自主分级：索引全自动；**别名新增只认 `docs/.miss-log.jsonl` 的真实查询缺口**；重指/删除/改阈值需人工。
- 「停用 / 删除 / 重指」三档分开，不得混用。
- 实测结论：省**账单**不省 **token**（见 [`docs-retrieval.md`](docs-retrieval.md)）。

### 2.7 `legacy-workspace-upgrade`（1.1.1）

工作区来自旧模板、`.workspace/skills/` 里没有现行 skill 时的**唯一入口**（没有它就只能靠人读文档）：

```bash
TPL=$(mktemp -d)/tpl
git clone --depth 1 --branch main https://github.com/KinoluKaslana/WorkspaceTemplate.git "$TPL"
python3 "$TPL/scripts/template_sync.py" --workspace . --template "$TPL" --ref main          # dry-run
python3 "$TPL/scripts/template_sync.py" --workspace . --template "$TPL" --ref main --apply  # 写盘 + 备份
python3 notes/rebuild_index.py
python3 scripts/skill_audit.py --sync-registry
python3 scripts/skill_audit.py --tools-snippet      # 按输出补 TOOLS.md
```

随后按需做运行时迁移（默认 dry-run，必须用户逐次放行）：

```bash
python3 scripts/workspace_preflight.py --check-initialized --contract=2 --json
python3 scripts/workspace_preflight.py --migrate-init --json            # dry-run
python3 scripts/workspace_preflight.py --migrate-init --apply --json    # 用户确认后
python3 scripts/workspace_preflight.py --migrate-init --rollback <UTC> --json
```

随后四条验收（`verify_rules --vs-template` / `mark_rules check` / `skill_audit --strict` / `workspace_preflight`）。
与 `workspace-init` 的分界：**有模板血缘但版本旧** → 本 skill；**无血缘/pre-v2.0 接管** → `workspace-init`。
完整说明见仓库根 [`UPGRADE.md`](../UPGRADE.md)。

### 2.8 `gate-profile`（1.0.0）

工作区遇到未识别的 gate 客户端/工具/响应形态时，用模板层 skill + `scripts/gate_profile.py` 生成/更新工作区自有 profile（`.workspace` 下 `gate.clients/<id>.json`，不进 `TEMPLATE_FILES`）：

```bash
<venv-python> scripts/gate_profile.py diagnose --workspace . --fixture <脱敏fixture.json>
<venv-python> scripts/gate_profile.py generate --workspace . --fixture <脱敏fixture.json> --dry-run
<venv-python> scripts/gate_profile.py offline --workspace . --fixture <脱敏fixture.json>
<venv-python> scripts/gate_profile.py validate --workspace . --client codex
```

- 本地 profile `extends` 只解析内置 profile；同名工具整规则覆盖；任何非法/缺失/重复/超限 fail-closed，不回落内置。
- Codex 0.177 `exec`（顶层 content-block 数组）按 profile 声明走 `serialized_envelope` 同一 `normalize_response`；`exec_command` 走 `structured`；命令字段（`cmd`/`command`）由 profile 声明。
- 权限：helper 只原子写本地 profile；不改 Template 核心/内置 profiles/`TEMPLATE_FILES`；payload 正文不落盘；需要新解包器/核心能力时停止并出产品任务包。记录由父 Agent/唯一集成 Agent 写 `TOOLS.md` 本地 profile 记录 + 一条 note。

## 3. 组合流程（常见路径）

| 用户目标 | 顺序 |
|---|---|
| 新工作区落地 | §0 Python 三选一 → `git-init`（可选）→ `delivery-closure` 收尾 |
| 老工作区升级 | `workspace-init`（接管）→ `template-update --apply` → `--migrate-init`（用户放行）→ `verify_rules` |
| 模板换分支 | `template-update --ref <ref>` → `verify_rules --vs-template` |
| 换台机器继续 | `workspace-repo-sync`（预检 → 拉 → 重建索引 → 复验） |
| 改完 docs | `docs-retrieval-maintenance`（build → hit → audit）→ `delivery-closure` |
| 老工作区升上来 | `legacy-workspace-upgrade`（自举）→ `--migrate-init`（用户放行）→ 之后改用 `template-update` |

## 4. 维护

```bash
python3 scripts/skill_audit.py                    # 契约/双登记/计数
python3 scripts/skill_audit.py --sync-registry     # 按目录重写 REGISTRY 入口表
```

触发时机：政策 MAJOR/MINOR 落地后、模板同步后、新增/改名 skill 后、每季度或发布前。审计只判机械项，**触发语是否真的在对的时机命中**仍需人工复核。



## 三层登记和机械锁

用户级登记位于 `skills/`，记录用户可显式调用的项目技能。模板内部登记位于 `.workspace/skills/`，随模板更新。工作区维护辅助登记位于 `.workspace/skills-local/`，本地批准与退役状态也在此核验。每层的 `REGISTRY.md` 保存路由，旁边的 `REGISTRY.lock.json` 保存路径、来源、版本和文件集合摘要。外部根的清单可由 `scripts/inspect_skills.py --include-nested --json` 产生，bootstrap 声明允许读取的根，TOOLS 提供事实对账。

`skill_audit.py register` 显式写一项登记和锁。`get` 用裸名或限定名获取路径和警告。`validate` 和 `--strict` 同时核验三个物理层、嵌套条目及外部清单。`allow` 写限时单次放行，命中的 `get` 消费。`--sync-registry` 重建模板内部表和本地辅助表，`--sync-external` 可从所声明并核验的外部根新增条目。已有条目漂移、缺失或失去所属根的授权时，整批同步会报错并保留原表和锁。复核后可用 `register --replace` 更新锁。

外部根声明可在 bootstrap 的 `skills.registered_roots` 中写对象，字段为 `name`、`directory`、`manifest`，可选 `storage: git`。只有命名空间字符串时，读取 `skills/<name>.manifest.json` 的 `canonical_root`，清单根本身是 Git 检出根时采用 Git 存储。`--replace` 显式重锁已复核的内容，保留未指定的路由描述与关键词。条目移出物理层后可用 `register NAME --type TYPE --remove` 删除对应登记与锁项。

模板同步补齐缺失的实例登记骨架，并保留既有用户级路由和锁。同步失败的自动回滚按本次备份恢复同步前表锁状态；手动回滚及生成物清理成对保留含登记数据或锁无效的实例文件，新增且通过登记引擎锁校验的空骨架仍可清理。升级前的混合根表依然保存在原位置，迁移时先备份其中的用户登记，再按新格式准备用户级表，通过 `register` 或 `--sync-external` 恢复对应条目与锁。辅助技能继续用原有审批证据，通过 `register` 建立锁。最后运行 `validate` 核对全部条目。
