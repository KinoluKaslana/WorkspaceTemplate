# CHANGELOG_DEV — dev 迭代记录

由 `.workspace/release_dev.json` 生成。

## 2.3.9.2（2026-12-24，R2@3.9.2）

D9 工具链重构第一阶段（8bd62e2）。统一只读检查与初始化认证，分离团队声明和本机绑定，支持确认后写入与复检。四端共用提示区分 P1 只读诊断、旧迁移与新版补齐或核实。repair4 三席同版签署 pass-with-notes，必修 0 项。

## 1.3.9.2（2026-12-17，R1@3.9.2）

D9 P1 只读工具链契约与 v1/v2 认证（两席 pass-with-notes/0、MF-01…MF-07 清零）

## 6.3.8.7（2026-12-16，R6@3.8.7）

R6@3.8.7（dev 6.3.8.7）：R6a 客户端守门通用适配（Track1/2）+ R6b gate-profile 自更新 skill + R6c skills 三层登记/REGISTER+LOCK/skill-registry gate；R6c 两席复核（reviewer-1 SOL、reviewer-3 flash；reviewer-2 PRO 按用户席位调整取消）pass-with-notes/0；R6c-3 TemplateDev 迁移完成（grill-me 整仓 submodule 8497ce43…；三层 40/12/3）。

## 5.3.8.7（2026-12-13，R5@3.8.7）

R5 v1 实迁与收尾：R5b 迁移入口/skills/TOOLS/CHANGELOG + 8 项 R5 回归；R5a 4/4 样本与主工作区迁移 20261212T171619Z（initialized、grandfathered=[]、.local BOUND）；三席 pass/0（reviewer-1 Claude medium 临时 / reviewer-2 DeepSeek high 临时 / reviewer-3 flash max；用户接受不重跑）。R6 6.3.8.7 仅计划，单独 commit。

## 4.3.8.7（2026-12-12，R4@3.8.7）

R4 v2 迁移引擎：从 v4.2 接回 manifest schema 2/dry-run/apply/rollback，修 9 项事务必修（ctx 所有权、前像哈希、gate 前像、bind 发布、manifest 提交点、gate scope、S7、4A、恢复材料）；三席 pass/0（reviewer-1 Claude 临时 / reviewer-2 DeepSeek-V4-Pro 临时 / reviewer-3 flash）；不实迁。

## 3.3.8.7（2026-12-12，R3@3.8.7）

R3 v2 政策精简与单一事实源：§0/§0.1–0.3/§16 语义不变精简（核心块 −33.3%，含独立 §0.4 为 −27.1%）；新增迁移过渡、coach B/§15、E14 合同键、skill 下沉；三席 pass/0（reviewer-1 Claude 临时 / reviewer-2 DeepSeek-V4-Pro 临时 / reviewer-3 flash）。

## 2.3.8.7（2026-12-12，R2@3.8.7）

R2c v4 认证-only：机械认证、record-git、pyenv、coach B、status-only 待迁移；三席 pass/0（reviewer-1 Claude 临时 / reviewer-2 DeepSeek-V4-Pro 临时 / reviewer-3 flash）。

## 1.3.8.7（2026-12-09，R1@3.8.7）

R1@3.8.7：dsh gate 存活证据修复——alive 心跳（分钟级节流）、gate_status 全日志扫 apply + PID 归因 + 多实例任一新鲜即 active；R114/docs 同步；三席 v3 pass，0 必修；tests 37/hooks 193/check_all 13/13。

## 4.3.8.6（2026-12-09，R4@3.8.6）

R4@3.8.6 D8：find_valid 按 revoked id 整组跳过；单条 revoke 后 invalid、多委托最新有效；d11 回归；CHANGELOG/rule-clauses 同步；三席 pass 必修 0（reviewer-1 临时 deepseek-v4-pro 替代）。

## 3.3.8.6（2026-12-09，R3@3.8.6）

R3@3.8.6 D6：R35-C1 台账 open→fixed（R39b 30e6e2b，append-only 保留原 open）；新增回归 pin（旧实现红/当前绿）；CHANGELOG/rule-clauses 同步；三席 pass-with-notes/pass 必修 0。

