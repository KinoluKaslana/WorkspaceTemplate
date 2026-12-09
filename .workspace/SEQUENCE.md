# SEQUENCE — 交付顺序与版本号

生成视图，权威源为 `.workspace/SEQUENCE.json`。迁移前原件位于截点 Git blob。

schema_version: 1
active_epoch: 3.8.6
epochs: 2

## 0. 文件归属

**边界**：`README_DEV.md`、`CHANGELOG_DEV.md` 与 `.workspace/release_dev.json` 均不在 `TEMPLATE_FILES` 清单内，只存在于 dev 分支。

`SEQUENCE.md`、`.workspace/SEQUENCE.json` 与 `.workspace/iterations/` 不在 `TEMPLATE_FILES`。

### 0.1 Epoch 记录

| epoch | started_at | from_release | note |
|---|---|---|---|
| 3.8.5 | 2026-12-07 | 3.8.5 | 承接 v3.8.5 正式发布，开启首个命名 epoch（R1@3.8.5 起步） |
| 3.8.6 | 2026-12-08 | 3.8.6 | 承接 v3.8.6 正式发布，开启命名 epoch（R1@3.8.6 起步） |

## 1. 已落地（landed）

rounds: 17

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

## 2. 计划（planned）

### R4@3.8.6 · `4.3.8.6`

- **epoch** `"3.8.6"`

- **round** `4`

- **status** `"planned"`

- **version** `"4.3.8.6"`

- **dev_seq** `4`

- **policy_version** `"3.8.6"`

**scope**

D8：delegations `mint → check → revoke → check` 旧 active（既有缺陷）——修复 `find_valid` 倒序跳过 revoked 后接受更早 active，补 revoke 后 invalid 回归。

- **worklist_refs** `["D8"]`

- **depends_on** `[3]`

**criteria**

D8 修复：`mint→check→revoke→check` 在 revoke 后必须 invalid，不得接受更早 active；补回归；check_all/tests 通过。

**risk**

改动 delegations 查找逻辑；保持 mint/check/revoke 语义与历史冻结锚。

- **commit** `null`

- **review** `{"kind": "seats", "notes": "R4/D8 三席 pass 必修 0：reviewer-1 临时替代 deepseek-v4-pro（原 gpt-6.2-sol 被 OpenAI 内容策略拦截，非 usage-limit；报告已声明，不是 gpt-6.2 结果）/ GPT-SOL-6（gpt-6.1-sol）/ PRO（deepseek-flash）；revoked id 整组跳过；d11 旧红/新绿；hooks 193、check_all 13/13、tests 695（1 skip）、anchor pass。", "verdict": "pass", "verified_at": "2026-12-09", "verified_by": ["SOL", "GPT-SOL-6", "PRO"]}`

**note**

R4@3.8.6（dev 4.3.8.6）：D8 delegations revoke 后旧 active 修复。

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
