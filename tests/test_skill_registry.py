"""R6c registration, lock drift, external inventories and one-shot authorization."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_skill_audit import FULL, SRC, audit, build, osnorm, skill_audit  # noqa: E402

sys.path.insert(0, str(SRC / "scripts"))
import inspect_skills  # noqa: E402


class SkillRegistry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="skill-registry-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.ws = build(self.tmp, {"demo-agent": FULL.format(name="demo-agent")})

    def command(self, *args):
        rc, out = audit(self.ws, *args)
        return rc, json.loads(out)

    def skill(self, parent, name="demo-user-skill"):
        directory = parent / name
        directory.mkdir(parents=True)
        osnorm.write_text(directory / "SKILL.md", FULL.format(name=name))
        return directory

    def register(self, directory, *args):
        rc, result = self.command("register", directory.name, "--type", "workspace-user",
                                  "--directory", str(directory), *args)
        self.assertEqual(rc, 0, result)
        return result

    def init_git(self, root):
        osnorm.run_text(["git", "init", "-q", str(root)], check=True)
        osnorm.run_text(["git", "-C", str(root), "add", "."], check=True)
        osnorm.run_text(["git", "-C", str(root), "-c", "user.name=Test", "-c",
                         "user.email=test@example.invalid", "commit", "-qm", "fixture"], check=True)

    def test_rollback_keeps_registered_user_pair(self):
        osnorm.write_text(self.ws / ".workspace/bootstrap.json", '{"workspace_status": "active"}\n')
        directory = self.skill(self.ws / "skills")
        self.register(directory)
        files = tuple(self.ws / "skills" / name for name in ("REGISTRY.md", "REGISTRY.lock.json"))
        before = [file.read_bytes() for file in files]
        backup = self.ws / ".workspace/backup-fixture"
        backup.mkdir()
        self.assertEqual(self.command("get", directory.name)[0], 0)
        for section in ("purge", "added", "replaced", "pruned", "preserved"):
            with self.subTest(section=section):
                for file, content in zip(files, before):
                    file.write_bytes(content)
                entries = "" if section == "purge" else "skills/REGISTRY.md\nskills/REGISTRY.lock.json\n"
                if section in ("replaced", "pruned", "preserved"):
                    (backup / "skills").mkdir(exist_ok=True)
                    for file in files:
                        osnorm.write_text(backup / "skills" / file.name, "old fixture\n")
                osnorm.write_text(backup / "MANIFEST.txt", f"[{section}]\n{entries}")
                result = osnorm.run_text([sys.executable, "-B", str(SRC / "scripts/template_sync.py"),
                                          "--workspace", str(self.ws), "--rollback", str(backup),
                                          "--purge-generated"], cwd=self.ws)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(all(file.is_file() for file in files), result.stdout)
                self.assertEqual([file.read_bytes() for file in files], before)
                self.assertEqual(self.command("get", directory.name)[1]["path"], str(directory / "SKILL.md"))

    def test_nested_inventory_and_whole_skill_checksum(self):
        directory = self.skill(self.ws / "skills")
        a = self.register(directory)
        self.assertEqual(self.command("get", directory.name)[1]["path"], str(directory / "SKILL.md"))
        nested = self.skill(directory / "nested", "demo-nested")
        self.assertEqual(self.command("validate", "--json")[0], 1)
        self.assertIn("unregistered", {i["code"] for i in self.command("validate", "--json")[1]["issues"]})
        self.register(nested)
        updated = self.register(directory, "--replace")
        self.assertNotEqual(a["checksum"], updated["checksum"])
        self.assertEqual(self.command("validate", "--json")[0], 0)
        before = (self.ws / "skills/REGISTRY.md").read_bytes()
        lock = self.ws / "skills/REGISTRY.lock.json"
        lock_before = lock.read_bytes()
        self.assertEqual(self.command("--sync-registry")[0], 0)
        self.assertEqual((self.ws / "skills/REGISTRY.md").read_bytes(), before)
        self.assertEqual(lock.read_bytes(), lock_before)
        self.assertNotIn(".workspace/skills", before.decode())

    def test_missing_lock_and_cross_layer_names(self):
        same = self.skill(self.ws / "skills", "demo-agent")
        self.register(same)
        self.assertEqual(self.command("get", "demo-agent")[1]["code"], "name-mismatch")
        self.assertEqual(self.command("get", "workspace-user:demo-agent")[0], 0)
        self.assertEqual(self.command("get", "workspace-skills:demo-agent")[0], 0)
        (self.ws / "skills/REGISTRY.lock.json").unlink()
        self.assertEqual(self.command("get", "workspace-user:demo-agent")[1]["code"], "missing-lock")
        self.assertIn("missing-lock", {i["code"] for i in self.command("validate", "--json")[1]["issues"]})

    def test_wrong_layer_and_duplicates(self):
        directory = self.skill(self.ws / "skills", "demo-wrong")
        rc, denied = self.command("register", directory.name, "--type", "template-auxiliary",
                                  "--directory", str(directory))
        self.assertEqual((rc, denied["code"]), (1, "layer-mismatch"))
        self.register(directory)
        register = self.ws / "skills/REGISTRY.md"
        lock = self.ws / "skills/REGISTRY.lock.json"
        original = (register.read_bytes(), lock.read_bytes())
        rc, denied = self.command("register", directory.name, "--type", "workspace-user",
                                  "--directory", str(directory))
        self.assertEqual((rc, denied["code"]), (1, "name-mismatch"))
        self.assertEqual((register.read_bytes(), lock.read_bytes()), original)
        text = osnorm.read_text(register)
        row = text.splitlines()[-1]
        osnorm.write_text(register, text.replace("登记（1 项）", "登记（2 项）") + row + "\n")
        self.assertEqual(self.command("get", directory.name)[1]["code"], "name-mismatch")

    def test_local_drift_override_is_consumed_once_and_expires(self):
        directory = self.skill(self.ws / "skills")
        self.register(directory)
        osnorm.write_text(directory / "instructions.md", "updated")
        name = directory.name
        rc, result = self.command("get", name)
        self.assertEqual((rc, result["code"], result["path"]), (1, "invalid-local", None))
        self.assertEqual(self.command("allow", name, "--reason", "approved fixture")[0], 0)
        with ThreadPoolExecutor(max_workers=2) as executor:
            uses = list(executor.map(lambda _: self.command("get", name), range(2)))
        self.assertEqual(sorted((rc, result["override_used"]) for rc, result in uses),
                         [(0, True), (1, False)])
        self.assertEqual(self.command("allow", name, "--reason", "approved again")[0], 0)
        path = self.ws / "skills/REGISTRY.overrides.json"
        payload = json.loads(osnorm.read_text(path))
        payload["overrides"][0].update(issued_at="2020-01-01T00:00:00+00:00",
                                       expires_at="2020-01-01T00:05:00+00:00")
        osnorm.write_text(path, json.dumps(payload))
        self.assertEqual(self.command("get", name)[0], 1)
        self.init_git(self.ws)
        rc, result = self.command("get", name)
        self.assertEqual((rc, result["valid"], result["override_used"]), (0, False, False))
        self.assertIsNotNone(result["path"])

    def test_git_drift_and_missing_remote(self):
        remote = self.ws / "skills" / "demo-git-root"
        directory = self.skill(remote, "demo-git")
        self.init_git(remote)
        self.register(directory, "--storage", "git", "--source", "https://example.invalid/demo.git")
        osnorm.write_text(directory / "reference.md", "changed")
        name = directory.name
        self.assertEqual(self.command("get", name)[1]["code"], "invalid-git")
        self.assertEqual(self.command("allow", name, "--reason", "reviewed fixture")[0], 0)
        self.assertTrue(self.command("get", name)[1]["override_used"])
        (directory / "SKILL.md").unlink()
        self.assertEqual(self.command("get", name)[1]["code"], "missing-remote")

    def test_git_revision_change_invalidates_override_even_with_identical_files(self):
        remote = self.ws / "skills" / "demo-git-root"
        directory = self.skill(remote, "demo-git")
        self.init_git(remote)
        self.register(directory, "--storage", "git", "--source", "https://example.invalid/demo.git")
        name = directory.name
        osnorm.run_text(["git", "-C", str(remote), "-c", "user.name=Test", "-c",
                         "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "first drift"],
                        check=True)
        self.assertEqual(self.command("allow", name, "--reason", "reviewed revision")[0], 0)
        osnorm.run_text(["git", "-C", str(remote), "-c", "user.name=Test", "-c",
                         "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "new revision"],
                        check=True)
        rc, result = self.command("get", name)
        self.assertEqual((rc, result["code"], result["path"], result["override_used"]),
                         (1, "invalid-git", None, False))

    def test_git_registration_cannot_use_workspace_checkout(self):
        directory = self.skill(self.ws / "skills")
        self.init_git(self.ws)
        rc, result = self.command("register", directory.name, "--type", "workspace-user",
                                  "--directory", str(directory), "--storage", "git",
                                  "--source", "https://example.invalid/demo.git")
        self.assertEqual((rc, result["code"]), (1, "invalid-git"))

    def test_external_manifest_and_tools_reconciliation(self):
        external = self.tmp / "demo-external"
        directory = self.skill(external / "nested", "demo-remote")
        manifest = inspect_skills.inspect(str(external), max_depth=100, include_nested=True)
        osnorm.write_text(self.ws / "skills/demo-root.manifest.json", json.dumps(manifest))
        osnorm.write_text(self.ws / ".workspace/bootstrap.json", json.dumps({"skills": {
            "registered_roots": ["workspace-skills", {"name": "demo-root", "directory": str(external),
                                                      "manifest": "skills/demo-root.manifest.json"}]}}))
        tool = self.ws / "TOOLS.md"
        initial_tools = osnorm.read_text(tool)
        self.assertEqual(self.command("--sync-external")[1]["code"], "tools-mismatch")
        osnorm.write_text(tool, initial_tools + f"| demo-root | {external} | {manifest['manifest_sha256']} | 只读 |\n")
        self.assertEqual(self.command("--sync-external")[0], 0)
        self.assertEqual(self.command("validate", "--json")[0], 0)
        name = "demo-root:" + directory.name
        self.assertEqual(self.command("get", name)[0], 0)
        declared_tools = osnorm.read_text(tool)
        osnorm.write_text(tool, initial_tools)
        self.assertEqual(self.command("get", name)[1]["code"], "tools-mismatch")
        self.assertEqual(self.command("allow", name, "--reason", "fixture")[1]["code"], "tools-mismatch")
        osnorm.write_text(tool, declared_tools)
        self.register(directory, "--storage", "external", "--replace", "--keywords", "fixture")
        files = [self.ws / "skills" / name for name in ("REGISTRY.md", "REGISTRY.lock.json")]
        contents = [file.read_bytes() for file in files]
        self.assertEqual(self.command("--sync-external")[0], 0)
        self.assertEqual([file.read_bytes() for file in files], contents)
        skill = directory / "SKILL.md"
        osnorm.write_text(skill, osnorm.read_text(skill) + "\nTest drift.\n")
        self.assertEqual(self.command("get", name)[1]["code"], "invalid-git")
        self.assertEqual(self.command("allow", name, "--reason", "reviewed fixture")[0], 0)
        self.assertTrue(self.command("get", name)[1]["override_used"])
        self.assertEqual(self.command("get", name)[0], 1)
        self.assertEqual(self.command("--sync-external")[1]["code"], "manifest-drift")
        self.assertEqual([file.read_bytes() for file in files], contents)
        self.skill(external / "another-level", "unregistered-demo")
        problems = self.command("validate", "--json")[1]["issues"]
        self.assertTrue({"manifest-drift", "unregistered"} <= {p["code"] for p in problems})

    def declare_external(self, directory, storage="external"):
        manifest = inspect_skills.inspect(str(directory), max_depth=100, include_nested=True)
        rel = "skills/demo-root.manifest.json"
        osnorm.write_text(self.ws / rel, json.dumps(manifest))
        osnorm.write_text(self.ws / ".workspace/bootstrap.json", json.dumps({"skills": {
            "registered_roots": ["workspace-skills", {"name": "demo-root", "directory": str(directory),
                                                      "manifest": rel, "storage": storage}]}}))
        tools = self.ws / "TOOLS.md"
        revision = (manifest["git"] or {}).get("revision", "")
        rows = [line for line in osnorm.read_text(tools).splitlines() if not line.startswith("| demo-root |")]
        rows.append(f"| demo-root | {directory} | {manifest['manifest_sha256']} | {revision} | 只读 |")
        osnorm.write_text(tools, "\n".join(rows) + "\n")
        return manifest

    def test_external_sync_blocks_relocated_root_with_existing_lock(self):
        local_checkout = self.ws / "skills/demo-checkout"
        local = self.skill(local_checkout, "demo-local-git")
        self.init_git(local_checkout)
        self.register(local, "--storage", "git", "--source", "https://example.invalid/demo.git")

        old_root = self.tmp / "demo-old-root"
        old_entry = self.skill(old_root, "demo-original")
        self.declare_external(old_root)
        rc, result = self.command("--sync-external")
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.command("get", old_entry.name)[0], 0)
        self.assertEqual(self.command("get", local.name)[0], 0)
        files = [self.ws / "skills" / name for name in ("REGISTRY.md", "REGISTRY.lock.json")]
        before = [file.read_bytes() for file in files]

        new_root = self.tmp / "demo-new-root"
        new_entry = self.skill(new_root, "demo-new")
        self.declare_external(new_root)
        rc, result = self.command("--sync-external")
        self.assertEqual((rc, result.get("code")), (1, "layer-mismatch"), result)
        self.assertIn(old_entry.name, result["warning"])
        self.assertEqual([file.read_bytes() for file in files], before)
        self.assertEqual(self.command("get", new_entry.name)[1]["code"], "unregistered")
        self.assertEqual(self.command("get", local.name)[0], 0)
        self.assertEqual(self.command("get", old_entry.name)[1]["code"], "layer-mismatch")
        self.assertTrue((old_entry / "SKILL.md").is_file())

        self.declare_external(old_root)
        self.assertEqual(self.command("--sync-external")[0], 0)
        self.assertEqual([file.read_bytes() for file in files], before)
        self.assertEqual(self.command("get", "demo-root:" + old_entry.name)[0], 0)

        relocated = self.skill(new_root, old_entry.name)
        self.declare_external(new_root)
        self.register(relocated, "--storage", "external", "--replace")
        self.assertEqual(self.command("get", old_entry.name)[1]["path"], str(relocated / "SKILL.md"))
        self.assertEqual(self.command("--sync-external")[0], 0)
        self.assertEqual(self.command("get", new_entry.name)[0], 0)
        self.assertEqual(self.command("get", local.name)[0], 0)

    def test_external_sync_rejects_overlapping_authorized_roots(self):
        external = self.tmp / "demo-external"
        nested = external / "nested"
        self.skill(nested, "demo-entry")
        self.declare_external(external)
        self.assertEqual(self.command("--sync-external")[0], 0)
        files = [self.ws / "skills" / name for name in ("REGISTRY.md", "REGISTRY.lock.json")]
        before = [file.read_bytes() for file in files]

        rel = "skills/demo-nested.manifest.json"
        manifest = inspect_skills.inspect(str(nested), max_depth=100, include_nested=True)
        osnorm.write_text(self.ws / rel, json.dumps(manifest))
        bootstrap = self.ws / ".workspace/bootstrap.json"
        config = json.loads(osnorm.read_text(bootstrap))
        config["skills"]["registered_roots"].append({
            "name": "demo-nested", "directory": str(nested), "manifest": rel, "storage": "external",
        })
        osnorm.write_text(bootstrap, json.dumps(config))
        rc, result = self.command("--sync-external")
        self.assertEqual((rc, result.get("code")), (1, "layer-mismatch"), result)
        self.assertEqual([file.read_bytes() for file in files], before)

    def test_external_sync_does_not_repin_attachment_drift(self):
        external = self.tmp / "demo-external"
        directory = self.skill(external, "demo-remote")
        reference = directory / "reference.md"
        osnorm.write_text(reference, "reviewed fixture\n")
        manifest = self.declare_external(external)
        name = "demo-root:" + directory.name
        self.assertEqual(self.command("--sync-external")[0], 0)
        self.assertEqual(self.command("get", name)[0], 0)
        files = tuple(self.ws / "skills" / key for key in ("REGISTRY.md", "REGISTRY.lock.json"))
        before = [file.read_bytes() for file in files]
        self.assertEqual(self.command("--sync-external")[0], 0)
        self.assertEqual([file.read_bytes() for file in files], before)

        osnorm.write_text(reference, "changed fixture attachment\n")
        current = inspect_skills.inspect(str(external), max_depth=100, include_nested=True)
        self.assertEqual(current["manifest_sha256"], manifest["manifest_sha256"])
        self.assertEqual(self.command("get", name)[1]["code"], "invalid-git")
        rc, result = self.command("--sync-external")
        self.assertEqual((rc, result.get("code")), (1, "invalid-git"), result)
        self.assertEqual([file.read_bytes() for file in files], before)

        extra = self.skill(external, "demo-added")
        self.declare_external(external)
        rc, result = self.command("--sync-external")
        self.assertEqual((rc, result.get("code")), (1, "invalid-git"), result)
        self.assertEqual([file.read_bytes() for file in files], before)
        rc, result = self.command("get", name)
        self.assertEqual((rc, result["path"], result["code"]), (1, None, "invalid-git"))
        self.assertEqual(self.command("get", extra.name)[1]["code"], "unregistered")
        self.register(directory, "--storage", "external", "--replace")
        self.assertEqual(self.command("get", name)[0], 0)
        self.assertEqual(self.command("--sync-external")[0], 0)
        self.assertEqual(self.command("get", "demo-root:" + extra.name)[0], 0)

        reviewed = [file.read_bytes() for file in files]
        self.assertEqual(self.command("--sync-external")[0], 0)
        self.assertEqual([file.read_bytes() for file in files], reviewed)
        (directory / "SKILL.md").unlink()
        self.declare_external(external)
        rc, result = self.command("--sync-external")
        self.assertEqual((rc, result.get("code")), (1, "missing-remote"), result)
        self.assertEqual([file.read_bytes() for file in files], reviewed)

    def test_external_sync_does_not_repin_git_revision(self):
        external = self.tmp / "demo-checkout"
        directory = self.skill(external, "demo-remote")
        self.init_git(external)
        osnorm.run_text(["git", "-C", str(external), "remote", "add", "origin",
                         "https://example.invalid/demo.git"], check=True)
        manifest = self.declare_external(external, storage="git")
        self.assertEqual(self.command("--sync-external")[0], 0)
        files = tuple(self.ws / "skills" / key for key in ("REGISTRY.md", "REGISTRY.lock.json"))
        before = [file.read_bytes() for file in files]
        osnorm.run_text(["git", "-C", str(external), "-c", "user.name=Test", "-c",
                         "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "fixture revision"],
                        check=True)
        current = self.declare_external(external, storage="git")
        self.assertNotEqual(current["git"]["revision"], manifest["git"]["revision"])
        self.assertEqual(current["manifest_sha256"], manifest["manifest_sha256"])
        rc, result = self.command("--sync-external")
        self.assertEqual((rc, result.get("code")), (1, "invalid-git"), result)
        self.assertEqual([file.read_bytes() for file in files], before)
        self.register(directory, "--storage", "git", "--replace")
        self.assertEqual(self.command("get", "demo-root:" + directory.name)[0], 0)

    def test_external_validation_keeps_git_metadata_bytes(self):
        external = self.tmp / "demo-external"
        directory = self.skill(external, "demo-remote")
        self.init_git(external)
        osnorm.run_text(["git", "-C", str(external), "remote", "add", "origin",
                         "https://example.invalid/demo.git"], check=True)
        self.declare_external(external, storage="git")
        self.assertEqual(self.command("--sync-external")[0], 0)
        entry = directory / "SKILL.md"
        entry_bytes = entry.read_bytes()
        stat = entry.stat()
        os.utime(entry, ns=(stat.st_atime_ns, stat.st_mtime_ns - 5_000_000_000))
        git_dir = external / ".git"
        before = {file.relative_to(git_dir): file.read_bytes() for file in git_dir.rglob("*") if file.is_file()}
        self.assertIn(Path("index"), before)
        with patch.dict(os.environ, {"GIT_OPTIONAL_LOCKS": "1"}):
            rc, result = self.command("validate", "--json")
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["issues"], [])
        self.assertEqual(entry.read_bytes(), entry_bytes)
        after = {file.relative_to(git_dir): file.read_bytes() for file in git_dir.rglob("*") if file.is_file()}
        self.assertEqual([path for path in before.keys() | after.keys() if before.get(path) != after.get(path)], [])

    def test_product_skeleton_and_gate_skill(self):
        for folder in ("skills", ".workspace/skills", ".workspace/skills-local"):
            directory = SRC / folder
            self.assertTrue((directory / "REGISTRY.md").is_file())
            self.assertTrue((directory / "REGISTRY.lock.json").is_file())
        for kind in ("workspace-user", "workspace-auxiliary"):
            self.assertEqual(skill_audit.read_register(kind), {})
            self.assertEqual(skill_audit.read_lock(kind), {})
        root = SRC / "skills/REGISTRY.md"
        self.assertNotIn(".workspace/skills", osnorm.read_text(root))
        contract = osnorm.read_text(SRC / ".workspace/skills/skill-registry/SKILL.md")
        for token in ("version: 1.0.0", " register ", " get ", " validate ", " allow ", "override_used"):
            self.assertIn(token, contract)
        for heading in ("职责边界", "触发条件", "前置事实", "输入输出", "标准流程", "失败", "验收", "维护"):
            self.assertIn(heading, contract)
        self.assertEqual(skill_audit.contract_findings(
            "skill-registry", contract, skill_audit.frontmatter(contract), skill_audit.clause_ids()), [])
        lock = skill_audit.read_lock("template-auxiliary")
        internal = SRC / ".workspace/skills"
        present = {path.parent.name for path in internal.glob("*/SKILL.md")}
        registered = set(skill_audit.read_register("template-auxiliary"))
        excluded = set() if "release" in present else {"release"}
        self.assertEqual(present, registered - excluded)
        self.assertEqual(present, set(lock) - excluded)
        self.assertEqual(len(present), 12 if (internal / "release/SKILL.md").is_file() else 11)
        for name in present:
            self.assertEqual(lock[name]["checksum"], skill_audit.file_set_checksum(internal / name))
        self.assertIn("**skill-registry**", osnorm.read_text(SRC / "TOOLS.md"))
