---
name: release
description: "Use when any request asks to raise the policy version, create a release tag, publish WorkspaceTemplate, or record a dev iteration version (NN.X.Y.Z). 任何升政策版本、打 tag、发版、记 dev 四段版本的请求都必须使用。"
version: 1.1.0
---

# Release — 模板发版机械闭环

## 职责边界

- **归本 skill**：政策版本、CHANGELOG、bootstrap、生成物、账本和 tag 的顺序化发布。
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

R53 及以前的八条账本保留全局轮次作为版本首段。从 R54 起，版本首段按政策版本独立计数，换版重置为 1。
全局轮次独立递增，决定计划条目与迭代日志路径。

```bash
python3 scripts/release.py --dev --round 54 --dry-run
python3 scripts/release.py --dev --round 54 --apply --product-commit <完整产品提交SHA> --summary "…"
python3 scripts/release.py --dev --verify --round 54
```

apply 读取计划内评审记录，冻结同轮迭代 JSON 的节数与整轮摘要，写权威计划和账本并生成视图。
中断后可用 `--dev --recover` 校验备份并恢复前态。
`--dev --verify` 用与 `check_all` 相同的版本对应检查核对 R54。切换前用
`plan_cutover.py --check --worklist <旧WORKLIST.md>` 重放迁移和影子对照。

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
.venv/bin/python -B scripts/release.py --dev --verify --round 54
```

## 维护

- 改本 skill 后：`python3 scripts/skill_audit.py --strict`；登记重排用 `--sync-registry`。
- 同步 `skills/REGISTRY.md` 与 `TOOLS.md`；版本历史见 `CHANGELOG.md`。
- 版本语义：PATCH=措辞；MINOR=新增步骤；MAJOR=改变发布边界。
