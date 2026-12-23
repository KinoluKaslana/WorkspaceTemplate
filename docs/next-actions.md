# `next_actions` 契约（v1 / v2）

> 实现说明，不构成政策。`next_actions[]` 是 `--check-initialized --contract=2 --json` 的路由表。
> 政策 §0 定义按 `state` 路由，本文件记录认证器发出的动作。

## 1. 单一注册表

`scripts/certification_contract.py` 的 `ACTION_TARGETS` 定义动作和目标键的对应关系。
`scripts/workspace_preflight.py` 将这些目标与交互、命令和说明合成 `NEXT_ACTIONS`，
再派生 `NEXT_ACTION_IDS`。两处动作集合不一致时不能认证成功。
所有 emitted action 经 `_action(id)` 从注册表构造；散落字符串由契约测试报告为红。

| id | 语义 | for（精确 missing 键） | ask_user | skill | command |
|---|---|---|---|---|---|
| `activate_workspace` | 运行时绑定后把 `workspace_status` 翻为 `active` | `workspace_status` | `false` | `workspace-init` | `python3 scripts/pyenv_init.py --mode uv\|venv\|mcp --apply` |
| `configure_python` | 未配置运行时：请用户三选一后绑定 | `python_runtime` | `true` | `workspace-init` | `python3 scripts/pyenv_init.py --mode uv\|venv\|mcp --apply` |
| `rebuild_venv` | 已登记模式但 venv 目录/解释器缺失：按原模式重建 | `python_runtime.venv` | `false` | `workspace-init` | `python3 scripts/pyenv_init.py --mode uv\|venv --apply` |
| `runtime_migration_pending` | 旧 `bootstrap.python` / 旧 gate 的待迁移诊断（R5 仍 status-only，不自动迁移） | `python_runtime.local_binding` | `false` | `legacy-workspace-upgrade` | —（status-only，无命令；显式迁移入口见 §4） |
| `decide_git_repo` | 询问建仓/不建仓并写 `bootstrap.git` | `git.decision` | `true` | `workspace-init` | `python3 scripts/workspace_preflight.py --record-git initialized\|declined` |
| `decide_readme` | 建仓后询问 README 决策并记录 | `readme.decision` | `true` | `workspace-init` | `python3 scripts/workspace_preflight.py --record-readme auto\|provided\|declined` |
| `resolve_required_tool` | 确认安装或本机绑定方式，协助补齐 | `toolchain.<id>` | `true` | `workspace-init` | `python3 scripts/toolchain.py --check --json` |
| `verify_required_tool` | 先核实访问条件，仍未知时暂停并请用户协助 | `toolchain.<id>` | `false` | `workspace-init` | `python3 scripts/toolchain.py --check --json` |

以上两个工具动作针对声明版本 2。这里的 `false` 指先核实已有证据。证据仍不足时请用户协助，
不能据此推断可继续。独立检查分列 `missing` 和 `unknown`，工作区认证的 `missing` 包含两类待办键，
`next_actions` 区分处理方式。可选工具的备用说明随 warnings 返回。

全新派生副本完成仓库身份核验和 Git 决策后，用户选择新版可直接预览
`python3 scripts/toolchain_write.py enable --input <清单文件> --json`。
这是独立入口，认证器不发出 `enable` 待办。用户确认启用后按合同 2 重新认证，
用新结果替换旧的 Python 配置和激活待办。
新版激活沿用 `activate_workspace`，资格通过时 `ask_user=true`，先运行
`python3 scripts/toolchain_write.py activate --json` 预览，用户确认后运行
`python3 scripts/toolchain_write.py activate --apply --json`，无需绑定工作区 Python。

声明版本 1 保留 P1 的 `resolve_required_tool` 诊断形式（status_only、空命令），
只报告激活待完成，省略激活动作。无清单的旧实例沿用表中的 Python 激活流程。
认证协议 v1 保留旧键，协议 v2 将旧 Python 兼容动作的 `for` 前缀映射为 `toolchain`。

## 2. 不变量