## 2.3.8.6（2026-12-09，R2@3.8.6）

R2@3.8.6 D4：83 处 advisory stdout 收敛到 osnorm.emit_stdout（23 文件）；CHANGELOG 留痕、delegations check ASCII fallback、测试夹具私有树隔离；三席三轮 pass-with-notes/ pass 必修 0。

## 1.3.8.6（2026-12-08，R1@3.8.6）

R1@3.8.6 C11：发布锚 .github/scripts/release_anchor.py 迁移为 scripts/release_anchor.py 并纳入 TEMPLATE_FILES；release.py --tag、CI、tests、docs 改走分发路径；脚本改用 osnorm。三席 R1 pass-with-notes 必修 0。

## 1.3.8.5（2026-12-08，R1@3.8.5）

R1@3.8.5 CI 双红修复：tag/CI 的 detached HEAD 不再加载 DEV_ONLY plan_*；dev epoch 首轮测试夹具改用 resolve_dev_round/iteration_relpath；三席 R3 pass-with-notes 必修 0。

## 1.3.8.4（2026-12-07，R56）

R56 3.8.4 选择性同步 + SEQUENCE/iterations/ledger/S1–S13 epoch 重构 + epoch_start.py（只写头）+ dev-only/main 边界加固；R56b2 三席 pass-with-notes，必修 0。

## 1.3.8.3（2026-12-07，R55）

R55 dev 同步 3.8.3 + 版本校准去硬编码 + README_DEV/任务机制；R55a2 三席 pass-with-notes，必修 0。

## 1.3.8.2（2026-12-06，R54）

R54 四文件结构化计划一次切换 + dev 版本号对应 + dev/main 边界（P0.4b 三席通过，必修 0）。

## 53.3.8.2（2026-11-28，R53）

R53 hotfix：Windows CI 六红归零——no-git 夹具 onexc（WinError 5 只读对象）、gitignore 恒 LF 追加（产品侧 CRLF 缺陷）、原子写并发定性（写侧 replace 预算耗尽，无撕裂读，原地写负控必红）、S5 显式工作清单双拼写（绝对缺失必红不弱化）、CI 8.3 短名四修、hooks 九项路径断言对齐。取版=修补后取 flash（用户裁决）；热修锚 dfeca8b、二修 0df25f3；v65 三席 pass 必修 0；Windows 3.12 同配置全量留 CI 验收。

## 51.3.8.0（2026-11-27，R51）

R51 闸门转 blocking（空白名单）：新增违规直接红且逐处定位，allowlist 空白名单，抬 baseline 不可解红。取版 gpt+四轮修补（含 ASTRA 完备性审查四必修）；v63 三席 pass-with-notes；Windows 原生复跑。

## 50.3.8.0（2026-11-26，R50）

R50 真机闭环+治理单源：C6 Windows 五项真机复验、C10 dsh 双证（gate.log 不参与活跃判断）、C2 bootstrap.gate 可恢复迁移、C3 缺账本语义限定、C4 同步后派生登记、C7 候选列表、C9 归档测试。取版 gpt+汇总席裁决修补；v59 三席 pass；Windows 原生 dsh 端到端（便携 node+dsh 真机会话）。

## 49.3.8.0（2026-11-26，R49）

R49 R5 语义迁移（账本归零）：15 处迁移（12 normpath_join→交换形态 + 3 relpath_sep_key→新键）、逐项删 structural、比较两侧统一盘符/分隔符口径、wtarget 恢复无盘契约。取版 gpt + 汇总席裁决修补；真 Windows SidecarCompatR48 10/10、双端键集合逐字相同；v58 三席 pass。

## 48.3.8.0（2026-11-25，R48）

R48 R5 迁移前置（只建判据不改调用点）：比较基准统一开关（非法值 fail-closed）、sidecar 三段兼容读、gate_key oracle 四条、12 条 a 类具名 subdomain、expires=R39 过期判定、C5/C8 收敛。取版 flash + 汇总席裁决修补；v56 三席 pass-with-notes + SOL 必修 illegal 子例由二修席补入。

