#!/usr/bin/env python3
"""skill_audit.py 回归（契约节 / 双登记 / 计数 / 名称集合 / --sync-registry）。

A1 完整 skill → 通过
A2 缺契约节（维护）→ 报缺节
A3 REGISTRY 计数与行数不符 → 报计数
A4 REGISTRY 名称集合与目录不符 → 报名称
A5 --sync-registry 重写表与计数后 → 审计通过
运行：python3 -B tests/test_skill_audit.py
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import osnorm  # noqa: E402
import skill_audit  # noqa: E402

SRC = Path(__file__).resolve().parent.parent

FULL = """---
name: {name}
description: "Use when testing {name}."
version: 1.0.0
---

# {name}

## 职责边界

归本 skill：测试。

## 触发条件

进入：测试。

## 前置事实（先读，不可跳过）

1. 无。

## 标准流程（一步）

```bash
true
```

## 失败与回滚

| 失败 | 处置 |
|---|---|
| 无 | 无 |

## 验收（命令 + 期望输出）

```bash
true   # 期望 exit 0
```

## 维护

- 版本历史见 CHANGELOG.md；改动后跑 skill_audit --strict。
"""


INTERNAL = ".workspace/skills/REGISTRY.md"
AUXILIARY = ".workspace/skills-local/REGISTRY.md"


def seed(ws: Path) -> None:
    (ws / "scripts").mkdir(parents=True)
    osnorm.write_text(ws / "TOOLS.md", "# tools\n", newline="lf")
    for name in ("skill_audit.py", "osnorm.py", "local_state.py", "inspect_skills.py"):
        shutil.copyfile(SRC / "scripts" / name, ws / "scripts" / name)
    for kind, relative in (("workspace-user", "skills/REGISTRY.md"),
                           ("template-auxiliary", INTERNAL), ("workspace-auxiliary", AUXILIARY)):
        reg = ws / relative
        reg.parent.mkdir(parents=True, exist_ok=True)
        osnorm.write_text(reg, skill_audit.register_text(kind, {}), newline="lf")
        osnorm.write_text(reg.with_name("REGISTRY.lock.json"), json.dumps(
            {"schema": 1, "updated_at": "2026-12-15T00:00:00+00:00", "skills": []}) + "\n")


def build(tmp: Path, skills: dict[str, str], declared: int | None = None) -> Path:
    ws = tmp / "ws"
    seed(ws)
    for name, body in skills.items():
        directory = ws / ".workspace" / "skills" / name
        directory.mkdir(parents=True)
        osnorm.write_text(directory / "SKILL.md", body, newline="lf")
        osnorm.write_text(ws / "TOOLS.md", osnorm.read_text(ws / "TOOLS.md") + f"| **{name}** | x |\n")
        rc, out = audit(ws, "register", name, "--type", "template-auxiliary", "--directory", str(directory))
        if rc:
            raise AssertionError(out)
    if declared is not None:
        reg = ws / INTERNAL
        osnorm.write_text(reg, osnorm.read_text(reg).replace(
            f"## 登记（{len(skills)} 项）", f"## 登记（{declared} 项）"))
    return ws


def register_local(ws: Path, directory: Path) -> tuple[int, str]:
    return audit(ws, "register", directory.name, "--type", "workspace-auxiliary", "--directory", str(directory))


def local_tool_row(ws: Path, name: str, directory: Path) -> None:
    path = ws / "TOOLS.md"
    content = osnorm.read_text(path)
    row = f"| **{name}** | {directory.relative_to(ws).as_posix()}/SKILL.md |\n"
    ending = "<!-- local-skills:end -->"
    if ending not in content:
        content += "\n<!-- local-skills:begin -->\n" + ending + "\n"
    osnorm.write_text(path, content.replace(ending, row + ending))


def audit(ws: Path, *args):
    p = osnorm.run_text([sys.executable, "-B", "scripts/skill_audit.py", *args], cwd=ws, errors="replace")
    return p.returncode, p.stdout


class SkillAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="skillaudit-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_a1_complete(self):
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        rc, out = audit(ws, "--strict")
        self.assertEqual(rc, 0, out)

    def test_a6_template_attachment_must_be_in_template_files(self):
        """模板层 skill 的附属文件没进 TEMPLATE_FILES → 同步会漏，审计必须拦。"""
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        ref = ws / ".workspace" / "skills" / "demo" / "references"
        ref.mkdir(parents=True)
        osnorm.write_text(ref / "notes.md", "x\n", newline="lf")
        vr = ws / "scripts" / "verify_rules.py"
        osnorm.write_text(vr, 'TEMPLATE_FILES = [".workspace/skills/demo/SKILL.md"]\n', newline="lf")
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("附属文件未进 TEMPLATE_FILES", out)
        osnorm.write_text(vr, 'TEMPLATE_FILES = [".workspace/skills/demo/SKILL.md", '
                      '".workspace/skills/demo/references/notes.md"]\n', newline="lf")
        rc, out = audit(ws, "register", "demo", "--type", "template-auxiliary",
                        "--directory", str(ref.parent), "--replace")
        self.assertEqual(rc, 0, out)
        rc2, out2 = audit(ws)
        self.assertEqual(rc2, 0, out2)

    def test_a2_missing_section(self):
        body = FULL.format(name="demo").replace("## 维护", "## 别的")
        ws = build(self.root, {"demo": body})
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("缺契约节", out)

    def test_a3_count_mismatch(self):
        ws = build(self.root, {"demo": FULL.format(name="demo")}, declared=3)
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("实际列出", out)

    def test_a4_name_mismatch(self):
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        reg = ws / INTERNAL
        osnorm.write_text(reg, osnorm.read_text(reg, bom=False, newline="preserve").replace(
            "| demo | Use when testing demo.", "| ghost | Use when testing demo."), newline="lf")
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("missing-lock", out)

    def test_a5_sync_registry(self):
        ws = build(self.root, {"demo": FULL.format(name="demo")}, declared=9)
        rc, _ = audit(ws)
        self.assertEqual(rc, 1)
        rc2, out2 = audit(ws, "--sync-registry")
        self.assertEqual(rc2, 0, out2)
        rc3, out3 = audit(ws, "--strict")
        self.assertEqual(rc3, 0, out3)
        self.assertIn("## 登记（1 项）", osnorm.read_text(ws / INTERNAL, bom=False, newline="preserve"))


    def test_a6_sync_registry_handles_non_kebab_names(self):
        """大写/下划线目录名：读得懂、写得对（不再永久 exit 1），约定问题交给 --strict 提示。

        历史：早期实现用 `[a-z0-9-]+` 匹配首列，而发现器是 `*/SKILL.md`（任意名）——
        两者不一致会让「能通过检查的名字」永久写不干净。现在解析按列结构做，
        命名约定单独提示，不再把约定问题伪装成集合不一致。
        """
        ws = build(self.root, {"Demo": FULL.format(name="Demo")})
        rc, out = audit(ws, "--sync-registry")
        self.assertEqual(rc, 0, out)
        reg = osnorm.read_text(ws / INTERNAL, bom=False, newline="preserve")
        self.assertIn("| Demo |", reg)
        rc2, out2 = audit(ws, "--strict")
        self.assertEqual(rc2, 1, out2)          # 只提示约定，不改文件
        self.assertIn("lowercase-kebab", out2)

    def test_a8_prose_mention_does_not_inflate_entry_count(self):
        """散文里提到 `.workspace/skills/x/SKILL.md` 不能虚增入口计数（只在入口节内数）。"""
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        audit(ws, "--sync-registry")
        reg = ws / INTERNAL
        text = osnorm.read_text(reg, bom=False, newline="preserve")
        osnorm.write_text(reg, text.replace("## 登记（1 项）", "正文示例：`.workspace/skills/demo/SKILL.md`\n\n## 登记（1 项）", 1), newline="lf")
        rc, out = audit(ws, "--strict")
        self.assertEqual(rc, 0, out)          # 散文里那次提及不该让计数变成 2

    def test_a9_entry_row_name_must_match_path(self):
        """首列名称与第三列路径不一致时要点名（结构化解析，而不是靠正则巧合）。"""
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        audit(ws, "--sync-registry")
        reg = ws / INTERNAL
        lock = reg.with_name("REGISTRY.lock.json")
        doc = json.loads(osnorm.read_text(lock))
        doc["skills"][0]["entry"] = ".workspace/skills/other/SKILL.md"
        osnorm.write_text(lock, json.dumps(doc))
        rc, out = audit(ws, "--strict")
        self.assertEqual(rc, 1, out)
        self.assertIn("名称与路径不一致", out)

    def test_a7_sync_registry_escapes_pipe_in_description(self):
        """描述里带竖线时不能撕开 REGISTRY 表格。"""
        body = FULL.format(name="demo").replace(
            'description: "Use when testing demo."', 'description: "Use when testing demo | pipe."')
        ws = build(self.root, {"demo": body})
        rc, out = audit(ws, "--sync-registry")
        self.assertEqual(rc, 0, out)
        reg = osnorm.read_text(ws / INTERNAL, bom=False, newline="preserve")
        self.assertIn("demo \\| pipe", reg)
        rc2, out2 = audit(ws, "--strict")
        self.assertEqual(rc2, 0, out2)


if __name__ == "__main__":
    unittest.main(verbosity=2)

LOCAL_FULL = """---
name: {name}
description: "Use when testing local {name}."
version: 1.0.0
status: {state}
---

