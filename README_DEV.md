# WorkspaceTemplate dev 开发指南

## 四类记录

| 记录 | 谁在何时读写 | 记录内容与边界 |
| --- | --- | --- |
| Dev 工作区的 WORKLIST | 提案人和协调器在 `WORKLIST.json` 新增任务和更新状态。修复席和复核席按任务 ID 查目标。 | `WORKLIST.json` 是权威源。`WORKLIST.md` 是 `plan_data.render_worklist` 的确定性生成视图。两者成对维护。 |
| `.workspace/SEQUENCE.json` | 协调器排期，复核席核对同一候选，开发发布命令登记落地。 | 轮次、版本、依赖、WORKLIST 引用和复核记录。`.workspace/SEQUENCE.md` 是生成视图。未排期需求留在 WORKLIST。 |
| `.workspace/release_dev.json` 与 `CHANGELOG_DEV.md` | 协调器在候选通过复核并获放行后用 `release.py --dev --apply` 更新，接手者据此查已入账版本。 | 已落地版本、日期、摘要和迭代锚。CHANGELOG_DEV 由账本生成。更正已落地事实时另开轮次并引用原条目。 |
| `.workspace/iterations/R<轮次>.json` | 修复席每次尝试后追加，复核席核对证据，入账时冻结。 | 每次尝试的触发、改动、证伪、结论和遗留。生成视图在 `iterations/views/`，发布事实进账本。 |

## 添加和推进任务

1. 在 `WORKLIST.json` 新增提案，分配稳定 ID，标为 `open`，填写目标、来源、验收和证据。保留归档条目及原 ID。每次更新 JSON 后重新生成同目录的 `WORKLIST.md`，禁止手改 Markdown 视图。
2. 协调器分流。决定执行时新增 SEQUENCE `planned` 行，写版本、依赖、验收及 `worklist_refs`，并将任务标为 `planned`。
3. 修复席按任务书工作，在该轮日志追加尝试和验证证据。复核三席独立核对同一候选 SHA，清零必修项。
4. 获放行后，开发发布命令入账、更新视图并冻结该轮日志。协调器把 WORKLIST 项标为 `landed` 并附轮次和证据，验收收口后转 `archived`。回退时在 WORKLIST 记录原因和证据。

S5 接受显式提供的 Markdown 有两种情况。文件字节与冻结的旧 WORKLIST 锚一致，或文件字节与同目录 JSON 经 `plan_data.render_worklist` 生成的视图完全一致。

## 任务 ID 和轮次

D7 是 WORKLIST 中的 3.9.0 政策精简任务，目前为 `open`。排期后才用于某个 Rxx 的 `worklist_refs`。一个 Rxx 可以引用多个任务。任务讨论用任务 ID，候选、迭代和账本用轮次，发布记录同时写版本。

R55a 对应 P7，在 dev 上同步政策 3.8.3，计划版本为 `1.3.8.3`。epoch、release skill 的维护者边界及 main 3.8.4 工作迁至 R56。

## 接手清单

1. 先读工作区规则和任务书，再读本指南、WORKLIST、SEQUENCE、最新账本及目标轮次的迭代日志。
2. 核对当前分支、HEAD、目标候选 SHA 和补丁 SHA。以文件和 Git 对象复原状态。
3. 在 dev 核对三份开发文件齐全，在 main 验证开发文件边界。按任务书限制写入范围和外部动作。
4. 交接时记录当前候选、已验证命令、失败或未运行的检查、下一步及范围外事项。上下文约过半、发生压缩或连续修补两轮时换新会话，复核席分别从同一候选开始。