## 47.3.8.0（2026-11-25，R47）

R47 stdio 三件套（R4 归零）：osnorm 新增 read_stdin_text/emit_stdout/emit_stderr（OSNORM_API 2→3）、删除 hook.py reconfigure 三行、收敛 print(json.dumps) 散点、账本 entries 3→0。取版 gpt + 汇总席签名修补；v55 三席通过 + 真 Windows ①②④ 原生复跑全过。

## 46.3.8.0（2026-11-24，R46）

R46 计划↔账本互校机制（S1–S13，R46a–R46g）：sequence_check.py 以第二实现为基线重做 S1–S11（git 历史锚、三席确认、_DEV 分支归属、远端锚）；新增 S12 迭代日志冻结锚（release.py --dev 写 iterations/iterations_sha256，落地后回改=红；未入账轮次豁免）与 S13 §1 landed 行整行冻结（append-only rows，含 S13 建前合法改写的代码白名单）；check_all 收尾打印「三席放行 ≠ 用户放行」WARN（不改退出码）；SEQUENCE.md 补 §4.1 锚分层威胁模型与迭代日志边界。三席核验 v54 + v54b 轻量复核通过。

## 44.3.8.0（2026-11-23，R44）

> 收录轮次 **R35–R44**（用户裁决）。dev 基线 = v3.8.0 之后的 14 个提交（`01c0966..e3ec3a5`，2026-11-18 → 11-23）。
> 本条目同时承接原 `CHANGELOG.md` 的 `## Unreleased` 段（main 只保留已发布版本）。
> 每节标注来源提交；轮次标签只出现在提交信息自己写明的场合（R38/R39b/R40/R41/R42a/R42b/R43、R34-C1..C5），
> 未写轮次的提交按主题归纳，不补编号。

### 1. doc-fact 生成器 + 发版机械闭环 + 事务级回滚（`9008294` → `18495b1`，随 3.8.0 正式发布）

- `scripts/policy_facts.py`：事实只在权威源维护，文档里的对应文字整段渲染进 `<!-- gen:policy-facts:begin/end -->`；
  版本字面量按**位置**判定（生成块内唯一合法 / `<!-- history:x.y.z -->` 已登记历史 / 其余不判）。
- `scripts/release.py`：`--dry-run` / `--apply` / `--verify` / `--tag` / `--list`；`--apply` 按序写政策头 →
  `CHANGELOG` 行首条目 → bootstrap → 生成块 → 条款注册表 → docs 索引 → 发版账本，全程事务化 + 临时备份回滚。
- 硬约束：只能升不能降、工作树不干净拒绝、绝不 commit/push/自动打 tag。
- 账本 `.workspace/releases.json` 与判据「账本末条 == 政策头」：手改版本号必红，除非连账本一起改写（留痕可见）。
- 事务缺陷修复：账本追加排到所有写盘之后（否则每次合法发版都报 `HASH-DIFF releases.json` 假红）；
  `restore()` 改 best-effort 逐文件恢复，输出「未恢复清单 + 每项原因 + 原始异常」。

### 2. Windows 跨系统兼容（`01c0966`，提交信息记 R34-C1..C5 与 R37 系列）