# {name}

## 职责边界

归本 skill：测试。不归：别的。

## 触发条件

进入：测试。

## 前置事实（先读，不可跳过）

1. 无。

## 输入输出契约

- 读：无。
- 写：无。

## 标准流程（一步）

```bash
true
```

## 失败与回滚

| 失败 | 处置 |
|---|---|
| 无 | 无 |

## 验收（命令 + 期望输出）

```bash
true   # 期望 exit 0
```

## 维护

- 版本历史见 CHANGELOG.md。
"""


class LocalLayer(unittest.TestCase):
    """本地层：状态机 / 审批证据（APPROVAL.json）/ 双表登记 / kebab。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"
        seed(self.ws)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, name="demo-local", area="active", state="approved", approval=None):
        sub = {"active": "", "draft": "_drafts", "retired": "_retired"}[area]
        d = self.ws / ".workspace" / "skills-local" / sub / name
        d.mkdir(parents=True)
        body = LOCAL_FULL.format(name=name, state=state)
        # 按字节写：Windows 的 write_text 会把 \n 转成 \r\n，审批哈希是按字节算的
        (d / "SKILL.md").write_bytes(body.encode("utf-8"))
        import hashlib
        sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
        if approval is None and state == "approved":
            approval = {"approved_by": "user", "approved_at": "2026-11-10T01:00:00+08:00",
                        "approved_skill_sha256": sha, "approved_directive": "建一个 demo"}
        if approval is not None:
            osnorm.write_text(d / "APPROVAL.json", json.dumps(approval, ensure_ascii=False), newline="lf")
        if area != "draft":
            local_tool_row(self.ws, name, d)
        if state == "approved" and area == "active" and approval is not None and approval.get("approved_skill_sha256") == sha:
            rc, out = register_local(self.ws, d)
            if rc:
                raise AssertionError(out)
        return sha

    def audit(self, *args):
        r = osnorm.run_text([sys.executable, "-B", str(self.ws / "scripts" / "skill_audit.py"), *args], cwd=self.ws, errors="replace")
        return r.returncode, r.stdout + r.stderr

    def test_l1_approved_with_evidence_passes(self):
        self.add()
        self.assertEqual(self.audit("--sync-registry")[0], 0)
        rc, out = self.audit("--strict")
        self.assertEqual(rc, 0, out)

    def test_l2_approved_without_approval_file_fails(self):
        self.add(approval=None, state="approved")
        # 删除自动生成的审批文件，模拟「只把 status 改成 approved」
        (self.ws / ".workspace" / "skills-local" / "demo-local" / "APPROVAL.json").unlink()
        self.audit("--sync-registry")
        rc, out = self.audit("--strict")
        self.assertEqual(rc, 1, out)
        self.assertIn("APPROVAL.json", out)

    def test_l3_sha_mismatch_fails(self):
        self.add(approval={"approved_by": "user", "approved_at": "2026-11-10T01:00:00+08:00",
                           "approved_skill_sha256": "deadbeef", "approved_directive": "x"})
        self.audit("--sync-registry")
        rc, out = self.audit("--strict")
        self.assertEqual(rc, 1, out)
        self.assertIn("需重审", out)

    def test_l4_draft_in_routable_dir_fails(self):
        self.add(state="draft")
        rc, out = self.audit("--strict")
        self.assertEqual(rc, 1, out)
        self.assertIn("可路由目录里不能放 draft", out)

    def test_l5_draft_in_drafts_ok(self):
        self.add(area="draft", state="draft")
        self.assertEqual(self.audit("--sync-registry")[0], 0)
        rc, out = self.audit("--strict")
        self.assertEqual(rc, 0, out)

    def test_l6_sync_writes_local_table(self):
        self.add()
        self.assertEqual(self.audit("--sync-registry")[0], 0)
        reg = osnorm.read_text(self.ws / AUXILIARY, bom=False, newline="preserve")
        self.assertIn("## 登记（1 项）", reg)
        self.assertIn("| demo-local |", reg)
        self.assertIn("workspace-auxiliary | approved |", reg)

    def test_l7_non_kebab_only_fails_in_strict(self):
        self.add(name="Demo_Local")
        self.audit("--sync-registry")
        self.assertEqual(self.audit()[0], 0)
        rc, out = self.audit("--strict")
        self.assertEqual(rc, 1, out)
        self.assertIn("lowercase-kebab", out)

    def test_l8_no_local_root_changes_nothing(self):
        rc, out = self.audit("--strict")
        self.assertEqual(rc, 0, out)          # 无本地层时行为与原来一致
