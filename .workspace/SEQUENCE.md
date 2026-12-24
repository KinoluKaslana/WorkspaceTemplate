# SEQUENCE — 交付顺序与版本号

生成视图，权威源为 `.workspace/SEQUENCE.json`。迁移前原件位于截点 Git blob。

schema_version: 1
active_epoch: 3.9.2
epochs: 6

## 0. 文件归属

**边界**：`README_DEV.md`、`CHANGELOG_DEV.md` 与 `.workspace/release_dev.json` 均不在 `TEMPLATE_FILES` 清单内，只存在于 dev 分支。

`SEQUENCE.md`、`.workspace/SEQUENCE.json` 与 `.workspace/iterations/` 不在 `TEMPLATE_FILES`。

### 0.1 Epoch 记录

| epoch | started_at | from_release | note |
|---|---|---|---|
| 3.8.5 | 2026-12-07 | 3.8.5 | 承接 v3.8.5 正式发布，开启首个命名 epoch（R1@3.8.5 起步） |
| 3.8.6 | 2026-12-08 | 3.8.6 | 承接 v3.8.6 正式发布，开启命名 epoch（R1@3.8.6 起步） |
| 3.8.7 | 2026-12-09 | 3.8.7 |  |
| 3.9.0 | 2026-12-16 | 3.9.0 | 承接 v3.9.0 发布 |
| 3.9.1 | 2026-12-16 | 3.9.1 | 承接 v3.9.1 发布 |
| 3.9.2 | 2026-12-16 | 3.9.2 | 承接 v3.9.2 发布 |

## 1. 已落地（landed）

rounds: 27