- 编码：子进程统一 UTF-8 + `errors=replace`，注入 `PYTHONUTF8` / `PYTHONIOENCODING`，消除 GBK 解码与 `stdout=None`。
- 路径族：支持 `C:\`、`C:/`、`/c:/`、UNC、WSL UNC，保留盘符并归一斜杠。
- 原子写：`os.replace` 只对 `PermissionError` 退避（≤2s），保持原子性。
- `release_anchor` 在 Windows 下正确取 tag；hooks 的 reads 字典键统一为工作区相对 POSIX 路径（修 `KeyError: AGENT_RULES.md`）。
- 新增 `tests/test_windows_compat.py`（+23 例）；平台相关假设改为平台无关断言。

### 3. osnorm 归一化层：地基、门禁与迁移（R38，`148615b` / `1c0cb8b` / `04684f3` / `8788afd`）

- `scripts/osnorm.py`：平台探测、路径族、`canonical_path`、`read_text`/`write_text`（UTF-8 + 换行契约）、
  `read_bytes`/`write_bytes`、`run_text`（恒捕获 + UTF-8 env）、`replace_retry`（WinError 5/32/33 退避）、
  `atomic_write_text`、`configure_stdio`。
- 金表 `tests/test_osnorm_cases.json` + 9 条性质 + R1–R9 AST 门禁 + 存量违规 allowlist。
- 迁移计数从「上限」改为 **exact + baseline 双校验**：count 必须等于实测，且不得高于历史最低值（堵 count 注水）。
- 账本纳入 `TEMPLATE_FILES` 哈希锚（用户裁决方案 C）：抬高账本必留 `HASH-DIFF`；`docs/tools.md` §6.5 口径同步。
- I/O 组 10 个脚本迁移（违规 761 → 670），CLI 输出与退出码逐字一致（characterization）。

### 4. BOM 策略机械化 + `encoding_guard`（`0fb966c`）

- `osnorm` 增 `BOM_POLICY="tolerate"`：`read_text(bom=None)` 按策略剥 BOM；`write_text` 固定无 BOM。
- 新增 `scripts/encoding_guard.py`：`--check` 报 BOM/CRLF/混合换行，`--fix` 剥 BOM + 统一 LF，
  改前备份到 `.workspace/backup-<ts>-encoding/`，幂等（干净树连跑两次零字节改动）。
- 接线：preflight `text_encoding`（WARN）、CI 对模板仓阻断、`template_sync` 收尾跑 `--check`。
- 修 pre-existing 缺陷：`bootstrap.json` 带 BOM 时 `policy_facts` 曾判 `workspace-status-unknown`；
  `notes_index_check` 曾把「距今 N 天」写进索引而隔天必红。

### 5. 提交前统一入口 + 扫描范围收口（`30e6e2b`，含 R39b）

- 新增 `scripts/check_all.py`：修复阶段 4 个 → 检查阶段 10 个（`--full` 再加 tests / hooks-tests）；
  `--json` 输出 `{"ok","stages"}`；**只调度，不 commit/push、不改判据**。
- `--fix` 收尾**强制复查**：修完再跑一遍全部检查阶段，单列「修复后仍有阶段未通过」，有失败即 rc=1。
- 新增模板层 skill `.workspace/skills/commit-gate/SKILL.md`：`git commit` 前强制 `--fix` → `--check` → `--full`。
- CI 治理 job 改用 `check_all.py --check`，本地与 CI 跑同一条命令。
- **R39b 扫描收口**：`policy_facts._iter_md()` 不再拿 `rglob("*.md")` 把旁路目录当本仓文档——
  跳过逻辑收敛成模块级 `TRANSIENT_DIR_PATTERNS` + 单一函数 `_transient_dir()`
  （`.git`、`.venv*`、`__pycache__`、`node_modules`、`.hook-state`、`.workspace/.local`、`backup-*`、`sandbox-*`、`*.egg-info`）。

### 6. 剩余脚本迁移完成（R40，`728b7e9`）

- `template_sync` / `release` / `local_state` / `gate_status` / `workspace_preflight` / `pyenv_init` /
  `docs_index` / `secret_scan` 共 84 处迁到 osnorm，scripts 违规清零（670 → 586）。
- osnorm 补两条「与 `open(...,'w')` 等价」的硬约束：只读目标先查 `os.access` 并抛 `PermissionError`；
  既有权限位随内容保留（避免 0644 治理文件被 `mkstemp` 的 0600 取代）。
- `check_all --fix` 幂等（内容未变不写盘）；commit-gate 阶段数改为 `--check` 10 / `--fix` 14 / `--fix --full` 16。

### 7. hooks 经装载器使用 osnorm（R41，`4eecb83` / `d29f16a`）

- 新增 `.workspace/hooks/osnorm_loader.py`：候选 ① hook 自身树 → ② `ws_root/scripts` → ③ fail-closed；
  只接受普通文件（拒 symlink）；同进程只解析一次并记指纹（path+size+mtime_ns+sha256），变化即
  `changed-after-load`；`OSNORM_API=1` 必选；① 存在但损坏一律拒绝、不回退 ②。
- fail-closed 包络：仅 `pre_write` / `pre_bash` 输出
  `hookSpecificOutput.{hookEventName=PreToolUse, permissionDecision=deny, permissionDecisionReason}`，其余事件 advisory。
- hooks 违规 67 → 18 处；`osnorm.py` 在 `TEMPLATE_FILES` 里前移到 hooks 之前（同步先落实现、再落使用者）。
- `d29f16a`：`test_unreadable` 平台分列——POSIX 用 `chmod 000`，Windows 用 `icacls <file> /deny <DOMAIN\USER>:(RD)`
  （实测 `(R)` 会连 `READ_CONTROL` 一起拒、DACL 修不回来）；删掉打不到子进程的注入兜底（那条绿是假证据）。

### 8. 测试侧严格读法（R42a/R42b，`dd23fd8` / `c00c287`）

- 规则：测试一律 `osnorm.read_text(bom=False, newline="preserve")` 或 `read_bytes`，**不得**继承产品的宽容策略
  （默认形态会剥 BOM、归一换行，产品开始写 BOM/CRLF 时测试照样绿）。
- 证伪（同一注入，迁移前红 / 迁移后绿）：`gate_status` 写 JSON 加 `\ufeff` → 迁移前 `FAILED (errors=4)`；
  `template_sync` MANIFEST 写 CRLF → `FAIL test_apply_writes_manifest_sections`（本版补了首行逐字与无 `\r` 两条断言）。
- 33 个测试文件、519 处迁移完；allowlist 账本 537 → 272 → 18（tests 清零，只余 hooks）。

### 9. hooks R5 结构性豁免（R43，`e094a85`）

- `tests/osnorm_allowlist.json` 升 v2，新增 `structural` 段：登记粒度 `(file, rule, target)`，
  `target` = `函数名#序数`（不写行号——行号会因无关编辑漂移，实测插入一行后 15 条一起翻红），
  每条带 `verdict(a|b)` / `oracle` / `count_baseline` / `reason`。
