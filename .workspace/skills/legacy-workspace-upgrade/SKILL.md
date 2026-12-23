---
name: legacy-workspace-upgrade
description: "Use when a workspace was created from an OLD template version and lacks the current skills (no template-update 3.x / workspace-repo-sync / docs-retrieval-maintenance). 老版本模板工作区缺少现行 skill 时用它自举升级（只依赖 Python，其余取自模板快照）。"
version: 1.1.1
---

# Legacy Workspace Upgrade — 旧版本工作区自举

工作区由**旧版本模板**创建时，`.workspace/skills/` 里的 `template-update` 是旧版（甚至不存在），**不能用工作区自身的 skill 完成升级**。本 skill 定义一条只依赖 Python 的自举路径：从模板快照取 `template_sync.py`，把当前模板层装进来，再补齐工作区自有登记。

**不负责**：新建工作区（→ README「快速开始」）、pre-v2.0 无血缘接管（→ `workspace-init`）、日常同步（→ `template-update`）、分支迁移（→ 用户自管）。

## 触发条件

- `AGENT_RULES.md` 版本低于模板当前版本，且 `.workspace/skills/` 缺当前 skill；
- `scripts/template_sync.py` 不存在，或 `skill_audit.py` 报 `REGISTRY 名称集合与目录不一致`；
- 用户说「把这个老工作区升到新模板 / 它没有你说的那些 skill」。

**误触发**：工作区已有 `template-update` 3.x 且 `verify_rules` clean → 用 `template-update` 正常同步。
**漏触发**：有 `template_sync.py` 但 `.workspace/skills/` 仍是旧版（半升级状态）——同样走本 skill，`--apply` 会补齐。

## 前置事实（先读，不可跳过）

1. `.workspace/bootstrap.json` 存在（无它则不是本模板工作区，停）；
2. 有 Python ≥3.10 与网络（或本地已有模板克隆）；
3. 用户已知悉会替换模板层文件（R59 高影响动作）并同意；
4. 任一条不成立 → 停下报告，不降级执行。

## 输入输出契约

- 读：`bootstrap.template.{source_repo,local_clone}`、`AGENT_RULES.md` 版本行、`.workspace/skills/` 目录、认证输出；
- 写：模板层文件（经 `template_sync.py`）、`.workspace/backup-<ts>-sync/`（含 `MANIFEST.txt`）、`bootstrap.template.*`、`skills/REGISTRY.md`（`--sync-registry`）、`TOOLS.md`（人工补登，先 grep 再写）；只有用户显式放行迁移时，才写本机 `.local/v1/<context_id>/runtime.json`、回滚材料 `.local/migrations/<UTC>/` 并删除共享旧 `python`/gate 字段；
- 报告：来源 ref/commit、版本前后、替换文件数、REGISTRY/TOOLS 补齐情况、运行时迁移待办（dry-run/apply/rollback）、四条验收输出。

## 标准流程

### 第 1 步：取快照并 dry-run

```bash
TPL=$(mktemp -d)/tpl
git clone --depth 1 --branch main https://github.com/KinoluKaslana/WorkspaceTemplate.git "$TPL"
python3 "$TPL/scripts/template_sync.py" --workspace . --template "$TPL" --ref main
```

期望输出含 `<旧版本> → <新版本>` 与「将替换 N 个文件」。ref 可换分支/标签/提交。

### 第 2 步：写盘（自动备份）

```bash
python3 "$TPL/scripts/template_sync.py" --workspace . --template "$TPL" --ref main --apply --keep-readme
```

**`--keep-readme` 必带**：旧工作区没有 `last_synced_commit`，脚本会把 `README.md` 当模板页覆盖用户首页。

### 第 3 步：补工作区自有登记

```bash
python3 notes/rebuild_index.py
python3 scripts/docs_index.py build
python3 scripts/skill_audit.py --sync-registry
python3 scripts/skill_audit.py --tools-snippet    # 按完整输出补 TOOLS.md（当前 7 行，少一行即失败）
```

旧 `bootstrap.python` / 旧 gate 不再“等待 R4/R5”：R4 引擎与 R5 升级入口都已就绪，但
**默认 dry-run、必须用户显式放行**，见第 3.5 步。模板同步只负责识别并在
`runtime_migration` 里报告待办，不自动迁移。

### 第 3.5 步：运行时 / 旧 gate 迁移（R5 入口，默认 dry-run）

1. **先认证，不改盘**：
   ```bash
   python3 scripts/workspace_preflight.py --check-initialized --contract=2 --json
   ```
   `grandfathered=["python:bootstrap-legacy"]`、`next_actions` 里的
   `runtime_migration_pending`（`status_only=true`）都说明旧共享字段仍在。
   声明版本 2 的待办交给 workspace-init。在旧路径中，认证若返回 `rebuild_venv`，先按 §0.1 用**原模式**重建 venv；只有返回
   `configure_python`（未配置）时才走 `pyenv_init.py`，不借旧 `bootstrap.python` 猜模式。
