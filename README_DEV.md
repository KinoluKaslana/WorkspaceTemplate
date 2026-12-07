# WorkspaceTemplate dev 开发指南

## 四类记录

| 记录 | 谁在何时读写 | 记录内容与边界 |
| --- | --- | --- |
| Dev 工作区的 WORKLIST | 提案人和协调器在 `WORKLIST.json` 新增任务和更新状态。修复席和复核席按任务 ID 查目标。 | `WORKLIST.json` 是权威源。`WORKLIST.md` 是 `plan_data.render_worklist` 的确定性生成视图。两者成对维护。 |
| `.workspace/SEQUENCE.json` | 协调器排期，复核席核对同一候选，开发发布命令登记落地。 | 轮次、版本、依赖、WORKLIST 引用和复核记录。`.workspace/SEQUENCE.md` 是生成视图。未排期需求留在 WORKLIST。 |
| `.workspace/release_dev.json` 与 `CHANGELOG_DEV.md` | 协调器在候选通过复核并获放行后用 `release.py --dev --apply` 更新，接手者据此查已入账版本。 | 已落地版本、日期、摘要和迭代锚。CHANGELOG_DEV 由账本生成。更正已落地事实时另开轮次并引用原条目。 |
| `.workspace/iterations/` | 修复席每次尝试后追加，复核席核对证据，入账时冻结。 | legacy 轮次在 `R<轮次>.json`（R46–R53 另保留冻结原件 `R<轮次>.md`，二者均不可回改），新 epoch 在 `<epoch>/R<n>.json`；视图分别在 `views/R<轮次>.md` 与 `views/<epoch>/R<n>.md`。 |

## Epoch 模型与 `R<n>@<epoch>` 编号

- **单文件 + `epoch` 字段**：沿用 `.workspace/SEQUENCE.json` 作为唯一权威计划源，顶层记录 `active_epoch` 与 `epochs` 头数组；`round`、账本条目与迭代日志通过可选 `epoch` 字段标识所属 epoch。
- **历史 legacy 冻结**：R44–R56 为 `legacy` epoch，**不回填** `epoch` 字段、不重编号，保证 `r54-migration.json` 与全父 S8/S12/S13 历史锚零破坏。
- **新 epoch 一一对应**：R56（`1.3.8.4`）为 `legacy` 末轮并占用 `3.8.4`（因此 `3.8.4` 不得再作为新 epoch 启动）；待 R56 合入 `main` 发布更高正式版本（如 `3.8.5` 或 `3.9.0`）并选择性同步回 `dev` 后，再启动首个命名 epoch（`epoch == policy_version`），epoch 内轮次从 `1` 连续递增，满足 `round == dev_seq`、`version == f"{round}.{epoch}"`（如 `R1@3.8.5` ↔ `1.3.8.5`，`R2@3.8.5` ↔ `2.3.8.5`）。
- **唯一键与跨 epoch 依赖**：轮次唯一键为 `(epoch, round)`；同 epoch 依赖写正整数 `round`，跨 epoch 依赖写 `"R<n>@<epoch>"` 或 `"R<n>@legacy"`。已关闭的 epoch 不得回开。
- **启动方式（只写头，不建空占位）**：`main` 正式发版后，选择性同步发布元数据回 `dev`（**禁止 `git merge main`**），运行 `python3 scripts/epoch_start.py --epoch <X.Y.Z> --apply` 写入新 epoch 头并重建 `SEQUENCE.md`；不生成空 `R1` planned，待从 `WORKLIST` 分流排期后再建 `R1@<X.Y.Z>`。
- **维护者边界**：`.workspace/skills/release/SKILL.md` 与 `scripts/epoch_start.py` 均为 dev-only，不进 `TEMPLATE_FILES`，`main` 发布态必须不存在（由 `main_boundary.py` 守卫，同时防御性拦截 `WORKLIST.json`/`WORKLIST.md`）。

## 添加和推进任务

1. 在 `WORKLIST.json` 新增提案，分配稳定 ID，标为 `open`，填写目标、来源、验收和证据。保留归档条目及原 ID。每次更新 JSON 后重新生成同目录的 `WORKLIST.md`，禁止手改 Markdown 视图。
2. 协调器分流。决定执行时在当前 `active_epoch` 下新增 SEQUENCE `planned` 行，写 `epoch`（非 legacy 时）、版本、依赖、验收及 `worklist_refs`，并将任务标为 `planned`。
3. 修复席按任务书工作，在该轮日志追加尝试和验证证据。复核三席独立核对同一候选 SHA，清零必修项。
4. 获放行后，开发发布命令入账、更新视图并冻结该轮日志。协调器把 WORKLIST 项标为 `landed` 并附轮次和证据，验收收口后转 `archived`。回退时在 WORKLIST 记录原因和证据。

S5 接受显式提供的 Markdown 有两种情况。文件字节与冻结的旧 WORKLIST 锚一致，或文件字节与同目录 JSON 经 `plan_data.render_worklist` 生成的视图完全一致。

## 任务 ID 和轮次

D7 是 WORKLIST 中的 3.9.0 政策精简任务，目前为 `open`。排期后才用于某个 Rxx 的 `worklist_refs`。一个 Rxx 可以引用多个任务。任务讨论用任务 ID，候选、迭代和账本用轮次，发布记录同时写版本。

R55（P7）已在 `1.3.8.3` 落地并合入 `main` `v3.8.4`（移除 `main` 的 `release` skill）。R56（P8）在 `3.8.4` 基线上实施 SEQUENCE epoch 重构（`1.3.8.4`，legacy 末轮，占用 `3.8.4`）；R56 合入 `main` 发布更高正式版（如 `3.8.5`）并同步回 `dev` 后，首个命名 epoch 从 `R1@3.8.5`（`1.3.8.5`）起步。

## 接手清单

1. 先读工作区规则和任务书，再读本指南、WORKLIST、SEQUENCE、最新账本及目标轮次的迭代日志。
2. 核对当前分支、HEAD、`active_epoch`、目标候选 SHA 和补丁 SHA。以文件和 Git 对象复原状态。
3. 在 dev 核对三份开发文件齐全与 `dev_version`/`sequence_check` 全绿，在 main 验证 `main_boundary` 无 dev-only 泄漏。按任务书限制写入范围和外部动作。
4. 交接时记录当前候选、已验证命令、失败或未运行的检查、下一步及范围外事项。上下文约过半、发生压缩或连续修补两轮时换新会话，复核席分别从同一候选开始。
