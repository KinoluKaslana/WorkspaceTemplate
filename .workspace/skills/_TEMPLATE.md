---
name: <目录名，与 .workspace/skills/<dir>/ 同名>
description: "Use when <触发状态或用户话术>；不用于 <相邻职责>。<中文触发语>。"
version: 0.1.0
# 本地层（.workspace/skills-local/）必须有 status：draft|approved|deprecated|removed；模板层不需要
# status: draft
---

# <名称> — <一句话职责>

## 职责边界

- **归本 skill**：<做什么>。
- **不归**：<不做什么> → <相邻 skill / 用户自管>。
- **不动**：<不该碰的文件/状态>。

## 触发条件

- 进入：<用户话术 / 可检测状态>；
- **误触发例**：<什么情况不该走这里>（应转哪个 skill）；
- **漏触发例**：<容易被忽略的入口>。

## 前置事实（先读，不可跳过）

1. <必须成立的事实 + 从哪个文件读>；
2. <事实不成立时：阻塞 / 降级(warn+记录) / n/a —— 三选一写明>。

## 输入输出契约

- 读：<bootstrap 字段 / 文件路径 / 命令输出>；
- 写：<精确路径（逐项），不允许的写入要明说>；
- 报告：<固定字段，供验收与复跑>。

## 标准流程（N 步，顺序固定）

### 第 k 步：<名>

```bash
<可直接复制的命令>   # 参数来源：bootstrap 字段 / 用户输入 / 上一步输出
```

<该步的判定与期望输出>

## 失败与回滚

| 失败特征（exit code / 输出特征） | 处置（回滚到哪个状态 + 自验命令） |
|---|---|
| <…> | <…> |

回滚必须能自验：回滚后再跑一次验收，必须回到基线。

## 验收（命令 + 期望输出，可被他人复跑）

```bash
<命令>     # 期望：<exit code / 固定输出片段>
```

## 维护

- 改本 skill 后：`python3 scripts/skill_audit.py --strict`（含 REGISTRY/TOOLS 双登记与计数自洽）；
- 同步 `.workspace/skills/REGISTRY.md` 与 `TOOLS.md`；需要重排用 `--sync-registry`；
- 版本语义：PATCH=措辞/示例；MINOR=新增步骤或能力；MAJOR=改变职责边界或验收口径；
- 版本历史见仓库 `CHANGELOG.md`。
