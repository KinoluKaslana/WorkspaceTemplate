# 架构：政策 · 守门 · 流程 · 工具

> 实现说明，不构成政策。判定口径以 [`AGENT_RULES.md`](../AGENT_RULES.md) 为准。
<!-- gen:policy-facts:begin -->
<!-- doc-fact:arch-policy-version -->
<!-- doc-fact:arch-plugin-version -->
<!-- doc-fact:arch-template-files -->
<!-- doc-fact:arch-skills -->
<!-- doc-fact:arch-scripts -->
> 当前对应：政策 **3.9.2** · 插件 **1.9.0** · `TEMPLATE_FILES` **137** 项 · skills **12** 个 · scripts **37** 个 · 条款 **R1..R136**。
<!-- gen:policy-facts:end -->

## 1. 四层模型

```
┌──────────────────────────────────────────────────────────────┐
│ ① 政策层  AGENT_RULES.md（+ *.custom.md）                     │
│    唯一权威；条款 ID R1..R136；模板层锁定只读                  │
└───────────────┬──────────────────────────────────────────────┘
                │ 读（主 Agent 每任务完整读并常驻）
┌───────────────▼──────────────────────────────────────────────┐
│ ② 守门层  .hermes/plugins/workspace-gate（Hermes）            │
│           .workspace/hooks/ + .codex/hooks.json + .claude/…   │
│    机械判据：写工作区前是否有「当前修订的完整读证据」           │
└───────────────┬──────────────────────────────────────────────┘
                │ 兜底（不是替代）
┌───────────────▼──────────────────────────────────────────────┐
│ ③ 流程层  .workspace/skills/（个数以 `scripts/skill_audit.py --strict` 为准）                          │
│    8 维契约：触发/前置/契约/边界/执行/失败回滚/验收/维护       │
└───────────────┬──────────────────────────────────────────────┘
                │ 调用
┌───────────────▼──────────────────────────────────────────────┐
│ ④ 工具层  scripts/*.py（个数见上方生成块）                   │
│    确定性、可复跑、带退出码；不读政策、只认参数与文件事实      │
└──────────────────────────────────────────────────────────────┘
```

**为什么这样分**：政策会演进、守门会失效、流程会写错、工具会有 bug。四层分开后，每层都能被独立验证：
`verify_rules` 验①、`selfcheck` 验②、`skill_audit` 验③、各脚本自带 `--json` + 退出码验④。

## 2. 一次「写文件」的完整路径

```
Agent 决定写 X
  ├─ Hermes：插件 pre_tool_call
  │    ├─ 解析 X 所属工作区（相对路径按 task cwd 锚点；解析不出一律拦）
  │    ├─ 取当前会话账本：是否覆盖 AGENT_RULES.md 当前修订的 1..total？
  │    │    ├─ 是 → 放行，记 intent{target, base_sha}
  │    │    └─ 否 → 子作用域？→ 查有效委托（目标精确命中 + 父证据有效）
  │    │              ├─ 命中 → 放行（记 delegation-allow）
  │    │              └─ 未命中 → block（[workspace-gate:no-read]）
  │    └─ 写后：post_tool_call → commits → commits.jsonl（无 intent 记 unobserved）
  └─ Codex / CC：PreToolUse hook
       ├─ Codex：apply_patch / Bash 静态可判写 → 同样判据
       └─ CC：Write/Edit 受管；Bash 不订阅（只能 Stop/SessionEnd 转录回放事后归因）
```

## 3. 读证据模型（贯穿全系统）

| 概念 | 定义 | 存放 |
|---|---|---|
| 覆盖 | 行区间集合，必须 `1..total` 连续无洞 | `coverage[]` |
| 指纹 | 读时磁盘内容 `c<bytes>:<sha256>` | `fingerprint` / `coverage_rev` |
| 完整 | 覆盖完整 **且** 指纹 == 判定时刻磁盘指纹 | 派生判定 |
| 委托 | 父为子签发的「可写目标集合 + 父证据引用 + TTL + gate 指纹」（由 `scripts/delegations.py mint` 签发） | `delegations.jsonl` |
| 三值记账 | `gate-intent` → `gate-commit` → 缺失一侧记 `unobserved-write` | `commits.jsonl` / `audit-*.jsonl` |

**关键性质**：改一次政策 → 指纹变 → 所有旧证据作废 → 必须重读。这是「读完再写」的机械保证，也是为什么「一次性读证明」不被接受。

## 4. 失败姿态（必须分两层说）

| 层 | 行为 |
|---|---|
| 钩子内部异常 | 写前钩子 fail-closed（拒）；观察型钩子（读后/收尾）fail-open（放，但记审计） |
| 客户端不送达钩子 | **fail-open**：守门不生效，只能用 `unobserved` 事后暴露 → 所以整体口径是 **advisory**，不是安全边界 |
| 同 uid 篡改 | 无防护：账本由同一用户在磁盘上，能改就能骗；防篡改属沙箱/权限层 |

**唯一实现的装载（hooks ↔ osnorm）**：`.workspace/hooks/*.py` 不裸 import `scripts/osnorm.py`
（`python -I` 会把脚本目录移出 `sys.path`），一律经 `.workspace/hooks/osnorm_loader.py`：
候选 ① hook 自身配套树 → ② 请求期 `ws_root` → ③ fail-closed；进程内**只解析一次**并钉住
指纹（路径 + size + mtime_ns + sha256），文件变化即拒绝（不换版本继续跑）；`OSNORM_API`
在 `exec_module` 之后、任何 API 调用之前校验；① 存在但不可用一律拒绝，**不回退 ②**。
装载不到时写前钩子按 §4 的 fail-closed 输出合法 deny 包络，生命周期钩子只 advisory。

