<!-- gen:policy-facts:begin -->
<!-- doc-fact:tools-md-heading -->
# 工具（scripts/，37 个）
<!-- gen:policy-facts:end -->

> 实现说明，不构成政策。所有脚本只依赖标准库，要求 Python ≥ 3.10。**`--json` 语义各脚本不同**：`verify_rules.py` 的 `--json` 是**输出文件路径**，`skill_audit.py`/`workspace_preflight.py`/`docs_*.py`/`template_sync.py`/`pyenv_init.py` 的 `--json` 是「打印 JSON 到 stdout」，`check_all.py --json` 同样是「stdout 只放 JSON，人读进度走 stderr」，`mark_rules.py` 无此参数——以各条示例与 `--help` 为准。

## 0. 一览

| 脚本 | 作用 | 典型用法 | 退出码 |
|---|---|---|---|
| `verify_rules.py` | 模板层完整性：文件哈希 + 条款 ID + custom 引用；`--vs-template` 做字节级比对 + git 信任锚 | `--workspace . [--vs-template <克隆>] [--json]` | 0 clean / 1 有 findings |
| `mark_rules.py` | 给条款打稳定 ID（`<!-- id:Rn -->`）并重建注册表 | `registry AGENT_RULES.md` | 0 / 1 |
| `inspect_skills.py` | 只读盘点 skills 目录（入口、name/description、嵌套） | `<skills-dir> [--include-nested]` | 0 / 1 |
| `version_check.py` | 版本三元组：政策 ↔ CHANGELOG ↔ bootstrap | `[--json]` | 0 / 1 |
| `policy_facts.py` | 政策事实和生成块校验。dev 账本版本两制与 CHANGELOG_DEV 生成字节也在此核验。 | `--check` / `--write` / `--print` | 0 / 1 / 2 |
| `release.py` | 正式发布事务与独立 dev 入账。 | `--dev --round 54 --dry-run` / `--dev --recover` | 0 / 1 |
| `notes_index_check.py` | notes 索引与重建结果一致（防手改/过期） | `[--json]` | 0 / 1 |
| `secret_scan.py` | 高置信度明文凭据扫描（只打印脱敏片段） | `[--root PATH] [--json]` | 0 / 1 |
| `clause_lint.py` | 条款属性门：正文用词 ↔ `clauses.meta.json` 声明一致；附带条款引用门（E12/E13：仓内文档 `§<n> R<m>` 的条款须存在且章节号对得上） | `[--strict] [--report] [--json]` | 0 / 1 |
| `skill_audit.py` | 三层登记与锁、递归盘点、名称和路径对账、一次性放行 | `register`、`get`、`validate`、`allow`、`--strict`、`--json`、`--tools-snippet` | 0 / 1 |
| ↳ 登记同步 | `--sync-registry` 重建模板内部和辅助层的路由表。显式 `--sync-external` 用核验后的外部清单更新用户级根表与锁 | `--sync-registry` 或 `--sync-external` | 0 / 1 / 4（拒绝清空辅助层表） |
| `docs_index.py` | docs 确定性索引：`build` / `check` / `query` | `build`；`query <词> --json --top 2` | 0 / 1(stale) / 2(缺索引) / 3(stale 查询) |
| `docs_hit_report.py` | 判据集命中报告（`tests/docs_probe.json`） | `--min 9 --top 2 --json` | 0 达标 / 1 未达标 / 2 stale |
| `docs_alias_audit.py` | 别名审计：死指针/指纹漂移/来源合规/留一验证 | `[--strict] [--restore] [--json]` | 0 / 1 |
| `template_sync.py` | 按 ref 同步模板层：dry-run / apply / prune / rollback；**写盘与校验都是事务性的**（失败自动回滚，`--keep-on-fail` 保留现场） | `--workspace . --ref alpha [--apply --prune --verify --json]`；`--rollback <备份目录>`；`--keep-on-fail` | 0 / 1 前置失败 / 2 校验失败（已回滚）/ 3 写盘或校验器异常（已回滚）/ 4 回滚失败（需按 MANIFEST 手工恢复） |
| `workspace_preflight.py` | 跨设备预检：逐项「登记 vs 本机实际」（条目以 `--json` 的 `items` 为准）；`--layout-only` 只读诊断 venv 布局；`--check-initialized` / `--require-initialized` 五项合取认证（`--contract=1` 默认 v1 旧五键 / `--contract=2` 显式 v2 `checks.toolchain`）；`--record-git` 机械入口；`--migrate-init` 迁移引擎（默认 dry-run，显式 apply/rollback） | `[--workspace .] [--json] [--strict] [--harness …] [--layout-only] [--check-initialized\|--require-initialized] [--contract 1\|2] [--record-git initialized\|declined] [--migrate-init [--apply\|--rollback UTC]]` | 普通预检 0/1；认证 0 已初始化 / 3 未初始化 / 1 认证失败 / 2 用法；`--layout-only`：0 找到解释器 / 0 mcp（`layout=n/a`，不探测）/ 1 本机 runtime 损坏或 root-mismatch / 3 没有、未配置或缺 identifier；迁移 dry-run 0，apply 0/1/130，rollback 0/1/2 |
| `certification_contract.py` | 初始化认证回执的一致性校验，检查状态、退出码、缺项与待办的对应关系 | 供认证器、同步和初始化提示复用，写入器通过认证摘要复检 | 无独立命令 |
| `workspace_runtime.py` | 共享只读库，加载工作区配置、定位历史 Python 绑定并按旧声明取证 | 由检查器和认证入口复用 | 无独立命令 |
| `toolchain.py` | 按 ID 输出逐项证据、必需缺项与未知项、可选提醒及总判定 | `--check --json` | 0 / 3 未齐 / 1 错误 / 2 用法 |
| `toolchain_write.py` | 共享清单首次启用、派生工作区激活、本机绑定 | `enable`、`activate`、`bind`，默认预览，`--apply` 写入 | 0 / 1 / 2 / 4 已提交但复检未通过或不可用 |
| `pyenv_init.py` | Python 运行时初始化：uv / 手动 venv / MCP | `--mode uv\|venv\|mcp [--apply] [--json]` | 0 / 1 / 2 参数 / 3 需装 uv / 4 校验失败 / 5 已配置拒绝 |
| `repo_identity.py` | 仓库身份三段纯函数流水线：编码规范化 → 路径格式转换 → 白名单判定；另提供只读共享激活资格判据 `may_activate_workspace` / `has_canonical_template_role` | `from repo_identity import normalize_encoding, convert_format, repair, classify, may_activate_workspace, has_canonical_template_role` | 库：非法或不可证明输入返回 `None`（激活资格返回 `(True/False/None, reason)`）；只读 |
| `gate_status.py` | harness 接线自检：各客户端有没有**运行期** gate 证据 | `[--require cc,codex,hermes,dsh] [--ttl-minutes N] [--json]` | 0 有证据 / 1 `--require` 缺证据 |
| `gate_profile.py` | gate-profile 自更新 helper：诊断脱敏 fixture、生成/校验本地 profile（extends 内置）、离线复现旧失败→新读证、调用 gate_status；只原子写工作区 `gate.clients/<id>.json`，stdout JSON 不含正文 | `diagnose/generate/validate/offline/gate-status --workspace . --fixture <json>` | 0 通过 / 1 失败或需产品任务包 |
| `local_state.py` | 本机状态按 context 分片（库，无 CLI）：`read_state` / `read_status` / `bind` / `resolve_identity` / `detect_platform_info` | `import local_state` | 库：不变量失败抛 `ValueError`/`TypeError`；判读结果在返回字典的 `status`/`reason` |
| `osnorm.py` | 路径交换格式与文本 I/O 的**唯一实现**（库，无 CLI）：`canonical_path` / `family` / `read_text` / `write_text` / `run_text` / `atomic_write_text` / `replace_retry` / `configure_stdio` / `BOM_POLICY` | `import osnorm` | 库：路径形式不可接受抛 `PathFormError`（`ValueError` 子类） |
| `encoding_guard.py` | 文本编码机械统一：扫模板层 + 用户可编辑清单的 BOM / 纯 CRLF / 混合换行；`--fix` 备份后剥 BOM + 统一 LF（幂等） | `--check [--json]`；`--fix`；`[--root PATH]` | `--check`：0 干净 / 1 有发现；`--fix`：0 全部修好 / 1 有文件修复失败 |
| `sequence_check.py` | S1–S13 校验计划、账本、迭代 JSON 与 Markdown 视图及 Git 全父历史。 | `--check` / `--fix` / `--worklist PATH` | 0 / 1 / 2 |
| `check_all.py` | 提交前统一门禁：check 模式 11 段（sequence 是第 10）；`--fix` 模式共 15 段（4 修复 + 11 检查；`--full` 再加 tests / hooks-tests）。全部阶段跑完后若有未推送提交且 dev 账本非空，打一行「尚未由用户放行（未 push）」WARN，**不改退出码** | `[--fix] [--check] [--full] [--json] [--only a,b]` | 0 全绿 / 1 任一阶段失败 / 2 用法错误 |