- 门禁机械校验四条：① oracle 指向的用例存在且被收集；② 该用例当前通过；③ 该 `(file, rule)` 实测计数不高于
  `count_baseline` 之和；④ target 能在真实代码里定位（函数存在 + 该序数处确是声明的表达式类）。
- 逐条判定：12 处 (a) 可等价（`join` + `normpath`，子域 = host 原生 POSIX 绝对 base + 不逃逸段、无盘符/设备名/反斜杠），
  3 处 (b) 不同域（`gate_key` / `_recent_files` / `_scan_hashes` 产**相对键**：osnorm 没有 `relpath`，
  `canonical_path` 只产绝对交换路径、对无 base 的相对路径直接抛 `PathFormError`）。
- 账本总数守恒：`entries` 3（`hook.py` 的 R4）+ `structural` 15 = 18 处，不靠删条目清零；hooks 行为零改动。

### 10. 路径折叠：变换层 `collapse_path`（R44a，`e3ec3a5`）

- `scripts/osnorm.py` 新增公开函数 `collapse_path(p)`：单入单出、纯词法、不抛、不认平台。
  消 `''`/`.` 段、并多余 `/`、去尾斜杠（根除外）；`..` 可消则消，绝对形态折到根即停，相对形态保留前导 `..`。
- `canonical_path` 内部**不再自己折叠**，一律委托 `collapse_path`；它只做形态判定、平台语义
  （盘符大写 / UNC / file-url / 保留名）、组装与 base 逃逸判定。
- 收益：`..` 折叠从三份（`_norm_posix_abs` / `_norm_drive` / `_norm_unc` / `_join_relative` 各一套，
  且语义不一致）合为一份；UNC 的手写循环只剩 share 越界判定。
