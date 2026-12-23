#!/usr/bin/env python3
"""R5 升级入口回归：只读迁移待办、无自动迁移路径、显式 apply/rollback 文档闭环。"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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

    def test_only_consistent_certification_is_reported(self):
        self.write_boot({"toolchain_contract": 2})
        scripts = self.ws / "scripts"
        scripts.mkdir()
        (scripts / "workspace_preflight.py").touch()
        before = {path: path.read_bytes() for path in self.ws.rglob("*") if path.is_file()}
        initialized = dict(state="initialized", initialized=True, exit_code=0,
                           missing=[], errors=[], next_actions=[])
        missing = ["toolchain.alpha"]
        errors = [{"code": "E_TOOLCHAIN_INVALID"}]
        actions = [{"id": "resolve_required_tool", "for": missing[0]}]
        uninitialized = dict(initialized, state="uninitialized", initialized=False, exit_code=3,
                             missing=missing, next_actions=actions)
        failed = dict(uninitialized, state="error", exit_code=1, errors=errors, next_actions=[])
        migration = dict(id="runtime_migration_pending", status_only=True, command="")
        conflicts = {
            "schema_bool": dict(schema_version=True),
            "schema_unknown": dict(schema_version=3),
            "migration_ask": dict(next_actions=[dict(migration, ask_user=True)]),
            "migration_wrong_field": dict(next_actions=[{**migration, "for": missing[0]}]),
            "migration_bad_summary": dict(next_actions=[dict(migration, summary=0)]),
            "migration_not_status": dict(next_actions=[dict(migration, status_only=1)]),
            "false_success": dict(initialized=False),
            "integer_boolean": dict(initialized=1),
            "missing": dict(missing=missing),
            "missing_type": dict(missing="toolchain.alpha"),
            "missing_entry_type": dict(missing=[{}]),
            "error": dict(errors=errors),
            "singular_error": dict(error="bad bootstrap"),
            "errors_type": dict(errors="invalid"),
            "supplement": dict(next_actions=actions),
            "supplement_disguised_as_status": dict(next_actions=[dict(actions[0], status_only=True)]),
            "legacy_migration_exec": dict(next_actions=[dict(id="runtime_migration_pending",
                                                              status_only=True, command="--apply")]),
            "actions_type": dict(next_actions=None),
            "action_type": dict(next_actions=["runtime_migration_pending"]),
            "conflict_bundle": dict(initialized=False, missing=missing, errors=errors, next_actions=actions),
            "reported_code": dict(exit_code=3),
            "boolean_code": dict(exit_code=False),
            "float_code": dict(exit_code=0.0),
            "state_type": dict(state=[]),
        }
        cases = [(label, 0, dict(initialized, **changes), "unavailable")
                 for label, changes in conflicts.items()]
        cases += [(f"absent_{field}", 0, {k: v for k, v in initialized.items() if k != field}, "unavailable")
                  for field in initialized]
        cases += [
            ("initialized", 0, initialized, "initialized"),
            ("uninitialized", 3, uninitialized, "uninitialized"),
            ("error", 1, failed, "error"),
            ("process_code", 1, initialized, "unavailable"),
            ("boolean_process_code", False, initialized, "unavailable"),
            ("missing_state_conflict", 3, dict(uninitialized, errors=errors), "unavailable"),
            ("error_state_conflict", 1, dict(failed, next_actions=actions), "unavailable"),
            ("non_json", 0, "traceback", "unavailable"),
            ("v2_compact", 0, dict(state="initialized", next_actions=[]), "unavailable"),
            ("v2_migration", 0, dict(state="initialized", next_actions=[migration]), "unavailable"),
            ("wrong_target", 3, dict(uninitialized, missing=["toolchain.beta"]), "unavailable"),
            ("invalid_action", 3, dict(uninitialized, next_actions=[{}]), "unavailable"),
            ("no_gap", 3, dict(uninitialized, missing=[], next_actions=[]), "unavailable"),
            ("no_error", 1, dict(failed, errors=[]), "unavailable"),
            ("bad_error", 1, dict(failed, errors=[None]), "unavailable"),
            ("bool_error", 1, dict(failed, exit_code=True), "unavailable"),
            ("bad_process", True, failed, "unavailable"),
        ]
        for label, rc, payload, expect in cases:
            with self.subTest(label=label):
                stdout = payload if isinstance(payload, str) else json.dumps(payload)
                proc = subprocess.CompletedProcess([], rc, stdout)
                with mock.patch.object(osnorm, "run_text", return_value=proc) as call:
                    report = template_sync._runtime_migration_report(self.ws)
                call.assert_called_once()
                self.assertEqual(call.call_args.args[0][3:],
                                 ["--check-initialized", "--contract=2", "--json"])
                self.assertEqual(report["certification_state"], expect)
                self.assertFalse(report["pending"] or report["auto_migrate"])
                if expect == "unavailable":
                    self.assertNotIn("missing", report)
                    self.assertNotIn("next_actions", report)
                    self.assertIn("--check-initialized --contract=2 --json", report["note"])
                else:
                    self.assertEqual(report["missing"], payload["missing"])
                    self.assertEqual(report["next_actions"], payload["next_actions"])
                self.assertEqual({path: path.read_bytes() for path in self.ws.rglob("*") if path.is_file()},
                                 before)

    def test_compact_receipt_is_scoped_to_legacy_sync_even_in_partial_distribution(self):
        scripts = self.ws / "scripts"
        scripts.mkdir()
        preflight = scripts / "workspace_preflight.py"
        osnorm.write_text(preflight, "print('{\"state\":\"initialized\",\"next_actions\":[]}')\n", newline="lf")
        self.assertEqual(template_sync._runtime_migration_report(self.ws)["certification_state"], "initialized")
        manifest = self.ws / ".workspace/toolchains.json"
        manifest.write_bytes(b"{")
        self.assertEqual(template_sync._runtime_migration_report(self.ws)["certification_state"], "unavailable")
        manifest.unlink()
        sibling = scripts / "certification_contract.py"
        foreign = mock.Mock()
        with mock.patch.dict(sys.modules, certification_contract=foreign), \
             mock.patch.object(template_sync, "_SCRIPT_DIR", str(scripts)), \
             mock.patch.object(osnorm, "run_text", wraps=osnorm.run_text) as run:
            for content in (None, "broken syntax!", "CONTRACT_API = 'unknown'\ndef valid_check(*a, **k): return True",
                            "raise SystemExit(0)"):
                with self.subTest(content=content):
                    if content is not None:
                        osnorm.write_text(sibling, content, newline="lf")
                    report = template_sync._runtime_migration_report(self.ws)
                    self.assertEqual(report["certification_state"], "unavailable")
                    self.assertIn("--check-initialized --contract=2 --json", report["note"])
                    run.assert_not_called()
            shutil.copyfile(ROOT / "scripts/certification_contract.py", sibling)
            self.assertEqual(template_sync._runtime_migration_report(self.ws)["certification_state"], "initialized")
            run.assert_called_once()
        foreign.valid_check.assert_not_called()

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

    def test_rejected_copy_never_supplies_certification(self):
        for rollback_fails in (False, True):
            with self.subTest(rollback_fails=rollback_fails):
                output = io.StringIO()
                args = ["--workspace", str(self.ws), "--template", str(self.tpl), "--ref", "HEAD",
                        "--apply", "--verify", "--json"]
                with mock.patch.object(template_sync, "_rollback", wraps=template_sync._rollback) as undo, \
                     mock.patch.object(osnorm, "run_text", wraps=osnorm.run_text) as run, \
                     redirect_stdout(output), redirect_stderr(io.StringIO()):
                    if rollback_fails:
                        undo.return_value = 2
                    rc = template_sync.main(args)
                self.assertEqual(rc, 4 if rollback_fails else 2, output.getvalue())
                undo.assert_called_once()
                self.assertEqual((self.ws / "scripts/workspace_preflight.py").exists(), rollback_fails)
                self.assertFalse(any("--check-initialized" in c.args[0] for c in run.call_args_list))
                report = json.loads(output.getvalue())["runtime_migration"]
                self.assertEqual(report["certification_state"], "unavailable")
                self.assertFalse(report["auto_migrate"])
                self.assertIn("--check-initialized", report["note"])

    def test_only_unambiguous_current_verify_output_is_clean(self):
        for rc, wire in ((0, ""), (0, "null"), (0, "[]"), (0, '{"clean":"false"}'),
                         (0, '{"clean":1}'), (0, '{"clean":false,"clean":true}'),
                         (0, '{"clean":true,"findings":{}}'), (0, '{"clean":true,"findings":["x"]}'),
                         (0, '{"clean":true,"error":"failed"}'), (0, '{"clean":true,"x":NaN}'),
                         (0, '{"clean":true}'), (0, '{"clean":true,"findings":[1]}'),
                         (0, '{"clean":true,"findings":[],"errors":["failed"]}'),
                         (0, '{"clean":true,"findings":[],"x":1e999}'),
                         (0, '{"clean":"false","findings":[]}'), (0, '{"clean":1,"findings":[]}'),
                         (0, '{"clean":false,"clean":true,"findings":[]}'),
                         (1, '{"clean":true,"findings":[]}'), (False, '{"clean":true,"findings":[]}')):
            with self.subTest(rc=rc, wire=wire):
                proc = subprocess.CompletedProcess([], rc, wire)
                self.assertIs(template_sync._verify_receipt(proc)["clean"], False)

    def test_manual_restore_reports_without_executing_restored_code(self):
        original = (self.ws / "AGENT_RULES.md").read_bytes()
        for as_json in (False, True):
            backup = json.loads(self.run_sync("--apply", "--json").stdout)["backup"]
            for mode in ("missing", "exception", "restore"):
                target = str(self.ws / "no-manifest") if mode == "missing" else backup
                args = ["--workspace", str(self.ws), "--rollback", target]
                with mock.patch.object(osnorm, "run_text", wraps=osnorm.run_text) as run, \
                     mock.patch.object(template_sync, "_rollback", wraps=template_sync._rollback) as undo, \
                     redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                    if mode == "exception":
                        undo.side_effect = OSError("failed to restore")
                    rc = template_sync.main(args + (["--json"] if as_json else []))
                undo.assert_called_once()
                self.assertEqual(rc, {"missing": 2, "exception": 1, "restore": 0}[mode])
                self.assertFalse(any("--check-initialized" in c.args[0] for c in run.call_args_list))
                text = out.getvalue() + err.getvalue()
                self.assertIn("--check-initialized --contract=2 --json", text)
                self.assertEqual("回滚完成" in text, mode == "restore")
                self.assertEqual("手工恢复" in text, mode == "exception")
                self.assertEqual((self.ws / "AGENT_RULES.md").read_bytes() == original, mode == "restore")
                if as_json:
                    report = json.loads(out.getvalue())
                    self.assertEqual(report["rollback_rc"], rc)
                    self.assertEqual(report["runtime_migration"]["certification_state"], "unavailable")

    def test_final_tree_and_both_renderers(self):
        for mode, code, restored, checks in (
                ("preview", 0, True, 0), ("apply", 0, False, 1), ("clean", 0, False, 1),
                ("no-stale", 2, True, 0), ("stale", 2, True, 0), ("old", 2, True, 1),
                ("keep", 2, False, 0), ("start", 3, True, 1), ("write", 3, True, 1),
                ("wrong-type", 2, True, 0), ("malformed", 2, True, 0), ("nonzero", 2, True, 0),
                ("dirty", 2, True, 0), ("compact", 2, True, 1),
                ("rollback", 4, False, 0), ("rollback-raise", 4, False, 0)):
            for as_json in (False, True):
                with self.subTest(mode=mode, json=as_json):
                    case = SyncReportsRuntimeMigration()
                    self.addCleanup(case.doCleanups)
                    case.setUp()
                    self._check_final(case.ws, case.tpl, mode, code, restored, checks, as_json)

    def _check_final(self, ws, tpl, mode, code, restored, checks, as_json):
        stale = ws / ".workspace/.verify-tmp.json"
        old_success = b'{"clean":true,"findings":[]}'
        if mode != "no-stale":
            stale.write_bytes(old_success)
        if mode == "clean":
            from mark_rules import build_registry
            osnorm.write_text(ws / ".workspace/rule-clauses.json", json.dumps(build_registry(tpl)))
        script = ws / "scripts/workspace_preflight.py"
        if restored and checks:
            script.parent.mkdir()
            key = "toolchain.local_binding"
            task = {**wp._action("runtime_migration_pending"), "for": key}
            old = dict(schema_version=2, state="uninitialized", initialized=False, exit_code=3,
                       errors=[], missing=[key], next_actions=[task])
            if mode == "compact":
                old = {"state": "initialized", "grandfathered": [], "next_actions": []}
            osnorm.write_text(script, f"print({json.dumps(old)!r})\nraise SystemExit({old.get('exit_code', 0)})\n")
        rules = ws / "AGENT_RULES.md"
        boot = ws / ".workspace/bootstrap.json"
        ignore = ws / ".gitignore"
        ignore.write_bytes(b"local-ignore\n")
        original = {p: p.read_bytes() for p in (rules, boot, script, ignore) if p.is_file()}
        args = ["--workspace", str(ws), "--template", str(tpl), "--ref", "HEAD"]
        if mode != "preview":
            args.append("--apply")
        if mode not in ("preview", "apply"):
            args.append("--verify")
        if mode == "keep":
            args.append("--keep-on-fail")
        if as_json:
            args.append("--json")

        invoke, copy = osnorm.run_text, shutil.copy2
        results = []
        synthetic = {
            "nonzero": (7, '{"clean":true,"findings":[]}'),
            "wrong-type": (0, '{"clean":"false","findings":[]}'),
            "malformed": (0, "{"),
            "dirty": (0, '{"clean":false,"findings":["fresh failure"]}'),
        }

        def run(argv, **kw):
            if "--vs-template" not in argv:
                return invoke(argv, **kw)
            if mode == "start":
                raise OSError("verifier unavailable")
            if mode in synthetic:
                rc, wire = synthetic[mode]
                results.append(rc)
                return subprocess.CompletedProcess(argv, rc, wire, "")
            # The R5 template only supplies an inventory. Use the actual verifier
            # against its installed files, with or without a local registry.
            proc = invoke([*argv[:2], str(ROOT / "scripts/verify_rules.py"), *argv[3:]], **kw)
            results.append(proc.returncode)
            return proc

        def install(src, dst, *a, **kw):
            if mode == "write" and Path(dst) == script and "backup-" not in str(src):
                raise OSError("copy failed")
            return copy(src, dst, *a, **kw)

        with mock.patch.object(template_sync, "_rollback", wraps=template_sync._rollback) as undo, \
             mock.patch.object(shutil, "copy2", side_effect=install), \
             mock.patch.object(osnorm, "run_text", side_effect=run) as calls, \
             redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as err:
            if mode == "rollback":
                undo.return_value = 2
            if mode == "rollback-raise":
                undo.side_effect = OSError("restore failed")
            result = template_sync.main(args)
        text = output.getvalue() + err.getvalue()
        self.assertEqual(result, code, text)
        self.assertEqual(undo.call_count, int(bool(code) and mode != "keep"))
        self.assertEqual(sum("--check-initialized" in c.args[0] for c in calls.call_args_list), checks)
        verify = [c.args[0] for c in calls.call_args_list if "--vs-template" in c.args[0]]
        self.assertEqual(len(verify), int(mode not in ("preview", "apply", "write")))
        if verify:
            self.assertNotIn("--json", verify[0])
        if verify and mode != "start":
            if mode in synthetic:
                self.assertEqual(results, [synthetic[mode][0]])
                if mode == "dirty":
                    self.assertIn("fresh failure", text)
            else:
                self.assertEqual(results, [0 if mode == "clean" else 2])
                if mode != "clean":
                    self.assertIn("registry not found", text)
        self.assertEqual(stale.read_bytes() if stale.exists() else None,
                         None if mode == "no-stale" else old_success)
        if restored:
            self.assertEqual({p: p.read_bytes() for p in (rules, boot, script, ignore) if p.is_file()}, original)
        else:
            self.assertEqual(rules.read_bytes(), (tpl / rules.name).read_bytes())
            self.assertEqual(script.read_bytes(), (tpl / "scripts" / script.name).read_bytes())
        self.assertFalse((ws / ".workspace/.local/migrations").exists())
        state = ("uninitialized" if restored and mode != "compact" else "initialized") if checks else "unavailable"
        if as_json:
            data = json.loads(output.getvalue())
            report = data["runtime_migration"]
            self.assertEqual(report["certification_state"], state)
            self.assertFalse(report["auto_migrate"])
            if undo.called:
                self.assertEqual(data["auto_rollback"]["rollback_rc"] == 0, restored)
            if verify:
                self.assertIs(data["verify"]["clean"], mode == "clean")
                self.assertEqual(data["verify"]["returncode"], results[0] if results else None)
            self.assertIs(data.get("kept_on_fail", False), mode == "keep")
        elif undo.called:
            self.assertIn("已自动回滚" if restored else "手工恢复", text)
        self.assertEqual("恢复可信文件" in text, mode in ("keep", "rollback", "rollback-raise"))
        self.assertIn(state, text)
        self.assertIn("status-only", text)
        if not checks:
            self.assertIn("--check-initialized --contract=2 --json", text)
        elif restored and mode != "compact":
            self.assertIn("toolchain.local_binding", text)
            self.assertIn("runtime_migration_pending", text)
            self.assertNotIn("认证不可用", text)

    def test_apply_certifies_once_using_post_sync_report(self):
        scripts = self.ws / "scripts"
        scripts.mkdir()
        osnorm.write_text(scripts / "workspace_preflight.py", "raise SystemExit(99)\n", newline="lf")
        output = io.StringIO()
        args = ["--workspace", str(self.ws), "--template", str(self.tpl), "--ref", "HEAD",
                "--apply", "--json"]
        with mock.patch.object(osnorm, "run_text", wraps=osnorm.run_text) as run, redirect_stdout(output):
            rc = template_sync.main(args)
        self.assertEqual(rc, 0, output.getvalue())
        cert_calls = [call.args[0] for call in run.call_args_list if "--check-initialized" in call.args[0]]
        self.assertEqual(cert_calls, [[sys.executable, "-B", str(scripts / "workspace_preflight.py"),
                                      "--check-initialized", "--contract=2", "--json"]])
        report = json.loads(output.getvalue())["runtime_migration"]
        self.assertEqual(report["certification_state"], "initialized")
        self.assertFalse(report["auto_migrate"])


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
