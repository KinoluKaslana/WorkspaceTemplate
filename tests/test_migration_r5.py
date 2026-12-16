#!/usr/bin/env python3
"""R5 升级入口回归：只读迁移待办、无自动迁移路径、显式 apply/rollback 文档闭环。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYNC = ROOT / "scripts" / "template_sync.py"
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
import osnorm  # noqa: E402 - 依赖上面的 sys.path 注入
import template_sync  # noqa: E402
import workspace_preflight as wp  # noqa: E402

LEGACY_BOOT = {
    "workspace_status": "active",
    "python": {"mode": "local-venv", "runtime": {"identifier": ".venv-314"}},
    "git": {"status": "declined"},
}


class RuntimeMigrationReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="r5-entry-")
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name)
        (self.ws / ".workspace").mkdir()
        self.write_boot(LEGACY_BOOT)

    def write_boot(self, boot):
        osnorm.write_text(self.ws / ".workspace" / "bootstrap.json",
                          json.dumps(boot, ensure_ascii=False, indent=2) + "\n",
                          newline="lf")

    def test_legacy_python_and_gate_are_status_only(self):
        boot = dict(LEGACY_BOOT)
        boot["gate"] = {"status": "configured", "harness": ["hermes"]}
        self.write_boot(boot)
        report = template_sync._runtime_migration_report(self.ws)
        self.assertTrue(report["pending"])
        self.assertTrue(report["legacy_bootstrap_python"])
        self.assertTrue(report["legacy_bootstrap_gate"])
        self.assertFalse(report["auto_migrate"])
        self.assertIn("--migrate-init", report["dry_run"])
        self.assertNotIn("--apply", report["dry_run"])
        self.assertEqual(report["certification_state"], "unavailable")
        self.assertFalse((self.ws / ".workspace" / ".local" / "migrations").exists())

    def test_certification_status_only_is_surfaced(self):
        scripts = self.ws / "scripts"
        scripts.mkdir()
        osnorm.write_text(
            scripts / "workspace_preflight.py",
            "import json, sys\n"
            "if '--migrate-init' in sys.argv:\n"
            "    print(json.dumps({'error': 'template_sync-must-not-call-migrate'}))\n"
            "    raise SystemExit(99)\n"
            "print(json.dumps({'state': 'initialized', 'grandfathered': [],\n"
            "                  'next_actions': [{'id': 'runtime_migration_pending',\n"
            "                                   'status_only': True, 'command': ''}]}))\n",
            newline="lf")
        report = template_sync._runtime_migration_report(self.ws)
        self.assertEqual(report["certification_state"], "initialized")
        self.assertTrue(report["runtime_migration_pending"])
        self.assertTrue(report["pending"])
        self.assertFalse(report["auto_migrate"])

    def test_template_sync_has_no_auto_migration_path(self):
        source = osnorm.read_text(SYNC)
        self.assertNotIn("migrate_init(", source)
        self.assertNotIn("--migrate-init --apply", source)
        self.assertIn("auto_migrate", source)

    def test_next_action_remains_status_only(self):
        spec = wp.NEXT_ACTIONS["runtime_migration_pending"]
        self.assertTrue(spec["status_only"])
        self.assertEqual(spec["command"], "")
        action = wp._action("runtime_migration_pending")
        self.assertEqual(action["command"], "")
        self.assertNotIn("--migrate-init", action["command"])


@unittest.skipUnless(shutil.which("git"), "未安装 git：本套用例需要真实 git 仓库")
class SyncReportsRuntimeMigration(unittest.TestCase):
    """同步只读报告待办并保留旧字段；不得自动迁移。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="r5-sync-")
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.tpl = base / "tpl"
        (self.tpl / "scripts").mkdir(parents=True)
        osnorm.write_text(self.tpl / "AGENT_RULES.md",
                          "# 模板\n\n> **模板政策版本：`9.9.9`。**\n", newline="lf")
        osnorm.write_text(self.tpl / "README.md", "template readme\n", newline="lf")
        osnorm.write_text(
            self.tpl / "scripts" / "verify_rules.py",
            "TEMPLATE_FILES = ['AGENT_RULES.md', 'README.md',\n"
            "                  'scripts/verify_rules.py',\n"
            "                  'scripts/workspace_preflight.py']\n",
            newline="lf")
        osnorm.write_text(
            self.tpl / "scripts" / "workspace_preflight.py",
            "import json, sys\n"
            "if '--migrate-init' in sys.argv:\n"
            "    print(json.dumps({'error': 'template_sync-must-not-call-migrate'}))\n"
            "    raise SystemExit(99)\n"
            "print(json.dumps({'state': 'initialized', 'grandfathered': [],\n"
            "                  'next_actions': []}))\n",
            newline="lf")
        subprocess.run(["git", "init", "-q", str(self.tpl)], check=True)
        subprocess.run(["git", "-C", str(self.tpl), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.tpl), "-c", "user.name=t",
                        "-c", "user.email=t@example.invalid", "commit", "-qm", "tpl"],
                       check=True)

        self.ws = base / "ws"
        (self.ws / ".workspace").mkdir(parents=True)
        osnorm.write_text(self.ws / ".workspace" / "bootstrap.json",
                          json.dumps(LEGACY_BOOT, ensure_ascii=False, indent=2) + "\n",
                          newline="lf")
        osnorm.write_text(self.ws / "AGENT_RULES.md",
                          "# 旧规则\n\n> **模板政策版本：`2.4.0`。**\n", newline="lf")
        osnorm.write_text(self.ws / "README.md", "local home\n", newline="lf")

    def run_sync(self, *args):
        return osnorm.run_text([sys.executable, str(SYNC), "--workspace", str(self.ws),
                               "--template", str(self.tpl), "--ref", "HEAD", *args], cwd=ROOT)

    def test_dry_run_reports_pending_without_writes(self):
        p = self.run_sync("--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        report = json.loads(p.stdout)
        migration = report["runtime_migration"]
        self.assertTrue(migration["pending"])
        self.assertTrue(migration["legacy_bootstrap_python"])
        self.assertFalse(migration["auto_migrate"])
        self.assertFalse((self.ws / ".workspace" / ".local" / "migrations").exists())

    def test_apply_preserves_legacy_python_and_never_migrates(self):
        before = (self.ws / ".workspace" / "bootstrap.json").read_bytes()
        before_python = json.loads(before)["python"]
        p = self.run_sync("--apply", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        report = json.loads(p.stdout)
        self.assertTrue(report["python_mode_preserved"])
        migration = report["runtime_migration"]
        self.assertTrue(migration["pending"])
        self.assertTrue(migration["legacy_bootstrap_python"])
        self.assertEqual(migration["certification_state"], "initialized")
        self.assertFalse(migration["auto_migrate"])
        after = json.loads((self.ws / ".workspace" / "bootstrap.json").read_text("utf-8"))
        self.assertEqual(after["python"], before_python)
        self.assertFalse((self.ws / ".workspace" / ".local" / "migrations").exists())


class UpgradeDocs(unittest.TestCase):
    def read(self, rel):
        return osnorm.read_text(ROOT / rel)

    def test_skills_document_explicit_migration_and_rollback(self):
        for rel in (".workspace/skills/template-update/SKILL.md",
                    ".workspace/skills/legacy-workspace-upgrade/SKILL.md"):
            text = self.read(rel)
            for token in ("--migrate-init", "--apply", "--rollback",
                          "python_mode_preserved", "用户"):
                self.assertIn(token, text, f"{rel} 缺 {token}")
        init = self.read(".workspace/skills/workspace-init/SKILL.md")
        for token in ("--migrate-init", "--rollback", "不得自动迁移"):
            self.assertIn(token, init)

    def test_docs_keep_status_only_and_explicit_entry(self):
        next_actions = self.read("docs/next-actions.md")
        for token in ("status_only", "auto_migrate", "--migrate-init"):
            self.assertIn(token, next_actions)
        tools = self.read("docs/tools.md")
        for token in ("python_mode_preserved", "--rollback", "auto_migrate"):
            self.assertIn(token, tools)
        upgrade = self.read("UPGRADE.md")
        for token in ("--migrate-init", "--rollback", "python_mode_preserved",
                      "用户"):
            self.assertIn(token, upgrade)


if __name__ == "__main__":
    unittest.main(verbosity=2)