- 冻结证据：24 输入 × 4 组 base 共 96 组，`canonical_path` 输出与改前**逐条相同（差异 0）**。
- 三份规则不一致处显式钉住：盘符族 `'C:/a/../../x' -> 'C:/x'`（静默折到根）；
  UNC 族 `'//h/s/../x' -> PathFormError`（越 share 即抛）。
- `OSNORM_API` 1 → 2；`.workspace/hooks/osnorm_loader.py` 的期望常量同批改为 2。
- 测试：tests 486 → 493（collapse 金表 13 条 + 幂等 / 不抛 / 两条语义钉住）。

### 覆盖边界（本条目刻意不写的东西）

- 只写**已合入 dev** 的提交；`R44` 在 `AGENT_RULES.md` 里是条款 ID（与轮次无关），
  因此本条目用提交号与主题指代该轮（R44a = `e3ec3a5`），不靠轮次编号识别。
- dev 版本 `44.3.8.0` 不对应任何 tag；政策头仍是 `3.8.0`。
- 未决（沿用 3.8.0 的已知未决，本轮未处理）：测试侧取数逻辑与生产侧并存（正则已单源、取数未单源）；
  回滚后只读文件仍保持 `444`；`gate_status.py` 的 scope 算法与 `gate_core` 仍有分叉。

## 账本字段

### R2@3.9.2

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-24"`

- **dev_seq** `2`

- **epoch** `"3.9.2"`

- **files_sha256** `null`

- **iterations** `7`

- **iterations_sha256** `"5809572588a77c71fe4df1b452a5dfafa155522042e2eabfd0781d41d77aa239"`

- **policy_version** `"3.9.2"`

- **round** `2`

- **tag** `null`

- **version** `"2.3.9.2"`

- **version_rule** `"per-release"`

### R1@3.9.2

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-17"`

- **dev_seq** `1`

- **epoch** `"3.9.2"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"87cdee9627ac90f702189e28278d1c329aa6d8c8e137c18ef627de537c7c68a1"`

- **policy_version** `"3.9.2"`

- **round** `1`

- **tag** `null`

- **version** `"1.3.9.2"`

- **version_rule** `"per-release"`

### R6@3.8.7

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-16"`

- **dev_seq** `6`

- **epoch** `"3.8.7"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"1a1fbcecfe3ddc4e4796d5be73317141926232560681a1478df0c1f973474bf6"`

- **policy_version** `"3.8.7"`

- **round** `6`

- **tag** `null`

- **version** `"6.3.8.7"`

- **version_rule** `"per-release"`

### R5@3.8.7

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-13"`

- **dev_seq** `5`

- **epoch** `"3.8.7"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"fcd6dec9a4592478659d877672dd7fd3c52d7a8caed7c1e21a57bf9f74a876e9"`

- **policy_version** `"3.8.7"`

- **round** `5`

- **tag** `null`

- **version** `"5.3.8.7"`

- **version_rule** `"per-release"`

### R4@3.8.7

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-12"`

- **dev_seq** `4`

- **epoch** `"3.8.7"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"94d81538b2cb8abf9d7ccb6bffdba4bcfebcbd76fdf9f08eabf7bbf54eb95ae6"`

- **policy_version** `"3.8.7"`

- **round** `4`

- **tag** `null`

- **version** `"4.3.8.7"`

- **version_rule** `"per-release"`

### R3@3.8.7

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-12"`

- **dev_seq** `3`

- **epoch** `"3.8.7"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"dcd8361d901c24b7b4540fa1a09deabfba03fa4e93261d8e58e2bad2020bd5c3"`

- **policy_version** `"3.8.7"`

- **round** `3`

- **tag** `null`

- **version** `"3.3.8.7"`

- **version_rule** `"per-release"`

### R2@3.8.7

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-12"`

- **dev_seq** `2`

- **epoch** `"3.8.7"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"76ac134e3b6afd09533a356e2ec14e485c90f38b8b36472160cb2e82d8e3d723"`

