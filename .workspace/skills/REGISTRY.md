# workspace-skills REGISTER

> 路由登记。物理位置由同目录机械锁提供。

## 登记（12 项）

| 名称 | 描述 | 关键词 | 类型 | 状态 | 入口 |
|---|---|---|---|---|---|
| commit-gate | Use when a git commit is imminent — before committing, right after `release.py --apply`, before merging into main, or whenever 「提交前检查」 comes up；不用于发版版本记录（那是 release）。提交前质量门：一条命令跑完全部格式修复与判据检查。 |  | template-auxiliary | approved | SKILL.md |
| delivery-closure | Use before declaring any task-mode deliverable complete (persistent artifacts produced). 声明任务完成前的交付闭环检查——产物清点/note 判定/索引回写/部署验证六步机械流程时使用。 |  | template-auxiliary | approved | SKILL.md |
| docs-retrieval-maintenance | Use when docs/ changed, the retrieval index is stale, an alias target was renamed, or the hit report drops. 维护 docs 检索索引与别名表：索引可全自动，别名仅在有真实查询缺口日志时可自主新增（用户不手改）。 |  | template-auxiliary | approved | SKILL.md |
| gate-profile | Use when gate_status fails, a write is denied even though the file was fully read, or a client tool_response shape is unrecognized/unrecorded. 诊断并生成工作区自有 gate profile（不自动放宽、不改核心、不落正文）。 |  | template-auxiliary | approved | SKILL.md |
| git-init | Use when the user asks to create/initialize a git repository for a workspace that previously declined one (bootstrap git.status=declined), or to re-record git info in bootstrap. 为此前未建仓的工作区创建 git 仓库并登记 bootstrap 时使用。 |  | template-auxiliary | approved | SKILL.md |
| legacy-workspace-upgrade | Use when a workspace was created from an OLD template version and lacks the current skills (no template-update 3.x / workspace-repo-sync / docs-retrieval-maintenance). 老版本模板工作区缺少现行 skill 时用它自举升级（只依赖 Python，其余取自模板快照）。 |  | template-auxiliary | approved | SKILL.md |
| release | Use when any request asks to raise the policy version, create a release tag, publish WorkspaceTemplate, or record a dev iteration version (NN.X.Y.Z). 任何升政策版本、打 tag、发版、记 dev 四段版本的请求都必须使用。 |  | template-auxiliary | approved | SKILL.md |
| skill-registry | Use when registering, locating or validating a workspace skill, when its registry lock drifts, or before applying an explicitly authorized one-time override. |  | template-auxiliary | approved | SKILL.md |
| template-update | Use when syncing a workspace's template layer from any template source revision (branch, tag, or commit) — not tied to one branch. 从任意模板来源（分支/标签/提交）更新工作区模板层时使用。 |  | template-auxiliary | approved | SKILL.md |
| workspace-init | Use when initializing or adopting a workspace created from an OLD WorkspaceTemplate version (pre-v2.0), or any workspace whose governance files predate the locked-template + custom-override architecture. 初始化/接管老版本模板工作区时使用。 |  | template-auxiliary | approved | SKILL.md |
| workspace-repo-sync | Use when syncing the workspace's own git repo across devices (notes/TOOLS/artifacts changed elsewhere), or when recorded tool paths may belong to another machine. 跨设备同步工作区自身仓库时使用：先核验登记事实与工具真实性，再让用户裁决差异。 |  | template-auxiliary | approved | SKILL.md |
| workspace-skill-authoring | Use when the user asks to create or modify a workspace-level (local) skill in THIS workspace — 「给我建一个 skill」「把这个流程固化成技能」「改一下本地 skill」。不用于模板层 skill 的修改（那要回模板仓）。当用户明确要求新增/修改工作区级 skill 时使用。 |  | template-auxiliary | approved | SKILL.md |
