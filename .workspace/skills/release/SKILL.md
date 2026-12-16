---
name: release
description: "Use when any request asks to raise the policy version, create a release tag, publish WorkspaceTemplate, or record a dev iteration version (NN.X.Y.Z). 任何升政策版本、打 tag、发版、记 dev 四段版本的请求都必须使用。"
version: 1.2.0
---

# Release — 模板发版机械闭环

## 职责边界

- **归本 skill**：政策版本、CHANGELOG、bootstrap、生成物、账本和 tag 的顺序化发布。
- **维护者边界**：本 skill 属于 **dev-only 模板维护者流程**，不进入 `TEMPLATE_FILES`，不向用户实例分发；`main` 发布态必须移除本文件（由 `main_boundary.py` 守卫）。
- **不归**：push 与实例同步；二者由人工在本地事务全绿后执行。
- **不动**：remote、分支和提交历史；脚本绝不 push。

## 触发条件

- 进入：任何「升政策版本 / 打 tag / 发版」请求。
- **误触发例**：只改业务文档但不发版，应走对应开发流程。
- **漏触发例**：只说「把政策号改成 X.Y.Z」也属于发版，不得直接编辑。

## 前置事实（先读，不可跳过）

1. 工作树必须干净，`.workspace/releases.json` 末条必须是当前政策版本；否则阻塞。
2. 新版本必须是严格递增 semver；不成立时阻塞，不降级、不跳过。

## 输入输出契约

- 读：用户给出的版本与摘要、git 状态、政策头、bootstrap、发版账本。
- 写：仅由 `scripts/release.py` 写政策头、CHANGELOG、bootstrap、生成块、注册表、docs 索引和账本。
- 报告：dry-run 计划、11 项清单、人工 tag/push/实例同步命令。

## 标准流程（7 步，顺序固定）

```bash
.venv/bin/python -B scripts/release.py --version X.Y.Z --summary "…" --dry-run
# 人工确认后：
.venv/bin/python -B scripts/release.py --version X.Y.Z --summary "…" --apply
.venv/bin/python -B scripts/release.py --verify
.venv/bin/python -B scripts/release.py --tag X.Y.Z --apply
git push origin HEAD && git push origin vX.Y.Z
# 再按 template-update skill 从 vX.Y.Z 做实例同步
```

强制顺序：`--dry-run` → 人工确认 → `--apply` → `--verify` → `--tag --apply` → 人工 push → 实例同步。禁止手改版本号、CHANGELOG 条目或 `releases.json`；任一步失败立即停工，不许跳过继续。

## dev 发版（四段版本）

R44–R56 属于 `legacy` epoch（不回填 `epoch` 字段；R44–R53 保留全局轮次为版本首段，R54–R56 按政策版本重置 `dev_seq`）。
R56（`1.3.8.4`）占用 `3.8.4`，故 `3.8.4` 不得开启为命名 epoch；待 R56 合入 `main` 发布更高正式版本（如 `3.8.5`）并选择性同步回 `dev` 后，每个新 `epoch` 等于当前正式政策版本 `X.Y.Z`（严格高于既有已占用政策版本），轮次在 epoch 内从 `1` 起连续编号（`R1@X.Y.Z` ↔ `1.X.Y.Z`、`R2@X.Y.Z` ↔ `2.X.Y.Z`），迭代日志位于 `.workspace/iterations/<epoch>/R<n>.json`（视图位于 `.workspace/iterations/views/<epoch>/R<n>.md`）。

```bash
python3 scripts/release.py --dev --round <轮次> [--epoch <X.Y.Z>] --dry-run
python3 scripts/release.py --dev --round <轮次> [--epoch <X.Y.Z>] --apply --product-commit <完整产品提交SHA> --summary "…"
python3 scripts/release.py --dev --verify --round <轮次> [--epoch <X.Y.Z>]
```

apply 读取计划内评审记录，冻结同轮迭代 JSON 的节数与整轮摘要，写权威计划和账本并生成视图。
中断后可用 `--dev --recover` 校验备份并恢复前态。
`--dev --verify` 用与 `check_all` 相同的版本对应检查核对目标轮次（未传 `--epoch` 时默认取 `SEQUENCE.json` 的 `active_epoch`）。