同步和初始化提示消费同一份工作区认证。在读取原始 JSON 时，重复的同名字段不能相互覆盖。
同一缺项同时收到“补齐”和“核实”时，整份待办不可用，不能挑选其中之一继续。
合法旧版精简迁移提示仍按原入口展示。检查是否可信不会再次探测工具，也不会授予写权限。

- 每个缺项最多对应一条待办。`error` 状态下 `next_actions == []`，即使仍有缺项。
- 对完整的 v2 `uninitialized` 回执，若 `checks.toolchain` 同时列出 `missing` 和 `unknown`，
  每个工具 ID 只能出现一次，且两组互斥。两组合并后加上 `toolchain.` 前缀，
  应与顶层 `missing` 中的工具键一致。每个工具键恰好对应一条待办。
  缺失项对应 `resolve_required_tool`，未知项对应 `verify_required_tool`，顺序不限。
  错派或漏项时，同步报告认证不可用并提示显式复查，Coach 不注入提示。
  这项完整性检查不扩展到其他缺项、旧声明或激活资格过滤。
- `id` 使用具体动作动词（用户裁决 A），而不是 `python|git|readme` 这类裸名词；
- `for` 与 `missing[]` 里的键逐字对应；`ask_user` 为布尔；
- `ask_user=true` 标记需经用户交互确认的缺失项（Python 模式选择 / 建仓 / README）；
  `ask_user=false` 标记先核实的未知项、已有记录可机械恢复的项（venv 重建）或仅诊断项
  （旧运行时 / 旧 gate 待迁移）；后者的 `status_only=true`、`command=""`，表示 R5 不执行迁移；
- `status_only=true` 的条目只用于状态/路由展示；R5 仍**不新增**可执行迁移 action，
  `runtime_migration_pending` 继续保持 `status_only=true`、`command=""`。R4 提供的
  `--migrate-init` 是**显式 CLI**，不属于 `next_actions` 的自动执行面；
- 默认启动、coach、`template_sync.py` 与 `workspace-init` 都不会自动执行
  `--migrate-init --apply`；只有用户在 dry-run 后逐次放行才写盘；
- 基于该字段的默认行为路由由 R3 政策定义；
- 模板 origin 场景下，`_finish_certification` 把所有**普通可执行动作**的 `ask_user`
  置为 `true`（先确认用户意图）；`status_only` 动作保持原 `ask_user` 值；注册表本身
  不写死这个场景；
- action 的 `reason` 与 `summary` 同文；命令是模板，认证器不代执行；
- `--require-initialized` 只给 CI 二值，不读 `next_actions`。

## 3. 扩展流程

新增一个缺失项动作时同步修改三处，再由机械门禁校验一致性：

1. `scripts/workspace_preflight.py`：`NEXT_ACTIONS` 增条目，`missing` 处调 `_action("<id>")`；
2. 本文件 §1 表格增同一行（表格 id 集合与注册表集合逐字相等）；
3. `tests/test_init_certification.py`：注册表完整性/文档对齐/未知 id 拒绝用例。

随后重建登记：`python3 scripts/mark_rules.py registry AGENT_RULES.md`、
`python3 scripts/docs_index.py build`，跑 `python3 scripts/check_all.py --check`。

## 4. 显式迁移入口（R4 引擎 / R5 收尾，不在 `next_actions` 内）

```bash
python3 scripts/workspace_preflight.py --migrate-init --json            # dry-run，零写盘
python3 scripts/workspace_preflight.py --migrate-init --apply --json    # 用户确认后
python3 scripts/workspace_preflight.py --migrate-init --rollback <UTC> --json
```

- 默认 dry-run；`--apply` 才写盘，`manifest` 原子发布是提交点；回滚材料在
  `.workspace/.local/migrations/<UTC>/`；
- `template_sync.py` 的 `runtime_migration` 只报告 `pending` / `legacy_bootstrap_python` /
  `legacy_bootstrap_gate` / `certification_state`，`auto_migrate=false`；
- `python_mode_preserved=true` 只表示同步未改共享 `bootstrap.python`，**不是**迁移完成；
- 这组命令没有注册为 action id，也不被任何默认启动/coach/同步路径自动调用。