## 1. 完整性：`verify_rules.py` + `mark_rules.py`

```bash
python3 scripts/mark_rules.py registry AGENT_RULES.md      # 改过模板层文件后必跑
python3 scripts/verify_rules.py --workspace .              # 本仓自检
python3 scripts/verify_rules.py --workspace . --vs-template ~/Github/WorkspaceTemplate
```

- **双级校验**：文件级（sha256 vs 注册表 + EXTRA 检测）+ 条款级（增/删/改/乱序/重复 ID）。
- `--vs-template` 是**权威判定**：字节级比对 + 模板克隆的 git 干净状态（信任锚）。克隆脏 → `[trust]` finding。
- README 例外：工作区换成自己的首页时报 `REPLACED`（进 `info`，不影响 `clean`）。
- 常见坑：改了 `TEMPLATE_FILES` 内文件却没重建注册表 → 实例同步后报 `HASH-DIFF`。

## 2. skills：`skill_audit.py`

```bash
python3 scripts/skill_audit.py                 # 逐 skill 列出 findings
python3 scripts/skill_audit.py --strict        # 0 findings 才 exit 0
python3 scripts/skill_audit.py --sync-registry # 重建内部与辅助路由表
python3 scripts/skill_audit.py --sync-external # 从已声明的清单更新外部登记与锁
python3 scripts/skill_audit.py --tools-snippet # 打印未登记 skill 的 TOOLS.md 行（不写文件）
```

检查项：frontmatter（name/description/version）、name 与目录一致、触发语前缀与长度、semver、条款 ID 与路径引用、**8 维契约节**、REGISTRY/TOOLS 双登记、REGISTRY 名称集合与计数自洽。

## 3. docs 检索三件套

```bash
python3 scripts/docs_index.py build                 # 原子重建 docs/.index.json（不存正文）
python3 scripts/docs_index.py check                 # 新鲜度：文件指纹 + 目录清单 + schema
python3 scripts/docs_index.py query R98 委托 --json # 定位（默认 top-2）
python3 scripts/docs_hit_report.py --min 9          # 判据集命中
python3 scripts/docs_alias_audit.py --strict        # 别名：死指针/漂移/来源/冗余
```

- 过期即拒答（stale），不返回旧定位；
- 检索结果**不是读证据**，不入 `coverage`；拿依据仍须 `read_file`；
- 别名只允许由 `docs/.miss-log.jsonl` 的真实缺口驱动（判据集 MISS 不算）。

## 4. 模板同步：`template_sync.py`

```bash
python3 scripts/template_sync.py --workspace . --list-refs
python3 scripts/template_sync.py --workspace . --ref alpha                  # dry-run
python3 scripts/template_sync.py --workspace . --ref alpha --apply --verify
python3 scripts/template_sync.py --workspace . --ref v3.3.1 --apply        # 标签
python3 scripts/template_sync.py --workspace . --ref 5edf554 --apply       # 提交
```

- 用 `git worktree add --detach` 取快照，不动模板克隆的工作树；
- 备份到 `.workspace/backup-<ts>-<唯一后缀>-sync/`（含 `MANIFEST.txt`）；
- 回报 `changed / skipped / identical / removed_upstream / pruned / python_mode_preserved`（后者只针对旧 `bootstrap.python` 节；本机状态不在同步范围）；
- `--prune` 删除上游已移除的模板层文件（先备份，并清理空父目录）。
- `--verify` 只取本次校验器的标准输出，退出 0、`clean` 为布尔真且 `findings` 为空才算通过。
  失败时默认自动回滚。指定 `--keep-on-fail` 时保留失败副本，不能据此报告初始化成功。
  手动 `--rollback` 不运行恢复的脚本，核对恢复内容后再显式检查。
- `--apply` 在安装模板文件后调用 `skill_audit.py --sync-registry` 和 `docs_index.py build`。生成文件随同步一起备份和回滚，JSON 的 `refreshed` 列出已运行的生成器。

## 4.5 条款属性：`clause_lint.py`

```bash
python3 scripts/clause_lint.py            # 逐条；0 errors 才 exit 0
python3 scripts/clause_lint.py --strict   # 警告也算失败
python3 scripts/clause_lint.py --report   # severity / check 类型 / manual 清单
```

校验 `AGENT_RULES.md` 正文用词与 `.workspace/clauses.meta.json` 声明是否一致：
键集合、枚举、强条款的 `check`、`manual:` 理由、`reviewed`、以及「可机械判定的触发条件不许标 manual」。
规则本身见 [`policy-language.md`](policy-language.md)。

## 4.6 三条可判定检查（条款属性绑定）

```bash
python3 scripts/version_check.py        # R2：政策版本 = CHANGELOG 顶层 = bootstrap 记录
python3 scripts/notes_index_check.py    # R80：notes 索引必须等于重建结果（防手改/过期）
python3 scripts/secret_scan.py          # R61：仓库内高置信度明文凭据
python3 scripts/workspace_preflight.py  # R11：MCP 模式不得同时存在本地 .venv-*
```

各自的「能证明/不能证明」写在 [`policy-language.md`](policy-language.md) §7；
新检查必须带**会变红的负例**（`tests/test_check_scripts.py`）。

## 4.7 dev 四段版本账本（`CHANGELOG_DEV.md` + `.workspace/release_dev.json`）

正式发布使用三段政策版本。旧八条 dev 版本首段等于全局轮次。
从 R54 起，四段版本首段是在同一政策版本下的 dev 序号，换政策版后从 1 开始。
`.workspace/release_dev.json` 按全局轮次追加，`CHANGELOG_DEV.md` 逆物理顺序生成。
`release.py --dev --apply --round N --product-commit SHA` 绑定真实产品提交和同轮迭代 JSON。
`release.py --dev --recover` 从 Git 本机事务目录恢复中断前的快照。

## 5. 跨设备：`workspace_preflight.py`

普通预检的 `--json` 输出见 `items`。启用声明版本 2 后，`toolchain` 替代旧的 `python` 条目。
每项 `recorded / actual / status / action`；`mismatch` 阻塞，`warn` 记录后继续，`n/a` 跳过。
**只报告、不改写记录**——记录是共享资产，改写由用户裁决后执行。

## 5.1 初始化认证：`--check-initialized` / `--require-initialized`

D7.1（R2）新增的早退模式：**只读、离线、幂等**——不建 `.local`、不补
`workspace_id`、不改 `workspace_status`、不跑编码/skills/docs 扫描。默认人类可读；
`--json` 输出固定契约。

| 模式 | 作用 | 退出码 |
|---|---|---|
| `--check-initialized [--contract=1\|2] [--json]` | 五项合取认证；`state` ∈ `initialized\|uninitialized\|error` | 0 / 3 / 1 / 2 |
| `--require-initialized [--json]` | CI 二值别名：仅 `initialized=true` 返 0 | 0 / 1 / 2 |
| `--record-git initialized\|declined` | 机械写 `bootstrap.git`（含 `remote`/`initialized_at` 或 `decision_source`） | 0 / 1 / 2 |

