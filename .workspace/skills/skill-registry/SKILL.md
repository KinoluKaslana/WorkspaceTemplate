---
name: skill-registry
description: "Use when registering, locating or validating a workspace skill, when its registry lock drifts, or before applying an explicitly authorized one-time override."
version: 1.0.0
---

# Skill 登记与校验

## 职责边界

本 skill 管登记、获取、校验和一次性放行。机械判定由 scripts/skill_audit.py 执行。类型、来源、可读根及用户授权见 AGENT_RULES.md（R37、R40、R41、R42、R43、R129、R133、R134）。

## 触发条件

新增或迁移 skill、准备按名称使用、核验外部来源、登记或锁异常时进入。

## 前置事实

从 TOOLS.md 取得工作区已配置的 Python。用户确认自定义 skill 的类型和允许读取的根。外部来源先核验 manifest 和 TOOLS 的只读事实。放行需要用户明确授权该条目的当前漂移。

## 输入输出契约

- 读：对应层的登记与锁、技能文件集合、允许读取的根、外部清单和审批证据。
- 写：明确登记时更新目标层登记和锁。用户批准后由机械入口保存一次性放行，获取时由同一入口消费。
- 报告：用返回的 code、valid、path、warning 与 override_used 判断。缺少 path 时暂停读取。

## 标准流程

使用工作区配置的解释器替换下列命令中的 python3。

    python3 scripts/skill_audit.py register demo-user-skill --type workspace-user --directory skills/demo-user-skill --keywords demo
    python3 scripts/skill_audit.py get demo-user-skill
    python3 scripts/skill_audit.py validate --json

同名条目使用命名空间限定。外部根缺失时说明如何恢复来源，由用户执行补充命令。若用户同意放行当前漂移，执行：

    python3 scripts/skill_audit.py allow demo-user-skill --reason "用户确认当前变更" --ttl 300
    python3 scripts/skill_audit.py get demo-user-skill

模板内部与工作区辅助的路由表分别由 `--sync-registry` 重建。用 `--sync-external` 对照已获准的外部清单显式更新用户级登记与对应锁。

## 失败与回滚

锁缺失、层越界或名称冲突时修正对应登记。远程缺失时恢复用户已批准的目录或子模块。Git 工作区内本地校验码不符时先报告 Git diff，再按用户授权读取。非 Git 工作区内本地漂移或远程漂移需补充授权或重新核验后显式更新锁。回滚登记时同时恢复对应的表和锁。

## 验收

运行 python3 scripts/skill_audit.py --strict。确认范围内文件各登记一次，报告包含相应层。放行依附于当前锁、文件集合及 Git revision，保存于同层的 `REGISTRY.overrides.json`。一次性放行的首次获取显示 `override_used`，重复获取按原规则校验。

## 维护

登记格式更新时同步契约、机械测试与文档。模板内部 skill 随模板同步，工作区自定义条目保留在其所属层。
