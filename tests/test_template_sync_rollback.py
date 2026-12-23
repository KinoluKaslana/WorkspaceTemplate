"""template_sync 的备份/回滚：MANIFEST 三段 + 回滚放回 replaced、删除 added。"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYNC = ROOT / "scripts" / "template_sync.py"

# 文本 I/O 单一实现：osnorm（R1/R2 门禁的唯一入口）。夹具与被测产物都经它读写。
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
import osnorm  # noqa: E402 - 依赖上面的 sys.path 注入

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)


@unittest.skipUnless(shutil.which("git"), "未安装 git：本套用例需要真实 git 仓库")
class Rollback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        from template_sync import SKILL_REGISTRY_SKELETONS, template_files

        self.base = Path(self.tmp.name).resolve()
        self.tpl = self.base / "template"
        for rel in dict.fromkeys([*template_files(ROOT), *SKILL_REGISTRY_SKELETONS, ".gitattributes"]):
            source = ROOT / rel
            if source.is_file():
                dest = self.tpl / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)
        for cmd in (("init", "-q"), ("add", "-A"),
                    ("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                     "commit", "-qm", "template fixture")):
            osnorm.run_text(["git", "-C", str(self.tpl), *cmd], check=True)
        self.ws = self.base / "ws"
        (self.ws / ".workspace").mkdir(parents=True)
        # Instance-owned files already present before a template upgrade.
        for rel in ("TOOLS.md", "notes/INDEX.md", "notes/_INVERTED.md"):
            dest = self.ws / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, dest)
        osnorm.write_text(self.ws / ".workspace" / "bootstrap.json", json.dumps({
            "workspace_status": "active",
            "python": {"mode": "local-venv", "runtime": {"identifier": "/x/.venv-312", "version": "3.12.0"}},
            "template": {"source_repo": str(self.tpl)},
        }, ensure_ascii=False, indent=2) + "\n", newline="lf")
        self.old_rules = "# 旧规则\n\n> **模板政策版本：`2.4.0`。**\n"
        osnorm.write_text(self.ws / "AGENT_RULES.md", self.old_rules, newline="lf")
        osnorm.write_text(self.ws / "README.md", "local home\n", newline="lf")

    def tearDown(self):
        self.tmp.cleanup()

    def sync_command(self, *args):
        return [sys.executable, str(SYNC), "--workspace", str(self.ws),
                "--template", str(self.tpl), "--ref", "HEAD", *args]

    def run_sync(self, *args):
        return osnorm.run_text(self.sync_command(*args), cwd=ROOT)

    def test_apply_writes_manifest_sections(self):
        bootstrap = self.ws / ".workspace/bootstrap.json"
        config = json.loads(osnorm.read_text(bootstrap))
        config["skills"] = {"registered_roots": ["workspace-skills-local"]}
        config["gate"] = {"status": "unconfigured"}
        osnorm.write_text(bootstrap, json.dumps(config))

        p = self.run_sync("--apply", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        report = json.loads(p.stdout)
        actual = json.loads(osnorm.read_text(bootstrap))
        self.assertEqual(actual["skills"]["registered_roots"], ["workspace-skills-local", "workspace-skills"])
        for section in ("python", "gate"):
            self.assertEqual(actual[section], config[section])
        self.assertTrue(report["python_mode_preserved"])
        self.assertTrue(report["gate_preserved"])
        self.assertEqual(report["refreshed"], ["scripts/skill_audit.py", "scripts/docs_index.py"])
        registry = osnorm.read_text(self.ws / ".workspace/skills/REGISTRY.md")
        self.assertIn("| template-update |", registry)
        self.assertNotIn("template-update", osnorm.read_text(self.ws / "skills/REGISTRY.md"))
        self.assertTrue((self.ws / ".workspace/skills-local/REGISTRY.lock.json").is_file())
        check = osnorm.run_text([sys.executable, "-B", "scripts/docs_index.py", "check"],
                                cwd=self.ws)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        check = osnorm.run_text([sys.executable, "-B", "scripts/skill_audit.py", "--strict"],
                                cwd=self.ws)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        bk = sorted((self.ws / ".workspace").glob("backup-*-sync"))[-1]
        man = osnorm.read_text(bk / "MANIFEST.txt", bom=False, newline="preserve")
        # 换行契约（写侧 `osnorm.write_text(newline="lf")` 的对外承诺）：MANIFEST 落盘必须是 LF。
        # 严格读法（newline="preserve"）能看到 CRLF，归一读法看不到——所以这条只能在严格读上成立。
        self.assertEqual(man.split("\n")[0], "# template_sync backup manifest")
        self.assertNotIn("\r", man, "MANIFEST 落盘出现 CR：写侧换行契约被破坏")
        for sec in ("[replaced]", "[added]", "[preserved]"):
            self.assertIn(sec, man)
        replaced = man.split("[replaced]")[1].split("[added]")[0]
        added = man.split("[added]")[1].split("[preserved]")[0]
        self.assertIn("AGENT_RULES.md", replaced)          # 旧文件：放回
        self.assertIn("UPGRADE.md", added)                 # 新文件：回滚时删除
        self.assertFalse((bk / "UPGRADE.md").exists())     # 新增文件无需备份

    def test_apply_installs_certification_contract(self):
        p = self.run_sync("--apply", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        report = json.loads(p.stdout)
        rel = "scripts/certification_contract.py"
        self.assertIn(rel, report["copied"])
        self.assertEqual((self.ws / rel).read_bytes(), (self.tpl / rel).read_bytes())
        cert = osnorm.run_text([sys.executable, "-B", str(self.ws / "scripts/workspace_preflight.py"),
                                "--workspace", str(self.ws), "--check-initialized", "--contract=2", "--json"],
                               cwd=self.base)
        data = json.loads(cert.stdout)
        self.assertIn(data["state"], ("initialized", "uninitialized", "error"))
        self.assertEqual(cert.returncode, data["exit_code"])
        self.assertEqual(report["runtime_migration"]["certification_state"], data["state"])

    def test_skill_registry_skeletons_preserve_existing_instance_files(self):
        from template_sync import SKILL_REGISTRY_SKELETONS

        self.assertEqual(self.run_sync("--apply").returncode, 0)
        register = self.ws / "skills/REGISTRY.md"
        osnorm.write_text(register, osnorm.read_text(register) + "\n实例备注。\n")
        before = {rel: (self.ws / rel).read_bytes() for rel in SKILL_REGISTRY_SKELETONS}
        p = self.run_sync("--apply", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual({rel: (self.ws / rel).read_bytes() for rel in before}, before)

    def test_apply_appends_gitignore_and_reports_it(self):
        """`--apply` 必须真的接线到 ensure_ignore_lines，并在 JSON 回报里给出追加了哪几行。

        只测 helper 不够：把 apply 里那行调用删掉，helper 测试照样绿。
        """
        gi = self.ws / ".gitignore"
        osnorm.write_text(gi, "node_modules/\n", newline="lf")
        p = self.run_sync("--apply", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        report = json.loads(p.stdout)
        self.assertEqual(report.get("gitignore_added"),
                         [".workspace/.hook-state/", ".workspace/.local/"], report)
        text = osnorm.read_text(gi, bom=False, newline="preserve")
        self.assertTrue(text.startswith("node_modules/\n"), "用户内容被改了")
        self.assertEqual(text.count(".workspace/.local/"), 1)
        # 第二次同步：已存在就不再追加，也不再回报
        p2 = self.run_sync("--apply", "--json")
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        self.assertNotIn("gitignore_added", json.loads(p2.stdout),
                         "重复同步又追加了一遍")
        self.assertEqual(osnorm.read_text(gi, bom=False, newline="preserve").count(".workspace/.local/"), 1)

    def test_rollback_restores_and_deletes(self):
        from template_sync import SKILL_REGISTRY_SKELETONS

        self.assertEqual(self.run_sync("--apply").returncode, 0)
        self.assertTrue(all((self.ws / rel).is_file() for rel in SKILL_REGISTRY_SKELETONS))
        self.assertTrue((self.ws / "UPGRADE.md").is_file())
        bk = sorted((self.ws / ".workspace").glob("backup-*-sync"))[-1]
        p = osnorm.run_text([sys.executable, str(SYNC), "--workspace", str(self.ws),
                            "--rollback", str(bk)], cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(osnorm.read_text(self.ws / "AGENT_RULES.md", bom=False, newline="preserve"), self.old_rules)
        self.assertEqual(osnorm.read_text(self.ws / "README.md", bom=False, newline="preserve"), "local home\n")
        self.assertFalse((self.ws / "UPGRADE.md").exists())
        self.assertFalse((self.ws / "docs").exists())
        self.assertFalse((self.ws / "scripts").exists())
        self.assertTrue((self.ws / ".workspace" / "bootstrap.json").is_file())
        self.assertFalse(any((self.ws / rel).exists() for rel in SKILL_REGISTRY_SKELETONS))

    def test_docs_refresh_failure_restores_generated_files(self):
        from template_sync import INSTANCE_SKILL_REGISTRIES, USER_SKILL_LOCK

        auxiliary = self._create_approved_auxiliary_skill()
        before = {
            "skills/REGISTRY.md": (
                "| `workspace-skills` | `.workspace/skills/` | 无路由器 | "
                "已登记（1 入口：old） | `TOOLS.md` |\n"
            ).encode("utf-8"),
            "docs/.index.json": b'{"old":true}\n',
            "TOOLS.md": (self.ws / "TOOLS.md").read_bytes(),
            (auxiliary / "SKILL.md").relative_to(self.ws).as_posix(): (auxiliary / "SKILL.md").read_bytes(),
            (auxiliary / "APPROVAL.json").relative_to(self.ws).as_posix(): (auxiliary / "APPROVAL.json").read_bytes(),
        }
        for rel, content in before.items():
            path = self.ws / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        boot = ".workspace/bootstrap.json"
        before[boot] = (self.ws / boot).read_bytes()

        register, lock = INSTANCE_SKILL_REGISTRIES["workspace-auxiliary"]
        osnorm.write_text(self.tpl / "scripts/docs_index.py", (
            "import json\n"
            "import osnorm\n"
            f"assert {auxiliary.name!r} in osnorm.read_text({register!r})\n"
            f"assert json.loads(osnorm.read_text({lock!r}))['skills'] == []\n"
            "raise SystemExit(9)\n"
        ), newline="lf")
        osnorm.run_text(["git", "-C", str(self.tpl), "-c", "user.name=Test",
                         "-c", "user.email=test@example.invalid",
                         "commit", "-qam", "inject docs build failure"], check=True)
        for existing in (False, True):
            with self.subTest(existing_auxiliary_pair=existing):
                absent = {USER_SKILL_LOCK}
                if existing:
                    for rel in (register, lock):
                        before[rel] = (self.tpl / rel).read_bytes()
                        (self.ws / rel).write_bytes(before[rel])
                else:
                    absent.update((register, lock))
                self.assertFalse(any((self.ws / rel).exists() for rel in absent))

                p = self.run_sync("--apply", "--json")
                self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
                rollback = json.loads(p.stdout)["auto_rollback"]
                self.assertEqual(rollback["rollback_rc"], 0, rollback)
                self.assertIn("docs_index.py build (rc=9)", rollback["reason"])
                for rel, content in before.items():
                    self.assertEqual((self.ws / rel).read_bytes(), content, rel)
                self.assertEqual([rel for rel in sorted(absent) if (self.ws / rel).exists()], [])
                self.assertFalse((self.ws / "scripts").exists())

    def test_auto_rollback_removes_registry_skeletons_written_by_failed_sync(self):
        tests_dir = str(Path(__file__).resolve().parent)
        if tests_dir not in sys.path:
            sys.path.insert(0, tests_dir)
        from test_skill_audit import LOCAL_FULL, local_tool_row

        # Existing instance: installed engine + template-internal files, an old
        # mixed root register, and an approved auxiliary skill without tables/locks.
        for rel in ("scripts", ".workspace/skills"):
            shutil.copytree(self.tpl / rel, self.ws / rel)
        root_register = self.ws / "skills/REGISTRY.md"
        root_register.parent.mkdir(parents=True)
        old_root = (
            "# Skills REGISTRY\n\n"
            "| `workspace-skills` | `.workspace/skills/` | 无路由器 | "
            "已登记（0 入口） | `TOOLS.md` |\n")
        osnorm.write_text(root_register, old_root, newline="lf")
        auxiliary = self.ws / ".workspace/skills-local/demo-maintenance"
        auxiliary.mkdir(parents=True)
        entry = auxiliary / "SKILL.md"
        osnorm.write_text(entry, LOCAL_FULL.format(name=auxiliary.name, state="approved"),
                          newline="lf")
        approval = auxiliary / "APPROVAL.json"
        osnorm.write_text(approval, json.dumps({
            "approved_by": "user", "approved_at": "2026-11-10T01:00:00+08:00",
            "approved_skill_sha256": hashlib.sha256(entry.read_bytes()).hexdigest(),
            "approved_directive": "Approve the maintenance fixture.",
        }), newline="lf")
        local_tool_row(self.ws, auxiliary.name, auxiliary)
        bootstrap = self.ws / ".workspace/bootstrap.json"
        boot_before = bootstrap.read_bytes()
        docs_index = self.ws / "scripts/docs_index.py"
        docs_before = docs_index.read_bytes()
        absent = ("skills/REGISTRY.lock.json", ".workspace/skills-local/REGISTRY.md",
                  ".workspace/skills-local/REGISTRY.lock.json")
        for rel in absent:
            self.assertFalse((self.ws / rel).exists(), rel)

        # Fail the refresh after the auxiliary table was rebuilt by --sync-registry.
        osnorm.write_text(self.tpl / "scripts/docs_index.py", "raise SystemExit(9)\n",
                          newline="lf")
        osnorm.run_text(["git", "-C", str(self.tpl), "-c", "user.name=Test",
                         "-c", "user.email=test@example.invalid",
                         "commit", "-qam", "inject docs build failure"], check=True)
        applied = self.run_sync("--apply", "--json")
        self.assertEqual(applied.returncode, 3, applied.stdout + applied.stderr)
        report = json.loads(applied.stdout)
        self.assertEqual(report["auto_rollback"]["rollback_rc"], 0, report)
        self.assertIn("docs_index.py build (rc=9)", report["auto_rollback"]["reason"])
        self.assertEqual(root_register.read_bytes(), old_root.encode("utf-8"))
        for rel in absent:
            self.assertFalse((self.ws / rel).exists(), rel)
        self.assertEqual(bootstrap.read_bytes(), boot_before)
        self.assertEqual(docs_index.read_bytes(), docs_before)
        self.assertTrue(entry.is_file())
        self.assertTrue(approval.is_file())

    def test_register_waits_for_failed_sync_to_roll_back(self):
        self._assert_register_waits_for_failed_sync(distinct_tmpdirs=False)

    def test_register_with_different_tmpdir_waits_for_failed_sync(self):
        self._assert_register_waits_for_failed_sync(distinct_tmpdirs=True)

    def _assert_register_waits_for_failed_sync(self, *, distinct_tmpdirs):
        from template_sync import INSTANCE_SKILL_REGISTRIES
        from test_skill_audit import audit

        bootstrap = self.ws / ".workspace/bootstrap.json"
        config = json.loads(osnorm.read_text(bootstrap))
        config["skills"] = {"registered_roots": ["workspace-skills", "workspace-skills-local"]}
        osnorm.write_text(bootstrap, json.dumps(config), newline="lf")
        first_sync = self.run_sync("--apply", "--json")
        self.assertEqual(first_sync.returncode, 0, first_sync.stdout + first_sync.stderr)
        rc, output = audit(self.ws, "validate", "--json")
        self.assertEqual(rc, 0, output)

        auxiliary = self._create_approved_auxiliary_skill()
        register, lock = (self.ws / rel for rel in INSTANCE_SKILL_REGISTRIES["workspace-auxiliary"])
        self.assertNotIn(auxiliary.name, osnorm.read_text(register))
        lock_before = lock.read_bytes()
        self.assertEqual(json.loads(lock_before)["skills"], [])
        paused, resume = (self.base / name for name in ("paused", "resume"))
        osnorm.write_text(self.tpl / "scripts/docs_index.py", (
            "from pathlib import Path\n"
            "import time\n"
            f"Path({str(paused)!r}).touch()\n"
            "deadline = time.monotonic() + 30\n"
            f"while not Path({str(resume)!r}).exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.01)\n"
            f"raise SystemExit(9 if Path({str(resume)!r}).exists() else 10)\n"
        ), newline="lf")
        osnorm.run_text(["git", "-C", str(self.tpl), "-c", "user.name=Test",
                         "-c", "user.email=test@example.invalid",
                         "commit", "-qam", "pause and fail docs refresh"], check=True)

        sync_tmpdir = self.base / "sync-tmp"
        sync_tmpdir.mkdir()
        register_tmpdir = sync_tmpdir
        if distinct_tmpdirs:
            register_tmpdir = self.base / "register-tmp"
            register_tmpdir.mkdir()
        sync_env = dict(os.environ, TMPDIR=str(sync_tmpdir), TEMP=str(sync_tmpdir), TMP=str(sync_tmpdir))
        register_env = dict(os.environ, TMPDIR=str(register_tmpdir), TEMP=str(register_tmpdir), TMP=str(register_tmpdir))
        with subprocess.Popen(self.sync_command("--apply", "--json"), cwd=ROOT, env=sync_env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as syncing:
            try:
                deadline = time.monotonic() + 15
                while not paused.exists() and syncing.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(paused.exists(), "sync never reached the docs refresh")
                self.assertIn(auxiliary.name, osnorm.read_text(register))
                self.assertEqual(lock.read_bytes(), lock_before)
                command = [sys.executable, "-B", "scripts/skill_audit.py", "register",
                           auxiliary.name, "--type", "workspace-auxiliary", "--directory", str(auxiliary)]
                with subprocess.Popen(command, cwd=self.ws, env=register_env, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as registering:
                    try:
                        try:
                            registering.communicate(timeout=2)
                            waited = False
                        except subprocess.TimeoutExpired:
                            waited = True
                        resume.touch()
                        sync_out, sync_err = syncing.communicate(timeout=15)
                        self.assertEqual(syncing.returncode, 3, sync_out + sync_err)
                        rollback = json.loads(sync_out)["auto_rollback"]
                        self.assertEqual(rollback["rollback_rc"], 0, rollback)
                        self.assertIn("docs_index.py build (rc=9)", rollback["reason"])
                        reg_out, reg_err = registering.communicate(timeout=15)
                        self.assertEqual(registering.returncode, 0, reg_out + reg_err)
                        reg_payload = json.loads(reg_out)
                        self.assertEqual(reg_payload["registered"], auxiliary.name)
                        self.assertEqual(reg_payload["type"], "workspace-auxiliary")
                        self.assertEqual(reg_payload["entry"],
                                         auxiliary.relative_to(self.ws).as_posix() + "/SKILL.md")
                        self.assertIn(auxiliary.name, osnorm.read_text(register))
                        self.assertEqual(json.loads(lock.read_bytes())["skills"][0]["name"],
                                         auxiliary.name)
                    finally:
                        if registering.poll() is None:
                            registering.kill()
            finally:
                resume.touch()
                if syncing.poll() is None:
                    syncing.kill()

        rc, output = audit(self.ws, "get", f"workspace-skills-local:{auxiliary.name}")
        self.assertEqual(rc, 0, output)
        self.assertEqual(json.loads(output)["path"], str(auxiliary / "SKILL.md"))
        rc, output = audit(self.ws, "validate", "--json")
        self.assertEqual(rc, 0, output)
        self.assertTrue(waited, "registration completed before the sync rolled back")

    @unittest.skipUnless(os.name == "posix", "POSIX 旧默认 /tmp 锁路径")
    def test_register_waits_for_legacy_default_tmpdir_lock(self):
        from template_sync import INSTANCE_SKILL_REGISTRIES
        from test_skill_audit import audit

        bootstrap = self.ws / ".workspace/bootstrap.json"
        config = json.loads(osnorm.read_text(bootstrap))
        config["skills"] = {"registered_roots": ["workspace-skills", "workspace-skills-local"]}
        osnorm.write_text(bootstrap, json.dumps(config), newline="lf")
        first_sync = self.run_sync("--apply", "--json")
        self.assertEqual(first_sync.returncode, 0, first_sync.stdout + first_sync.stderr)
        auxiliary = self._create_approved_auxiliary_skill()
        register, lock = (self.ws / rel for rel in INSTANCE_SKILL_REGISTRIES["workspace-auxiliary"])
        uid = getattr(os, "getuid", lambda: 0)()
        scope = hashlib.sha256(str(self.ws.resolve()).encode("utf-8")).hexdigest()[:24]
        legacy_default = Path("/tmp") / f"workspace-template-locks-{uid}" / f"skill-registry-{scope}.lock"
        legacy_default.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        ready, release = (Path(self.tmp.name) / name for name in ("legacy-ready", "legacy-release"))
        holder = (
            "from pathlib import Path\n"
            "import fcntl, time\n"
            f"handle = open(Path({str(legacy_default)!r}), 'a+b')\n"
            "fcntl.flock(handle.fileno(), fcntl.LOCK_EX)\n"
            f"Path({str(ready)!r}).touch()\n"
            "deadline = time.monotonic() + 15\n"
            f"while not Path({str(release)!r}).exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.01)\n"
            "fcntl.flock(handle.fileno(), fcntl.LOCK_UN)\n"
            "handle.close()\n"
        )
        with subprocess.Popen([sys.executable, "-c", holder], cwd=ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as holding:
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and holding.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(ready.exists(), "legacy lock holder did not start")
                tmp_b = Path(self.tmp.name) / "tmp-register"
                tmp_b.mkdir()
                env_b = {**os.environ, "TMPDIR": str(tmp_b)}
                env_b.pop("TEMP", None)
                env_b.pop("TMP", None)
                command = [sys.executable, "-B", "scripts/skill_audit.py", "register",
                           auxiliary.name, "--type", "workspace-auxiliary",
                           "--directory", str(auxiliary)]
                with subprocess.Popen(command, cwd=self.ws, env=env_b, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as registering:
                    try:
                        try:
                            registering.communicate(timeout=2)
                            waited = False
                        except subprocess.TimeoutExpired:
                            waited = True
                        release.touch()
                        reg_out, reg_err = registering.communicate(timeout=15)
                        self.assertEqual(registering.returncode, 0, reg_out + reg_err)
                        payload = json.loads(reg_out)
                        self.assertEqual(payload["registered"], auxiliary.name)
                        self.assertEqual(payload["type"], "workspace-auxiliary")
                        self.assertEqual(payload["entry"],
                                         auxiliary.relative_to(self.ws).as_posix() + "/SKILL.md")
                        self.assertIn(auxiliary.name, osnorm.read_text(register))
                        self.assertEqual(json.loads(lock.read_bytes())["skills"][0]["name"],
                                         auxiliary.name)
                    finally:
                        release.touch()
                        if registering.poll() is None:
                            registering.kill()
            finally:
                release.touch()
                if holding.poll() is None:
                    holding.kill()
                holding.communicate(timeout=5)

        rc, output = audit(self.ws, "get", f"workspace-skills-local:{auxiliary.name}")
        self.assertEqual(rc, 0, output)
        self.assertEqual(json.loads(output)["path"], str(auxiliary / "SKILL.md"))
        rc, output = audit(self.ws, "validate", "--json")
        self.assertEqual(rc, 0, output)
        self.assertTrue(waited, "registration did not wait for the legacy default-tmpdir lock")

    def test_registry_lock_failure_reports_unavailable(self):
        bootstrap = self.ws / ".workspace/bootstrap.json"
        config = json.loads(osnorm.read_text(bootstrap))
        config["skills"] = {"registered_roots": ["workspace-skills", "workspace-skills-local"]}
        osnorm.write_text(bootstrap, json.dumps(config), newline="lf")
        first_sync = self.run_sync("--apply", "--json")
        self.assertEqual(first_sync.returncode, 0, first_sync.stdout + first_sync.stderr)
        auxiliary = self._create_approved_auxiliary_skill()
        uid = getattr(os, "getuid", lambda: 0)()
        scope = hashlib.sha256(str(self.ws.resolve()).encode("utf-8")).hexdigest()[:24]
        state_dir = Path.home() / ".local" / "state" / "workspace-template" / "registry-locks"
        legacy_lock = Path(tempfile.gettempdir()) / f"workspace-template-locks-{uid}" / f"skill-registry-{scope}.lock"
        custom_tmp = Path(self.tmp.name) / "tmp-lock"
        custom_tmp.mkdir()
        custom_legacy = custom_tmp / f"workspace-template-locks-{uid}" / f"skill-registry-{scope}.lock"
        custom_env = {**os.environ, "TMPDIR": str(custom_tmp)}
        custom_env.pop("TEMP", None)
        custom_env.pop("TMP", None)
        backup = self.ws / ".workspace" / "backup-lock-test"
        backup.mkdir()
        osnorm.write_text(backup / "MANIFEST.txt",
                          "# template_sync backup manifest\n[replaced]\n[added]\n[preserved]\n",
                          newline="lf")

        scenarios = [
            ("fixed-state", state_dir / f"registry-{scope}.lock", None),
            ("legacy-current-tmpdir", legacy_lock, None),
            ("legacy-custom-tmpdir", custom_legacy, custom_env),
        ]
        if os.name == "posix":
            default_legacy = Path("/tmp") / f"workspace-template-locks-{uid}" / f"skill-registry-{scope}.lock"
            scenarios.append(("legacy-default-tmpdir", default_legacy, custom_env))
        for label, lock_path, env in scenarios:
            with self.subTest(lock=label):
                lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                if lock_path.is_dir():
                    lock_path.rmdir()
                elif lock_path.exists() or lock_path.is_symlink():
                    lock_path.unlink()
                lock_path.mkdir()
                try:
                    self._assert_registry_lock_unavailable(auxiliary, backup, env=env)
                finally:
                    if lock_path.is_dir():
                        lock_path.rmdir()
                recovered = self._run_sync_env(("--rollback", str(backup)), env)
                self.assertEqual(recovered.returncode, 0, recovered.stdout + recovered.stderr)

    def _run_sync_env(self, args, env):
        if env is None:
            return self.run_sync(*args)
        return osnorm.run_text(self.sync_command(*args), cwd=ROOT, env=env, errors="replace")

    def _assert_registry_lock_unavailable(self, auxiliary, backup, *, env=None):
        sync = self._run_sync_env(("--apply", "--json"), env)
        self.assertEqual(sync.returncode, 1, sync.stdout + sync.stderr)
        self.assertEqual(json.loads(sync.stdout)["error"], "registry-lock-unavailable")
        register_cmd = [
            sys.executable, "-B", "scripts/skill_audit.py", "register", auxiliary.name,
            "--type", "workspace-auxiliary", "--directory", str(auxiliary)]
        register_kwargs = {"cwd": self.ws, "errors": "replace"}
        if env is not None:
            register_kwargs["env"] = env
        register = osnorm.run_text(register_cmd, **register_kwargs)
        self.assertEqual(register.returncode, 1, register.stdout + register.stderr)
        payload = json.loads(register.stdout)
        self.assertFalse(payload["valid"])
        self.assertEqual(payload["code"], "registry-lock-unavailable")
        rollback = self._run_sync_env(("--rollback", str(backup), "--json"), env)
        self.assertEqual(rollback.returncode, 1, rollback.stdout + rollback.stderr)
        self.assertEqual(json.loads(rollback.stdout)["error"], "registry-lock-unavailable")
        for flags in (("--json",), ("--list-refs", "--apply", "--json")):
            readonly = self._run_sync_env(flags, env)
            self.assertEqual(readonly.returncode, 0, readonly.stdout + readonly.stderr)

    def test_rollback_purge_preserves_new_version_user_registry_pair(self):
        """Old backup + purge must not move a new-format root REGISTER away from its lock."""
        self.assertEqual(self.run_sync("--apply").returncode, 0)
        directory = self.ws / "skills" / "demo-user"
        directory.mkdir(parents=True)
        osnorm.write_text(
            directory / "SKILL.md",
            '---\nname: demo-user\ndescription: "Use when testing demo-user."\nversion: 1.0.0\n---\n'
            "# demo-user\n", newline="lf")
        reg = osnorm.run_text(
            [sys.executable, "-B", "scripts/skill_audit.py", "register", "demo-user",
             "--type", "workspace-user", "--directory", "skills/demo-user"],
            cwd=self.ws, errors="replace")
        self.assertEqual(reg.returncode, 0, reg.stdout + reg.stderr)
        root_reg = self.ws / "skills" / "REGISTRY.md"
        root_lock = self.ws / "skills" / "REGISTRY.lock.json"
        before = (root_reg.read_bytes(), root_lock.read_bytes())
        backup = self.ws / ".workspace" / "backup-old-sync"
        backup.mkdir()
        osnorm.write_text(backup / "MANIFEST.txt",
                          "# template_sync backup manifest\n[replaced]\n[added]\n[preserved]\n",
                          newline="lf")
        p = osnorm.run_text(
            [sys.executable, str(SYNC), "--workspace", str(self.ws),
             "--rollback", str(backup), "--purge-generated"], cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(root_reg.read_bytes(), before[0])
        self.assertEqual(root_lock.read_bytes(), before[1])
        self.assertIn("保留未清除", p.stdout)
        got = osnorm.run_text(
            [sys.executable, "-B", "scripts/skill_audit.py", "get", "demo-user", "--json"],
            cwd=self.ws, errors="replace")
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
        payload = json.loads(got.stdout)
        self.assertTrue(payload.get("valid"))
        self.assertEqual(Path(payload.get("path", "")).name, "SKILL.md")
        self.assertEqual(Path(payload.get("path", "")).parent.name, "demo-user")

    def _create_approved_auxiliary_skill(self):
        from test_skill_audit import LOCAL_FULL, local_tool_row

        auxiliary = self.ws / ".workspace/skills-local/demo-maintenance"
        auxiliary.mkdir(parents=True)
        entry = auxiliary / "SKILL.md"
        osnorm.write_text(entry, LOCAL_FULL.format(name=auxiliary.name, state="approved"), newline="lf")
        osnorm.write_text(auxiliary / "APPROVAL.json", json.dumps({
            "approved_by": "user", "approved_at": "2026-11-10T01:00:00+08:00",
            "approved_skill_sha256": hashlib.sha256(entry.read_bytes()).hexdigest(),
            "approved_directive": "Approve the maintenance fixture.",
        }))
        local_tool_row(self.ws, auxiliary.name, auxiliary)
        return auxiliary

    def _sync_and_register_instance_skills(self):
        from template_sync import SKILL_REGISTRY_SKELETONS
        from test_skill_audit import FULL, audit, register_local

        # Model an existing instance so the installed engine is usable after rollback.
        for rel in ("scripts", ".workspace/skills"):
            shutil.copytree(self.tpl / rel, self.ws / rel)
        bootstrap = self.ws / ".workspace/bootstrap.json"
        config = json.loads(osnorm.read_text(bootstrap))
        config["skills"] = {"registered_roots": ["workspace-skills", "workspace-skills-local"]}
        osnorm.write_text(bootstrap, json.dumps(config))
        applied = self.run_sync("--apply", "--json")
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        backup = Path(json.loads(applied.stdout)["backup"])
        added = osnorm.read_text(backup / "MANIFEST.txt").split("[added]\n", 1)[1].split("\n[", 1)[0]
        self.assertTrue(set(SKILL_REGISTRY_SKELETONS) <= set(added.splitlines()), added)
        registers = (self.ws / rel for rel in SKILL_REGISTRY_SKELETONS if rel.endswith(".md"))
        empty_registers = {path: path.read_bytes() for path in registers}

        user = self.ws / "skills/demo-user"
        user.mkdir()
        osnorm.write_text(user / "SKILL.md", FULL.format(name=user.name), newline="lf")
        rc, out = audit(self.ws, "register", user.name, "--type", "workspace-user", "--directory", str(user))
        self.assertEqual(rc, 0, out)
        auxiliary = self._create_approved_auxiliary_skill()
        rc, out = register_local(self.ws, auxiliary)
        self.assertEqual(rc, 0, out)
        for name in (user.name, f"workspace-skills-local:{auxiliary.name}"):
            rc, out = audit(self.ws, "get", name)
            self.assertEqual(rc, 0, out)
        rc, out = audit(self.ws, "validate", "--json")
        self.assertEqual(rc, 0, out)
        return backup, user, auxiliary, empty_registers

    def test_rollback_preserves_both_populated_instance_registries(self):
        from template_sync import SKILL_REGISTRY_SKELETONS
        from test_skill_audit import audit

        backup, user, auxiliary, _ = self._sync_and_register_instance_skills()
        entry, approval = auxiliary / "SKILL.md", auxiliary / "APPROVAL.json"
        files = [self.ws / rel for rel in SKILL_REGISTRY_SKELETONS] + [entry, approval]
        before = {path: path.read_bytes() for path in files}
        rolled_back = self.run_sync("--rollback", str(backup), "--purge-generated")
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        for path, content in before.items():
            with self.subTest(path=path.relative_to(self.ws)):
                self.assertTrue(path.is_file(), rolled_back.stdout)
                self.assertEqual(path.read_bytes(), content)
        for name, path in ((user.name, user / "SKILL.md"), (auxiliary.name, entry)):
            rc, out = audit(self.ws, "get", name)
            self.assertEqual(rc, 0, out)
            self.assertEqual(json.loads(out)["path"], str(path))

    def _assert_rollback_preserves_invalid_instance_locks(self, damage_lock):
        from test_skill_audit import audit

        backup, user, auxiliary, empty_registers = self._sync_and_register_instance_skills()
        files = [user / "SKILL.md", auxiliary / "SKILL.md", auxiliary / "APPROVAL.json"]
        for register, empty in empty_registers.items():
            register.write_bytes(empty)
            lock = register.with_name("REGISTRY.lock.json")
            text = osnorm.read_text(lock).rstrip()
            self.assertTrue(json.loads(text)["skills"])
            osnorm.write_text(lock, damage_lock(text, register))
            files.extend((register, lock))
        rc, out = audit(self.ws, "validate", "--json")
        self.assertEqual(rc, 1, out)
        invalid = [issue["message"] for issue in json.loads(out)["issues"] if issue["code"] == "invalid-lock"]
        self.assertCountEqual(invalid, ["workspace-user LOCK schema invalid", "workspace-auxiliary LOCK schema invalid"])

        before = {path: path.read_bytes() for path in files}
        rolled_back = self.run_sync("--rollback", str(backup), "--purge-generated")
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        for path, content in before.items():
            with self.subTest(path=path.relative_to(self.ws)):
                self.assertTrue(path.is_file(), rolled_back.stdout)
                self.assertEqual(path.read_bytes(), content)

    def test_rollback_preserves_locks_with_duplicate_skills_members(self):
        self._assert_rollback_preserves_invalid_instance_locks(lambda text, _: text[:-1] + ', "skills": []}\n')

    def test_rollback_preserves_invalid_locks_with_empty_skills(self):
        def invalid_metadata(text, register):
            lock = json.loads(text)
            lock["skills"] = []
            if register.parent.name == "skills":
                lock["schema"] = True
            else:
                lock["updated_at"] = "missing timestamp"
            return json.dumps(lock) + "\n"

        self._assert_rollback_preserves_invalid_instance_locks(invalid_metadata)

    def test_rollback_preserves_unsupported_schema_and_naive_timestamp(self):
        def invalid_metadata(text, register):
            lock = json.loads(text)
            lock["skills"] = []
            if register.parent.name == "skills":
                lock["schema"] = 2
            else:
                lock["updated_at"] = "2026-12-15T00:00:00"
            return json.dumps(lock) + "\n"

        self._assert_rollback_preserves_invalid_instance_locks(invalid_metadata)

    def test_rollback_removes_valid_empty_lock_skeletons(self):
        from template_sync import SKILL_REGISTRY_SKELETONS

        applied = self.run_sync("--apply", "--json")
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        backup = Path(json.loads(applied.stdout)["backup"])
        for rel in SKILL_REGISTRY_SKELETONS:
            path = self.ws / rel
            self.assertTrue(path.is_file(), rel)
            if rel.endswith(".json"):
                data = json.loads(osnorm.read_text(path))
                self.assertEqual(data.get("skills"), [], rel)
        rolled_back = self.run_sync("--rollback", str(backup), "--purge-generated")
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        for rel in SKILL_REGISTRY_SKELETONS:
            self.assertFalse((self.ws / rel).exists(), rel)

    def test_rollback_preserves_partially_edited_auxiliary_pair(self):
        applied = self.run_sync("--apply", "--json")
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        backup = Path(json.loads(applied.stdout)["backup"])
        register = self.ws / ".workspace/skills-local/REGISTRY.md"
        lock = register.with_name("REGISTRY.lock.json")
        # A damaged row type and an empty lock still leave a recoverable route.
        osnorm.write_text(register, osnorm.read_text(register)
                          + "| demo-recovery | Description | | damaged | approved | SKILL.md |\n")
        before = {path: path.read_bytes() for path in (register, lock)}
        rolled_back = self.run_sync("--rollback", str(backup), "--purge-generated")
        self.assertEqual(rolled_back.returncode, 0, rolled_back.stdout + rolled_back.stderr)
        for path, content in before.items():
            self.assertTrue(path.is_file(), rolled_back.stdout)
            self.assertEqual(path.read_bytes(), content)

    def test_rollback_purges_generated_files(self):
        """第 3 步生成的 REGISTRY/索引：升级前不存在时，--purge-generated 要删掉。"""
        self.assertEqual(self.run_sync("--apply").returncode, 0)
        reg = self.ws / "skills" / "REGISTRY.md"
        reg.parent.mkdir(parents=True, exist_ok=True)
        osnorm.write_text(reg, "# generated\n", newline="lf")
        (self.ws / "notes").mkdir(exist_ok=True)
        osnorm.write_text(self.ws / "notes" / "INDEX.md", "# idx\n", newline="lf")
        bk = sorted((self.ws / ".workspace").glob("backup-*-sync"))[-1]
        p = osnorm.run_text([sys.executable, str(SYNC), "--workspace", str(self.ws),
                            "--rollback", str(bk), "--purge-generated"], cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertFalse(reg.exists())
        self.assertFalse((self.ws / "notes" / "INDEX.md").exists())
        self.assertTrue((self.ws / "AGENT_RULES.md").is_file())

    def test_rollback_without_manifest_fails(self):
        bk = self.ws / ".workspace" / "backup-empty"
        bk.mkdir()
        p = osnorm.run_text([sys.executable, str(SYNC), "--workspace", str(self.ws),
                            "--rollback", str(bk)], cwd=ROOT)
        self.assertEqual(p.returncode, 2)
        self.assertIn("MANIFEST", p.stderr + p.stdout)


def _make_fixture_template(base: Path) -> Path:
    """最小的「模板仓」：两个 TEMPLATE_FILES + 一个永远 clean=false 的 verify_rules 桩。"""
    tpl = base / "tpl"
    (tpl / "scripts").mkdir(parents=True)
    osnorm.write_text(tpl / "AGENT_RULES.md", "# 模板\n\n> **模板政策版本：`9.9.9`。**\n", newline="lf")
    osnorm.write_text(tpl / "README.md", "template readme\n", newline="lf")
    osnorm.write_text(tpl / "scripts" / "verify_rules.py", 'TEMPLATE_FILES = ["AGENT_RULES.md", "README.md"]\n'
        "import json\n"
        "import sys\n"
        "if __name__ == '__main__':\n"
        "    data = {'clean': False, 'findings': ['forced-by-test']}\n"
        "    if '--json' in sys.argv:\n"
        "        open(sys.argv[sys.argv.index('--json') + 1], 'w', encoding='utf-8').write(json.dumps(data))\n"
        "    print(json.dumps(data))\n", newline="lf")
    subprocess.run(["git", "init", "-q", str(tpl)], check=True)
    subprocess.run(["git", "-C", str(tpl), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tpl), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "commit", "-q", "-m", "tpl"], check=True)
    return tpl


@unittest.skipUnless(shutil.which("git"), "未安装 git：本套用例需要真实 git 仓库")
class Transactional(unittest.TestCase):
    """同步是事务性的：verify 不过或写盘中途失败，默认回到同步前，不留半套状态。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.tpl = _make_fixture_template(base)
        self.ws = base / "ws"
        (self.ws / ".workspace").mkdir(parents=True)
        osnorm.write_text(self.ws / ".workspace" / "bootstrap.json", json.dumps({
            "workspace_status": "active",
            "python": {"mode": "local-venv", "runtime": {"identifier": "/x/.venv-312", "version": "3.12.0"}},
            "template": {"source_repo": str(ROOT), "current_policy_version": "2.4.0"},
        }, ensure_ascii=False, indent=2) + "\n", newline="lf")
        self.old_rules = "# 旧规则\n\n> **模板政策版本：`2.4.0`。**\n"
        osnorm.write_text(self.ws / "AGENT_RULES.md", self.old_rules, newline="lf")

    def tearDown(self):
        self.tmp.cleanup()

    def run_sync(self, *args):
        return osnorm.run_text([sys.executable, str(SYNC), "--workspace", str(self.ws),
                               "--template", str(self.tpl), "--ref", "HEAD", *args], cwd=ROOT)

    def test_verify_failure_rolls_back(self):
        boot_before = osnorm.read_bytes(self.ws / ".workspace" / "bootstrap.json")
        p = self.run_sync("--apply", "--verify")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("自动回滚", p.stderr)
        self.assertEqual(osnorm.read_text(self.ws / "AGENT_RULES.md", bom=False, newline="preserve"), self.old_rules)
        # bootstrap 逐字节回到同步前（含 python/gate 段，不只是版本字段）
        self.assertEqual(osnorm.read_bytes(self.ws / ".workspace" / "bootstrap.json"), boot_before)
        self.assertFalse((self.ws / "scripts").exists())      # 本次新增的目录被清掉
        boot = json.loads(osnorm.read_text(self.ws / ".workspace" / "bootstrap.json", bom=False, newline="preserve"))
        self.assertEqual((boot.get("template") or {}).get("current_policy_version"), "2.4.0")

    def test_verify_failure_keep_on_fail(self):
        p = self.run_sync("--apply", "--verify", "--keep-on-fail")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertNotIn("自动回滚", p.stderr)          # 明确要求保留：不回滚
        self.assertIn("9.9.9", osnorm.read_text(self.ws / "AGENT_RULES.md", bom=False, newline="preserve"))

    def test_verify_exception_rolls_back(self):
        """校验器本身抛异常（不是 clean:false）也要回滚，rc=3。"""
        import importlib.util
        import unittest.mock as mock

        spec = importlib.util.spec_from_file_location("tpl_sync_mod", SYNC)
        mod = importlib.util.module_from_spec(spec)          # type: ignore[arg-type]
        spec.loader.exec_module(mod)                          # type: ignore[union-attr]
        real_run = subprocess.run

        def fake_run(cmd, *a, **kw):
            if any("verify_rules.py" in str(c) for c in cmd):
                raise FileNotFoundError("injected: verify 起不来")
            return real_run(cmd, *a, **kw)

        boot_before = osnorm.read_bytes(self.ws / ".workspace" / "bootstrap.json")
        # 就地调用会写真实 stdout/stderr：用 StringIO 兜住，避免终端编码（cp1252）影响断言
        with mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = mod.main(["--workspace", str(self.ws), "--template", str(self.tpl),
                           "--ref", "HEAD", "--apply", "--verify"])
        self.assertEqual(rc, 3)
        self.assertEqual(osnorm.read_text(self.ws / "AGENT_RULES.md", bom=False, newline="preserve"), self.old_rules)
        self.assertEqual(osnorm.read_bytes(self.ws / ".workspace" / "bootstrap.json"), boot_before)

    def test_rollback_failure_returns_4(self):
        """回滚本身失败时返回 4（与「已回滚」的 2/3 区分），提示按 MANIFEST 手工恢复。"""
        import importlib.util
        import unittest.mock as mock

        spec = importlib.util.spec_from_file_location("tpl_sync_mod4", SYNC)
        mod = importlib.util.module_from_spec(spec)          # type: ignore[arg-type]
        spec.loader.exec_module(mod)                          # type: ignore[union-attr]
        with mock.patch.object(mod, "_rollback", return_value=2), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = mod.main(["--workspace", str(self.ws), "--template", str(self.tpl),
                           "--ref", "HEAD", "--apply", "--verify"])
        self.assertEqual(rc, 4)

    @unittest.skipIf(os.name == "nt", "Windows 上创建符号链接需要额外权限")
    def test_write_failure_rolls_back(self):
        # 悬空符号链接：第二个文件复制时抛 FileNotFoundError，前面已写入的 AGENT_RULES.md 必须被放回
        (self.ws / "README.md").symlink_to(self.ws / "missing" / "x.md")
        p = self.run_sync("--apply")
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertIn("自动回滚", p.stderr)
        self.assertEqual(osnorm.read_text(self.ws / "AGENT_RULES.md", bom=False, newline="preserve"), self.old_rules)


    def test_rollback_keeps_registry_with_foreign_namespace(self):
        """REGISTRY 里已有用户自己的命名空间时，--purge-generated 不得删除它。

        删掉后 `skill_audit --sync-registry` 只会重建 workspace-skills 那一节，
        个人库/本地层等行再也回不来 → 静默丢用户数据。
        """
        self.assertEqual(self.run_sync("--apply").returncode, 0)
        reg = self.ws / "skills" / "REGISTRY.md"
        reg.parent.mkdir(parents=True, exist_ok=True)
        osnorm.write_text(reg, "# Skills\n\n| 命名空间 | root | 索引 | 路由状态 | TOOLS |\n|---|---|---|---|---|\n"
            "| `workspace-skills` | `.workspace/skills/` | 无 | 已登记（0 入口） | TOOLS |\n"
            "| `skills` | `/home/u/skills` | 根路由 | 已登记 | TOOLS |\n", newline="lf")
        bk = sorted((self.ws / ".workspace").glob("backup-*-sync"))[-1]
        p = osnorm.run_text([sys.executable, str(SYNC), "--workspace", str(self.ws),
                            "--rollback", str(bk), "--purge-generated"], cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(reg.is_file(), "含用户命名空间的 REGISTRY 被删掉了")
        self.assertIn("保留未清除", p.stdout)
        self.assertIn("`skills`", osnorm.read_text(reg, bom=False, newline="preserve"))

    def test_rollback_keeps_registry_with_local_layer_namespace(self):
        """本地层命名空间 `workspace-skills-local` 也是用户数据：purge 不得删。

        历史 bug：判定用 `startswith("workspace-skills")`，而本地层恰好以它开头 →
        被判成模板原生 → 一个刚引入本地层的全新工作区会被静默删掉整张 REGISTRY。
        """
        self.assertEqual(self.run_sync("--apply").returncode, 0)
        reg = self.ws / "skills" / "REGISTRY.md"
        reg.parent.mkdir(parents=True, exist_ok=True)
        osnorm.write_text(reg, "# Skills\n\n| 命名空间 | root | 索引 | 路由状态 | TOOLS |\n|---|---|---|---|---|\n"
            "| `workspace-skills` | `.workspace/skills/` | 无 | 已登记（0 入口） | TOOLS |\n"
            "| `workspace-skills-local` | `.workspace/skills-local/` | 无 | 已登记（1 个本地 skill） | TOOLS |\n", newline="lf")
        bk = sorted((self.ws / ".workspace").glob("backup-*-sync"))[-1]
        p = osnorm.run_text([sys.executable, str(SYNC), "--workspace", str(self.ws),
                            "--rollback", str(bk), "--purge-generated"], cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(reg.is_file(), "含本地层命名空间的 REGISTRY 被删掉了")
        self.assertIn("workspace-skills-local", osnorm.read_text(reg, bom=False, newline="preserve"))

    def test_rollback_snapshots_purged_generated(self):
        """被清除的生成物必须先留快照，否则「清除」等于不可恢复。"""
        self.assertEqual(self.run_sync("--apply").returncode, 0)
        reg = self.ws / "skills" / "REGISTRY.md"
        reg.parent.mkdir(parents=True, exist_ok=True)
        osnorm.write_text(reg, "# generated\n", newline="lf")
        bk = sorted((self.ws / ".workspace").glob("backup-*-sync"))[-1]
        p = osnorm.run_text([sys.executable, str(SYNC), "--workspace", str(self.ws),
                            "--rollback", str(bk), "--purge-generated"], cwd=ROOT)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertFalse(reg.exists())
        snap = bk / "purged" / "skills" / "REGISTRY.md"
        self.assertTrue(snap.is_file(), "清除前没有留快照")
        self.assertEqual(osnorm.read_text(snap, bom=False, newline="preserve"), "# generated\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