2. **dry-run 看 pending**：
   ```bash
   python3 scripts/workspace_preflight.py --migrate-init --json
   ```
   把 `pending`（`legacy_python` / `legacy_gate` / `stale_readme_note`）与目标 context
   展示给用户；默认零写盘。
3. **用户逐次确认后才 apply**：
   ```bash
   python3 scripts/workspace_preflight.py --migrate-init --apply --json
   ```
   记录输出里的 `migration`、`manifest`、`pre_sha256` / `post_sha256`、`actions`、
   `kept_existing_local_runtime` 与 `warnings`。同步报告里的 `python_mode_preserved=true`
   只说明同步没改共享 `bootstrap.python`，**不是**迁移完成。回滚材料在
   `.workspace/.local/migrations/<UTC>/`（`bootstrap.json.pre`、`recovery.json`、
   `runtime.json.pre`、`gate-pre/`、`manifest.json`）。
4. **迁移后验收**：`--check-initialized --contract=2 --json` 为 `initialized=true` 且
   `grandfathered=[]`；本机 `.local` 为 `BOUND`；模式保持（`kept_existing_local_runtime`
   时更不得重绑）；`bootstrap.python` 不存在；§15 的 gate 结论仍独立。
5. **回滚**：
   ```bash
   python3 scripts/workspace_preflight.py --migrate-init --rollback <UTC> --json
   ```
   只有前像 `pre_sha256`、当前 `post_sha256`、本机 runtime post、gate 前像全部匹配才写；
   `E_MIGRATE_ROLLBACK_CONFLICT` 表示现场已变，**保留两侧材料并停**，不手改 JSON、不写绝对路径。
6. 失败/取消：提交点前的失败由脚本补偿；提交点后保留 manifest，按第 5 条回滚或交用户裁决。

**禁止**：手改 `bootstrap.json` 的 `python`/`gate` 节；在同步、默认启动、coach 或本 skill
的非 3.5 步骤里自动调用 `--migrate-init`。

### 第 4 步：验收

```bash
python3 scripts/verify_rules.py --workspace . --vs-template "$TPL"
python3 scripts/mark_rules.py check AGENT_RULES.md
python3 scripts/skill_audit.py --strict
python3 scripts/workspace_preflight.py
```

## 失败与回滚

| 失败特征 | 处置 |
|---|---|
| dry-run 报 `ref-not-found` | `--list-refs` 选对 ref；或先 `git fetch --all --tags` |
| `--apply` 后 `verify_rules` 报 `HASH-DIFF` | 说明工作区里有人改过模板层：重跑 `--apply`；要保留的语义写进 `*.custom.md` |
| `skill_audit` 报名称集合/TOOLS 未登记 | 回到第 3 步（`--sync-registry` + `--tools-snippet`） |
| `--migrate-init --apply` 报 `E_MIGRATE_LOCAL_BINDING_REQUIRED` | 本机 UNBOUND 而他机 `.local` 已绑定：先按本机身份配置运行时，禁止用旧共享字段建绑定 |
| `--migrate-init --rollback` 报 `E_MIGRATE_ROLLBACK_CONFLICT` | 现场已变（前像/post/旧 manifest 不匹配）：保留 `.local/migrations/<UTC>/` 材料并停，交用户裁决 |
| 任何验收红 | `python3 "$TPL/scripts/template_sync.py" --workspace . --rollback <备份目录> --purge-generated`（放回 replaced + 删除 added + 清除生成的 REGISTRY/索引），不要带漂移继续 |

回滚后必须重跑第 4 步确认回到基线。
第 3 步生成的文件不在 MANIFEST 内：`--rollback --purge-generated` 会删除升级前不存在的 `skills/REGISTRY.md`、`notes/INDEX.md`、`notes/_INVERTED.md`、`docs/.index.json` 等；`TOOLS.md` 补登行需手工删。

## 验收（可被他人复跑）

```bash
python3 scripts/verify_rules.py --workspace . --vs-template "$TPL"   # 期望 clean: true
python3 scripts/skill_audit.py --strict                              # 期望 exit 0，0 findings
python3 scripts/mark_rules.py check AGENT_RULES.md                   # 期望 all clauses marked
python3 scripts/workspace_preflight.py                               # 期望 mismatch=0（warn 逐条解释）
python3 scripts/workspace_preflight.py --check-initialized --contract=2 --json    # 期望 initialized=true、grandfathered=[]
python3 "$TPL/scripts/template_sync.py" --workspace . --template "$TPL" --ref main   # 幂等：应 0 个文件
```

## 维护

- 版本历史见仓库 `CHANGELOG.md`；改动后跑 `python3 scripts/skill_audit.py --strict`。
- 本 skill 的步骤与 `UPGRADE.md` 必须保持一致：改一处即改另一处（`tests/test_docs_consistency.py` 会检查链接，人工复核措辞）。