## main 发布后同步 dev（禁止 `git merge main`）与 epoch 启动

`main` 正式发布（CI 绿 + tag + push）后，回 `dev` 开启下一阶段必须按以下顺序执行，**禁止 `git merge main`**（防止将 `main` 删除 dev-only 文件的提交引入 `dev` 祖先，触发 S13 红灯）：

1. 选择性同步 `main` 的发布元数据到 `dev`：`AGENT_RULES.md` 政策头、`CHANGELOG.md`、`.workspace/bootstrap.json`、`.workspace/releases.json` 以及必要的 `main` 边界/生成物同步，完整保留全部 dev-only 文件。
2. 运行 `python3 scripts/policy_facts.py --write`、`python3 scripts/mark_rules.py registry AGENT_RULES.md`、`python3 scripts/docs_index.py build` 刷新派生文件。
3. 确认上一 epoch 已无未落地 `planned` 轮次后，执行 epoch 启动脚本（先 `--dry-run`，再 `--apply`）：

```bash
python3 scripts/epoch_start.py --epoch X.Y.Z --note "承接 vX.Y.Z 发布" --dry-run
python3 scripts/epoch_start.py --epoch X.Y.Z --note "承接 vX.Y.Z 发布" --apply
```

`epoch_start.py` 只在 `.workspace/SEQUENCE.json` 写入 `active_epoch` 与新 epoch 头并重建 `SEQUENCE.md`，**不自动创建空 `R1` planned 占位**；新任务仍按 `README_DEV.md` 从 `WORKLIST` 分流排期后再建 `R1@X.Y.Z`。
`epoch_start.py` 写盘前会用 `release_dev.json` 预检首轮 `1.<epoch>` 不重号且严格高于既有轮次已占用的最高政策版本（例如 R56 落地后直接跑 `--epoch 3.8.4` 会被拒绝）。

## 发版前 dev/main 对账（5 项，逐条跑，任一不成立就不发）

1. 带上述参数的 `scripts/release.py --dev --verify` 返回 0，确认计划、账本、生成视图与版本试算一致。
2. `scripts/policy_facts.py --check` ok：政策版本字面量只出现在生成块内；dev 双账本成对且递增。
3. `scripts/version_check.py` ok：政策头 / `CHANGELOG.md` 顶层 / bootstrap 仍是**同一个三段版本**（dev 没串味）。
4. `git log --oneline <dev 基线>..HEAD` 的每个提交都能在 `CHANGELOG_DEV.md` 对应轮次里找到落点
   （找不到 = 这轮改动没被记录，补条目而不是补提交信息）。
5. `scripts/check_all.py --check` 13/13：登记、生成物、索引、条款、版本五项全绿后再 `--full`。

## 失败与回滚

| 失败特征（exit code / 输出特征） | 处置（回滚到哪个状态 + 自验命令） |
|---|---|
| `--apply` 非零 | 脚本从临时备份恢复全部事务文件；跑 `git status --short`，必须回到执行前基线 |
| 回滚后仍有差异 | 停工；用 `git diff -- <文件>` 定位，仅恢复本次差异，再重跑 dry-run；不得手改三处发版事实 |
| tag 身份校验失败 | 脚本删除刚建的本地 tag；修复后从 `--verify` 重来，不得 push |

## 验收（命令 + 期望输出，可被他人复跑）

```bash
.venv/bin/python -B scripts/release.py --verify  # 期望 exit 0
.venv/bin/python -B scripts/release.py --list    # 期望末条版本等于政策头
.venv/bin/python -B scripts/release.py --dev --verify --round <轮次> [--epoch <X.Y.Z>]
```

## 维护

- 改本 skill 后：`python3 scripts/skill_audit.py --strict`；登记重排用 `--sync-registry`。
- 同步 `.workspace/skills/REGISTRY.md` 与 `TOOLS.md`；版本历史见 `CHANGELOG.md`。
- 版本语义：PATCH=措辞；MINOR=新增步骤；MAJOR=改变发布边界。
