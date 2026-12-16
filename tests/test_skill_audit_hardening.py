#!/usr/bin/env python3
"""skill_audit / template_sync 加固回归（列席评审发现的加固项）。

覆盖：退役路径、状态不默认、CRLF 审批哈希、评审产物越界、计数缺失不静默、
重复节、旧标题兼容、非 ASCII 目录名、空目录拒绝清表、TOOLS 本地块、--tools-snippet 余量提示。
运行：python3 -B tests/test_skill_audit_hardening.py
"""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import osnorm  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_skill_audit import AUXILIARY, INTERNAL, FULL, audit, build, local_tool_row, register_local  # noqa: E402

LOCAL_FULL = FULL.replace('version: 1.0.0', 'version: 1.0.0\nstatus: {status}') + "\n## 输入输出\n\n读：测试资料。\n"


def add_local(ws: Path, name: str, status: str = "approved", area: str = "", raw: bytes | None = None) -> Path:
    d = ws / ".workspace" / "skills-local" / (f"{area}/" if area else "") / name
    d.mkdir(parents=True)
    body = raw if raw is not None else LOCAL_FULL.format(name=name, status=status).encode("utf-8")
    (d / "SKILL.md").write_bytes(body)
    return d


def approve(d: Path, body: bytes, **over) -> None:
    ev = {"approved_by": "user", "approved_at": "2026-11-10T00:00:00",
          "approved_directive": "照做", "approved_skill_sha256": hashlib.sha256(body).hexdigest()}
    ev.update(over)
    osnorm.write_text(d / "APPROVAL.json", json.dumps(ev, ensure_ascii=False), newline="lf")


def registry_text(ws: Path) -> str:
    return osnorm.read_text(ws / INTERNAL, bom=False, newline="preserve")


class Hardening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="hard-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_t1_retired_path(self):
        """退役项登记路径必须是 _retired/。"""
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        retired = add_local(ws, "old-one", status="deprecated", area="_retired")
        local_tool_row(ws, "old-one", retired)
        self.assertEqual(register_local(ws, retired)[0], 0)
        rc, out = audit(ws, "--sync-registry")
        self.assertEqual(rc, 0, out)
        lock = (ws / AUXILIARY).with_name("REGISTRY.lock.json")
        self.assertIn(".workspace/skills-local/_retired/old-one/SKILL.md", osnorm.read_text(lock))

    def test_t2_status_not_defaulted(self):
        """活跃区 status 缺失不再默认成 draft。"""
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        body = FULL.format(name="d1").encode("utf-8")
        d = add_local(ws, "d1", raw=body)
        approve(d, body)
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("status 缺失或非法", out)

    def test_t2b_deprecated_in_active(self):
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        d = add_local(ws, "d2", status="deprecated")
        approve(d, (d / "SKILL.md").read_bytes())
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("只能是 approved", out)

    def test_t3_crlf_hash(self):
        """审批哈希按字节：CRLF 文件不应因换行归一化而假失配。"""
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        body = LOCAL_FULL.format(name="crlf", status="approved").replace("\n", "\r\n").encode("utf-8")
        d = add_local(ws, "crlf", raw=body)
        approve(d, body)
        audit(ws, "--sync-registry")
        rc, out = audit(ws)
        self.assertNotIn("approved_skill_sha256", out)

    def test_t4_artifact_escape(self):
        """评审产物必须是工作区内相对路径。"""
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        body = LOCAL_FULL.format(name="esc", status="approved").encode("utf-8")
        d = add_local(ws, "esc", raw=body)
        approve(d, body, approved_directive=None, review_artifact="/etc/hosts")
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("approved_directive", out)

    def test_t5_missing_count(self):
        """计数行缺失必须报，而不是静默跳过。"""
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        reg = ws / INTERNAL
        osnorm.write_text(reg, osnorm.read_text(reg, bom=False, newline="preserve").replace("## 登记（1 项）", "见下表"), newline="lf")
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("缺计数", out)

    def test_t6_duplicate_section(self):
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        reg = ws / AUXILIARY
        osnorm.write_text(reg, osnorm.read_text(reg) + "\n## 登记（0 项）\n")
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("多个", out)

    def test_t7_heading_suffix(self):
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        path = add_local(ws, "old-one", status="deprecated", area="_retired")
        local_tool_row(ws, "old-one", path)
        self.assertEqual(register_local(ws, path)[0], 0)
        reg = ws / AUXILIARY
        osnorm.write_text(reg, osnorm.read_text(reg).replace("## 登记（1 项）", "## 登记（1 项） · 辅助层"))
        rc, out = audit(ws)
        self.assertEqual(rc, 0, out)

    def test_t8_unicode_name(self):
        """非 ASCII 目录名不该让 --sync-registry 永久失败。"""
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        add_local(ws, "示例技能", status="draft", area="_drafts")
        rc, out = audit(ws, "--sync-registry")
        self.assertEqual(rc, 0, out)

    def test_t9_refuse_wipe(self):
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        path = add_local(ws, "precious", status="deprecated", area="_retired")
        self.assertEqual(register_local(ws, path)[0], 0)
        (path / "SKILL.md").unlink()
        reg = ws / AUXILIARY
        before = osnorm.read_bytes(reg)
        rc, _ = audit(ws, "--sync-registry")
        self.assertEqual(rc, 4)
        self.assertEqual(before, osnorm.read_bytes(reg))

    def test_t10_tools_block(self):
        """TOOLS 本地块：块外的同名行不算登记。"""
        ws = build(self.root, {"demo": FULL.format(name="demo")})
        body = LOCAL_FULL.format(name="blk", status="approved").encode("utf-8")
        d = add_local(ws, "blk", raw=body)
        approve(d, body)
        tools = ws / "TOOLS.md"
        osnorm.write_text(tools, osnorm.read_text(tools, bom=False, newline="preserve") + "| **blk** | 块外 |\n", newline="lf")
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("本地层块", out)
        self.assertEqual(register_local(ws, d)[0], 0)
        before = osnorm.read_bytes(tools)
        self.assertEqual(audit(ws, "--sync-registry")[0], 0)
        self.assertEqual(osnorm.read_bytes(tools), before)
        local_tool_row(ws, "blk", d)
        self.assertEqual(audit(ws, "--strict")[0], 0)

    def test_t12_dotdir_not_treated_as_file(self):
        """`.workspace/.local` 是点目录，不能按「文件名带扩展名」判成缺失文件。"""
        body = FULL.format(name="dotdir") + "\n状态目录 `.workspace/.local` 不进仓库。\n"
        ws = build(self.root, {"dotdir": body})
        rc, out = audit(ws)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("引用不存在的路径", out)

    def test_t13_missing_file_still_flagged(self):
        """真正的缺失文件仍然要报，收紧不能把这一类一起放过。"""
        body = FULL.format(name="miss") + "\n见 `docs/nope.md`。\n"
        ws = build(self.root, {"miss": body})
        rc, out = audit(ws)
        self.assertEqual(rc, 1, out)
        self.assertIn("docs/nope.md", out)

    def test_t11_tools_snippet_reports_others(self):
        """--tools-snippet 必须提示其余 findings。"""
        ws = build(self.root, {"demo": FULL.format(name="demo").replace("## 维护", "## 别的")})
        rc, out = audit(ws, "--tools-snippet")
        self.assertEqual(rc, 0, out)
        self.assertIn("另有", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