v1 默认五项判据（`initialized` 是派生布尔，永不落盘）：`bootstrap`（文件合法 + `schema_version` 精确整数 1）、
`workspace_status=active`、`python_runtime`（本机 BOUND 或受限物理 venv grandfather，解释器实跑
`rc==0` 且 `>=3.10`）、`git`（决策与磁盘一致）、`readme`（仅 `git=initialized` 时必决）。
`checks{}/missing[]/errors[]/warnings[]/next_actions[]` 之外，JSON 还带 `schema_version`、
`workspace`、`state`、`initialized`、`exit_code`、`grandfathered`、`obligations_remaining`。
`next_actions[]` 每项含 `id/for/ask_user/skill/command/reason`；`ask_user=false` 标记
可按既有记录机械修复的项（venv 重建）或仅诊断项（旧运行时 / 旧 gate 待迁移，
`status_only=true`、`command=""`），`ask_user=true` 标记需用户交互确认的项；基于该字段的默认行为路由由
R3 政策定义。R2 未提供迁移 CLI；R4 已提供 `--migrate-init` 引擎、R5 已接升级入口
（§5.2 / [`next-actions.md`](next-actions.md) §4）；认证对旧 MCP 仍只输出
`runtime_migration_pending`（`status_only=true`、`command=""`），不生成可执行迁移命令。
id 的单一注册表与扩展契约见 [`docs/next-actions.md`](next-actions.md)。

### D9 声明版本 2

从工作区根运行 `python3 scripts/toolchain.py --check --json` 查看工具。初始化使用
`python3 scripts/workspace_preflight.py --check-initialized --contract=2 --json`，还会组合
工作区身份、Git 和 README 等检查。两个命令都不安装工具。认证输出协议与声明版本独立。

共享文件 `.workspace/toolchains.json` 的一个例子如下。

```json
{
  "schema_version": 2,
  "tools": [
    {"id": "convert", "kind": "local", "level": "required", "locator": "pandoc"},
    {"id": "archive", "kind": "mcp", "level": "optional", "fallback": "参见 TOOLS.md"}
  ]
}
```

`tools: []` 保留可选模板项。工作区同 ID 项优先，不同 ID 可以使用相同工具类型。
首次启用把清单与 bootstrap 的 `toolchain_contract: 2` 及工作区身份配对，此后团队只更新清单。
标记存在而文件丢失时报错。启用、激活和绑定的命令及确认步骤见
[workspace-init](../.workspace/skills/workspace-init/SKILL.md)。

本机绑定按工作区、设备及用户隔离在 `.workspace/.local/toolchains/<context_id>/`。
本地工具优先使用绑定，无绑定时按定位名或 ID 查找。已失效的绑定不会悄悄换到 PATH 中的副本。
MCP 以本机已确认、可读的绑定为依据。缺少绑定返回 `missing`，证据不足返回 `unknown`。名称提示仅用于定位。检查不运行工具或连接服务，
业务功能和当前会话访问权限在使用时确认。临时调用失败不自动覆盖绑定。

独立检查的 `tools` 按 ID 提供 `available`、`missing`、`unknown` 或 `error` 及原因。
必需项缺失或未知时总状态为 `uninitialized`，分别进入补齐和核实流程。可选项的备用说明随
`warnings` 返回。结构错误优先，工作流停止依赖该结果的操作。写入器返回 0 表示成功，1 表示未提交，2 表示用法有误。
写入器核实目标文件后记录 `committed=true`。重复请求已满足时 `changed=false`。
已提交后若捕获中断而未取得认证，或复检未通过，返回 4。
认证不可得或摘要自相矛盾时，`certification_summary` 为 null。只重跑检查，避免重放已提交的写入。