- **policy_version** `"3.8.7"`

- **round** `2`

- **tag** `null`

- **version** `"2.3.8.7"`

- **version_rule** `"per-release"`

### R1@3.8.7

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-09"`

- **dev_seq** `1`

- **epoch** `"3.8.7"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"7b36eec5ba53ed62ca2454cc15b830c98f32579a6fac170b264c25cc47f51888"`

- **policy_version** `"3.8.7"`

- **round** `1`

- **tag** `null`

- **version** `"1.3.8.7"`

- **version_rule** `"per-release"`

### R4@3.8.6

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-09"`

- **dev_seq** `4`

- **epoch** `"3.8.6"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"dee4169a50c35eb3fe1e0a4051c7aba8fe3d6d720fd260e639336294c207883b"`

- **policy_version** `"3.8.6"`

- **round** `4`

- **tag** `null`

- **version** `"4.3.8.6"`

- **version_rule** `"per-release"`

### R3@3.8.6

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-09"`

- **dev_seq** `3`

- **epoch** `"3.8.6"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"d2e8f5540377fa78700be509927bc830cf0ca23d518a0cf3ac3bc2f1678c59aa"`

- **policy_version** `"3.8.6"`

- **round** `3`

- **tag** `null`

- **version** `"3.3.8.6"`

- **version_rule** `"per-release"`

### R2@3.8.6

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-09"`

- **dev_seq** `2`

- **epoch** `"3.8.6"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"de8e9b6ec4f6daffc98a0e26228515cd02d4b7882984536ca9100623f114a1c1"`

- **policy_version** `"3.8.6"`

- **round** `2`

- **tag** `null`

- **version** `"2.3.8.6"`

- **version_rule** `"per-release"`

### R1@3.8.6

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-08"`

- **dev_seq** `1`

- **epoch** `"3.8.6"`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"7849acd0f55943982de9ce35a5a1c3976446b1ed0eb1cf3e4447ecaa50d9db53"`

- **policy_version** `"3.8.6"`

- **round** `1`

- **tag** `null`

- **version** `"1.3.8.6"`

- **version_rule** `"per-release"`

### R1@3.8.5

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-08"`

- **dev_seq** `1`

- **epoch** `"3.8.5"`

- **files_sha256** `null`

- **iterations** `3`

- **iterations_sha256** `"c31737a0c1d01fc1edd4c57a80490865614ee2197185fa139ab6c9e3b0439ee7"`

- **policy_version** `"3.8.5"`

- **round** `1`

- **tag** `null`

- **version** `"1.3.8.5"`

- **version_rule** `"per-release"`

### R56

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-07"`

- **dev_seq** `1`

- **files_sha256** `null`

- **iterations** `2`

- **iterations_sha256** `"6bca9380a8d8ef6e7c567acd8a0b76180e001f612a223f00dae133b4f1fdadf3"`

- **policy_version** `"3.8.4"`

- **round** `56`

- **tag** `null`

- **version** `"1.3.8.4"`

- **version_rule** `"per-release"`

### R55

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-07"`

- **dev_seq** `1`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"75b4abb6a2cbc39580d21545e86e59ad45b8393cd977c2dbf883f72262bf268a"`

- **policy_version** `"3.8.3"`

- **round** `55`

- **tag** `null`

- **version** `"1.3.8.3"`

- **version_rule** `"per-release"`

### R54

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-12-06"`

- **dev_seq** `1`

- **files_sha256** `null`

- **iterations** `1`

- **iterations_sha256** `"ec2cf54e03d69d55f3b6b59515ed11b31ed096b721a749cec6a669ec40c2e9c5"`

- **policy_version** `"3.8.2"`

- **round** `54`

- **tag** `null`

- **version** `"1.3.8.2"`

- **version_rule** `"per-release"`

### R53

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-11-28"`

- **dev_seq** `null`

- **files_sha256** `{"AGENT_RULES.md": "5b15291bc715f58a", "CHANGELOG_DEV.md": "644d06646f1aeb6b"}`