| epoch | round | status | version | dev_seq | policy_version | scope | worklist_refs | depends_on | criteria | risk | commit | review | note |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| legacy | 44 | landed | 44.3.8.0 | 44 | 3.8.0 | R35–R44 全集（见 `CHANGELOG_DEV.md` §1–§10） | [] | [] | "" | "" | e3ec3a58507f08712c719710225719d7e5060b19 | {"kind": "historical-s9-legacy", "legacy_cell": "`legacy`（机制建立前，未做轮次级三席确认；R44a 为双修复席产出 + 控制席复验）", "reason": "首条 dev 版本；同时承接原 `CHANGELOG.md` 的 `## Unreleased`"} | 首条 dev 版本；同时承接原 `CHANGELOG.md` 的 `## Unreleased` |
| legacy | 45 | landed-no-ledger | null | null | null | dev 四段版本机制本身（`release.py --dev`、双账本、`policy_facts` dev 判据） | [] | [] | "" | "" | f0ed3fd7701f4346807ddfdc1c6186ec286ae369 | {"kind": "historical-s9-legacy", "legacy_cell": "`legacy`（机制建立前；本副本以完整树基线提交为 git 对象锚）", "reason": "机制轮不单独占版本号：它写的正是 `44.3.8.0` 这一条"} | 机制轮不单独占版本号：它写的正是 `44.3.8.0` 这一条 |
| legacy | 46 | landed | 46.3.8.0 | 46 | 3.8.0 | R46 计划互校机制：S1–S13（R46a–R46g；含 S12 迭代日志冻结锚、S13 §1 行冻结与建前改写白名单、放行 WARN） | [] | [] | "" | "" | 0d3185d8416b8f8b5cf2467d5f6a85910a14a92d | {"kind": "historical-s9-seats", "legacy_cell": "verified_by=[SOL, GPT-SOL-6, PRO] verdict=pass verified_at=2026-11-24", "notes": "", "verdict": "pass", "verified_at": "2026-11-24", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 迭代粒度机制：每轮一次尝试一节（it1–it7）；v54 三席唯一必修已修 `0d3185d` + v54b 复核通过 |
| legacy | 47 | landed | 47.3.8.0 | 47 | 3.8.0 | stdio 三件套（R4 归零）：osnorm read_stdin_text/emit_stdout/emit_stderr、OSNORM_API 3、hook.py 收敛、entries 归零 | [] | [] | "" | "" | a6e86201b17104572452ae5baad196aa45075c2c | {"kind": "historical-s9-seats", "legacy_cell": "verified_by=[SOL, GPT-SOL-6, PRO] verdict=pass-with-notes verified_at=2026-11-25 notes=候选②冷启动可于定位前拒非法字节，已装载时由 strict 拒，两条路径都 deny；真 Windows ①②④ 原生复跑全过", "notes": "候选②冷启动可于定位前拒非法字节，已装载时由 strict 拒，两条路径都 deny", "verdict": "pass-with-notes", "verified_at": "2026-11-25", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 迭代日志 it1–it3（R46f 机制） |
| legacy | 48 | landed | 48.3.8.0 | 48 | 3.8.0 | R5 迁移前置（只建判据不改调用点）：比较基准统一开关、sidecar 三段兼容读、gate_key oracle 四条、12 条 a 类 subdomain、expires=R39 过期判定、C5/C8 收敛 | ["C5", "C8"] | [] | "" | "" | 949b470ab6b414fe929ab2adad87a45f3618e91f | {"kind": "historical-s9-seats", "legacy_cell": "verified_by=[SOL, GPT-SOL-6, PRO] verdict=pass-with-notes verified_at=2026-11-25 notes=SOL 必修 illegal 子例已由二修席补入，三态配方验证；S7 三条 commit:null 为基线遗留", "notes": "SOL 必修 illegal 子例已由二修席补入，三态配方验证", "verdict": "pass-with-notes", "verified_at": "2026-11-25", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 迭代日志 it1–it4（R46f 机制） |
| legacy | 49 | landed | 49.3.8.0 | 49 | 3.8.0 | R5 语义迁移（账本归零）：15 处迁移（12 normpath_join→交换形态 + 3 relpath_sep_key→新键）、逐项删 structural、比较两侧统一口径、wtarget 无盘契约 | [] | [] | "" | "" | 20ef01cf29c6766ed54087d4b8dc51e6839e49a3 | {"kind": "historical-s9-seats", "legacy_cell": "verified_by=[SOL, GPT-SOL-6, PRO] verdict=pass verified_at=2026-11-26 notes=真 Windows SidecarCompatR48 10/10，双端键集合 11 项逐字相同；二修为测试层自适应（零产品代码）", "notes": "真 Windows SidecarCompatR48 10/10，双端键集合 11 项逐字相同", "verdict": "pass", "verified_at": "2026-11-26", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 迭代日志 it1–it3（R46f 机制） |
| legacy | 50 | landed | 50.3.8.0 | 50 | 3.8.0 | 真机闭环+治理单源：C6 Windows 五项复验、C10 dsh 双证（glob 修复）、C2 bootstrap.gate 化石块可恢复迁移、C3/C4/C7/C9 治理收敛 | ["C2", "C3", "C4", "C6", "C7", "C9", "C10"] | [] | "" | "" | b1a6e023d99050339b1633925b85c682f67eac55 | {"kind": "historical-s9-seats", "legacy_cell": "verified_by=[SOL, GPT-SOL-6, PRO] verdict=pass verified_at=2026-11-26 notes=Windows 原生五项+GBK 字节一致复跑，dsh 双证与 Windows 原生 dsh 端到端，三端对照一致，证据归档 ~/.cache/seat-logs/r50-50.3.8.0/", "notes": "Windows 原生五项+GBK 字节一致复跑，dsh 双证与 Windows 原生 dsh 端到端，三端对照一致，证据归档 ~/.cache/seat-logs/r50-50.3.8.0/", "verdict": "pass", "verified_at": "2026-11-26", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 迭代日志 it1–it4（R46f 机制） |
| legacy | 51 | landed | 51.3.8.0 | 51 | 3.8.0 | 闸门转 blocking（空白名单）：新增违规直接红且逐处定位、allowlist 空白名单、抬 baseline 不可解红 | [] | [] | "" | "" | ee02480977105735011fd7bcff84b0b39d7b2394 | {"kind": "historical-s9-seats", "legacy_cell": "verified_by=[SOL, GPT-SOL-6, PRO] verdict=pass-with-notes verified_at=2026-11-27 notes=v60/v61/v62/v63 四轮核验+Astra 完备性审查四必修闭环，Windows 原生复跑，守护链边界随裁决入账", "notes": "v60/v61/v62/v63 四轮核验+Astra 完备性审查四必修闭环，Windows 原生复跑，守护链边界随裁决入账", "verdict": "pass-with-notes", "verified_at": "2026-11-27", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 迭代日志 it1–it6（R46f 机制） |
| legacy | 53 | landed | 53.3.8.2 | 53 | 3.8.2 | R53 hotfix：Windows CI 六红归零——no-git 夹具 onexc、gitignore 恒 LF、原子写写侧预算、S5 双拼写、8.3 短名四修、hooks 九项断言对齐 | [] | [] | "" | "" | 0df25f3d4eb6f4a6e2af55d5d7e96d795ddd4fc2 | {"kind": "historical-s9-seats", "legacy_cell": "verified_by=[SOL, GPT-SOL-6, PRO] verdict=pass verified_at=2026-11-28 notes=取版=修补后取 flash；热修锚 dfeca8b、二修 0df25f3；Windows 3.12 同配置全量留 CI 验收", "notes": "取版=修补后取 flash", "verdict": "pass", "verified_at": "2026-11-28", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 迭代日志 it1–it4（R46f 机制） |
| legacy | 54 | landed | 1.3.8.2 | 1 | 3.8.2 | 按用户裁决 v4 一次切换 SEQUENCE、WORKLIST、dev 账本与迭代日志。S1–S13 读取结构化数据，R45 行级例外只在迁移封存中留证。新增 R54 dev 版本对应和 dev/main 边界。 | [] | [53] | 独立重建迁移封存与旧检查器完整影子报告；全父首次入账、整轮冻结和全历史落地整值校验；核验 R54=1.3.8.2、拒绝 54.3.8.2、main 路径泄漏判红，以及四视图可重生和整体回退。全量 tests/hooks/check_all 通过。 | 四文件在同一变更切换。通过截点重放、权威源与视图字节对账及同仓整体回退复验。 | c4763eca8159ed9ce96c9337518f2071e72fa0dd | {"kind": "seats", "notes": "复核席1号 SOL / 复核席2号 deepseek-flash（兼容键 GPT-SOL-6）/ 复核席3号 PRO：P0.4b 必修 0；测试夹具隔离修复，pre/post 685 通过；main 清理与 docs 残留为发布前置。", "verdict": "pass-with-notes", "verified_at": "2026-12-06", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 用户 2026-12-05 裁决 v4。R54=1.3.8.2（round=54、dev_seq=1）；切换同批从 TEMPLATE_FILES 摘除 CHANGELOG_DEV.md 和 .workspace/release_dev.json（R43 哈希锚口径改为 dev Git 证据）；保留旧 WORKLIST 附件供迁移与影子重放。 |
| legacy | 55 | landed | 1.3.8.3 | 1 | 3.8.3 | P7：dev 同步 3.8.3、版本校准与开发指南。 | ["P7"] | [54] | check_all、两种 WORKLIST 输入、dev 版本对账与完整测试通过。 | 选择性同步需要在保留 dev 历史的前提下重新生成发布元数据。 | 64fb9e634d9f79d27e0cc538bd38533fb4708030 | {"kind": "seats", "notes": "复核席1号 SOL pass / 复核席2号 deepseek-flash（兼容键 GPT-SOL-6）pass-with-notes / 复核席3号 PRO pass-with-notes：R55a2 必修 0；README_DEV 终态 archived、WORKLIST JSON/MD 成对纪律；无 epoch/release skill 删除。", "verdict": "pass-with-notes", "verified_at": "2026-12-07", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | R55a。epoch、release skill 边界和 main 3.8.4 迁至 R56。 |
| legacy | 56 | landed | 1.3.8.4 | 1 | 3.8.4 | P8：3.8.4 基线选择性同步、SEQUENCE/iterations/ledger/S1–S13 epoch 重构、epoch_start.py 与 dev-only/main 边界加固。 | ["P8"] | [55] | dev 选择性同步 3.8.4（不 merge main）；单文件 SEQUENCE + 可选 epoch 字段且不改写 R44–R55 既有对象；iterations 新 epoch 落 <epoch>/R<n>.json；epoch_start.py 只写 epoch 头；S1–S13、dev_version、release --dev、main_boundary 与全量 tests/hooks/check_all 全绿。 | 历史 R44–R55 落地对象与 CHANGELOG_DEV 字节受全父 S7/S8/S12/S13 冻结锚保护，须保持省略 epoch 时渲染与校验零破坏。 | 5d45eef3c849e41923e3ac3e53cccb728b14d844 | {"kind": "seats", "notes": "复核席1号 SOL (codex/gpt-6.2-sol high) pass-with-notes / 复核席2号 deepseek-flash (兼容键 GPT-SOL-6) pass-with-notes / 复核席3号 Gemini 4 Neon (兼容键 PRO) pass-with-notes：R56b2 必修 0；一轮四类必修反例（空 active_epoch 头、显式 legacy 透传、epoch 顺序与可写范围、epoch_start 首轮重号与 from-release 预检）及 S12 孤儿日志全数实跑闭合；非阻塞附注留后续与 Windows CI。", "verdict": "pass-with-notes", "verified_at": "2026-12-07", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | R56（P8）：R56a/R56b/R56c 分段实现，共用一个 1.3.8.4 账本；R56 发布后下一 epoch 从 R1@<policy> 起步。 |
| 3.8.5 | 1 | landed | 1.3.8.5 | 1 | 3.8.5 | C12：CI 双红修复（tag/CI 的 detached HEAD 不再加载 DEV_ONLY plan_*；dev epoch 首轮测试夹具改用 resolve_dev_round/iteration_relpath；发布锚留痕）。 | ["C12"] | ["R56@legacy"] | 旧 v3.8.4 tag 的 RealTree 必红（ModuleNotFoundError）→ 候选绿；dev dba9b87 的 DevReleaseTests 8 errors → 候选 8/8；全量 tests/hooks、check_all、release_anchor、双 epoch 与历史夹具 S4 全绿。 | 仅改 sequence_check 的 detached/分支判定与 test_release 夹具；生产 release 逻辑未动；风险集中在 tag/main 的 detached 检出与未来 epoch 复用。 | b92c2df1ae21eff596c73eb62c8a30e9157bca4c | {"kind": "seats", "notes": "三席 R3 pass-with-notes 必修 0：SOL/GPT-SOL-6/PRO 独立复核；原始 CI 双红（tag-gate detached HEAD 误加载 DEV_ONLY plan_*；dev epoch 3.8.5 首轮夹具 8 errors）与 R1/R2 全部必修逐条关闭；全量 692/191、check_all 17/17、release_anchor pass。", "verdict": "pass-with-notes", "verified_at": "2026-12-08", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | R1@3.8.5（dev 1.3.8.5）：落地 CI 双红修复候选 eb4c5dc；三席三轮复核（R1 2 必修 / R2 1 必修 / R3 全 pass）。 |
| 3.8.6 | 1 | landed | 1.3.8.6 | 1 | 3.8.6 | C11：把发布锚脚本从 `.github/scripts/release_anchor.py` 迁到 `scripts/release_anchor.py` 并纳入 `TEMPLATE_FILES`；`release.py --tag` 与 CI 改走分发路径。 | ["C11"] | ["R1@3.8.5"] | `TEMPLATE_FILES` 含 `scripts/release_anchor.py`；`.github/` 仍不进 `TEMPLATE_FILES`；发布锚 self-test、tag 身份、同步后 `release.py --tag` 路径均可用；check_all/tests 全绿。 | `TEMPLATE_FILES` 变更会改变分发面与注册表；需确认不误发 CI-only 文件，tag 身份与发布锚自检不能回退。 | fc11b0a133827217d2be8eb9d72190ce154f9f89 | {"kind": "seats", "notes": "三席 R1 复核 pass-with-notes 必修 0：SOL（gpt-6.2-sol）/ GPT-SOL-6（gpt-6.1-sol，Carbon 403 替代）/ PRO（deepseek-flash）；C11 分发边界、self-test、tag 身份、osnorm、全量 692/191 均通过；SIGSEGV 单次未复现（附注）。", "verdict": "pass-with-notes", "verified_at": "2026-12-08", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | R1@3.8.6（dev 1.3.8.6）：C11/O9 发布锚分发修复；本轮先落地，后续轮次继续 3.8.6 epoch 计划。 |
| 3.8.6 | 2 | landed | 2.3.8.6 | 2 | 3.8.6 | D4：把 23 处 advisory 输出（`ensure_ascii=False`）收敛到 `emit_stdout`；hook.py 已做，其余按审计清单后续。 | ["D4"] | [1] | 23 处清单逐项收敛或豁免留痕；输出编码与管道语义测试全绿；check_all/tests 通过。 | 输出编码在 Windows/管道场景可能变化；需保持 UTF-8 管道语义与现有测试。 | c6a60e6898380896943f5f3f473ad17ef52d1ea6 | {"kind": "seats", "notes": "R2/D4 三轮复核 0 必修：SOL（gpt-6.2-sol）/ GPT-SOL-6（gpt-6.1-sol）/ PRO（deepseek-flash）；M1 CHANGELOG 发布锚、M2 delegations 负结果 fallback、M3 测试夹具假绿均关闭；83 处/23 文件；GPT-SOL-6 附注既有 delegations mint→check→revoke→check 旧 active bug（dev 同缺陷，非 D4）。", "verdict": "pass-with-notes", "verified_at": "2026-12-09", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | R2@3.8.6（dev 2.3.8.6）：D4 advisory 输出收敛。 |
| 3.8.6 | 3 | landed | 3.3.8.6 | 3 | 3.8.6 | D6：回写 R35 台账状态（R39b 已修，台账仍标 open）。 | ["D6"] | [2] | 台账条目状态与 R39b 修复事实一致；WORKLIST/索引无漂移；check_all 通过。 | 只改台账/索引类文件，避免改动历史冻结锚。 | 23a62a387e4d4e5a6a6f41b9a03e25b725f568da | {"kind": "seats", "notes": "R3/D6 三席复核 0 必修：SOL（gpt-6.2-sol）/ GPT-SOL-6（gpt-6.1-sol）/ PRO（deepseek-flash）；R35-C1 台账 open→fixed（R39b 30e6e2b），append-only 保留原 open 子串；新增回归 pin 旧实现红/当前绿；695 tests/192 hooks、check_all 13/13、anchor pass。", "verdict": "pass-with-notes", "verified_at": "2026-12-09", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | R3@3.8.6（dev 3.3.8.6）：D6 台账状态回写。 |
| 3.8.6 | 4 | landed | 4.3.8.6 | 4 | 3.8.6 | D8：delegations `mint → check → revoke → check` 旧 active（既有缺陷）——修复 `find_valid` 倒序跳过 revoked 后接受更早 active，补 revoke 后 invalid 回归。 | ["D8"] | [3] | D8 修复：`mint→check→revoke→check` 在 revoke 后必须 invalid，不得接受更早 active；补回归；check_all/tests 通过。 | 改动 delegations 查找逻辑；保持 mint/check/revoke 语义与历史冻结锚。 | fa8ff3a367827a2ebc15e8b06f264955622daaf1 | {"kind": "seats", "notes": "R4/D8 三席 pass 必修 0：reviewer-1 临时替代 deepseek-v4-pro（原 gpt-6.2-sol 被 OpenAI 内容策略拦截，非 usage-limit；报告已声明，不是 gpt-6.2 结果）/ GPT-SOL-6（gpt-6.1-sol）/ PRO（deepseek-flash）；revoked id 整组跳过；d11 旧红/新绿；hooks 193、check_all 13/13、tests 695（1 skip）、anchor pass。", "verdict": "pass", "verified_at": "2026-12-09", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | R4@3.8.6（dev 4.3.8.6）：D8 delegations revoke 后旧 active 修复。 |
| 3.8.7 | 1 | landed | 1.3.8.7 | 1 | 3.8.7 | D7 前置：dsh 长会话 gate 存活证据修复。`apply` 只证明插件加载；新增 `alive` 存活事件，`gate_status` 以 `apply` + `alive` + 账本三证判定；修 R114/docs 与 `TEMPLATE_FILES` 注册表。 | ["D7"] | [] | `gate_status --require dsh` 在旧 apply + 新 alive + 新账本时 active；只有 alive 无 apply 时 inactive；旧插件无 alive 时保持 apply TTL 兼容；`tests.test_gate_status` 全绿；`node --check plugin.js`；R114/docs 措辞同步；`check_all --check` 13/13。 | 改 gate 证据口径；必须保留 apply 的「加载过」语义，不能用 alive 伪造加载；R114 与 docs 必须同批改。 | 8f0335c43a0a94ae173d1734ef061343bb7cf0b0 | {"kind": "seats", "notes": "R1 v3 三席：reviewer-1 pass-with-notes / reviewer-2 pass / reviewer-3 pass-with-notes，均 0 必修；v1 MF-1/MF-2、v2 并发多实例均已闭环；37 tests、5 dsh_wiring、check_all 13/13。", "verdict": "pass-with-notes", "verified_at": "2026-12-09", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | D7 前置；独立回退。若用户要求压缩，可并入 R2；独立轮便于定位 gate 证据回归。 |
| 3.8.7 | 2 | landed | 2.3.8.7 | 2 | 3.8.7 | D7.1 机械认证与机械入口（认证-only）：`workspace_preflight --check-initialized`（A 极性 0/3/1）、`--record-git`、`--require-initialized`；修 preflight 读取缺陷与 pyenv 非 git 激活；CC/Codex/Hermes init coach；dsh post-execute `additionalContexts` init coach（feature flag）；测试与真实树矩阵。R2a 核心认证、R2b coach/actions、R2c 精简冻结为内部阶段；**不包含 `--migrate-init`**，整条迁移 CLI/事务移 R4/R5。 | ["D7"] | [1] | 1A 三态与 JSON state 路由；13 类 fail-closed；主工作区 S7 grandfather=true；旧 mcp S8 uninitialized + 缺本机绑定诊断/待 R4 迁移动作，不执行 `--migrate-init apply`；沙箱 S5 test-copy；CC/Codex/Hermes context 注入；dsh post-execute additionalContexts（旗标关闭时 no-op）；`tests.test_init_certification` + `tests.test_workspace_preflight` + `tests.test_pyenv_init` 全绿；`check_all --check` 13/13；R2c 冻结候选后三席各一份报告。 | 认证假阳性/假阴性；hook 注入跨 harness 差异；dsh 无 pre-prompt 注入；S8 动作/文档不得残留可执行迁移入口；R2 不做迁移写盘。feature flag 默认关闭避免调用未实现参数。 | ffe5a0d304b7cca513c56830a00ea2e251abb449 | {"kind": "seats", "notes": "reviewer-1 pass/0（临时 Claude Opus 5.5，固定 gpt 额度保护）；reviewer-2 pass/0（临时 DeepSeek-V4-Pro，固定 agy 不可用）；reviewer-3 pass-with-notes/0（deepseek-flash）；AGGREGATION-R2C pass/0；seats.json 未改。", "verdict": "pass-with-notes", "verified_at": "2026-12-12", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | D7.1：认证先行，不碰政策正文；R2a/R2b/R2c 为内部工作阶段，最终 R2c 一次三席签核。2026-12-12 用户裁决：R2 只留认证；`--migrate-init` 整条移交 R4/R5，S8 动作不指向可执行 apply。 |
| 3.8.7 | 3 | landed | 3.3.8.7 | 3 | 3.8.7 | D7.2 政策精简与单一事实源：落盘 §0/§0.1/§0.2/§0.3/§16 合并稿（保留 R1..R136 与行尾 marker，净减约 31% 字节）；`clauses.meta.json` 增 `certified_by`/`sunk_to`；`clause_lint` E14；`workspace-init`/`git-init`/`legacy-workspace-upgrade` 口径对齐；清 4 处 `§0.4`；§0 写 hook 注入 + 手动 fallback。；R3 把 coach initialized 固定为 B（0 注入）：initialized 不投递，只投 uninitialized/error；政策/文档写死“initialized 不短路 §15、coach 只提示不代替 gate”。；迁移过渡政策：`.local` 本机权威、R4 前保留旧 `bootstrap.python`/gate、模板同步与默认启动禁止自动迁移/删除、未迁实例保留 legacy 识别与受控升级路径、显式 apply、`initialized` 与 §15 独立。 | ["D7"] | [2] | `mark_rules check` + `clause_lint` 0/0/136；`verify_rules`/`policy_facts`/`skill_audit --strict` 全绿；`workspace-init`/`git-init`/`legacy-workspace-upgrade` 对齐 `--check-initialized`/`--record-git`，不引用已移除的 `--migrate-init`；迁移入口由 R4/R5 提供；`§0.4` 现行文档归零、历史 CHANGELOG 保留；`check_all --full`；条款数 136 不变。；coach initialized 固定 B：initialized 0 输出；只 uninitialized/error 投递；tests 覆盖 initialized 无注入且 gate_status 仍独立缺证据。；迁移过渡条款随 R3 同批验收：marker/136 条不变，`clause_lint`/`verify_rules`/`policy_facts`/`skill_audit --strict` 全绿；默认路由遇旧 MCP 不调用缺失的迁移命令。 | 授权句下沉丢失；marker/节号破坏；政策/skill/脚本漂移；hook 文案与 dsh 现实不一致（dsh 只能 post-execute）。；误投 initialized 提醒造成“初始化=gate 已接线”的错觉。；政策过渡条款与 R2 认证、R4/R5 迁移边界漂移。 | c47b2b818bc87227d90f0643dcfe94870f302fd0 | {"kind": "seats", "notes": "reviewer-1 pass/0（临时 Claude Opus 5.5，固定 gpt 额度保护）；reviewer-2 pass/0（临时 DeepSeek-V4-Pro，固定 agy 不可用）；reviewer-3 pass-with-notes/0（deepseek-flash）；AGGREGATION-R3 pass/0；M1 历史 CHANGELOG 回退、M2 R18/§0.4 落点修正；seats.json 未改。", "verdict": "pass-with-notes", "verified_at": "2026-12-12", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | D7.2：政策与 skill 同批；先有 R2 的认证命令再改正文。 2026-12-10 用户澄清 initialized 本意为 0 注入；R2 v2 与 R3 均按 B，A 不作目标。 2026-12-12 用户裁决：R3 增加迁移过渡政策一节；只写政策/口径，不写事务实现。 |
| 3.8.7 | 4 | landed | 4.3.8.7 | 4 | 3.8.7 | D7.3a 统一 Python 记录·迁移引擎：以 fixer-1 v4.2 迁移差异为基线，提供默认 dry-run、显式 apply、manifest schema 2、sha256/前像/回滚；修 B42-1..4 + M5-a/b/c + reviewer-2 B2-a/B2-b；覆盖 ctx 归属、用户文件保留、前像哈希、gate 前像/scope、bind 与 manifest 发布点、SIGINT。只跑隔离夹具/临时克隆，**不写主工作区、样本或真实实例**；不新增通用 `toolchain_migrate.py`/`.workspace/toolchains.json`。 | ["D7"] | [3] | R4 v2 迁移引擎：9 项事务必修逐条闭环（ctx 所有权/用户文件、前像哈希、gate 前像、bind 发布、manifest 提交点、gate scope、S7 二次探测、4A rollback、恢复材料）；13 项迁移测试 + 828 tests；check_all 13/13 + 15/15；clause_lint 0/0/136；verify clean；TEMPLATE_FILES 111 / architecture 111 / rule-clauses 110+自身；真实两树只读零写盘；R4 不实迁；三席报告 + 汇总；R4 引擎签核是 R5 前置。 | 事务/原子性/取消边界仍是最高风险；R4 禁止真实写盘；gate 前像、ctx 归属、manifest 提交点必须由夹具证明；引擎变更会使 R5 证据失效，须重审。 | bbaa8f3a511a2cefc9c6b0305e83c29b11e949cc | {"kind": "seats", "notes": "reviewer-1 pass/0（临时 Claude Opus 5.5，固定 gpt 额度保护；MUT-A/B/C 证明负面夹具真红）；reviewer-2 pass/0（临时 DeepSeek-V4-Pro，固定 agy 不可用）；reviewer-3 pass-with-notes/0（deepseek-flash）；AGGREGATION-R4 pass/0；M1 登记三处一致；seats.json 未改。", "verdict": "pass-with-notes", "verified_at": "2026-12-12", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | D7.3a：2026-12-12 用户裁决 B-OPS-GATE；R4 只交付已签迁移引擎，不实迁。R5 使用 R4 已签引擎执行样本/主工作区迁移；若 R5 前引擎变更，三席全部重签。 |
| 3.8.7 | 5 | landed | 5.3.8.7 | 5 | 3.8.7 | D7.3b 统一 Python 记录·实迁与收尾：对授权样本和主工作区执行 `--migrate-init --apply`，`.local/runtime.json` 为唯一机器事实源，删 `bootstrap.python`；manifest/sha256/rollback 与迁移后认证；`template-update`/`legacy-workspace-upgrade`/`workspace-init` 迁移入口；`TOOLS.md`、CHANGELOG/UPGRADE。R4 已签引擎不重写；R5 只做实迁、入口和登记。 | ["D7"] | [4] | R5a：授权样本 dry-run → apply → 认证 → rollback → 原态校验/重试；样本通过后用户单独放行主工作区 apply；主工作区迁移后 `initialized=true`、`grandfathered=[]`、`.local` BOUND、模式保持、`bootstrap.python` 不存在，manifest/前像/回滚材料与 gate 独立检查齐全；R5b：`template-update`/`legacy-workspace-upgrade`/`workspace-init` legacy 识别与显式 apply/rollback 入口，`template_sync` 不自动迁移；`TOOLS.md`/CHANGELOG/UPGRADE；R4 引擎指纹绑定；`check_all --full`、tests、`sequence_check`；三席 R5a 实迁核证 + R5b 最终候选报告；用户放行 3.9.0。 | 迁移写盘/数据丢失；样本必须先于主工作区；R5b 若改变执行链/参数/目标/权限/rollback 指引，须新候选三席重签并补跑样本，必要时重做实迁核证；引擎变化使 R4 证据失效；跨机 `.local` 不共享；`template_sync` 严禁自动迁移。 | a940099968d63a5686925e08bb2cc06a4c426428 | {"kind": "seats", "notes": "reviewer-1 pass/0（临时 Claude Opus 5.5，thinking=medium；固定 gpt 因 Codex read_file 未用）；reviewer-2 pass/0（临时 DeepSeek-V4-Pro，thinking=high；固定 agy credits 不足）；reviewer-3 pass-with-notes/0（flash max）；用户明确不重跑，接受当前 thinking；R5b product a940099；R5a samples 4/4 + main apply 20261212T171619Z；AGGREGATION-R5 pass/HOLD 后用户指令 commit。", "verdict": "pass-with-notes", "verified_at": "2026-12-12", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | D7.3b：2026-12-12 用户裁决 B-OPS-GATE；R5a/R5b 为同一 R5 内部验收门，不新增 R6。R5 使用 R4 已签引擎；实迁前用户分别放行样本/主工作区；失败按 manifest 回退，补偿失败保留材料。 |
| 3.8.7 | 6 | landed | 6.3.8.7 | 6 | 3.8.7 | R6a 客户端守门通用适配：标准 hook 事件 + 声明式 client profile + 通用解包器（shell_wrap/content_blocks/json_text/codex_exec）；内置 cc/codex/dsh/hermes；第三方 profile 走 .workspace/gate.clients/（不进 TEMPLATE_FILES）；Codex 0.177 exec/exec_command 的输入与响应包络归一化；保留内容锚定与 fail-closed。R6b profile 自更新 skill：模板层 gate-profile，诊断/写 workspace profile/跑夹具，禁止改 Template 核心代码；越界时出任务包。不改 3.9.0 政策范围。 R6c Skills 登记权威拆分：三层 REGISTER（user-facing / 模板内部 / 工作区辅助）+ 每目录 REGISTRY.lock.json + 模板层 skill-registry gate（register/get/validate）+ 一次性 override；grill-me 迁到 skills/grill-me/；40 个外部 skill 建 lock。 | ["D10", "D11"] | [5] | R6a：`hook.py` 核心只处理标准 hook 事件；新增 `clients/*.json` 声明式 profile（cc/codex/dsh/hermes 内置，随 TEMPLATE_FILES 哈希锁定）；Codex 0.177 `exec`/`exec_command` 的 tool_input（`cmd`/`workdir`/嵌套 `tools.exec_command`）与 tool_response（content blocks + JSON `output`/`exit_code`）可被归一化；读证据仍绑当前修订与 1..total 覆盖，截断/空正文/指纹不符照旧拒绝；拒绝文案按 profile 给出客户端可用的读取命令。R6b：新增模板层 skill `.workspace/skills/gate-profile/`（8 维契约、APPROVAL、REGISTRY/TOOLS/bootstrap 登记），可在 `gate_status` 失败/写被拦但已读/响应形态未识别时诊断并生成/修改 `.workspace/gate.clients/<id>.json`，跑离线夹具与 gate_status；不得改 Template 核心代码，需要新解包器时停止并产出任务包。验收：native Codex 0.177 + Paseo Codex + cc + dsh 全矩阵；Paseo 只作 Codex 传输层，不单列 profile；R2/R3/R4/R5 零回退；`check_all --full`、tests、sequence_check、TEMPLATE_FILES/docs/rule-clauses 一致；三席复核 + 汇总席；用户放行 3.9.0。 R6c：三份 REGISTER/LOCK 与磁盘一致；未登记嵌套 SKILL.md 红；根 REGISTRY 只含 user-facing；grill-me 迁到 user-facing 根；lock 缺失/越层/manifest 漂移/TOOLS 对账全查；用户 override 单次有效；R6c-1..4 分段验收；skill_audit --strict / check_all --full 全绿；三席 + 汇总。 | profile 机制过度抽象；payload 脱敏不彻底；自更新 skill 越权改核心；Paseo 传输差异被误写成 Template 代码；R6 拖住 3.9.0；TEMPLATE_FILES/哈希/登记三处漂移。 登记重构影响所有 skill 的发现/路由；迁移期锁缺失可能使大量 skill invalid；override 令牌滥用；grill-me 子模块迁移破坏路径。 | 43fcf1f0919e921b8114b94535b7c622647a0dbe | {"kind": "seats", "notes": "R6a/R6b 三席通过；R6c 按用户席位调整取消 reviewer-2(PRO)，由 reviewer-1(SOL)+reviewer-3(flash) 两席 repair6 pass-with-notes/0（MUST_FIX=0）；用户 2026-12-16 放行 R6。", "verdict": "pass-with-notes", "verified_at": "2026-12-16", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 2026-12-12 用户裁决：R6 插在 R5 之后（3.8.x 终结前最后一轮）；R6a/R6b 为同一 R6 内部验收门，不新增版本号；SEQUENCE 由产品仓应用后跑 sequence_check。WORKLIST D10。 2026-12-13 用户追加 R6c（D11）：REGISTER+LOCK+skill-registry gate；四段 R6c-1..4；grill-me 归 user-facing。 |
| 3.9.2 | 1 | landed | 1.3.9.2 | 1 | 3.9.2 | D9 P1（R1@3.9.2）只读工具链契约与认证：两级工具链模型（模板级全部可选；工作区 required/optional+fallback；受信 Adapter/probe/能力绑定；覆盖不得放宽模板约束；保留标识拒绝）；vendor v1/v2 合同（v2 checks.toolchain/capabilities/无协议 python_runtime；v1 无损投影与 E_CONTRACT_UPGRADE_REQUIRED）；共享只读激活资格判据；manual 非权威只读告警/有界读取；docs/AGENT_RULES/clause_lint/E14/policy_facts/skill 漂移清理。P1 只读；不写真实实例、不迁移、不激活、不实现人工记录写入协议/coach/四 harness E2E/C1-C2。 | ["D9"] | [] | D9 P1-CONTRACT 与 USER-DECISIONS（含 2026-12-17 NB2 口径 A）逐项满足；MF-01…MF-07 全部清零；两席 reviewer-1/reviewer-3 对最终 repair2 候选独立重签 pass-with-notes、must-fix 0（reviewer-2 已取消不补席）；tests.test_toolchain 39 tests、16 模块定向 434 tests（skip 1）、命名分支 check_all --full 15/15（1085 tests + 193 hooks）、check_all --check 13/13 与静态门禁通过；候选树/补丁/证据指纹一致；旧 MF/N 无回归；NB1–NB4 与 reviewer-1 备注收口，N-6/N-7 延后 P2，unknown 如实保留。 | 两级工具链语义/旧 v1 消费者兼容边界复杂；受信 Adapter/能力绑定与覆盖约束易被绕过；manual 记录/秘密回显/缺模块 ImportError 等安全失败路径；契约文字与路径保真口径冲突（NB2 已由用户确认修订）；Windows/macOS/真实 MCP/真实无宿主环境/迁移回滚本轮未验证；历史平台/消费者库存未知。 | 2384a1191470bfcd8c920c7bc4b2add990d34b95 | {"kind": "seats", "notes": "reviewer-1(SOL) 与 reviewer-3(dsh/flash) 对 repair2 候选独立重签 pass-with-notes，must-fix 0；reviewer-2(PRO) 已按用户取消不补席，未参与本轮。两席报告：REVIEW-R1-repair2-reviewer-1.md / REVIEW-R1-repair2-reviewer-3.md；汇总：AGGREGATION-R1-P1-repair2.md；用户 2026-12-17 放行并授权 commit/dev 入账/push。", "verdict": "pass-with-notes", "verified_at": "2026-12-17", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 2026-12-16 用户确认 D9 设计裁决与 P1 只读范围；P1 经 base→repair1→repair2 三轮候选，最终候选 commit 2384a1191470bfcd8c920c7bc4b2add990d34b95 / tree 8b2ef91cf8f1dc9ca53a3041494f0c67bcf1af60 / patch SHA 0217e1f0bdf3e4bf7cac06617aa3f72a29cda3c87638d08ab03db83217e24183；2026-12-17 两席 pass-with-notes/0 与 AGGREGATION-R1-P1-repair2，用户最终放行 P1 并授权本地 commit + dev 入账 + push；NB2 口径 A、NB4 已文档边界接受、N-6/N-7 延后 P2。 |
| 3.9.2 | 2 | landed | 2.3.9.2 | 2 | 3.9.2 | D9 重构 v2 第一阶段，P1 之上独立检查器、新版共享声明与首次启用、本机绑定及复检、preflight 和 Coach 四端模拟接入、跨设备接续。 | ["D9"] | [1] | 按 TemplateDev vision-261222/D9-STAGE1-CONTRACT.md A–F 验收。旧协议回归、只读和单次取证、误删保护、确认落盘、跨设备、四端模拟及完整门禁。汇总席选版，复核席 1、2、3 独立核验同一候选，变更后三席全部重签，汇总及用户放行。 | 旧声明语义漂移、清单误删、本机绑定串用、写入与认证混淆、提示误导或重复。 | 8bd62e2b9707a1e3ff11b82318faacbd6cf38fbd | {"kind": "seats", "notes": "D9 repair4 同树定向复核，P1 只读分组已修复。1 号 pass、2 号 pass、3 号 pass-with-notes，必修 0。2 号提交前签，1、3 号按用户批准范围在提交后补签。各席 22 项全过，沿用同树全量与未改逻辑的既有验证。四端限离线模拟。保留分发、半同步与 3 号观察脚本及绑定摘要留存限制。详见 TemplateDev 的 d9-r2-close-261224/AGGREGATION.md。", "verdict": "pass-with-notes", "verified_at": "2026-12-24", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]} | 2026-12-20 用户确认冻结 P2-DESIGN v0.3 并落 P2-CONTRACT/TASK-P2a/P2b 与 SEQUENCE R2/R3 planned；P2a 强监管两修复席独立候选→汇总席 REVIEW-PLAN→两席复核→AGGREGATION→用户放行；基线产品 dev 3589efb；未放行不 commit/入账/push；D9 仍 planned。 2026-12-21 用户要求撤回历轮模板同步回滚专项修复，移至 R4 / D15。R2 仍保留初版 D9 共享写锁、工具链事务及独立回滚。按 TemplateDev 的 d9-design-261216/P2a-REPAIR4-SCOPE.md 重新冻结并复核，向两席提供 D15 设计征求意见。原票保留，不预判结果。 2026-12-22 用户批准 Q1–Q15，协调器据此重排 R2/R3，替代原 P2 整包实施顺序，保留旧材料及 R4/D15 依赖。 2026-12-22 用户恢复三席复核，协调器更新本轮验收。历史双席票据不变。 2026-12-24 用户先授权原 2 号通过后提交功能，随后批准 1、3 号对同一 repair4 定向补签。三席齐签后，汇总审计确认无必修，用户核准以 pass-with-notes 入账 2.3.9.2。D9 后续范围留 R3。 |

## 2. 计划（planned）

### R3@3.9.2 · `3.3.9.2`

- **epoch** `"3.9.2"`

- **round** `3`

- **status** `"planned"`

- **version** `"3.3.9.2"`

- **dev_seq** `3`

- **policy_version** `"3.9.2"`

**scope**

D9 后续写入与配置。整合原 P2a 剩余的显式迁移、事务恢复和高级管理，以及 P2b 剩余的 Coach 配置优先级。复用 R2 检查器与四端提示。

- **worklist_refs** `["D9"]`

- **depends_on** `[2]`

**criteria**

以 R2 放行版本为基线，另行冻结写入与配置合同。验证并发、后写冲突、恢复、原始输入边界和 opt-in 配置矩阵，保持 D15/D16 独立。真实四端验收与默认开启另议。

**risk**

旧状态迁移、并发和恢复、关闭注入时额外开销、真实会话未测。

- **commit** `null`

- **review** `null`

**note**

P2b 基线为 P2a 放行入账后的 dev 提交（不是固定 3589efb）；P2b 开启前需 P2a 已放行/入账；P3 轮次/版本另行裁决；强监管流程同 P2a；未放行不 commit/入账/push；D9 仍 planned。 2026-12-22 用户批准 Q1–Q15，协调器据此重排 R2/R3，替代原 P2 整包实施顺序，保留旧材料及 R4/D15 依赖。

### R4@3.9.2 · `4.3.9.2`

- **epoch** `"3.9.2"`

- **round** `4`

- **status** `"planned"`

- **version** `"4.3.9.2"`

- **dev_seq** `4`

- **policy_version** `"3.9.2"`

**scope**

D15 模板同步与回滚中的用户数据保护。归属不明、用户已改或用途改变默认停下逐项确认。覆盖旧备份和摘要、同步与恢复互斥、损坏备份、清理类型预检、多项补偿、真实写入记录、核心冲突整批拒绝、首页与自定义规则、登记及生成物。共享字段撤销另立 D16。

- **worklist_refs** `["D15"]`

- **depends_on** `[3]`

**criteria**

TemplateDev 的 d15-rollback-261221/D15-DESIGN.md 中 T01–T11 逐项验收。缺证或冲突不覆盖，目录与混合清单首写前拒绝，逐项回读验证，不完整恢复不得报成功。保留用户后写和 D9 独立事务边界。专项、D9 回归、静态与全量门禁通过。复核席 1、3 对同一候选全量重签，必修清零，汇总后用户放行。

**risk**

旧备份无法证明实写，锁外后写、同名重建、多文件局部失败、刷新器越界、版本与条款不一致。缺证保留，停止自动覆盖。

- **commit** `null`

- **review** `null`

**note**

2026-12-21 用户要求将 D9 P2a 初版至 repair3 的模板回滚问题汇入独立新轮次，协调器追加排期。依赖 R3，取其放行入账后的 dev 为基线。R4 与 R2 的 repair4 相互独立，不沿用历史票。D16 独立验证，未占轮号。

## 4. 机械校验判据

| 判据 | 摘要 | 适用域 |
|---|---|---|
| S1 | 轮序 | 全计划 |
| S2 | 版本两制 | 带版本轮次 |
| S3 | 落地与账本双向对账 | 落地轮次 |
| S4 | 前置依赖 | 全计划 |
| S5 | WORKLIST 引用 | 显式引用 |
| S6 | 历史数量下界 | 落地轮次 |
| S7 | 全父首次入账 | dev 账本 |
| S8 | 全父账本前缀、轮序与版本唯一 | dev 账本 |
| S9 | 三席确认 | 落地轮次 |
| S10 | 分支归属 | 模板仓 |
| S11 | 远端祖先锚 | 当前分支 |
| S12 | 整轮迭代冻结 | 迭代日志 |
| S13 | 全历史落地整值冻结 | 落地轮次 |

### 4.1 历史锚

本地 Git 全父历史校验落地与入账。S13 对整个 landed 对象作整值冻结。
S3 和 S6 核验计划与账本成对删除，S4 核验依赖倒置，S1 报告计划文件缺失。
完整重写本地可达历史会改变 Git 锚。远端锚可用时校验祖先关系。
守门钩子的信任边界见 `AGENT_RULES.md §12 R100`。
从截点 Git 对象独立重建迁移凭证。S9 读取计划内评审记录。
