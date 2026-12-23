"""The same --check wire samples must survive or fail in both advisory consumers."""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from tests import test_toolchain_v2 as fixtures
from tests.test_init_certification import SRC, osnorm, snapshot, wp
import certification_contract as contract
import template_sync as sync
import verify_rules

with mock.patch.object(sys, "path", [str(SRC / ".workspace/hooks"), *sys.path]):
    import init_coach as coach


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.StageOne()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.ws = self.case.ws

    def consume(self, wire, rc, state):
        before = snapshot(self.ws)
        proc = subprocess.CompletedProcess([], rc, wire, "")
        with mock.patch.object(osnorm, "run_text", return_value=proc) as run:
            report = sync._runtime_migration_report(self.ws)
            hint = coach.certification(osnorm, self.ws)
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assertEqual(call.args[0][-3:], ["--check-initialized", "--contract=2", "--json"])
            self.assertNotIn("--apply", call.args[0])
        self.assertEqual(snapshot(self.ws), before)
        self.assertFalse(report["auto_migrate"])
        self.assertEqual(report["certification_state"], state)
        if state == "unavailable":
            self.assertNotIn("next_actions", report)
            self.assertNotIn("missing", report)
            self.assertFalse(report["runtime_migration_pending"])
            self.assertIn("--check-initialized --contract=2 --json", report["note"])
        if state in ("error", "uninitialized"):
            self.assertEqual(hint["state"], state)
            for field in ("next_actions", "missing", "errors"):
                self.assertEqual(report[field], hint[field])
        else:
            self.assertIsNone(hint)

    def test_real_process_codes_and_summary(self):
        self.case.adopt()
        for state, rc in (("initialized", 0), ("uninitialized", 3), ("error", 1)):
            if rc == 3:
                self.case.update(fixtures.tool("alpha"))
            elif rc == 1:
                self.case.mp.unlink()
            args = [sys.executable, "-B", "scripts/workspace_preflight.py", "--contract=2", "--json"]
            for mode in ("--check-initialized", "--require-initialized"):
                result = osnorm.run_text([*args, mode], cwd=self.ws)
                self.assertEqual(result.returncode, rc if mode.startswith("--check") else int(bool(rc)))
                self.assertEqual(json.loads(result.stdout)["exit_code"], rc)
                if mode.startswith("--check"):
                    self.consume(result.stdout, result.returncode, state)
                    if not rc:
                        wire = result.stdout.strip()
                        for duplicate in ('"missing":["toolchain.alpha"]', '"next_actions":[{}]'):
                            self.consume("{" + duplicate + "," + wire[1:], 0, "unavailable")
                            self.consume(wire[:-1] + "," + duplicate + "}", 0, "unavailable")
            summary = wp.check_initialized(self.ws, 2, summary_only=True)
            self.assertTrue(wp.valid_certification_summary(summary))
            self.assertEqual((summary.state, summary.exit_code), (state, rc))
            self.assertFalse(wp.valid_certification_summary(summary._replace(exit_code=True)))

    def test_ambiguous_or_mistyped_receipts(self):
        self.case.adopt(fixtures.tool("alpha"), rc=4)
        base = wp.check_initialized(self.ws, 2)
        task, = base["next_actions"]
        wire = json.dumps(base)
        self.consume(wire, 3, "uninitialized")
        for extra in ('"missing":[]', '"other":NaN', '"other":Infinity', '"other":-Infinity',
                      '"other":1e999', '"other":{"a":0,"a":1}', '"other":"\\ud800"'):
            for bad in ("{" + extra + "," + wire[1:], wire[:-1] + "," + extra + "}"):
                with self.subTest(extra=extra):
                    self.consume(bad, 3, "unavailable")
        migration = {**wp._action("runtime_migration_pending"), "for": "toolchain.local_binding"}
        for invalid in ([task, task], [task, dict(task, id="verify_required_tool")],
                        [task, migration], [dict(task, id="decide_readme")],
                        [dict(task, reason=False)], [dict(task, ask_user=1)],
                        [dict(task, id="unregistered")], [{k: v for k, v in task.items() if k != "reason"}],
                        [dict(task, id="verify_required_tool", status_only=True, command="")],
                        [dict(task, status_only=True, command="")],
                        [{**task, "for": "toolchain.other"}], [dict(task, status_only=True)]):
            with self.subTest(actions=invalid):
                self.consume(json.dumps(dict(base, next_actions=invalid)), 3, "unavailable")
        for key, value in (("missing", base["missing"] * 2), ("schema_version", 2.0),
                           ("exit_code", 3.0), ("initialized", 0), ("errors", [{}])):
            self.consume(json.dumps({**base, key: value}), 3, "unavailable")
        self.consume(wire, 3.0, "unavailable")
        self.consume(wire, 1, "unavailable")
        failed = dict(base, state="error", exit_code=1, errors=[{"code": "E_BAD"}])
        self.consume(json.dumps(failed), 1, "unavailable")
        self.consume(json.dumps(dict(failed, next_actions=[])), 1, "error")
        self.consume(json.dumps(dict(failed, next_actions=[])), True, "unavailable")

    def test_classified_tool_actions_match_each_gap_once(self):
        self.case.adopt(fixtures.tool("alpha"), fixtures.tool("beta", "local"), rc=4)
        # Simulate unavailable local evidence even on hosts that can read mode 000.
        with mock.patch.object(fixtures.tc, "_local_status", return_value=("unknown", "unreadable")):
            base = wp.check_initialized(self.ws, 2)
        checks = base["checks"]
        tools = checks["toolchain"]
        self.assertEqual((tools["missing"], tools["unknown"]), (["alpha"], ["beta"]))
        resolve, verify = base["next_actions"]
        self.consume(json.dumps(base), 3, "uninitialized")
        self.consume(json.dumps(dict(base, next_actions=[verify, resolve])), 3, "uninitialized")
        swapped = [{**resolve, "for": verify["for"]}, {**verify, "for": resolve["for"]}]
        for actions in (swapped, [resolve], [verify], [], [resolve, verify, resolve],
                        [dict(resolve, id=verify["id"]), verify], [resolve, dict(verify, id=resolve["id"])],
                        [dict(resolve, status_only=True, skill="", command=""), verify]):
            with self.subTest(actions=actions):
                self.consume(json.dumps(dict(base, next_actions=actions)), 3, "unavailable")

        for field, bad in (("missing", None), ("unknown", "beta"), ("missing", [1]),
                           ("unknown", [""]), ("missing", ["alpha", "alpha"]),
                           ("unknown", ["beta", "alpha"]), ("missing", []),
                           ("unknown", ["beta", "other"])):
            with self.subTest(field=field, value=bad):
                altered = dict(checks, toolchain={**tools, field: bad})
                self.consume(json.dumps(dict(base, checks=altered)), 3, "unavailable")
        self.consume(json.dumps(dict(base, missing=base["missing"] + ["toolchain.extra"])), 3, "unavailable")
        raw = json.dumps(dict(base, next_actions=swapped))
        with mock.patch.object(coach.osnorm_loader, "load", return_value=osnorm), \
             mock.patch.object(osnorm, "run_text", return_value=subprocess.CompletedProcess([], 3, raw)) as run:
            self.assertIsNone(coach.context_for(self.ws, "swapped"))
            run.assert_called_once()
            self.assertFalse(coach._state_path(self.ws).exists())

    def test_tool_ids_keep_dots_and_literal_prefixes(self):
        names = ("alpha", "alpha.dev", "toolchain.alpha", "venv", "local_binding")
        self.case.adopt(*(fixtures.tool(name) for name in names), rc=4)
        base = wp.check_initialized(self.ws, 2)
        self.assertCountEqual(base["checks"]["toolchain"]["missing"], names)
        self.assertCountEqual(base["missing"], ["toolchain." + name for name in names])
        self.consume(json.dumps(base), 3, "uninitialized")

        # The literal ID toolchain.alpha is distinct from alpha, even across classes.
        self.case.update(fixtures.tool("alpha"), fixtures.tool("alpha.dev"),
                         fixtures.tool("toolchain.alpha", "local"))
        with mock.patch.object(fixtures.tc, "_local_status", return_value=("unknown", "unreadable")):
            mixed = wp.check_initialized(self.ws, 2)
        self.assertEqual(mixed["checks"]["toolchain"]["unknown"], ["toolchain.alpha"])
        self.consume(json.dumps(mixed), 3, "uninitialized")
        tasks = {a["for"]: a for a in mixed["next_actions"]}
        plain, dotted, prefixed = (tasks["toolchain." + name] for name in names[:3])
        for actions in ([plain, prefixed], [plain, dotted],
                        [plain, dict(dotted, id="verify_required_tool"), prefixed],
                        [plain, dict(dotted, status_only=True, skill="", command=""), prefixed],
                        [dotted, {**plain, "for": prefixed["for"]}, {**prefixed, "for": plain["for"]}]):
            with self.subTest(actions=actions):
                self.consume(json.dumps(dict(mixed, next_actions=actions)), 3, "unavailable")

    def test_tool_classification_does_not_require_unrelated_actions(self):
        self.case.adopt(fixtures.tool("alpha"), rc=4)
        base = wp.check_initialized(self.ws, 2)
        resolve, = base["next_actions"]
        self.consume(json.dumps(dict(base, next_actions=[])), 3, "unavailable")
        git = wp._action("decide_git_repo")
        mixed = dict(base, missing=[*base["missing"], git["for"], "workspace_status"],
                     next_actions=[git, resolve])
        self.consume(json.dumps(mixed), 3, "uninitialized")
        error = dict(mixed, state="error", exit_code=1, errors=[{"code": "E_BAD"}], next_actions=[])
        self.consume(json.dumps(error), 1, "error")

        # Keep references consistent to isolate the short ID and action checks.
        for key, action in ((" ", resolve), ("a b", resolve),
                            ("venv", wp._action("rebuild_venv")),
                            ("local_binding", wp._action("runtime_migration_pending"))):
            with self.subTest(key=key):
                target = "toolchain." + key
                checks = dict(base["checks"], toolchain=dict(base["checks"]["toolchain"], missing=[key]))
                changed = dict(base, checks=checks, missing=[target], next_actions=[{**action, "for": target}])
                self.consume(json.dumps(changed), 3, "unavailable")

        # A prefixed ID must not match the shorter target already in the receipt.
        checks = dict(base["checks"], toolchain=dict(base["checks"]["toolchain"], missing=["toolchain.alpha"]))
        self.consume(json.dumps(dict(base, checks=checks)), 3, "unavailable")

        # A P1 projection without v2 classifications can still be status-only.
        p1 = {**wp._action("resolve_required_tool"), "for": resolve["for"]}
        legacy = dict(base, checks={"toolchain": {"recorded": {"profile": "default"}}}, next_actions=[p1])
        self.consume(json.dumps(legacy), 3, "uninitialized")

    def test_legacy_migration_hint_stays_in_sync(self):
        self.case.adopt(fixtures.tool("alpha"), rc=4)
        migration = wp._action("runtime_migration_pending")
        full = dict(schema_version=1, state="uninitialized", exit_code=3, initialized=False,
                    errors=[], missing=[migration["for"]], next_actions=[migration])
        for version in (1, 2):
            wire = json.dumps(dict(full, schema_version=version))
            proc = subprocess.CompletedProcess([], 3, wire)
            with mock.patch.object(osnorm, "run_text", return_value=proc) as run:
                result = sync._runtime_migration_report(self.ws)
                self.assertIsNone(coach.certification(osnorm, self.ws))
            self.assertEqual(run.call_count, 2)
            self.assertEqual(result["certification_state"], "uninitialized" if version == 1 else "unavailable")
            self.assertIs(result["runtime_migration_pending"], version == 1)
            self.assertFalse(result["auto_migrate"])
        migration["for"] = "toolchain.local_binding"
        full.update(schema_version=2, missing=[migration["for"]])
        self.consume(json.dumps(full), 3, "uninitialized")
        for bad in (dict(migration, command="--apply"), dict(migration, ask_user=True),
                    dict(migration, status_only=False), dict(migration, status_only=1)):
            self.consume(json.dumps(dict(full, next_actions=[bad])), 3, "unavailable")

    def test_incomplete_decoder_never_starts_certification(self):
        self.case.adopt(fixtures.tool("alpha"), rc=4)
        before = snapshot(self.ws)
        for absent in (True, False):
            with mock.patch.object(osnorm, "strict_json_loads", None), mock.patch.object(osnorm, "run_text") as run:
                if absent:
                    del osnorm.strict_json_loads
                report = sync._runtime_migration_report(self.ws)
                self.assertEqual(report["certification_state"], "unavailable")
                self.assertIn("--check-initialized --contract=2 --json", report["note"])
                self.assertIsNone(coach.certification(osnorm, self.ws))
                run.assert_not_called()
                self.assertEqual(snapshot(self.ws), before)

    def test_mixed_versions_and_distribution(self):
        paths = verify_rules.TEMPLATE_FILES
        for consumer in ("scripts/template_sync.py", "scripts/workspace_preflight.py",
                         ".workspace/hooks/init_coach.py"):
            self.assertLess(paths.index("scripts/certification_contract.py"), paths.index(consumer))
            self.assertLess(paths.index("scripts/osnorm.py"), paths.index(consumer))
        self.assertIn("tests/test_certification_contract.py", paths)
        self.assertEqual(contract.ACTION_TARGETS.keys(), wp.NEXT_ACTION_IDS)
        self.case.adopt(fixtures.tool("alpha"), rc=4)
        wire = json.dumps(wp.check_initialized(self.ws, 2))
        with mock.patch.dict(sys.modules, certification_contract=None):
            self.consume(wire, 3, "uninitialized")
            with mock.patch.object(sync, "_SCRIPT_DIR", str(self.ws / "missing")):
                self.assertEqual(sync._runtime_migration_report(self.ws)["certification_state"], "unavailable")
        foreign = mock.Mock()
        with mock.patch.dict(sys.modules, certification_contract=foreign):
            self.consume(wire, 3, "uninitialized")
        foreign.valid_check.assert_not_called()
        with mock.patch.object(sys, "path", [str(self.ws / "scripts"), *sys.path]), mock.patch.dict(sys.modules):
            sys.modules.pop("certification_contract", None)
            self.consume(wire, 3, "uninitialized")
            self.assertNotIn("certification_contract", sys.modules)
        with mock.patch.object(coach, "_HOOK_DIR", str(self.ws / ".workspace/hooks")):
            path = self.ws / "scripts/certification_contract.py"
            for content in ("raise SystemExit(0)", "def broken(", "",
                            "CONTRACT_API='other'\ndef valid_check(*a, **k): return True", None):
                if content is None:
                    path.unlink()
                else:
                    osnorm.write_text(path, content)
                with mock.patch.object(osnorm, "run_text") as run:
                    self.assertIsNone(coach.certification(osnorm, self.ws))
                    run.assert_not_called()
                failure = self.case.cli("workspace_preflight.py", "--check-initialized", "--contract=2", rc=1)
                self.assertEqual((failure["state"], failure["next_actions"]), ("error", []))
        env = dict(os.environ, PYTHONPATH=str(SRC / "scripts"))
        self.assertEqual(self.case.cli("toolchain.py", "--check", rc=3, env=env)["missing"], ["alpha"])
        failure = self.case.cli("workspace_preflight.py", "--check-initialized", "--contract=2", rc=1, env=env)
        self.assertEqual(failure["state"], "error")
        result = self.case.apply("bind", "--id", "alpha", "--target", "one", rc=4)
        self.assertTrue(result["committed"])
        self.assertIsNone(result["certification_summary"])
