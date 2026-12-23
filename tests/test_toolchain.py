"""D9 P1 wire contract exercised through the normal certification CLI."""
import hashlib
import json
import os
import sys
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from tests.test_init_certification import (
    SRC, bind_runtime, default_boot, env_with_seed, git_init, make_ws, osnorm,
    run, snapshot, write_boot,
)


class ToolchainCertificationTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.ws = make_ws(Path(area.name))
        seed = ".workspace/toolchains.defaults.json"
        shutil.copyfile(SRC / seed, self.ws / seed)
        module = "scripts/toolchain.py"
        shutil.copyfile(SRC / module, self.ws / module)
        self.wid = str(uuid.uuid4())
        write_boot(self.ws, default_boot(workspace_id=self.wid, toolchain_contract=1))
        self.manifest = self.ws / ".workspace/toolchains.json"

    def declare(self, tools=(), *, profile="degraded", **selection):
        osnorm.write_text(self.manifest, json.dumps({
            "schema_version": 1,
            "profile": profile,
            "selection": {
                "source": "workspace" if profile == "degraded" else "template-default",
                "decided_at": "2026-12-16T12:00:00Z",
                "decision_source": "user",
                **selection,
            },
            "tools": list(tools),
        }), newline="lf")

    def certify(self, *args):
        return run(self.ws, "--check-initialized", "--json", *args)

    def test_missing_toolchain_module_keeps_certification_json(self):
        (self.ws / "scripts/toolchain.py").unlink()
        for marker in (False, True):
            boot = default_boot(workspace_id=self.wid)
            if marker:
                boot["toolchain_contract"] = 1
            write_boot(self.ws, boot)
            for declaration in (False, True):
                if declaration:
                    self.declare(profile="default")
                else:
                    self.manifest.unlink(missing_ok=True)
                for contract in (1, 2):
                    with self.subTest(marker=marker, declaration=declaration, contract=contract):
                        process = osnorm.run_text(
                            [sys.executable, "-B", str(self.ws / "scripts/workspace_preflight.py"),
                             "--check-initialized", "--json", f"--contract={contract}"],
                            cwd=self.ws, env=env_with_seed(), timeout=5,
                        )
                        self.assertEqual(process.stderr, "")
                        rc, report = process.returncode, json.loads(process.stdout)
                        if contract == 1 and not marker and not declaration:
                            self.assertEqual(rc, 3, report)
                            self.assertEqual(report["state"], "uninitialized")
                            continue
                        self.assertEqual(rc, 1, report)
                        self.assertEqual(report["state"], "error", report)
                        self.assertEqual(report["schema_version"], contract)
                        self.assertFalse(report["initialized"])
                        self.assertEqual(report["next_actions"], [])
                        self.assertEqual(report["errors"][0]["code"], "E_TOOLCHAIN_MODULE_MISSING")
                        self.assertNotIn("ModuleNotFoundError", json.dumps(report))
                        if contract == 2:
                            self.assertEqual(report["checks"]["toolchain"]["status"], "error")
                            self.assert_early_error_capabilities(report)

    def test_p1_standalone_still_probes_without_certifier(self):
        bind_runtime(self.ws, default_boot(workspace_id=self.wid, toolchain_contract=1))
        (self.ws / "scripts/workspace_preflight.py").unlink()
        for constraint, rc in ((">=3.10", 0), (">=99.0", 1)):
            self.declare([python_tool(version_constraint=constraint)], profile="default")
            proc = osnorm.run_text([sys.executable, "-B", "scripts/toolchain.py", "--check", "--json"],
                                   cwd=self.ws, env=env_with_seed())
            self.assertEqual(proc.returncode, rc, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["errors"], ["E_TOOLCHAIN_PROBE_FAILED"] if rc else [])
            self.assertTrue(report["tools"][0]["version"])
            self.assertEqual(report["tools"][0]["kind"], "local")
            self.assertEqual(report["tools"][0]["status"], "error" if rc else "available")

    def test_bootstrap_errors_keep_v2_capability_catalog(self):
        path = self.ws / ".workspace/bootstrap.json"
        osnorm.write_text(path, "{", newline="lf")
        for code in ("E_BOOTSTRAP_CORRUPT", "E_BOOTSTRAP_MISSING"):
            with self.subTest(code=code):
                rc, report = self.certify("--contract=2")
                self.assertEqual((rc, report["exit_code"], report["state"]), (1, 1, "error"))
                self.assertEqual([error["code"] for error in report["errors"]], [code])
                self.assertEqual(report["next_actions"], [])
                self.assert_early_error_capabilities(report)
            path.unlink(missing_ok=True)

    def assert_early_error_capabilities(self, report):
        self.assertEqual(tuple(report["checks"]), (
            "bootstrap", "workspace_status", "toolchain", "git", "readme",
        ))
        self.assertEqual({key: value["status"] for key, value in report["capabilities"].items()}, {
            "python-runtime": "unknown", "git-cli": "unknown", "mcp-session": "unknown",
            "host-runner": "available", "mechanical-certification": "unavailable",
            "gate": "unknown", "hooks": "unknown",
        })
        for capability in report["capabilities"].values():
            self.assertTrue(capability["reason"])
        self.assertEqual(report["gate"], "separate_check_required")
        self.assertNotIn("python_runtime", json.dumps(report))

    def test_explicit_empty_chain_keeps_host_runner_and_separate_gate(self):
        self.declare(excluded_template_tools=["python"])
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 0, report)
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(report["profile"], "degraded")
        self.assertEqual(report["checks"]["toolchain"]["status"], "ok")
        self.assertEqual(report["capabilities"]["host-runner"]["status"], "available")
        self.assertEqual(report["capabilities"]["python-runtime"]["status"], "unavailable")
        self.assertEqual(report["gate"], "separate_check_required")
        self.assertNotIn("python_runtime", json.dumps(report))
        rc, legacy = self.certify()
        self.assertEqual(rc, 1, legacy)
        self.assertEqual(legacy["errors"][0]["code"], "E_CONTRACT_UPGRADE_REQUIRED")
        self.assertEqual(legacy["next_actions"], [])

    def test_required_git_and_optional_python_are_independent(self):
        self.declare([git_tool()], profile="default")
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 0, report)
        self.assertEqual(report["capabilities"]["git-cli"]["status"], "available")
        self.assertEqual(report["capabilities"]["python-runtime"]["status"], "unavailable")
        self.assertTrue(any("python" in warning and "Fallback" in warning
                            for warning in report["warnings"]))

    def test_required_override_missing_has_targeted_action(self):
        self.declare([python_tool()], profile="default")
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 3, report)
        self.assertEqual(report["missing"], ["toolchain.project-python"])
        self.assertEqual(report["next_actions"][0]["for"], "toolchain.project-python")
        self.assertEqual(report["next_actions"][0]["command"], "")
        self.assertEqual(report["checks"]["toolchain"]["status"], "uninitialized")

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_required_override_does_not_reuse_available_template_python(self):
        bind_runtime(self.ws, default_boot(workspace_id=self.wid, toolchain_contract=1))
        self.declare([git_tool()], profile="default")
        rc, baseline = self.certify("--contract=2")
        self.assertEqual(rc, 0, baseline)
        self.assertEqual(baseline["capabilities"]["python-runtime"]["status"], "available")

        self.declare([python_tool(platforms=["fixture-other-platform"])], profile="default")
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 3, report)
        self.assertEqual(report["missing"], ["toolchain.project-python"])
        self.assertEqual(report["capabilities"]["python-runtime"]["status"], "unavailable")
        self.assertEqual([row["id"] for row in report["checks"]["toolchain"]["actual"]["tools"]],
                         ["project-python"])

    def test_probe_failure_is_blocking_only_for_required_tool(self):
        for level, expected_rc in (("required", 1), ("optional", 0)):
            with self.subTest(level=level):
                self.declare([git_tool(level=level, fallback="Review the files directly",
                                       version_constraint=">=999")])
                rc, report = self.certify("--contract=2")
                self.assertEqual(rc, expected_rc, report)
                self.assertEqual(report["next_actions"], [])
                self.assertEqual(report["capabilities"]["git-cli"]["status"], "unavailable")
                if level == "optional":
                    self.assertIn("Review the files directly", " ".join(report["warnings"]))

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_required_git_probe_failures_respect_both_contracts(self):
        self.declare([git_tool(id="team-git_cli", version_constraint=">=99")])
        bin_dir = self.ws / "bin"
        bin_dir.mkdir()
        git = bin_dir / "git"
        env = {**env_with_seed(), "PATH": str(bin_dir)}
        for output, version, reason in (
            ('printf "git version 2.56.1\\n"', "2.56.1",
             "installed version does not meet the declared constraint"),
            ('printf "invalid version\\n"', None, "probe did not return a valid version"),
            ('printf "git version 2.56.1\\n"; exit 7', None,
             "probe did not return a valid version"),
        ):
            with self.subTest(probe=output):
                osnorm.write_text(git, f"#!/bin/sh\n{output}\n", newline="lf")
                git.chmod(0o700)
                for flag in ("--check-initialized", "--require-initialized"):
                    with self.subTest(flag=flag):
                        rc, legacy = run(self.ws, flag, "--contract=1", "--json", env=env)
                        self.assert_v1_upgrade_required(rc, legacy)
                        rc, report = run(self.ws, flag, "--contract=2", "--json", env=env)
                        self.assertEqual((rc, report["exit_code"], report["state"]), (1, 1, "error"))
                        self.assertEqual(report["errors"], [{
                            "code": "E_TOOLCHAIN_PROBE_FAILED", "field": "toolchain.team-git_cli",
                            "detail": reason,
                        }])
                        self.assertEqual(report["next_actions"], [])
                        row, = report["checks"]["toolchain"]["actual"]["tools"]
                        self.assertEqual((row["id"], row["status"], row["version"]),
                                         ("team-git_cli", "failed", version))

    def assert_v1_upgrade_required(self, rc, report):
        self.assertEqual((rc, report["exit_code"], report["state"]), (1, 1, "error"))
        self.assertEqual(report["schema_version"], 1)
        self.assertFalse(report["initialized"])
        self.assertEqual(tuple(report["checks"]),
                         ("bootstrap", "workspace_status", "python_runtime", "git", "readme"))
        self.assertEqual([(error["code"], error["field"]) for error in report["errors"]],
                         [("E_CONTRACT_UPGRADE_REQUIRED", "python_runtime")])
        self.assertEqual(report["checks"]["python_runtime"]["status"], "error")
        self.assertNotIn("tools", report["checks"]["python_runtime"]["actual"] or {})
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["warnings"], [])
        self.assertEqual(report["next_actions"], [])

    def test_adopted_manifest_missing_is_an_error_in_both_contracts(self):
        for contract in ("1", "2"):
            rc, report = self.certify("--contract=" + contract)
            self.assertEqual(rc, 1, report)
            self.assertEqual(report["errors"][0]["code"], "E_TOOLCHAIN_MANIFEST_LOST")
            self.assertEqual(report["next_actions"], [])

    def test_invalid_declarations_report_real_errors_in_both_contracts(self):
        bad_tools = [
            [git_tool(adapter="unknown")],
            [git_tool(verify="unknown")],
            [git_tool(provides=["new-capability"])],
            [git_tool(provides=["gate"])],
            [git_tool(required=True)],
            [git_tool(kind="invalid")],
            [git_tool(version_constraint="latest")],
            [git_tool(), git_tool()],
            [git_tool(), git_tool(id="another-git")],
            [git_tool(id="python"), {
                "id": "workspace-python", "category": "workspace", "level": "required",
                "kind": "local", "adapter": "python", "provides": ["python-runtime"],
            }],
            [git_tool(configure="/absolute/path")],
            [git_tool(configure="../escape")],
            [git_tool(configure="password=fixture-value")],
            [git_tool(configure="rm -rf target")],
            [git_tool(category="template", level="optional", fallback="Inspect manually")],
        ]
        for tools in bad_tools:
            with self.subTest(tools=tools):
                self.declare(tools)
                for contract in ("1", "2"):
                    rc, report = self.certify("--contract=" + contract)
                    self.assertEqual(rc, 1, report)
                    self.assertNotEqual(report["errors"][0]["code"], "E_CONTRACT_UPGRADE_REQUIRED")
                    self.assertEqual(report["next_actions"], [])
                    self.assertNotIn("fixture-value", json.dumps(report))


    def test_required_git_enoent_and_require_initialized_exit_code(self):
        self.declare([git_tool()])
        env = {**env_with_seed(), "PATH": str(self.ws / "empty-path")}
        for flag, expected_rc in (("--check-initialized", 3), ("--require-initialized", 1)):
            with self.subTest(flag=flag):
                rc, legacy = run(self.ws, flag, "--contract=1", "--json", env=env)
                self.assert_v1_upgrade_required(rc, legacy)
                rc, report = run(self.ws, flag, "--contract=2", "--json", env=env)
                self.assertEqual((rc, report["exit_code"], report["state"]),
                                 (expected_rc, 3, "uninitialized"))
                self.assertEqual(report["missing"], ["toolchain.git"])
                action, = report["next_actions"]
                self.assertEqual((action["id"], action["for"], action["command"]),
                                 ("resolve_required_tool", "toolchain.git", ""))

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_python_probe_failure_is_optional_and_does_not_change_profile(self):
        boot = default_boot(workspace_id=self.wid, toolchain_contract=1)
        bind_runtime(self.ws, boot)
        self.declare([git_tool()], profile="default")
        rc, healthy = self.certify("--contract=2")
        self.assertEqual(rc, 0, healthy)
        self.assertEqual(healthy["capabilities"]["python-runtime"]["status"], "available")
        exe = self.ws / ".venv-314/bin/python"
        exe.unlink()
        osnorm.write_text(exe, "#!/bin/sh\nexit 7\n", newline="lf")
        exe.chmod(0o700)
        rc, broken = self.certify("--contract=2")
        self.assertEqual(rc, 0, broken)
        self.assertEqual(broken["profile"], "default")
        self.assertEqual(broken["capabilities"]["python-runtime"]["status"], "unavailable")

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_foreign_binding_cannot_satisfy_required_override(self):
        boot = default_boot(workspace_id=self.wid, toolchain_contract=1)
        bind_runtime(self.ws, boot, seed="different-instance-on-another-host")
        self.declare([python_tool(id="python")], profile="default")
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 3, report)
        self.assertEqual(report["missing"], ["toolchain.python"])
        self.assertNotIn("different-instance-on-another-host", json.dumps(report))

    def test_required_declared_tool_does_not_mask_identity_or_carrier_errors(self):
        self.declare([git_tool(version_constraint=">=99")])
        write_boot(self.ws, default_boot(toolchain_contract=1))
        for code in ("E_WORKSPACE_ID_INVALID", "E_LOCAL_STATE_ROOT_INVALID"):
            for contract in (1, 2):
                with self.subTest(code=code, contract=contract):
                    rc, report = self.certify(f"--contract={contract}")
                    self.assertEqual((rc, report["exit_code"], report["state"]), (1, 1, "error"))
                    self.assertEqual([error["code"] for error in report["errors"]], [code])
                    self.assertEqual(report["next_actions"], [])
            if code == "E_WORKSPACE_ID_INVALID":
                write_boot(self.ws, default_boot(workspace_id=self.wid, toolchain_contract=1))
                osnorm.write_text(self.ws / ".workspace/.local", "invalid carrier")

    def test_local_carrier_error_blocks_even_empty_chain(self):
        self.declare()
        osnorm.write_text(self.ws / ".workspace/.local", "invalid carrier")
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 1, report)
        self.assertEqual(report["errors"][0]["code"], "E_LOCAL_STATE_ROOT_INVALID")

    def test_unselected_python_binding_still_checks_mcp_venv_conflict(self):
        bind_runtime(self.ws, default_boot(workspace_id=self.wid, toolchain_contract=1),
                     mode="mcp", runtime={"mcp_server": "fixture", "mcp_tool": "python"})
        (self.ws / ".venv-314").mkdir()
        self.declare()
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 1, report)
        self.assertEqual(report["errors"][0]["code"], "E_MCP_VENV_CONFLICT")

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_unselected_python_binding_checks_layout_without_running_interpreter(self):
        bind_runtime(self.ws, default_boot(workspace_id=self.wid, toolchain_contract=1))
        self.declare()
        exe = self.ws / ".venv-314/bin/python"
        exe.unlink()
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 1, report)
        self.assertEqual(report["errors"][0]["code"], "E_VENV_BROKEN")

        osnorm.write_text(exe, '#!/bin/sh\nprintf x > "$0.calls"\nexit 9\n', newline="lf")
        exe.chmod(0o700)
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 0, report)
        self.assertFalse(exe.with_suffix(".calls").exists())

    def test_explicit_degraded_empty_chain_can_omit_the_exclusion_list(self):
        self.declare()
        rc, omitted = self.certify("--contract=2")
        self.assertEqual(rc, 0, omitted)
        self.declare(excluded_template_tools=["python"])
        rc, explicit = self.certify("--contract=2")
        self.assertEqual(rc, 0, explicit)
        self.assertEqual(omitted, explicit)

    def test_offline_mcp_does_not_claim_session_access(self):
        self.declare([{
            "id": "project-mcp", "category": "workspace", "level": "required",
            "kind": "mcp", "adapter": "mcp", "provides": ["mcp-session"],
            "server": "fixture-server", "transport": "stdio",
            "host_config_ref": "host:fixture-server", "tools": ["query"],
        }])
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 0, report)
        self.assertEqual(report["capabilities"]["mcp-session"]["status"], "unknown")
        self.assertEqual(report["verification_scope"], "host-runner-only")

    def test_schema_json_and_adoption_fail_closed(self):
        for raw in (b"\xff", b"[1]", b'{"schema_version":true}',
                    b'{"schema_version":1,"schema_version":1}'):
            with self.subTest(raw=raw):
                self.manifest.write_bytes(raw)
                rc, report = self.certify("--contract=2")
                self.assertEqual(rc, 1, report)
                self.assertNotIn("python_runtime", json.dumps(report))
        self.declare()
        for details in ({}, {"toolchain_contract": 1, "toolchain_manifest_sha256": "sha256:invalid"},
                        {"toolchain_contract": 1, "python": {"mode": "unconfigured"}}):
            write_boot(self.ws, default_boot(workspace_id=self.wid, **details))
            rc, report = self.certify("--contract=2")
            self.assertEqual(rc, 1, report)
            self.assertEqual(report["errors"][0]["code"], "E_TOOLCHAIN_ADOPTION_CONFLICT")

    @unittest.skipIf(os.name == "nt", "symlink permissions vary on Windows")
    def test_manifest_symlink_is_rejected(self):
        target = self.ws / "saved-declaration.json"
        self.declare()
        self.manifest.rename(target)
        self.manifest.symlink_to(target)
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 1, report)
        self.assertEqual(report["errors"][0]["code"], "E_TOOLCHAIN_IO")

    def test_recomputed_digest_does_not_authorize_rewritten_seed(self):
        seed_path = self.ws / ".workspace/toolchains.defaults.json"
        seed = json.loads(osnorm.read_text(seed_path))
        seed.pop("seed_digest")
        seed["tools"][0]["version_constraint"] = ">=1"
        canonical = json.dumps(seed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        seed["seed_digest"] = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        osnorm.write_text(seed_path, json.dumps(seed), newline="lf")
        self.declare()
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 1, report)
        self.assertEqual(report["errors"][0]["code"], "E_TOOLCHAIN_SEED")

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_legacy_venv_and_manual_records_have_distinct_authority(self):
        boot = default_boot()
        write_boot(self.ws, boot)
        osnorm.write_text(self.ws / ".workspace/manual-selections.json",
                          '{"verification":"manual","initialized":true}', newline="lf")
        rc, manual = self.certify("--contract=2")
        self.assertEqual(rc, 3, manual)
        self.assertFalse(manual["initialized"])
        fake_bin = self.ws / ".venv-legacy/bin"
        fake_bin.mkdir(parents=True)
        (fake_bin / "python").symlink_to(sys.executable)
        boot["python"] = {"mode": "local-venv", "runtime": {"identifier": ".venv-legacy"}}
        write_boot(self.ws, boot)
        before = snapshot(self.ws)
        rc, legacy = self.certify("--contract=2")
        self.assertEqual(rc, 0, legacy)
        self.assertEqual(legacy["profile"], "legacy")
        self.assertEqual(legacy["checks"]["toolchain"]["recorded"], {"profile": "legacy"})
        self.assertEqual(legacy["checks"]["toolchain"]["actual"], {"tools": []})
        self.assertEqual(legacy["checks"]["toolchain"]["detail"], "D7 compatibility assessment")
        self.assertEqual(legacy["grandfathered"], ["python:bootstrap-legacy"])
        self.assertNotIn("python_runtime", json.dumps(legacy))
        self.assertEqual(snapshot(self.ws), before)

    def test_shared_activation_uses_git_identity_without_writing(self):
        from toolchain import may_activate_workspace

        boot = default_boot()
        before = snapshot(self.ws)
        self.assertEqual(may_activate_workspace(self.ws, boot), (True, None))
        self.assertEqual(snapshot(self.ws), before)

        git_init(self.ws, origin=boot["template"]["source_repo"])
        boot["git"]["status"] = "initialized"
        allowed, _ = may_activate_workspace(self.ws, boot)
        self.assertFalse(allowed)
        osnorm.run_text(["git", "-C", str(self.ws), "remote", "remove", "origin"], check=True)
        self.assertEqual(may_activate_workspace(self.ws, boot), (True, None))
        osnorm.run_text(["git", "-C", str(self.ws), "config", "--local", "workspace.role",
                         "canonical-template"], check=True)
        allowed, _ = may_activate_workspace(self.ws, boot)
        self.assertFalse(allowed)

    def test_missing_host_executable_produces_no_certifier_process(self):
        with self.assertRaises(FileNotFoundError):
            osnorm.run_text([str(self.ws / "missing-python"),
                             str(self.ws / "scripts/workspace_preflight.py"),
                             "--check-initialized", "--contract=2", "--json"])
        guidance = osnorm.read_text(SRC / "docs/tools.md")
        self.assertIn("`state=uncontrolled`", guidance)
        self.assertIn("`verification_scope=none`", guidance)
        self.assertIn("`checks.toolchain.status=not_checked`", guidance)

    def test_default_profile_empty_workspace_tools_are_legal(self):
        self.declare([], profile="default")
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 0, report)
        self.assertEqual(report["state"], "initialized")
        self.assertEqual(report["profile"], "default")
        self.assertEqual(report["capabilities"]["python-runtime"]["status"], "unavailable")
        self.assertTrue(any("python" in warning and "Fallback" in warning
                            for warning in report["warnings"]), report["warnings"])
        rc1, legacy = self.certify()
        self.assertEqual(rc1, 1, legacy)
        self.assertEqual(legacy["errors"][0]["code"], "E_CONTRACT_UPGRADE_REQUIRED")
        self.assertEqual(legacy["next_actions"], [])

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_v1_lossless_template_python_projection(self):
        boot = default_boot(workspace_id=self.wid, toolchain_contract=1)
        bind_runtime(self.ws, boot)
        self.declare([], profile="default")
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 0, report)
        self.assertEqual(report["state"], "initialized")
        self.assertEqual(report["capabilities"]["python-runtime"]["status"], "available")
        rc1, legacy = self.certify()
        self.assertEqual(rc1, 0, legacy)
        self.assertEqual(legacy["state"], "initialized")
        self.assertEqual(tuple(legacy["checks"].keys()),
                         ("bootstrap", "workspace_status", "python_runtime", "git", "readme"))
        self.assertEqual(legacy["checks"]["python_runtime"]["status"], "ok")
        seed_tool = json.loads(osnorm.read_text(
            self.ws / ".workspace/toolchains.defaults.json"))["tools"][0]
        self.declare([seed_tool], profile="default")
        rc2, legacy2 = self.certify()
        self.assertEqual(rc2, 0, legacy2)
        self.assertEqual(legacy2["state"], "initialized")
        self.assertEqual(legacy2["checks"]["python_runtime"]["status"], "ok")

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_adopted_certification_reuses_the_probe_and_keeps_activation_read_only(self):
        boot = default_boot(workspace_status="template", workspace_id=self.wid, toolchain_contract=1)
        bind_runtime(self.ws, boot)
        self.declare(profile="default")
        osnorm.write_text(self.ws / ".workspace/manual-selections.json",
                          '{"verification":"manual"}', newline="lf")
        exe = self.ws / ".venv-314/bin/python"
        exe.unlink()
        osnorm.write_text(exe, '#!/bin/sh\n'
                              'if [ -e "$0.calls" ]; then printf x >> "$0.calls"; exit 9; fi\n'
                              'printf x > "$0.calls"\n'
                              'printf "3.14.0|1\\n"\n', newline="lf")
        exe.chmod(0o700)
        calls = exe.with_suffix(".calls")
        for contract in (1, 2):
            with self.subTest(contract=contract):
                calls.unlink(missing_ok=True)
                rc, report = self.certify(f"--contract={contract}")
                self.assertEqual(rc, 3, report)
                self.assertEqual(osnorm.read_text(calls), "x")
                self.assertEqual(report["next_actions"], [])
                self.assertIn("manual_toolchain_record_present:pending_reverify", report["warnings"])

        calls.unlink()
        self.manifest.unlink()
        del boot["toolchain_contract"]
        write_boot(self.ws, boot)
        rc, legacy = self.certify()
        self.assertEqual(rc, 3, legacy)
        self.assertIn("activate_workspace", [action["id"] for action in legacy["next_actions"]])

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_required_python_version_constraint_is_error(self):
        boot = default_boot(workspace_id=self.wid, toolchain_contract=1)
        bind_runtime(self.ws, boot)
        self.declare([python_tool(version_constraint=">=99.0")], profile="default")
        manual = self.ws / ".workspace/manual-selections.json"
        osnorm.write_text(manual, '{"verification":"manual"}', newline="lf")
        for flag in ("--check-initialized", "--require-initialized"):
            with self.subTest(flag=flag):
                rc, legacy = run(self.ws, flag, "--contract=1", "--json")
                self.assert_v1_upgrade_required(rc, legacy)
                rc, report = run(self.ws, flag, "--contract=2", "--json")
                self.assertEqual((rc, report["exit_code"], report["state"]), (1, 1, "error"))
                self.assertEqual(report["errors"], [{
                    "code": "E_TOOLCHAIN_PROBE_FAILED", "field": "toolchain.project-python",
                    "detail": "installed version does not meet the declared constraint",
                }])
                self.assertEqual(report["next_actions"], [])
                self.assertEqual(report["capabilities"]["python-runtime"]["status"], "unavailable")
                self.assertIn("manual_toolchain_record_present:pending_reverify", report["warnings"])

        boot["git"] = {"status": "initialized"}
        write_boot(self.ws, boot)
        rc, legacy = self.certify()
        self.assertEqual(rc, 1, legacy)
        self.assertEqual([error["code"] for error in legacy["errors"]], ["E_GIT_MISSING_DOTGIT"])
        self.assertNotIn("tools", legacy["checks"]["python_runtime"]["actual"] or {})

    @unittest.skipIf(os.name == "nt", "POSIX executable fixture")
    def test_python_override_preserves_seed_versions_and_capabilities(self):
        bind_runtime(self.ws, default_boot(workspace_id=self.wid, toolchain_contract=1))
        for constraint, provides in (
            (None, ["python-runtime"]), (">=1", ["python-runtime"]),
            (">3.9", ["python-runtime"]), ("<=3.14", ["python-runtime"]),
            (">=3.10", []),
        ):
            with self.subTest(constraint=constraint, provides=provides):
                tool = python_tool(provides=provides, version_constraint=constraint)
                if constraint is None:
                    del tool["version_constraint"]
                self.declare([tool], profile="default")
                for contract in (1, 2):
                    rc, report = self.certify(f"--contract={contract}")
                    self.assertEqual(rc, 1, report)
                    self.assertEqual(report["errors"][0]["code"], "E_TOOLCHAIN_OVERRIDE")
                    self.assertEqual(report["next_actions"], [])
        for constraint in (">=3.10", ">=3.10.0", ">=3.12", ">3.10", "==3.12"):
            with self.subTest(constraint=constraint):
                self.declare([python_tool(version_constraint=constraint)], profile="default")
                rc, report = self.certify("--contract=2")
                if rc:
                    self.assertEqual(report["errors"][0]["code"], "E_TOOLCHAIN_PROBE_FAILED")
                else:
                    self.assertEqual(report["state"], "initialized")

    def test_python_override_preserves_trusted_seed_platforms(self):
        from toolchain import inspect

        seed_path = self.ws / ".workspace/toolchains.defaults.json"
        seed = json.loads(osnorm.read_text(seed_path))
        seed.pop("seed_digest")
        seed["tools"][0]["platforms"] = [sys.platform]
        canonical = json.dumps(seed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        pin = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        seed["seed_digest"] = pin
        osnorm.write_text(seed_path, json.dumps(seed), newline="lf")
        boot = default_boot(workspace_id=self.wid, toolchain_contract=1)

        def local_python(_selected):
            return {"status": "ok", "recorded": {"mode": "local-venv"},
                    "actual": {"version": "3.14.10"}}, []

        # Supply a distinct trusted seed to exercise the resolver independently
        # of the production seed's platform-neutral policy.
        with mock.patch("toolchain._SEED_DIGEST", pin):
            for platforms in (None, [sys.platform, "fixture-extra"], [sys.platform]):
                with self.subTest(platforms=platforms):
                    tool = python_tool()
                    if platforms is not None:
                        tool["platforms"] = platforms
                    self.declare([tool], profile="default")
                    result = inspect(self.ws, boot, local_python)
                    if platforms == [sys.platform]:
                        self.assertEqual(result.check["status"], "ok")
                    else:
                        self.assertEqual(result.check["status"], "error")
                        self.assertEqual(result.errors[0]["code"], "E_TOOLCHAIN_OVERRIDE")

    def test_manifest_without_adoption_marker_is_error(self):
        write_boot(self.ws, default_boot(workspace_id=self.wid))
        self.declare([git_tool()], profile="default")
        for contract in ("1", "2"):
            rc, report = self.certify("--contract=" + contract)
            self.assertEqual(rc, 1, report)
            self.assertEqual(report["errors"][0]["code"], "E_TOOLCHAIN_ADOPTION_CONFLICT")
            self.assertEqual(report["next_actions"], [])

    def test_capabilities_expose_hooks_and_no_governance_duplicate(self):
        self.declare(excluded_template_tools=["python"])
        rc, report = self.certify("--contract=2")
        self.assertEqual(rc, 0, report)
        self.assertEqual(report["capabilities"]["hooks"]["status"], "unknown")
        self.assertEqual(report["capabilities"]["gate"]["status"], "unknown")
        self.assertEqual(report["capabilities"]["host-runner"]["status"], "available")
        self.assertEqual(report["capabilities"]["mechanical-certification"]["status"],
                         "available")
        self.assertNotIn("governance_enforcement", report)

    def test_manual_record_is_non_authoritative_and_warned(self):
        osnorm.write_text(self.ws / ".workspace/manual-selections.json",
                          json.dumps({"verification": "manual", "initialized": True}),
                          newline="lf")
        self.declare([git_tool()], profile="degraded",
                     excluded_template_tools=["python"])
        env = {**env_with_seed(), "PATH": str(self.ws / "empty-path")}
        rc, report = run(self.ws, "--check-initialized", "--json", "--contract=2", env=env)
        self.assertEqual(rc, 3, report)
        self.assertFalse(report["initialized"])
        self.assertEqual(report["missing"], ["toolchain.git"])
        self.assertTrue(any("manual_toolchain_record_present:pending_reverify" in warning
                            for warning in report["warnings"]), report["warnings"])

    @unittest.skipIf(os.name == "nt", "POSIX special-file fixture")
    def test_manual_record_carriers_cannot_block_or_change_certification(self):
        bind_runtime(self.ws, default_boot(workspace_id=self.wid, toolchain_contract=1))
        self.declare(profile="default")
        path = self.ws / ".workspace/manual-selections.json"
        outside = self.ws / "outside-record"
        osnorm.write_text(outside, '{"verification":"manual"}', newline="lf")
        for carrier in ("fifo", "directory", "symlink", "oversized", "unreadable"):
            with self.subTest(carrier=carrier):
                if carrier == "fifo":
                    os.mkfifo(path)
                elif carrier == "directory":
                    path.mkdir()
                elif carrier == "symlink":
                    path.symlink_to(outside)
                else:
                    value = ('{"verification":"manual"}' +
                             (" " * (128 * 1024) if carrier == "oversized" else ""))
                    osnorm.write_text(path, value, newline="lf")
                    if carrier == "unreadable":
                        path.chmod(0)
                try:
                    for contract in (1, 2):
                        result = osnorm.run_text(
                            [sys.executable, "-B", str(self.ws / "scripts/workspace_preflight.py"),
                             "--check-initialized", "--json", f"--contract={contract}"],
                            cwd=self.ws, env=env_with_seed(), timeout=2,
                        )
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(result.stderr, "")
                        report = json.loads(result.stdout)
                        self.assertEqual(report["state"], "initialized")
                        self.assertEqual(report["next_actions"], [])
                        self.assertEqual(report["errors"], [])
                        if carrier != "unreadable" or not os.access(path, os.R_OK):
                            self.assertIn("manual_toolchain_record_invalid:pending_reverify",
                                          report["warnings"])
                finally:
                    if carrier == "directory":
                        path.rmdir()
                    else:
                        path.unlink()

    def test_reserved_runtime_identifier_is_rejected_without_echo(self):
        for tool_id in ("python_runtime", "project-python_runtime"):
            self.declare([git_tool(id=tool_id)])
            for contract in (1, 2):
                with self.subTest(tool_id=tool_id, contract=contract):
                    rc, report = self.certify(f"--contract={contract}")
                    self.assertEqual(rc, 1, report)
                    self.assertEqual(report["errors"][0]["code"], "E_TOOLCHAIN_RESERVED_IDENTIFIER")
                    self.assertEqual(report["next_actions"], [])
                    if contract == 2:
                        self.assertNotIn("python_runtime", json.dumps(report))

    def test_v2_preserves_workspace_path_and_links_missing_tool_to_its_id(self):
        renamed = self.ws.with_name("python_runtime-workspace")
        self.ws.rename(renamed)
        self.ws = renamed
        self.manifest = renamed / ".workspace/toolchains.json"
        self.declare([git_tool(id="project-git_cli")])
        env = {**env_with_seed(), "PATH": str(self.ws / "empty-path")}
        rc, report = run(self.ws, "--check-initialized", "--json", "--contract=2", env=env)
        self.assertEqual(rc, 3, report)
        self.assertEqual(report["workspace"], str(renamed.resolve()))
        self.assertEqual(report["checks"]["toolchain"]["actual"]["tools"][0]["id"], "project-git_cli")
        self.assertEqual(report["missing"], ["toolchain.project-git_cli"])
        self.assertEqual(report["next_actions"][0]["for"], "toolchain.project-git_cli")

    def test_secret_like_values_fail_without_echo_in_both_contracts(self):
        synthetic = "sk-" + "x" * 20
        mcp = {
            "id": "fixture-mcp", "category": "workspace", "level": "required",
            "kind": "mcp", "adapter": "mcp", "provides": ["mcp-session"],
            "server": "fixture", "transport": "stdio", "host_config_ref": "host:fixture",
        }
        for field, tool in (
            ("id", git_tool(id=synthetic)), ("embedded-id", git_tool(id="tool_" + synthetic)),
            ("name", git_tool(name=synthetic)),
            ("fallback", git_tool(level="optional", fallback=synthetic)),
            ("platforms", git_tool(platforms=[synthetic])),
            ("provides", git_tool(provides=[synthetic])),
            ("env_refs", git_tool(env_refs=[synthetic])),
            ("server", {**mcp, "server": synthetic}),
            ("host_config_ref", {**mcp, "host_config_ref": "host:" + synthetic}),
        ):
            self.declare([tool])
            for contract in (1, 2):
                with self.subTest(field=field, contract=contract):
                    rc, report = self.certify(f"--contract={contract}")
                    self.assertEqual(rc, 1, f"{field} should be rejected")
                    self.assertNotIn(synthetic, json.dumps(report), f"{field} was echoed")
                    self.assertEqual(report["next_actions"], [])

    def test_v2_scrubs_runtime_token_from_user_text(self):
        self.declare([git_tool(id="project-git_cli", level="optional",
                               fallback="use python_runtime when unavailable")], profile="default")
        env = {**env_with_seed(), "PATH": str(self.ws / "empty-path")}
        rc, report = run(self.ws, "--check-initialized", "--json", "--contract=2", env=env)
        self.assertEqual(rc, 0, report)
        self.assertNotIn("python_runtime", json.dumps(report))
        self.assertTrue(any("use toolchain when unavailable" in w for w in report["warnings"]))


def git_tool(**changes):
    return {
        "id": "git", "category": "workspace", "level": "required",
        "kind": "local", "adapter": "git", "provides": ["git-cli"],
        **changes,
    }



def python_tool(**changes):
    return {
        "id": "project-python", "category": "workspace", "level": "required",
        "kind": "local", "adapter": "python", "provides": ["python-runtime"],
        "version_constraint": ">=3.10",
        **changes,
    }