`TOOLS.md` 仅识别单独一行的 `<!-- tool-id: ID -->` 关联标记，正文与示例不参与业务判定。
`osnorm.strict_json_loads` 负责严格解码，拒绝重复键和非有限数值。
认证模块只检查回执字段之间的关系。同步报告只透传可信回执中的 `missing` 和 `next_actions`，不会据此安装工具或执行迁移。
同步校验由本次校验进程的退出码和本次结果共同决定。回滚后只报告最终状态。
文本和 JSON 的复查指引见 [待办契约](next-actions.md#2-不变量)。
若回执声称已初始化却仍有必需缺项、错误或补齐待办，`certification_state` 为 `unavailable`。
此时在目标工作区重新运行 `python3 scripts/workspace_preflight.py --check-initialized --contract=2 --json`。

### D9 P1 工具链只读认证

P1 保留原有降级语义。必需 MCP 的离线元数据有效时，工具行可为 `unknown`，整体仍可能仅告警并返回 `ok`（0）。这一结果不能证明当前会话能调用该服务。

显式 `--contract=2` 返回 `schema_version:2`，五项检查中的运行时键为
`checks.toolchain`。该行包括 `status`、`source`、选择档与有效工具探针摘要。
`profile` 为 `default`、`degraded`、派生的 `legacy`，或尚未确定时的 `null`。
`verification_scope` 为 `local`（已取得本机工具探针证据）或
`host-runner-only`（执行了认证器、未取得本机工具探针证据）。
`capabilities` 的每项给出 `status`（`available|unavailable|unknown`）与 `reason`。
`gate:"separate_check_required"` 独立于初始化状态；gate 能力在认证输出中为
`unknown`，运行期证据由 `gate_status.py` 核验。`--require-initialized --json`
仍报合同内的三态与 `exit_code`，进程退出码按 CI 语义收敛到 0 或 1。

- 模板种子 `.workspace/toolchains.defaults.json` 分发可选 Python 建议。种子摘要为按键排序、
  无额外空白的 UTF-8 JSON SHA-256（排除 `seed_digest` 字段），由认证模块固定的模板摘要核验。
  实例模板快照逐字段匹配种子。
- 实例声明 `.workspace/toolchains.json` 顶层为 `schema_version: 1`（精确整数）、`profile`
  （`default`/`degraded`，拒绝 `legacy`）、`selection`、`tools[]`。`selection` 至少含 `source`、
  `decided_at`、`decision_source`；`degraded` 由工作区显式选择记录证明并缩减/排除模板建议。
  `tools[]` 每项必填 `id`、`category`（`template`/`workspace`）、唯一等级字段 `level`
  （`required`/`optional`，拒绝布尔 `required`）、`kind`（`local`/`mcp`）、`adapter`（受信注册 id）、
  `provides`（能力目录内的数组）；`category=template` 只接受 `level=optional` 且与种子一致，
  实例新增模板条目不接受。可选工具要求非空 `fallback`；`version_constraint` 使用单比较器
  `>=`、`>`、`<=`、`<` 或 `==`；`install`/`configure` 只是指针，`command`/`args`/shell 元字符
  被拒绝且永不自动执行；`env_refs` 只引用变量名；`local` 拒绝 MCP 连接字段，`mcp` 要求
  `server`/`transport`/`host_config_ref` 且拒绝 `command`/`args`/`url`。绝对路径、`..`、明文秘密、
  控制字符、重复字段、未知字段/Adapter/probe/能力一律结构错误。
- 默认档合并模板建议与工作区工具；`tools=[]` 合法（有效链仍含模板可选 Python）。降级档使用显式
  工作区选择，只保留其明列的模板快照和工作区工具，显式空链/非 Python 链在此档出现。
  `excluded_template_tools` 可省略，降级档中省略的模板快照等效于排除该模板建议，空工具表排除全部建议。
  工作区同 id 或同功能（Adapter/能力键）项覆盖模板；同层重复 id、两个工作区提供者争同一能力、
  id 覆盖目标与功能键覆盖目标不一致 = 结构错误；被覆盖项缺失或失败不静默回退模板项。
  覆盖项沿用模板 Adapter 和探针，保留模板能力。它的版本比较器与平台列表限定在模板范围内。
  模板已有约束而覆盖项省略或放宽时，认证报告 `E_TOOLCHAIN_OVERRIDE`（rc 1、空待办）。
  可选工具的缺失或失败产生 warning，含工具 id、原因及 `fallback`；必需工具缺失产生对应
  `toolchain.<id>` 待办与 `resolve_required_tool`（`status_only=true`、空命令），探针失败或
  版本不符产生错误（`next_actions=[]`）。
- `scripts/toolchain.py` 的 `CAPABILITIES` 与 `ADAPTERS` 是能力、Adapter 与探针注册表单一来源，
  每个 Adapter 绑定自己的 kind/probe/可声明能力。Python 复用 D7 本机绑定与解释器实跑，Git 执行
  固定的 `git --version`，MCP 仅验证离线描述；`platforms` 按当前平台过滤。无有效 Python
  提供者时，本机 BOUND 载体仍检查结构、MCP 与 venv 冲突和部分 venv 布局，解释器探针跳过。
  版本条件同时用于
  Python 与本地探针结果。MCP 会话能力为 `unknown`，依赖该能力的动作仍需核验当前会话。
  能力目录为 `python-runtime`、`git-cli`、`mcp-session` 及治理保留的 `host-runner`、`gate`、
  `hooks`、`mechanical-certification`（保留能力不接受工具 `provides` 声明，只由宿主/运行期事实
  注入；`host-runner`/`mechanical-certification` 为 `available`，`gate`/`hooks` 为 `unknown`，
  `gate:"separate_check_required"` 仍由 §15 独立核验）。
  认证在工具链判定前中止时，v2 仍返回七项能力，三项工具能力为 `unknown`，
  `mechanical-certification` 为 `unavailable`，宿主执行与独立 gate 的报告照常保留。
- 采纳标识 `bootstrap.toolchain_contract:1` 与有效清单成对核验。若同时记录
  `toolchain_manifest_sha256`，摘要采用同一种规范 JSON 编码。缺任一载体、清单无标识（半提交）、
  摘要不符或旧 Python 权威并存时返回错误。P1 只读，真实实例采纳与激活写入口留待后续阶段。
  无标识且无清单的 D7 实例继续复用原判据，可运行旧 venv 享受既有兼容；失败矩阵按模板级 optional
  （缺失/失败仅 warning + 能力不可用）、工作区 required（缺失 uninitialized/3，探针失败/版本不符
  error/1）、optional（warning + fallback）、坏声明/冲突/路径/秘密（error/1）区分。
  共享只读激活资格判据由 `repo_identity.may_activate_workspace` 提供，`pyenv_init.py` 与隔离夹具
  共用，核验 git 决策、脱离模板正主、纯本地仓与 `workspace.role=canonical-template` 互锁且不写盘。
- v1 兼容窗口为 W0 默认 v1、显式 v2。默认档仅模板 Python 可用且无工作区工具/降级时，v1 无损投影
  复用同一次探针并保留人工记录待核验告警。合法声明若需要 v2 才能表达（包括必需工作区工具缺失、
  探针失败或版本不符），v1 返回旧五键、`E_CONTRACT_UPGRADE_REQUIRED`、rc 1 和空待办，并清空
  `warnings`；v2 保留工具诊断。坏声明、身份或载体等结构错误优先报告真实错误码。
  v2 检查人工记录并按需告警。旧 D7 无声明的 v1 沿用 D7 路径，跳过人工记录。
  已采纳实例在两版均只报告激活状态。
  E14 保存原十条 v1 `certified_by` 映射，并以 `certified_by_v2` 指向 `toolchain`。W1 切换默认依赖
  消费者转换表、回归、回滚样本及用户批准；W2 需独立批准退役 v1 键和旧映射。
- v2 的结构化引用使用 `toolchain`。旧迁移的 Coach 提示兼容显示 `python_runtime.local_binding (toolchain.local_binding)`，动作 `for` 使用 `toolchain.local_binding`。P1 的旧声明在认证协议 v2 下，若工具 ID 中出现旧标识
  `python_runtime` 时返回 `E_TOOLCHAIN_RESERVED_IDENTIFIER`，诊断省略原值。工作区路径与不透明
  结构化用户值按原值返回。P1 按需映射旧协议引用；显式替换和路径改名留给 P2/P3 的迁移与工具链 skill。
  可回显的工具标识与说明使用同一套秘密形态校验。该校验识别字段开头或分隔符后的已知秘密形态，
  对直接接在 ASCII 字母或数字后的形态可能无法识别。声明只填写秘密引用。
- 导入 `scripts/toolchain.py` 时遇到 `ImportError`（包括模块缺失），v2 和需要 D9 判据的 v1 返回
  `E_TOOLCHAIN_MODULE_MISSING`（rc 1、空待办）。语法损坏落入 `E_INTERNAL_ERROR`。v2 在错误分支
  保留五键、宿主运行事实和独立 gate 提示。
  未采纳 D9 的 v1 继续执行既有 D7 路径。v2 的 D7 兼容行使用
  `recorded.profile`、`actual.tools=[]` 与 `detail:"D7 compatibility assessment"`。

宿主执行器无法启动时，宿主调用失败，Python CLI 无 JSON 或自身退出码。可信调用层按
`state=uncontrolled`、`initialized=false`、`verification_scope=none`、
`checks.toolchain.status=not_checked` 与 `next_actions=[]` 报告，治理能力标为不可用或未知。
`.workspace/manual-selections.json` 是留待 P2 的非权威人工记录载体，机械认证独立核验声明、
本机绑定和探针。人工记录使用 `verification:"manual"`，恢复执行器后重新核验；P1 只读读者仅告警
`manual_toolchain_record_present:pending_reverify` / `manual_toolchain_record_invalid:pending_reverify`。
读取范围为工作区内不超过 64 KiB 的普通文件，软链接和特殊载体跳过读取。人工记录对
`checks.toolchain`、认证状态和待办均无影响。

既有 D7 Python 认证的 13 类 fail-closed（一律 `state=error`、`initialized=false`、`next_actions=[]`）：bootstrap
缺失/软链/不可读、UTF-8 或 JSON 损坏/顶层非对象、`schema_version` 缺失/布尔/非 1、
`workspace_status` 非法、`workspace_id` 非法 UUID、本机身份不可解析、`.local` 为
`CORRUPT`/`root-mismatch`（认证器不读 `bootstrap.python` 作为回退）、venv 相对路径越界、解释器
`rc!=0`/`<3.10`、`mcp` 与 `.venv-*` 冲突或缺元数据、`git.status` 非法、`initialized` 缺
`.git`/origin 仍指模板正主、普通 `declined` 残留 `.git`（`test-copy:sandbox_provision`
的本地目录 origin + BOUND 例外）、readme 非法/缺 `decided_at`/`mode` 错配。

`--record-git` 写 `initialized` 的条件是 `.git` 存在、`git rev-parse --show-toplevel`
等于工作区根、origin 不是模板正主；`declined` 在普通工作区的条件是 `.git` 不存在。
R2 未提供迁移 CLI；R4 已提供 `--migrate-init` 引擎（§5.2），R5 完成升级入口 / skills /
TOOLS 收尾。旧 `bootstrap.python` / 旧 gate 的迁移入口在 `legacy-workspace-upgrade`；
认证对旧 MCP 仍只输出 `runtime_migration_pending`（`status_only=true`、`command=""`），
R5 不新增可执行迁移 action。

## 5.2 迁移引擎与升级入口：`--migrate-init`（R4 引擎 / R5 收尾）

R4 提供迁移引擎，R5 把入口写进 skills / TOOLS / UPGRADE；两者都**不执行真实实例迁移**，
默认 dry-run 零写盘：

```bash
python3 scripts/workspace_preflight.py --workspace . --migrate-init --json
python3 scripts/workspace_preflight.py --workspace . --migrate-init --apply --json
python3 scripts/workspace_preflight.py --workspace . --migrate-init --rollback <UTC> --json
```

- dry-run 只输出 `pending`（旧 `bootstrap.python` / `bootstrap.gate` / 旧版 README 节号注记）；
- `--apply` 显式执行，manifest schema 2 原子发布是提交点；提交前失败/取消补偿，
  提交后保留完整可回滚清单（`.workspace/.local/migrations/<UTC>/`）；
- `--rollback` 先校验 `bootstrap.json.pre` 的 `pre_sha256`、当前 `post_sha256`、
  本机 runtime post 与 gate 前像，全部通过才写；冲突返回
  `E_MIGRATE_ROLLBACK_CONFLICT` 并保留两侧现场；
- 只操作显式目标；模板同步、默认启动、coach、`workspace-init` 都不自动调用。R5 只做
  入口与文档收尾，不删除真实实例的 `bootstrap.python` / gate；
- `template_sync.py --json` 的 `runtime_migration` 是同步后的只读待办：
  `pending` / `legacy_bootstrap_python` / `legacy_bootstrap_gate` /
  `certification_state` / `runtime_migration_pending`，并固定 `auto_migrate=false`；
- `python_mode_preserved=true` 只证明同步前后共享 `bootstrap.python` 字节一致，
  **不表示已迁移**；实迁需用户 dry-run 后逐次放行。

真实实例的 R5a 顺序（样本 → 主工作区）见仓库根 [`UPGRADE.md`](../UPGRADE.md) §5.3。

## 5.5 Gate 接线：`gate_status.py`

gate 结论按机器分片落在 `<ws>/.workspace/.hook-state/<scope>/gate.json`（`<scope>` 见 `docs/hooks-catalog.md`）；
`bootstrap.json` 的 `gate` 节是旧位置。`--migrate-legacy` 先把旧值完整保存到本机分片的 `gate-history/`，再删除共享旧字段。`workspace_preflight.py` 会提示旧位置，当前结论仍从本机 `gate.json` 读取。证据文件 `gate.log` 也按 `<scope>` 分片，
别的机器同步过来的证据不会被当作本机证据。


```bash
python3 scripts/gate_status.py --ttl-minutes 30                  # 四端「有没有运行期证据」
python3 scripts/gate_status.py --require dsh,cc --json           # 缺证据 → 退出码 1
```

政策 §15 把这条核验定为启动前必须项（与 Python 选择同性质），结论落本机状态 `.workspace/.hook-state/<scope>/gate.json`。判据只看运行期证据：`cc`/`codex` 来自 `.workspace/.hook-state/<scope>/gate.log` 的 `client=` 行；`hermes` 来自
`$HERMES_HOME/logs/workspace-gate-plugin.log` 的 `workspace-gate active` 行（机器级，插件日志不绑工作区——这是已知边界）；
`dsh` **必须同时**有 `.workspace/.dsh-gate.log` 中同一工作区的 `apply` 事件（证明插件已加载）、新鲜的 `alive` 事件（证明插件仍在运行；旧插件无 `alive` 时以新鲜 `apply` 代替）与新鲜且有效的 `.hook-state/<scope>/dsh-<sid>.json` 账本。
TTL 必须为正（0 直接拒绝）；时间戳在当前时刻之后超过 2 分钟不算证据（时钟回拨/伪造）。
**文件在不在不算证据**——
dsh 没有项目级自动发现，不带 `--patch` 启动就完全没有 gate；`hermes` 需要 `HERMES_ENABLE_PROJECT_PLUGINS=true`
且 config 里 `plugins.enabled` 含 `workspace-gate`。克隆后先跑这一条，别用「目录长这样」推断「已经受管」。

`--record` 会把结论写进本机 `gate.json`（原子替换）：有证据才写 `configured`；`unconfigured` 需要
`--force --user-decision '<用户原话>'`；从 `configured` 翻转或缩小 harness 集合同样需要 `--user-decision`（R117）。

**与预检的失败姿态**：`workspace_preflight` 的 `gate` 项判 `mismatch` 表示「不能进入受管写入/同步」，
不表示只读也被禁止（R118）。预检复核 TTL 固定按 ≤30 分钟算，并报告 gate 项的 `source`（`gate.json` 或 `none`）。迁移保留已有本机结论；旧字段不会被提升为本机证据。

## 5.6 本机状态分片：`local_state.py`

本机状态（运行时模式、venv、版本、后续的 gate 结论）按**执行上下文**分片存放，不写进随仓库分发的 `bootstrap.json`：

```
<workspace>/.workspace/.local/v1/<context_id>/runtime.json
context_id   = HMAC-SHA256(machine_material, f"{workspace_id}|{realm}|{principal}")
root_binding = HMAC-SHA256(context_id, realpath(workspace))
```

- `machine_material`：Linux/WSL `/etc/machine-id`（回退 `/var/lib/dbus/machine-id`）、Windows `MachineGuid`、macOS `IOPlatformUUID`（Darwin 不走 Linux 的 machine-id 文件）；CI 用 `WORKSPACE_CONTEXT_SEED` 显式给定。采集入口 `detect_platform_info()`（只读、best-effort）。
- `principal`：POSIX `uid` / Windows `SID`（`whoami /user` 解析；取不到返回 `None`，**不回退用户名**）；`realm`：`linux|windows|macos|wsl|container:<rt>|ci:<provider>`（可用 `WORKSPACE_REALM` 覆盖）。
- `mode` 的持久值与历史 `bootstrap.python.mode` 一致：`uv` / `local-venv` / `mcp`（`pyenv_init --mode venv` 只是 CLI 别名）；它现在存在本机状态里，`bootstrap` 不再保存。
- 只读判定（`read_state` / `read_status`）不创建、不修复；只认精确的 `runtime.json`，同步冲突副本与别人的 context 目录一律不采信。
- 状态文件不存明文绝对路径：`root_binding` 是 HMAC，venv 用工作区相对路径；工作区一移动，绑定自动失效（`UNBOUND` + `root-mismatch`）。`venv_relpath` 必须无 drive、无 root、无 `..`、非空。
- 首次绑定把内容写进同级临时目录（`mkdtemp`）→ 文件 `fsync` → **临时目录 `fsync`** → 整体 `rename` → 父目录 `fsync`，读者看不到「目录在、`runtime.json` 不在」的中间态；更新已有 context 用 `mkstemp + fsync + os.replace + 目录 fsync`。
- 写锁在 OS 临时目录（`workspace-template-locks-<uid>/<context_id>.lock`，`0700`），不落在状态树里，不会被同步到别的机器；同 context 的并发写串行化。
- 工作区之下的路径链上任何一段是 symlink 都拒绝写入；`runtime.json` 用 `O_NOFOLLOW` 打开。工作区自身是 symlink 时按 `realpath` 锚定（状态仍落在工作区实体内）。
- `ephemeral` 是调用方显式传入的 `bool`（CI 用），对应目录名带 `-eph` 后缀；传非 `bool` 抛 `TypeError`，避免字符串 `"false"` 被当成真值。

`runtime.json` 里的 `capabilities` 只记**能由模式本身推出**的事实：本地 venv / uv 的`workspace_file_access` 与 `dependency_persistence` 为真（结构性），`network_access` 与 MCP 三项一律为 `null`（未探测）；`basis` 取 `structural` / `unverified` 说明这份声明的来源，不要在未探测时写 `true`。

接口：`read_state()` 返回 `{status, reason, context_id, data}`，`BOUND` 时 `data` 是经校验的 payload；`read_status()` 是只含前三键的兼容视图；`bind()` 返回 `read_state()` 的结果。

判读结果：`BOUND`（`ok`）/ `UNBOUND`（`no-local-state` / `no-self-state` / `root-mismatch`）/ `CORRUPT`（`bad-json` / `unknown-schema` / `missing-fields` / `missing-runtime` / `workspace-mismatch` / `context-mismatch` / `realm-mismatch` / `invalid-fields` / `unsafe-path`）/ `IDENTITY_UNAVAILABLE`（`identity-unavailable`）。

契约测试：`tests/test_local_state.py`（29 例：含并发读、首次绑定原子发布、symlink 逃逸、HMAC 固定向量、首绑文件+目录 fsync、多进程写、工作区别名、SID 解析、全分支只读不写盘）。

**存量实例注意**：`.gitignore` 不在 `TEMPLATE_FILES`，同步不会带来 `.workspace/.local/` 这一行，需按 `.workspace/skills/template-update/` 的「同步后检查」手工补一行。

## 6. Python 运行时：`pyenv_init.py`

```bash
python3 scripts/pyenv_init.py --mode uv --python 3.12            # dry-run
python3 scripts/pyenv_init.py --mode uv --python 3.12 --apply
python3 scripts/pyenv_init.py --mode venv --python 3.12 --apply
python3 scripts/pyenv_init.py --mode mcp --mcp-server s --mcp-tool t --apply
```

- uv 缺失 → exit 3 + 安装方式；**默认不联网安装**，仅当用户明确要求时才由用户执行安装（或用户自己加 `--allow-install` 跑官方脚本）；
- 已配置的工作区 → exit 5 `already-configured`（保护既有选择；`--force` 才切换）；
- 写**本机状态** `.workspace/.local/v1/<context_id>/runtime.json`（mode / venv 目录名 / 版本 / runtime 标识 / 能力声明），并翻转 `bootstrap.workspace_status=active`、写入 `workspace_id`、删掉旧的 `python` 节；输出一段 `TOOLS.md` 待粘贴行。
- 激活判据：已登记 `git.status=declined`（无 `.git`）与纯本地 `git.status=initialized`（无 `origin`）可翻 `active`；`unconfigured`/无法证明脱离模板正主/`origin` 指向模板仍 fail-closed。本机 `git config --local workspace.role=canonical-template` 时硬拒绝（`E_CANONICAL_TEMPLATE_PROTECTED`，rc=4）。

## 6.5 路径归一与文本 I/O：`osnorm.py`

`scripts/osnorm.py` 是**文件系统路径交换格式 + 文本 I/O 的单一实现**：纯 stdlib、叶子模块
（不 import 本仓任何模块）、import 期无全局副作用（`configure_stdio()` 必须显式调用）。
它**不是**业务校验器：git 语义、身份派生、扫描范围、锁与事务、权限 ACL 都不在它里面。

```python
from osnorm import (OSNORM_API, PathFormError, canonical_path, family, read_text, write_text,
                    read_bytes, write_bytes, append_text, run_text, utf8_env, collapse_path,
                    replace_retry, atomic_write_text, configure_stdio,
                    read_stdin_text, emit_stdout, emit_stderr)

canonical_path(r"\\?\UNC\host\share\x")        # '//host/share/x'
canonical_path("a/b", base="/r")               # '/r/a/b'（相对路径必须给 base）
collapse_path("a//b/./c")                     # 'a/b/c'（变换层：纯词法，不抛、不知道平台）
family("/mnt/c/Users")                        # 'wsl-mount'（≠ windows-drive）
read_text(p, bom=True)                        # utf-8-sig（剥 BOM）；bom=False 保 BOM
read_text(p)                                  # bom=None → 取 BOM_POLICY（默认 tolerate：剥 BOM）
write_text(p, "a\r\nb")                       # 磁盘落 'a\nb'（newline='lf' 默认）
append_text(p, "line\n")                      # O_APPEND 并发追加；不重写整文件
run_text(["git", "-C", ws, "status"])         # proc.stdout 恒为 str，永不是 None
OSNORM_API                                    # 3（hooks 装载器的版本判据）
```

**两层分工（`collapse_path` 与 `canonical_path`）**：路径写法的**裸折叠**只有一份实现——
`collapse_path(p) -> str`（消 `''`/`.` 段、并多余 `/`、去尾斜杠；`..` 可消则消，绝对形态
不可消即折到根、相对形态保留前导 `..`；不抛、不判越界、**不认 `\`**、不查文件系统）。
`canonical_path` 内部**不再自己折叠**，只做形态判定 / 平台语义（反斜杠、盘符、UNC share
边界）/ 组装 / 逃逸检查，全部折叠都委托 `collapse_path`。所以 `C:/a/../../x` → `C:/x`
（盘符族越界静默折到盘符根），而 `//h/s/../x` → `PathFormError`（UNC 的 `..` 折到 share
即逃出共享）——两处语义差异由各自的判定层保留，折叠层对两者一视同仁。

**canonical 判定（唯一判据表，全部由 `canonical_path` 实现）**

| 输入 | 结果 |
|---|---|
| `C:\a\b` / `C:/a/b` / `c:/A/b` | `C:/a/b` / `C:/a/b` / `C:/A/b`（盘符大写、段保留） |
| `/c:/a/b`（msys） | `C:/a/b` |
| `\\?\C:\a\b` / `//?/C:/a/b` | `C:/a/b`（剥前缀） |
| `\\?\UNC\host\share\x` / `\\host\share\x` | `//host/share/x` |
| `\\wsl.localhost\<distro>\…` | `//wsl.localhost/<distro>/…` |
| `/mnt/c/...` | 原样（**不**改写成 `C:`；wsl 挂载与盘符不同族） |
| `file:///C:/x` / `file://localhost/x` / `file://host/share/x` | `C:/x` / `/x` / `//host/share/x` |
| `\\.\PhysicalDrive0`、`\\?\GLOBALROOT\…`、`CON`/`NUL`/`COM1` | 抛 `PathFormError`（设备命名空间与保留名不是文件） |
| `C:relative`、裸 `C:`、`//host`（无 share）、`""`/全空白、含 NUL | 抛 `PathFormError` |
| `a/b`（无 base）、`../x`（逃出 base） | 抛 `PathFormError`（**没有 cwd 隐式回退**） |
| `a/b`（base=`/r`） | `/r/a/b`，与 `Path(...).as_posix()` 逐字一致（键口径） |

**换行与解码契约（API 与性质测试共用同一契约）**：`write_text(newline="lf")`（默认）先把
`\r\n`/`\r` 归一为 `\n`，磁盘恒为 LF；`newline="preserve"` 原样。`read_text` 的 `bom=True`
用 `utf-8-sig` 剥 BOM，`bom=False` 把 `\ufeff` 留给调用方；**不传 `bom`（`None`）时取模块级
`BOM_POLICY`**（默认 `tolerate` = 剥 BOM，见下节 §6.6）。`errors` 按场景显式声明：
治理/JSON 用 `strict`，日志用 `replace`，`secret_scan` 用 `ignore`；**不猜编码**——
UTF-16/GBK 在 `strict` 下上抛。

**追加与原子发布**：日志/账本（`gate.log`、`audit-*.jsonl`、`commits.jsonl`、委托账本）是
**多进程并发追加**的，`append_text` 用 `O_APPEND` 单次续写（语义等同 `open(..., "a")`），
**不能**拿 `write_text` 代替——原子发布是「重建整个文件」，会覆盖别的进程刚写的行。

**原子发布与子进程**：`atomic_write_text` 走「同目录临时文件 → fsync → `replace_retry`
（有界退避，Windows 读侧持句柄时 `os.replace` 会失败）→ 目录 fsync」，读者看不到半截文件；
预算耗尽时原样抛出，**绝不退化成非原子写**。`run_text` 固定 `capture_output=True` +
UTF-8 + `errors`，并把 `PYTHONUTF8=1`/`PYTHONIOENCODING=utf-8` 注入子进程环境
（`os.environ` → `utf8_env()` → 调用方 `env`，调用方优先），因此 `proc.stdout` 恒为 `str`。
流式/交互式子进程由调用方自行使用 `Popen`，同样受 R2 的编码参数检查。

**门禁（blocking）**：`tests/test_osnorm_single_source.py` 由 `tests/` discovery 与 CI 执行——
`scripts/`、`.workspace/hooks/`、`tests/` 里再出现自带 `encoding=` 的文本 I/O（R1）、
自带 `text=`/`encoding=` 的子进程（R2）、直接 `os.replace`（R3）、直接 `reconfigure`（R4）、
自写归一化函数/内联键（R5）、`os.path.normcase`（R6）即红。规则级结构性豁免只有 osnorm 自身
（`canonical_path` / `run_text` / `replace_retry` / `configure_stdio`）与 `local_state` 的 no-follow
发布路径；两个 hooks adapter 的**定义**（`hook._absolute` / `gate_core._norm_join`，只剩 R5 语义的
路径拼接）按 R7 的 adapter oracle 钉在声明子域上；`release._utf8_stdio` 现在只是
`osnorm.configure_stdio` 的转调，不再是豁免。**hooks 侧一律经装载器使用 osnorm，禁止裸 import**：
`.workspace/hooks/osnorm_loader.py` 按「① hook 自身树 → ② 请求期 `ws_root` → ③ fail-closed」
解析，进程内只解析一次并钉住指纹（路径 + size + mtime_ns + sha256），
`OSNORM_API` 在 `exec_module` 之后、任何 API 调用之前校验；候选必须是非 symlink 的普通文件。
hooks 用 `read_stdin_text` 严格解码管道 stdin，并经 `emit_stdout` / `emit_stderr` 写 UTF-8 字节。
TTY 沿用流的编码，编解码错误采用 `replace`。
R51 起，门禁按 `文件:行: [规则] 违规类别` 逐处报告，并独立校验
`tests/osnorm_allowlist.json` 的 `entries`、`structural`、`subdomains`、`baseline` 四段均为空。
账本中的计数或登记无法抵消违规，重建文件哈希注册表后亦如此。
门禁入口的回归用例注入 `sys.stdout.reconfigure(encoding="utf-8")`（R4）和
`os.path.normpath(os.path.join(base, name))`（R5），逐处核对文件、行号与类别。
`print(json.dumps(...))` 是允许的 CLI JSON 输出形态，作为负控注入时门禁通过。
以下为历史账本格式及仍由回归用例验证的判据：

- `entries`（兜底存量）：`(file, rule, target, line_kind)` 节点级表项。`count` 必须**精确等于**
  实测（`>` 或 `<` 都红；归零必须删表项）；`baseline` 记录每个 `(file, rule)` 的历史最低值，
  `count` 不得高于它。R47 移除了 `hook.py` 的三处 `reconfigure`，`entries` 已归零。
- `structural`（结构性豁免，落 S3）：位置永久保留，但**理由由一条可执行 oracle 持续验证**。
  登记粒度 `(file, rule, target)`，`target` = `函数名#序数`（序数 = 该函数内 R5 命中按源码顺序
  的第几处，**不写行号**——行号会随上面任意一行改动漂移，漂移即红就把门禁变成噪音）。
  每条至少含 `file / rule / target / expr / verdict(a|b) / count_baseline / reason / oracle`，
  门禁机械校验四项：① `oracle` 指向的用例真实存在且被 `unittest` 收集（跑真实子进程，
  出现 `_FailedTest` 即「查无此例」；`oracle` 可为字符串或字符串列表，列表逐条都要收集且通过）；
  ② 该用例当前通过（rc=0）；③ 该 `(file, rule)` 实测计数不得高于 `count_baseline` 之和（未覆盖即红）；
  ④ 目标能在真实代码里定位——函数存在、该序数处确实是声明的表达式类。迁移前 15 个表项与实测
  15 处 **严格一一对应**，该批表项已在 R49 归零。
  判定的两个方向都有 oracle：`(a)` 可等价 = 在声明的子域内与 `canonical_path` 得出**同一路径
  标识**（原生形态 + 回喂 canonical 往返）且出界就分叉；`(b)` 不同域 = 证明 osnorm 根本产不出
  该处产物（例如相对键：osnorm 没有 `relpath`，`canonical_path` 对无 base 的相对路径直接拒）。
  R48 起 `verdict=a` 的 12 条公共边界抽到顶层 `subdomains`（`host-native-join`）：条目只写
  `subdomain` 名 + 本条特有理由，门禁校验名在注册表、reason 引用了它、且边界文本没有被复制
  进 reason——避免 11 条文案各自漂移。比较基准从「宿主原生串」切换到「交换形态」由
  `OSNORM_COMPARE_BASELINE=native|exchange` 控制（默认 `exchange`，两侧一起 canonical），
  保证 R49 改调用点后判据不假绿/假红；`entries` 的 `expires` 采用**收紧**口径：早于当前 dev
  轮次即红（R39 批次已在 R44–R47 迁完，不再续期）。
- 账本进 `TEMPLATE_FILES` 哈希锁定：改动账本会触发 `HASH-DIFF`，派生实例自行放宽会被
  `verify_rules --vs-template` 暴露。

## 6.6 文本编码：`encoding_guard.py`（BOM / 换行机械统一）

```bash
python3 scripts/encoding_guard.py --check            # 只报告；有发现 rc=1
python3 scripts/encoding_guard.py --check --json     # {"root","scanned","findings":[{"path","problems"}]}
python3 scripts/encoding_guard.py --fix              # 备份后剥 BOM + 统一 LF（幂等）
python3 scripts/encoding_guard.py --check --root /path/to/ws   # 诊断别的树（CI/排查用）
```

**扫什么**：`TEMPLATE_FILES`（唯一事实源 `scripts/verify_rules.py`）+ 用户可编辑清单
（`.workspace/bootstrap.json`、`WORKSPACE.md`、`TOOLS.md`、`notes/**/*.md`、任意 `*.custom.md`）。

**判什么**（只看字节，不解码）：`BOM` / 纯 `CRLF` / 纯 `CR` / 混合换行 `MIXED`。

**为什么是「一处决定 + 一键清理」而不是「报错让用户改」**：BOM 与 CRLF 都是外部工具
（记事本、PowerShell `Set-Content`、Git autocrlf）写的，用户通常不知道 BOM 是什么，
也难判断哪个编辑器会写它。所以四层分工：

| 层 | 做法 | 落点 |
|---|---|---|
| 读 | `osnorm.BOM_POLICY = "tolerate"`：`read_text(bom=None)` 剥 BOM | `scripts/osnorm.py` |
| 写 | `write_text` 固定 UTF-8 无 BOM（永不自产 BOM） | `scripts/osnorm.py` |
| 清理 | `--fix` 备份 → 剥 BOM → 统一 LF；无发现的文件一个字节都不碰 | 本脚本 |
| 门禁 | 模板仓自身 CI **阻断**；实例的 `workspace_preflight` 只 **WARN** | `ci.yml` / `workspace_preflight.py` |

`--fix` 的备份目录是 `.workspace/backup-encoding/<ts>/`（保留工作区相对路径，原始字节），
不覆盖已有备份；写盘走 `osnorm.atomic_write_bytes` 并保留原文件权限位。
`backup-*` 是递归文档扫描的旁路目录（`policy_facts._transient_dir()`），备份副本不会被
当成本仓文档，所以 `--fix` 之后再跑 `--check` 必须 rc=0；再跑一次 `--fix` 必须一个文件都不改（幂等）。

`template_sync.py --apply` 收尾会跑一次 `--check`，把「有 N 个文件带 BOM/换行问题 + 一键命令」
写进报告（`--json` 里的 `text_encoding`），**不自动改用户文件**。

## 6.7 提交前统一门禁：`check_all.py`

```bash
<venv-python> scripts/check_all.py            # = --check：只跑检查（阶段 5–17）
<venv-python> scripts/check_all.py --fix      # 先修（1–4），再查（5–15）
<venv-python> scripts/check_all.py --full     # 再加 tests + hooks-tests（16–17，约 2 分钟）
<venv-python> scripts/check_all.py --check --json | head -c 400
<venv-python> scripts/check_all.py --only encoding_check,version   # 调试单点，不是提交门
```

**为什么要它**：格式修复、注册表重建、判据检查、索引校验分散在十几个脚本里，靠人「记得逐个跑」
必然漏；本地跑一套、CI 跑另一套还会漂移。`check_all.py` 把顺序固定成一张表，本地提交前与
CI 治理 job 跑**同一条命令**。

| 序 | 阶段 | 命令 | 归类 |
|---|---|---|---|
| 1 | `encoding` | `scripts/encoding_guard.py --fix` | 仅 `--fix` |
| 2 | `registry` | `scripts/mark_rules.py registry AGENT_RULES.md` | 仅 `--fix` |
| 3 | `docs_index_fix` | `scripts/docs_index.py build` | 仅 `--fix` |
| 4 | `notes_fix` | `notes/rebuild_index.py` | 仅 `--fix` |
| 5 | `encoding_check` | `scripts/encoding_guard.py --check` | 检查 |
| 6 | `registry_check` | `scripts/mark_rules.py check AGENT_RULES.md` | 检查 |
| 7 | `verify_rules` | `scripts/verify_rules.py --workspace .` | 检查 |
| 8 | `clause_lint` | `scripts/clause_lint.py` | 检查 |
| 9 | `skill_audit` | `scripts/skill_audit.py --strict` | 检查 |
| 10 | `policy_facts` | `scripts/policy_facts.py --check` | 检查 |
| 11 | `docs_index_check` | `scripts/docs_index.py check` | 检查 |
| 12 | `notes_check` | `scripts/notes_index_check.py` | 检查 |
| 13 | `version` | `scripts/version_check.py` | 检查 |
| 14 | `sequence` | `scripts/sequence_check.py` | 检查 |
| 15 | `osnorm_gate` | `python -m unittest tests.test_osnorm_single_source` | 检查 |
| 16 | `tests` | `python -m unittest discover -s tests -p 'test_*.py'` | 仅 `--full` |
| 17 | `hooks` | `python -m unittest discover -s hooks-tests -p 'test_*.py'` | 仅 `--full` |

**为什么顺序不能重排**：修复阶段必须在检查阶段之前（否则查的是修之前的状态）；`osnorm_gate`
在 unittest 派发之前（它的职责是钉住「唯一实现」这条约束，红了就不该再往下跑全量测试）。
`sequence` 排在 `version` 之后：先确认政策/CHANGELOG/bootstrap 三元组自洽，再问「计划（`SEQUENCE.md`）
与账本是否互认」；它仍是判据检查，所以在 `osnorm_gate` 之前。实例侧 / 非模板仓没有 `.workspace/SEQUENCE.md`
（研发路线图不随模板下发），该阶段**显式 skip 且 rc=0**；但模板仓的 dev 分支删掉计划文件是 **FAIL**，
且 S10/S11 无论是否 skip 都执行。

**行为契约**（机械可判）：

- 每阶段打一行 `[ok] <stage> <秒>` / `[FAIL] <stage> <秒>`；失败时回显该阶段输出**尾部 20 行**。
- 任一阶段失败 → rc=1；`--fix` 里修复阶段失败**不短路**，后面的检查照跑（一次看到全貌）。
- `--fix` 收尾**强制复查**：修复阶段跑完后再跑一遍全部检查阶段，单独打印 `修复后复查` 段，
  末尾汇总写「修复后仍有阶段未通过：<names>」；有失败即 rc=1（修复是否收口只看这次复查）。
- `--json` 的 stdout 只有 `{"ok": bool, "stages": [{"name","ok","rc","seconds","tail"}]}`，人读进度走 stderr。
- **放行提示（只提示，不改退出码）**：全部阶段跑完后，若当前分支**有上游**且 `ahead > 0`（有未推送提交）、
  且 dev 账本 `.workspace/release_dev.json` **非空**，打印一行
  `WARN: 本轮已由三席放行，但尚未由用户放行（未 push）；全绿 ≠ 已放行`。push 永远由用户执行，
  所以「全绿但没 push」是正常中间态、不判红；但它必须出现一次，免得把三席放行读成用户放行。
  `--json` 下这行走 stderr，stdout 仍只有一个 JSON 对象；退出码不受影响。
- 子进程一律走 `osnorm.run_text`（恒捕获 + utf-8），解释器用**当前** `sys.executable`。
- **只调度，不改判据**：不解释 findings、不自动 `git commit` / `git push`、不把失败改判成通过。
- `--only a,b` 精确覆盖模式过滤（按阶段表顺序执行）——调试口；提交前只认完整三连。

**它不覆盖什么**：`scripts/release_anchor.py`（模板层改动必须进 `CHANGELOG`、tag 身份）
由 CI 的 governance/tag-gate 与 `release.py --tag` 单独调用；`docs_hit_report.py` 的命中率判据、
`docs_alias_audit.py` 的别名审计不在阶段表内
（前者的判据集与阈值是独立口径，后者按需人工触发）。

## 7. 退出码约定

| 码 | 含义 |
|---|---|
| 0 | 成功 / 达标 |
| 1 | 有 findings 或前置检查失败（可用，但需处理） |
| 2 | 参数错误 / 缺索引 / 校验失败（视脚本） |
| 3 | 需要外部条件（如安装 uv）/ stale 查询 |
| 4 | 创建或校验失败 |
| 5 | 拒绝改写（已配置的 Python 模式） |

带 `--json` 的脚本把机器可读结果放 stdout；`verify_rules.py --json <path>` 写文件；人类提示在同段 JSON 的 `hint` 字段或 stderr。



## 8. 计划数据检查与迁移

`scripts/sequence_check.py --check` 校验 JSON 权威源、Markdown 视图和 Git 历史。显式传入
`--worklist /path/to/WORKLIST.json` 校验 Dev 工作清单。只需更新视图时可运行
`--fix`。新制 dev 版本按政策版本分别计数，迭代日志用全局轮次定位。

在保护 checkout 中执行 `scripts/plan_migrate.py --check` 重放历史。
`scripts/plan_cutover.py --help` 列出配对仓、原始 WORKLIST、保护摘要和部署指针参数。

- `dev_version.py` 提供两个 dev 版本制及物理轮序校验。
- `epoch_start.py` 在正式发版并同步回 dev 后登记新 epoch 头与 `active_epoch`（默认 dry-run，`--apply` 写入，不建空 `R1` 占位；dev-only）。
- `plan_data.py` 提供严格 JSON 解析、schema 和确定性 Markdown 渲染。
- `plan_check.py` 执行结构化数据校验和视图对账。
- `plan_history.py` 检查所有 Git 父边和首次入账来源。
- `plan_migrate.py` 重放历史截点，转换受绑定的工作清单。
- `plan_cutover.py` 核验固定迁移输入、完整影子重放与同仓回退。

七份旧迭代 Markdown 保留在 `.workspace/iterations/R<round>.md`，S12 同时检查工作树和截点原字节。
迭代 JSON 视图位于 `.workspace/iterations/views/`。 `.workspace/SEQUENCE.md` 是生成视图，迁移前原件由截点 Git 对象定位。
研发数据与视图不进入模板分发清单。

R54 一次切换由 `plan_cutover.py --check --worklist <原WORKLIST.md>` 核验。
封存凭证从固定截点 Git 对象与转换器独立重建。旧侧从固定提交提取旧检查器，在旧 Git 树和原 WORKLIST 上重跑。
`--output <仓外报告>` 保存确定路径归一后的完整报告，`--old-report <仓外报告>` 将存档与完整重放对照。
判据状态允许的差异只有 S12 的历史降级。

本地整体回退以一次切换的单父提交为单位。在干净候选副本用
`plan_cutover.py --rollback-patch <切换SHA> --output <仓外补丁>` 生成完整反向补丁。
`git apply --index --check <补丁>` 验证整份补丁，应用后用 `git write-tree` 与切换父提交的 tree SHA 对账。
回退覆盖数据、视图、脚本和登记。旧 WORKLIST 的原附件始终按固定摘要保全。

`dev_version.py --check` 核对当前/指定轮次（含 `--epoch`）的政策头、计划与账本版本字段、CHANGELOG_DEV 字节及发布试算。
`main_boundary.py --check` 检查 main 不含 dev-only 路径，在 dev 明示 SKIP。
`check_all.py --check` 调度两个检查，main CI 另传受事件约束的 `--branch main`。