- **iterations** `4`

- **iterations_sha256** `"d0a863d0f6dedc685f3c7e05f17ffc36a437ef5c4911cfecc1b3cabde4ace3af"`

- **policy_version** `null`

- **round** `53`

- **tag** `null`

- **version** `"53.3.8.2"`

- **version_rule** `null`

### R51

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-11-27"`

- **dev_seq** `null`

- **files_sha256** `{"AGENT_RULES.md": "c84751c0a66dfe46", "CHANGELOG_DEV.md": "702ea836cd605a49"}`

- **iterations** `6`

- **iterations_sha256** `"289940f7c63525b272cd43352e051776bd9bfb668edde731038a3850ea59e36b"`

- **policy_version** `null`

- **round** `51`

- **tag** `null`

- **version** `"51.3.8.0"`

- **version_rule** `null`

### R50

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-11-26"`

- **dev_seq** `null`

- **files_sha256** `{"AGENT_RULES.md": "c84751c0a66dfe46", "CHANGELOG_DEV.md": "102db0433f291eff"}`

- **iterations** `4`

- **iterations_sha256** `"2ae1bf31ccf6b502bdc5c35682798ec00a38dc38270c4233578707a57fd96950"`

- **policy_version** `null`

- **round** `50`

- **tag** `null`

- **version** `"50.3.8.0"`

- **version_rule** `null`

### R49

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-11-26"`

- **dev_seq** `null`

- **files_sha256** `{"AGENT_RULES.md": "0ffb5264ca8382d1", "CHANGELOG_DEV.md": "a02f6304b8ecde6e"}`

- **iterations** `3`

- **iterations_sha256** `"7114d0aea3762d42395d71e22e77429aa8e63f30fd6e8bf934bf21b53fa4b9fd"`

- **policy_version** `null`

- **round** `49`

- **tag** `null`

- **version** `"49.3.8.0"`

- **version_rule** `null`

### R48

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-11-25"`

- **dev_seq** `null`

- **files_sha256** `{"AGENT_RULES.md": "0ffb5264ca8382d1", "CHANGELOG_DEV.md": "bbd57ffe4e3872f4"}`

- **iterations** `4`

- **iterations_sha256** `"9691dc101604c3d3b4483d166b4cf27fa9fad5b19114ce026aa33ad2e5ae3727"`

- **policy_version** `null`

- **round** `48`

- **tag** `null`

- **version** `"48.3.8.0"`

- **version_rule** `null`

### R47

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-11-25"`

- **dev_seq** `null`

- **files_sha256** `{"AGENT_RULES.md": "0ffb5264ca8382d1", "CHANGELOG_DEV.md": "dfbfffb3c1ddbe12"}`

- **iterations** `3`

- **iterations_sha256** `"961310b5f8296606b7c2a70b61877f06da4b7d781efe70b583243c41b6206351"`

- **policy_version** `null`

- **round** `47`

- **tag** `null`

- **version** `"47.3.8.0"`

- **version_rule** `null`

### R46

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-11-24"`

- **dev_seq** `null`

- **files_sha256** `{"AGENT_RULES.md": "0ffb5264ca8382d1", "CHANGELOG_DEV.md": "a59ba0f035eab01a"}`

- **iterations** `7`

- **iterations_sha256** `"06d002bec3e198a23e30362a8b3aadaedafa8faaac96dc2bf464f652fbbf6a46"`

- **policy_version** `null`

- **round** `46`

- **tag** `null`

- **version** `"46.3.8.0"`

- **version_rule** `null`

### R44

- **summary** 同上对应版本正文

- **commit** `null`

- **date** `"2026-11-23"`

- **dev_seq** `null`

- **files_sha256** `{"AGENT_RULES.md": "0ffb5264ca8382d1", "CHANGELOG_DEV.md": "2054f994a36890f0"}`

- **iterations** `null`

- **iterations_sha256** `null`

- **policy_version** `null`

- **round** `44`

- **tag** `null`

- **version** `"44.3.8.0"`

- **version_rule** `null`