### 初始化认证与接线

`toolchain.py` 负责工具事实，`workspace_preflight.py` 组合工作区状态。
`certification_contract.py` 检查回执的字段关系，不读取工作区或运行工具。
同步和四端共用的 Init Coach 按各自的兼容范围消费回执，写入器只复检进程内摘要。
若无法取得可信结果，工作区显式复查，Coach 不投递冲突待办。文件是否已写入与认证是否通过分开报告。

客户端适配层负责识别事件来源、解包和投递。初始化认证不会替代接线核验、读证据或操作授权。
详见[待办契约](next-actions.md)和[工具说明](tools.md)。

## 5. 跨设备模型

工作区在多台机器各自克隆，**三样东西必须分开**：

| 类别 | 例子 | 规则 |
|---|---|---|
| 设备本地 | 根路径、venv 目录、模板克隆路径、HERMES_HOME、运行时模式（`.local/v1/<context_id>/runtime.json`） | 按主机分列登记（`TOOLS.md` §1）；**不互相改写** |
| 仓库共享 | `notes/`、`skills/`、`scripts/`、`docs/` | 走 git；冲突由用户裁决 |
| 派生/易变 | `docs/.index.json`、`notes/INDEX.md`、`.hook-state/<scope>/` | 拉取后重建；`.hook-state/` 必须被 gitignore |

`workspace_preflight.py` 把这三类差异摊开（项数以 `workspace_preflight.py --json` 的 `items` 为准），`workspace-repo-sync` skill 负责按用户裁决执行。

## 6. 模板演进与实例的关系

```
模板仓库（正主）            工作区实例
  AGENT_RULES.md   ──整文件替换──►  AGENT_RULES.md（锁定）
  scripts/…        ──整文件替换──►  scripts/…（锁定，清单见 `TEMPLATE_FILES`）
  *.custom.md      ──── 永不触碰 ──► 本地规则（custom 优先）
  WORKSPACE/TOOLS  ──── 永不触碰 ──► 业务与环境事实
```

- 同步入口：`scripts/template_sync.py --ref <分支|标签|提交> [--apply] [--prune]`；
- 同步**不改** `bootstrap` 的既有 `python`/`gate` 旧节（`python_mode_preserved` / `gate_preserved` 是硬条件）；运行时模式与 gate 结论都在**本机状态**，天然不在同步范围内；
- **`.github/` 不下发**：CI 工作流属模板仓自己的基础设施，不进 `TEMPLATE_FILES`、不随 `template_sync`
  同步到实例（`tests/test_docs_consistency.py` 的 D9 断言此边界）。发布锚脚本因被 `release.py --tag`
  使用，已放在 `scripts/release_anchor.py` 并纳入 `TEMPLATE_FILES` 随模板分发；CI 也改用该分发路径。
- 清单唯一事实源：`scripts/verify_rules.py` 的 `TEMPLATE_FILES`（**不在此处写死项数**；新增/删除模板层文件时以脚本输出为准；若误写固定项数，`docs/policy-language.md` §7 的 G4 会通过 `arch-template-files` 与磁盘清单实测值对账并报错）。

## 7. 扩展点

| 想加 | 改哪里 | 不要改 |
|---|---|---|
| 新 harness | `docs/hooks-catalog.md` §3 七步 + `.codex/hooks.json` 或 `.claude/settings.json` | 不要复制政策正文 |
| 新 skill | 按 `.workspace/skills/_TEMPLATE.md` 落盘 + `skill_audit --sync-registry` | 不要在 skill 里写义务句 |
| 新工具 | `scripts/` + `TOOLS.md` 登记 + `TEMPLATE_FILES`（若是模板层） | 不要绕过 `--json`/退出码约定 |
| 新政策 | 改 `AGENT_RULES.md`（R 号只增）+ `CHANGELOG.md` + 重建注册表 | 不要在 docs 里定义务 |


### 计划数据与发布边界

模板 dev 仓保存 `.workspace/SEQUENCE.json`、`.workspace/release_dev.json` 和逐轮迭代 JSON。
Dev 工作区保存 `WORKLIST.json`。SEQUENCE.md、CHANGELOG_DEV.md 和 iterations/views/ 中的 Markdown 是确定性视图。七份旧迭代 Markdown 原件保留原路径。切换校验从保护 checkout 重放 Git
截点及原始 WORKLIST，并核对配对前后提交。运行期按全父边检查账本增长及落地对象冻结。


## Skill 登记边界

`skills/`、`.workspace/skills/` 和 `.workspace/skills-local/` 各自有独立的 REGISTER 及机械锁。模板内部表与锁属于模板分发文件，用户级和工作区辅助表及锁属于实例。引擎为 `scripts/skill_audit.py`，借助 TOOLS 的环境事实和 bootstrap 的可读根声明验证外部清单。登记与获取流程由 [skill-registry](skills.md#三层登记和机械锁) 承载。


## 工具链认证与宿主执行器

`workspace_preflight.py` 汇总工作区状态、Git、README 与工具链证据，并按 v1 或 v2
合同报告。`toolchain.py` 统一生成工具明细、缺项、未知项、警告与总判定。工作流直接按 ID 取结果。新版共享需求与本机定位分开保存，每次检查只在本次调用内复用定位结果。Python 绑定仍由 `local_state.py` 验证；工作区工具链可以缺少 Python，
认证脚本由独立的宿主 Python 执行。gate 证据通过当前 harness 独立核验。
