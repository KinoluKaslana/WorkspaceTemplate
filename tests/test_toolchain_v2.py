"""D9 v2 acceptance with isolated workspace identities and advisory clients."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import mock

from tests.test_init_certification import (
    SRC, default_boot, git_init, make_ws, osnorm, run, snapshot, wp, write_boot,
)
import toolchain as tc
import toolchain_write as writer


def tool(key, kind="mcp", **fields):
    return {"id": key, "kind": kind, "level": "required", **fields}


class StageOne(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.ws = make_ws(home)
        env = mock.patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                              HERMES_HOME=str(home), WORKSPACE_CONTEXT_SEED="device-A",
                              WORKSPACE_INIT_COACH="1")
        env.start()
        self.addCleanup(env.stop)
        for rel in (tc.SEED, "scripts/toolchain_write.py"):
            shutil.copyfile(SRC / rel, self.ws / rel)
        self.bp = self.ws / writer.BOOT
        self.mp = self.ws / tc.MANIFEST
        self.input = home / "input.json"
        self.enable = ["enable", "--input", str(self.input)]

    def cli(self, script, *args, rc=0, **kwargs):
        proc = osnorm.run_text([sys.executable, "-B", str(self.ws / "scripts" / script),
                                "--workspace", str(self.ws), *args, "--json"], cwd=self.ws, **kwargs)
        self.assertEqual(proc.returncode, rc, (proc.stdout, proc.stderr))
        return json.loads(proc.stdout)

    def apply(self, *args, rc=0):
        return self.cli("toolchain_write.py", *args, "--apply", rc=rc)

    def adopt(self, *tools, rc=0):
        osnorm.write_text(self.input, json.dumps(dict(schema_version=2, tools=tools)))
        return self.apply(*self.enable, rc=rc)

    def update(self, *tools):
        osnorm.write_text(self.mp, json.dumps(dict(schema_version=2, tools=tools)))

    def test_fresh_template_to_active_no_python(self):
        # The template distribution's bootstrap, never the test process's interpreter.
        boot = json.loads(osnorm.read_text(SRC / writer.BOOT))
        if boot.get("workspace_status") != "template" or "workspace_id" in boot:
            boot = default_boot(workspace_status="template", python=writer.PLACEHOLDER,
                                git={"status": "unconfigured"})
        self.assertEqual(boot["python"], writer.PLACEHOLDER)
        boot["business"] = {"keep": True}
        write_boot(self.ws, boot)
        self.assertEqual(run(self.ws, "--record-git", "declined")[0], 0)
        for contract in ("1", "2"):
            legacy = self.cli("workspace_preflight.py", "--check-initialized", "--contract", contract, rc=3)
            self.assertCountEqual([a["id"] for a in legacy["next_actions"]],
                                  ["activate_workspace", "configure_python"])
        before = snapshot(self.ws)
        self.assertFalse(self.apply("activate", rc=1)["committed"])
        self.assertEqual(snapshot(self.ws), before)
        osnorm.write_text(self.input, '{"schema_version":2,"tools":[]}')
        before = snapshot(self.input.parent)
        paths = set(self.input.parent.rglob("*"))
        preview = self.cli("toolchain_write.py", *self.enable)
        self.assertTrue(preview["would_change"])
        self.assertFalse(preview["committed"] or preview["changed"])
        self.assertEqual(snapshot(self.input.parent), before)
        self.assertEqual(set(self.input.parent.rglob("*")), paths)
        enabled = self.apply(*self.enable, rc=4)
        self.assertTrue(enabled["committed"] and enabled["changed"])
        self.assertEqual(enabled["certification_summary"],
                         dict(state="uninitialized", exit_code=3, missing=["workspace_status"]))
        data = json.loads(osnorm.read_text(self.bp))
        self.assertEqual(data["business"], boot["business"])
        self.assertNotIn("python", data)
        self.assertEqual(data["workspace_status"], "template")
        self.assertNotIn("toolchain_manifest_sha256", data)
        self.assertFalse(self.apply(*self.enable, rc=4)["changed"])
        self.assertEqual(run(self.ws, "--check-initialized", "--json")[1]["errors"][0]["code"],
                         "E_CONTRACT_UPGRADE_REQUIRED")
        cert = wp.check_initialized(self.ws, 2)
        self.assertEqual([a["id"] for a in cert["next_actions"]], ["activate_workspace"])
        self.assertTrue(cert["next_actions"][0]["ask_user"])
        self.assertIn("toolchain_write.py", cert["next_actions"][0]["command"])
        with mock.patch.dict(os.environ, PATH=""):
            result = self.apply("activate")
            self.assertTrue(result["changed"] and result["committed"])
            self.assertEqual(result["certification_summary"]["state"], "initialized")
            self.assertTrue(result["warnings"])
        self.assertFalse(self.apply("activate")["changed"])
        self.assertFalse((self.ws / ".workspace/.local").exists())
        self.assertFalse(list(self.ws.glob(".venv-*")))

    def test_without_certifier_check_stays_independent_and_write_reports_commit(self):
        self.adopt(tool("m1"), tool("m2"), rc=4)
        self.apply("bind", "--id", "m1", "--target", "server", rc=4)
        expected = self.cli("toolchain.py", "--check", rc=3)
        self.assertEqual(expected["missing"], ["m2"])
        (self.ws / "scripts/workspace_preflight.py").unlink()
        before = snapshot(self.ws)
        self.assertEqual(self.cli("toolchain.py", "--check", rc=3), expected)
        self.assertEqual(snapshot(self.ws), before)
        out = self.apply("bind", "--id", "m2", "--target", "other", rc=4)
        self.assertTrue(out["committed"] and out["changed"])
        self.assertIsNone(out["certification_summary"])
        self.assertIn("do not repeat", str(out["errors"]))
        self.assertEqual(self.cli("toolchain.py", "--check")["status"], "ok")

    def test_permission_is_unknown_broken_record_is_error(self):
        self.adopt(tool("alpha"), tool("python", "local"),
                   tool("may", level="optional", fallback="manual"), rc=4)
        with mock.patch.dict(os.environ, PATH=str(self.ws)):
            (self.ws / "python").touch()
            self.apply("bind", "--id", "alpha", "--target", "one")
            path = next(self.ws.rglob("bindings.json"))
            original = path.read_bytes()
            real = tc.read_carrier

            def denied(p, *args):
                if p == path:
                    raise PermissionError
                return real(p, *args)

            args = SimpleNamespace(action="bind", workspace=self.ws, apply=True,
                                   id="alpha", target="two", replace=True)
            with mock.patch.object(tc, "read_carrier", side_effect=denied):
                report = tc.check(self.ws)
                self.assertEqual(report["unknown"], ["alpha", "python"])
                self.assertFalse(report["missing"] or report["errors"])
                self.assertIn("manual", str(report["warnings"]))
                cert = wp.check_initialized(self.ws, 2)
                self.assertEqual([(a["id"], a["for"]) for a in cert["next_actions"]],
                                 [("verify_required_tool", "toolchain." + k) for k in report["unknown"]])
                self.assertEqual(writer.execute(args)[0], 1)
            self.assertEqual(original, path.read_bytes())
            self.assertEqual(tc.check(self.ws)["status"], "ok")
            for data in (b"{", b"{}", None):
                if data is None:
                    path.unlink()
                else:
                    path.write_bytes(data)
                self.assertEqual(tc.check(self.ws)["status"], "error")
                self.assertEqual(wp.check_initialized(self.ws, 2)["next_actions"], [])
                self.assertEqual(writer.execute(args)[0], 1)

    def test_concurrent_first_binding_different_tempdirs(self):
        self.adopt(tool("alpha"), rc=4)

        def bind(target):
            tmp = self.input.parent / target
            tmp.mkdir()
            proc = osnorm.run_text([sys.executable, "-B", "scripts/toolchain_write.py", "bind",
                                    "--id", "alpha", "--target", target, "--apply", "--json"],
                                   cwd=self.ws, env={"TMPDIR": str(tmp)}, timeout=15)
            return proc.returncode, json.loads(proc.stdout)["committed"], target

        with ThreadPoolExecutor(2) as pool:
            results = sorted(pool.map(bind, ("service1", "service2")))
        self.assertEqual([r[:2] for r in results], [(0, True), (1, False)])
        data = json.loads(next(self.ws.rglob("bindings.json")).read_bytes())
        self.assertEqual(data["bindings"]["alpha"], {"kind": "mcp", "target": results[0][2]})

    def test_new_context_interruption_and_unsafe_parent(self):
        self.adopt(tool("alpha"), rc=4)
        args = SimpleNamespace(action="bind", workspace=self.ws, apply=True,
                               id="alpha", target="one", replace=False)
        with mock.patch.object(osnorm, "atomic_write_bytes", side_effect=KeyboardInterrupt):
            self.assertEqual(writer.execute(args)[0], 1)
        self.assertEqual(tc.check(self.ws)["missing"], ["alpha"])
        folder = self.ws / ".workspace/.local/toolchains"
        folder.rmdir()
        folder.symlink_to(self.input.parent, target_is_directory=True)
        self.assertEqual(writer.execute(args)[0], 1)
        self.assertEqual(tc.check(self.ws)["status"], "error")

    def test_first_binding_conflict_preserves_uncertain_and_later_state(self):
        self.adopt(tool("alpha"), rc=4)
        args = SimpleNamespace(action="bind", workspace=self.ws, apply=True,
                               id="alpha", target="one", replace=False)
        shared = self.bp.read_bytes(), self.mp.read_bytes()
        wid = json.loads(shared[0])["workspace_id"]
        mkdir, rmdir = Path.mkdir, Path.rmdir
        write = osnorm.atomic_write_bytes
        for case in ("interrupted", "raced", "incomplete", "later", "replaced", "cleanup",
                     "symlink", "recreated", "early_record", "later_file", "same_bytes"):
            with self.subTest(case=case), mock.patch.dict(os.environ, WORKSPACE_CONTEXT_SEED=case):
                path, _ = tc.bindings(self.ws, wid)
                folder = path.parent
                folder.parent.mkdir(parents=True, exist_ok=True)
                if case == "incomplete":
                    folder.mkdir()

                def create(directory, *a, **kw):
                    if directory == folder and case == "raced":
                        mkdir(directory)
                    mkdir(directory, *a, **kw)
                    if directory == folder and case == "early_record":
                        path.write_bytes(b"later")
                    if directory == folder and case == "interrupted":
                        raise KeyboardInterrupt

                def interrupt(target, data):
                    if case == "early_record":
                        return write(target, data)  # A missed recheck would overwrite the record.
                    if case == "later_file":
                        (folder / "extra").write_bytes(b"keep")
                    elif case == "later":
                        path.write_bytes(b"later")
                    elif case == "symlink":
                        folder.rmdir()
                        folder.symlink_to(self.input.parent, target_is_directory=True)
                    elif case in ("replaced", "same_bytes"):
                        folder.rename(folder.with_name(folder.name + "-old"))
                        folder.mkdir()
                        if case == "same_bytes":
                            path.write_bytes(data)
                    raise KeyboardInterrupt

                def cleanup(directory):
                    if directory == folder and case == "cleanup":
                        raise PermissionError
                    rmdir(directory)
                    if directory == folder and case == "recreated":
                        mkdir(directory)

                with mock.patch.object(Path, "mkdir", create), \
                     mock.patch.object(Path, "rmdir", cleanup), \
                     mock.patch.object(osnorm, "atomic_write_bytes", side_effect=interrupt):
                    rc, out = writer.execute(args)
                self.assertEqual(rc, 1)
                self.assertFalse(out["committed"] or out["changed"])
                error = str(out["errors"])
                self.assertIn("BINDING_CONFLICT", error)
                location = folder.parent if case == "incomplete" else folder
                self.assertIn(location.relative_to(self.ws).as_posix(), error)
                self.assertIn("inspect", error.lower())
                self.assertIn("do not repeat", error.lower())
                self.assertIn("--check-initialized", error)
                self.assertNotIn("bootstrap.json", error)
                self.assertNotIn(str(self.ws), error)
                self.assertTrue(folder.is_dir())
                if case in ("later", "early_record"):
                    self.assertEqual(path.read_bytes(), b"later")
                elif case == "same_bytes":
                    self.assertEqual(json.loads(path.read_bytes())["bindings"]["alpha"]["target"], "one")
                elif case == "later_file":
                    self.assertEqual((folder / "extra").read_bytes(), b"keep")
                elif case == "symlink":
                    self.assertTrue(folder.is_symlink())
                else:
                    self.assertEqual(list(folder.iterdir()), [])
                self.assertEqual((self.bp.read_bytes(), self.mp.read_bytes()), shared)

    def test_interrupted_after_mkdir_returns_before_ownership_recorded(self):
        self.adopt(tool("alpha"), rc=4)
        args = SimpleNamespace(action="bind", workspace=self.ws, apply=True,
                               id="alpha", target="one", replace=False)
        before = snapshot(self.ws)
        path, _ = tc.bindings(self.ws, json.loads(self.bp.read_bytes())["workspace_id"])

        def interrupt(frame, event, arg):
            if frame.f_code is writer.publish.__code__ and event == "line" and path.parent.is_dir():
                raise KeyboardInterrupt
            return interrupt

        previous = sys.gettrace()
        try:
            sys.settrace(interrupt)
            rc, out = writer.execute(args)
        finally:
            sys.settrace(previous)
        self.assertEqual(rc, 1)
        self.assertFalse(out["committed"] or out["changed"])
        self.assertIn("BINDING_CONFLICT", str(out["errors"]))
        self.assertIn(path.parent.relative_to(self.ws).as_posix(), str(out["errors"]))
        self.assertEqual(list(path.parent.iterdir()), [])
        self.assertEqual(snapshot(self.ws), before)

    def test_interrupted_owned_empty_context_can_retry(self):
        self.adopt(tool("alpha"), rc=4)
        args = SimpleNamespace(action="bind", workspace=self.ws, apply=True,
                               id="alpha", target="one", replace=False)
        with mock.patch.dict(os.environ, WORKSPACE_CONTEXT_SEED="other"):
            self.assertEqual(writer.execute(args)[0], 0)
        before = snapshot(self.ws)
        with mock.patch.object(osnorm, "atomic_write_bytes", side_effect=KeyboardInterrupt):
            self.assertEqual(writer.execute(args)[0], 1)
        self.assertEqual(snapshot(self.ws), before)
        self.assertEqual(writer.execute(args)[0], 0)
        self.assertLessEqual(before.items(), snapshot(self.ws).items())

    def test_contradictory_typed_receipts_do_not_authorize_success(self):
        write_boot(self.ws, default_boot(workspace_status="template"))
        self.adopt(tool("alpha"), rc=4)
        args = SimpleNamespace(action="activate", workspace=self.ws, apply=True)
        summary = wp.CertificationSummary
        missing = ["toolchain.alpha"]
        for i, report in enumerate((
            summary("initialized", 3, missing, [], []),
            summary("initialized", 3, [], [], []),
            summary("initialized", 0, missing, [], []),
            summary("initialized", 0, [], [], ["E_BAD"]),
            summary("initialized", False, [], [], []),
            summary("initialized", 0, [], [None], []),
            summary("initialized", 0, [], ["  "], []),
            summary("initialized", 0, (), [], []),
            summary("uninitialized", 3, [], [], []),
            summary("uninitialized", 3, missing, [], ["E_BAD"]),
            summary("error", 1, missing, [], []),
            summary("unknown", 1, [], [], ["E_BAD"]),
        )):
            with self.subTest(report=report), mock.patch.object(
                    wp, "check_initialized", return_value=report) as check:
                rc, out = writer.execute(args)
                check.assert_called_once_with(self.ws, contract=2, summary_only=True)
                self.assertEqual(rc, 4)
                self.assertTrue(out["committed"])
                self.assertEqual(out["changed"], i == 0)
                self.assertIsNone(out["certification_summary"])
                self.assertIn("do not repeat", str(out["errors"]))
                self.assertIn("--check-initialized", str(out["errors"]))
        self.assertEqual(json.loads(self.bp.read_bytes())["workspace_status"], "active")
        actual = wp.check_initialized(self.ws, contract=2, summary_only=True)
        self.assertEqual((actual.state, actual.exit_code, actual.missing), ("uninitialized", 3, missing))

    def test_injected_full_report_is_not_a_receipt(self):
        self.adopt(tool("may", level="optional", fallback="manual"))
        report = wp.check_initialized(self.ws, 2)
        self.assertEqual(report["state"], "initialized")
        row = report["checks"]["toolchain"]["actual"]["tools"][0]
        self.assertEqual((row["level"], row["status"]), ("optional", "missing"))
        row["level"] = "required"
        args = SimpleNamespace(action="bind", workspace=self.ws, apply=True,
                               id="may", target="one", replace=False)
        with mock.patch.object(wp, "check_initialized", return_value=report) as check:
            rc, out = writer.execute(args)
        check.assert_called_once_with(self.ws, contract=2, summary_only=True)
        self.assertEqual(rc, 4)
        self.assertTrue(out["changed"] and out["committed"])
        self.assertIsNone(out["certification_summary"])
        self.assertEqual(tc.check(self.ws)["tools"][0]["status"], "available")

    def test_template_damage_before_and_after_publish(self):
        for bad in (None, "oops"):
            write_boot(self.ws, default_boot(template=bad))
            self.assertFalse(self.adopt(rc=1)["committed"])
            cert = self.cli("workspace_preflight.py", "--check-initialized", "--contract=2", rc=1)
            self.assertEqual(cert["errors"][0]["code"], "E_TEMPLATE_INVALID")
        write_boot(self.ws, default_boot())
        args = SimpleNamespace(action="enable", input=self.input, workspace=self.ws, apply=True)
        publish = writer.publish

        def damage(*args):
            publish(*args)
            write_boot(self.ws, dict(json.loads(self.bp.read_bytes()), template=None))

        with mock.patch.object(writer, "publish", side_effect=damage):
            rc, out = writer.execute(args)
        self.assertEqual(rc, 4)
        self.assertTrue(out["changed"] and out["committed"])
        self.assertEqual(out["certification_summary"]["state"], "error")
        self.assertEqual(out["errors"], ["E_TEMPLATE_INVALID"])

    def test_real_error_receipt_keeps_missing_and_error_priority(self):
        osnorm.write_text(self.input, json.dumps(dict(schema_version=2, tools=[tool("alpha")])))
        args = SimpleNamespace(action="enable", input=self.input, workspace=self.ws, apply=True)
        publish = writer.publish

        def damage(*args):
            publish(*args)
            write_boot(self.ws, dict(json.loads(self.bp.read_bytes()), readme="broken"))

        with mock.patch.object(writer, "publish", side_effect=damage):
            rc, out = writer.execute(args)
        self.assertEqual(rc, 4)
        self.assertTrue(out["committed"] and out["changed"])
        self.assertEqual(out["certification_summary"],
                         dict(state="error", exit_code=1, missing=["toolchain.alpha"]))
        self.assertEqual(out["errors"], ["E_README_SECTION_INVALID"])
        self.assertEqual(wp.check_initialized(self.ws, 2)["next_actions"], [])

    def test_shared_declarations_private_bindings(self):
        exe = self.ws / "editor"
        osnorm.write_text(exe, "never execute")
        exe.chmod(0o700)
        with mock.patch.dict(os.environ, PATH=str(self.ws)):
            self.adopt(tool("python", "local", locator="editor"), tool("other", "local", locator="editor"),
                       tool("alpha"), tool("beta", level="optional", fallback="use offline mode"), rc=4)
            shared = [p.read_bytes() for p in (self.bp, self.mp)]
            before = snapshot(self.ws)
            with mock.patch.object(tc, "_local_status", wraps=tc._local_status) as probe:
                report = tc.check(self.ws)
                self.assertEqual(probe.call_count, 1)
            self.assertEqual(self.cli("toolchain.py", "--check", rc=3), report)
            self.assertEqual(snapshot(self.ws), before)
            self.assertEqual(report["missing"], ["alpha"])
            self.assertEqual(len(report["tools"]), 4)
            self.assertEqual(report["tools"][-1]["fallback"], "use offline mode")
            bind = ["bind", "--id", "alpha", "--target"]
            self.apply(*bind, "one")
            self.assertFalse(self.apply(*bind, "one")["changed"])
            self.apply(*bind, "two", rc=1)
            self.apply(*bind, "two", "--replace")
            with mock.patch.dict(os.environ, WORKSPACE_CONTEXT_SEED="device-B"):
                self.assertEqual(tc.check(self.ws)["missing"], ["alpha"])
                self.assertIn("offline mode", str(tc.check(self.ws)["warnings"]))
                self.apply(*bind, "three")
            self.assertEqual(tc.check(self.ws)["status"], "ok")
            self.assertEqual(shared, [p.read_bytes() for p in (self.bp, self.mp)])
            self.assertEqual(len(list(self.ws.rglob("bindings.json"))), 2)
            self.apply("bind", "--id", "other", "--target", str(self.ws / "gone"), rc=4)
            self.assertEqual(tc.check(self.ws)["missing"], ["other"])
            exe.unlink()
            self.assertEqual(tc.check(self.ws)["missing"], ["python", "other"])

    def test_new_device_receives_only_shared_requirements(self):
        cli = self.input.parent / "editor"
        cli.write_bytes(b"never run")
        self.adopt()
        self.update(tool("python", "local", locator="editor"), tool("one"), tool("two"),
                    tool("may", level="optional", fallback="offline guide"))
        with mock.patch.dict(os.environ, PATH=str(cli.parent)):
            for key, rc in (("one", 4), ("two", 0)):
                self.apply("bind", "--id", key, "--target", "first", rc=rc)
            a = self.ws
            shared = [writer.BOOT, tc.SEED, tc.MANIFEST]
            b = make_ws(a.parent, "other-device")
            for rel in shared + ["scripts/toolchain_write.py"]:
                shutil.copyfile(a / rel, b / rel)
            self.assertFalse((b / ".workspace/.local").exists())
            self.ws = b
            with mock.patch.dict(os.environ, WORKSPACE_CONTEXT_SEED="device-B"):
                before = snapshot(b)
                report = self.cli("toolchain.py", "--check", rc=3)
                self.assertEqual(report["missing"], ["one", "two"])
                self.assertIn("offline guide", str(report["warnings"]))
                self.assertEqual(before, snapshot(b))
                for key, rc in (("one", 4), ("two", 0)):
                    self.apply("bind", "--id", key, "--target", "second", rc=rc)
                cert = self.cli("workspace_preflight.py", "--check-initialized", "--contract=2")
                self.assertTrue(cert["initialized"])
            self.assertEqual(tc.check(a)["status"], "ok")
            for rel in shared:
                self.assertEqual((a / rel).read_bytes(), (b / rel).read_bytes())
            for ws, target in ((a, "first"), (b, "second")):
                records = json.loads(next(ws.rglob("bindings.json")).read_bytes())["bindings"]
                self.assertEqual(set(records), {"one", "two"})
                self.assertEqual({r["target"] for r in records.values()}, {target})

    def test_type_changes_and_loss(self):
        self.adopt(tool("alpha"), rc=4)
        self.apply("bind", "--id", "alpha", "--target", "service")
        self.update(tool("alpha", "local", locator="no-such-f2-tool"))
        self.assertEqual(tc.check(self.ws)["missing"], ["alpha"])
        self.update()
        self.assertTrue(next(self.ws.rglob("bindings.json")).exists())
        self.update(tool("alpha", level="optional", fallback="new"))
        self.assertEqual(tc.check(self.ws)["tools"][0]["status"], "available")
        self.mp.unlink()
        self.assertEqual(tc.check(self.ws)["status"], "error")
        self.apply(*self.enable, rc=1)
        self.assertFalse(self.mp.exists())

    def test_bad_declarations_and_error_priority(self):
        self.adopt()
        for item in [tool("bad", locator=x) for x in (
                "/bin/tool", "--help", "x;y", "x y", "sk-12345678912345", "a:b", "../x")] + [
                tool("bad", category="template"), tool("bad", level="optional"), tool("a")]:
            self.update(tool("a"), item)
            cert = wp.check_initialized(self.ws, 2)
            self.assertEqual(cert["state"], "error")
            self.assertEqual(cert["next_actions"], [])
            self.assertNotIn("sk-123456", json.dumps(cert))
        self.update(tool("a"))
        osnorm.write_text(self.ws / "TOOLS.md", "ordinary text")
        first = tc.check(self.ws)
        osnorm.write_text(self.ws / "TOOLS.md", "<!-- tool-id: old -->")
        second = tc.check(self.ws)
        self.assertEqual(second["warnings"], first["warnings"] + ["TOOLS.md tool-id mismatch"])

    def test_reject_unsafe_or_legacy_state(self):
        for data in ({"template": ["bad"]}, {"python": {"mode": "mcp"}},
                     {"python": dict(writer.PLACEHOLDER, extra=True)}, {"workspace_id": "invalid"},
                     {"toolchain_contract": 1}, {"git": {"status": "unconfigured"}}):
            write_boot(self.ws, default_boot(**data))
            before = snapshot(self.ws)
            self.assertFalse(self.adopt(rc=1)["committed"])
            self.assertEqual(snapshot(self.ws), before)
        write_boot(self.ws, default_boot())
        self.mp.symlink_to(self.input)
        self.adopt(rc=1)
        self.mp.unlink()
        self.adopt(tool("abc"), rc=4)
        self.apply("bind", "--id", "abc", "--target", "server")
        path = next(self.ws.rglob("bindings.json"))
        path.write_bytes(b'{"schema_version":1}')
        self.apply("bind", "--id", "abc", "--target", "server", "--replace", rc=1)
        self.assertEqual(tc.check(self.ws)["status"], "error")
        path.unlink()
        path.symlink_to(self.input)
        self.assertEqual(tc.check(self.ws)["status"], "error")

    def test_refuse_template_origin(self):
        self.adopt()
        boot = json.loads(osnorm.read_text(self.bp))
        git_init(self.ws, boot["template"]["source_repo"])
        boot.update(git={"status": "initialized"}, workspace_status="template")
        write_boot(self.ws, boot)
        self.assertFalse(self.apply("activate", rc=1)["committed"])

    def test_publish_failure_and_compensation(self):
        osnorm.write_text(self.input, '{"schema_version":2,"tools":[]}')
        args = SimpleNamespace(action="enable", input=self.input, workspace=self.ws, apply=True)
        before = self.bp.read_bytes()
        real = osnorm.atomic_write_bytes
        for later in (False, True):
            def fail(path, payload):
                if path == self.bp:
                    if later:
                        self.mp.write_bytes(b"later")
                    raise OSError
                real(path, payload)

            with mock.patch.object(osnorm, "atomic_write_bytes", side_effect=fail):
                rc, out = writer.execute(args)
            self.assertEqual(rc, 1)
            self.assertFalse(out["committed"])
            self.assertEqual(self.bp.read_bytes(), before)
            self.assertEqual(self.mp.exists(), later)
            if later:
                self.assertEqual(self.mp.read_bytes(), b"later")
                self.assertIn("CONFLICT", str(out["errors"]))

    def _interrupt_publish(self, boundary):
        write_boot(self.ws, default_boot(workspace_status="template"))
        osnorm.write_text(self.input, json.dumps(dict(schema_version=2, tools=[tool("alpha")])))
        write = osnorm.atomic_write_bytes
        for action, target, writes in (("enable", None, 2), ("activate", None, 1),
                                       ("bind", "one", 1), ("bind", "one", 0),
                                       ("bind", "two", 1), ("bind", "recovered", 1)):
            args = SimpleNamespace(workspace=self.ws, action=action, input=self.input, apply=True,
                                   id="alpha", target=target, replace=target in ("two", "recovered"))
            before = snapshot(self.ws)
            args.apply = False
            self.assertIs(writer.execute(args)[1]["would_change"], bool(writes))
            self.assertEqual(snapshot(self.ws), before)
            args.apply = True
            observed = False

            def interrupt(frame, event, arg):
                nonlocal observed
                if (boundary == "proof" and event == "call" and frame.f_code.co_name == "record_verified"
                        and frame.f_back.f_code.co_name == "confirm"):
                    observed = True
                    raise KeyboardInterrupt
                if boundary != "proof" and frame.f_code is writer.publish.__code__ and event == "return":
                    observed = True
                    if boundary == "return":
                        raise KeyboardInterrupt
                if observed and frame.f_code is writer.execute.__code__ and event == "line":
                    raise KeyboardInterrupt
                return interrupt

            def replace(path, data):
                write(path, data)
                if target == "recovered":
                    raise OSError

            with mock.patch.object(osnorm, "atomic_write_bytes", side_effect=replace) as publish, \
                    mock.patch.object(wp, "check_initialized", wraps=wp.check_initialized) as check:
                previous = sys.gettrace()
                try:
                    sys.settrace(interrupt)
                    rc, out = writer.execute(args)
                finally:
                    sys.settrace(previous)
            with self.subTest(action=action, target=target, writes=writes):
                self.assertTrue(observed)
                if target == "recovered" and boundary != "proof":
                    self.assertIn("postimage verified", str(out["warnings"]))
                self.assertEqual(check.call_count, 0)
                self.assertEqual(publish.call_count, writes)
                expected = before.copy()
                for call in publish.call_args_list:
                    path, data = call.args
                    expected[str(path.relative_to(self.ws))] = data
                self.assertEqual(snapshot(self.ws), expected)
                self.assertEqual(before != expected, bool(writes))
                if target:
                    self.assertEqual(json.loads(next(self.ws.rglob("bindings.json")).read_bytes())
                                     ["bindings"]["alpha"]["target"], target)
                args.apply = False
                self.assertFalse(writer.execute(args)[1]["would_change"])
                self.assertEqual(snapshot(self.ws), expected)
                self.assertEqual((rc, out["committed"], out["changed"], out["certification_summary"]),
                                 (4, True, bool(writes), None))
                self.assertIn("do not repeat", str(out["errors"]))
                self.assertIn("--check-initialized", str(out["errors"]))

    def test_observed_conflict_is_not_retried_as_a_recovered_write(self):
        self.adopt(tool("alpha"), rc=4)
        args = SimpleNamespace(action="bind", workspace=self.ws, apply=True,
                               id="alpha", target="one", replace=False)
        read = writer.snapshot
        original = {}

        def observe(ws, path, *, observed=None):
            if observed is None or path.name != "bindings.json":
                return read(ws, path, observed=observed)
            data = read(ws, path)
            if data and not original:
                # A later writer restores identical bytes after we observed the conflict.
                original[path] = data
                path.write_bytes(b"later")
                try:
                    return read(ws, path, observed=observed)
                finally:
                    path.write_bytes(data)
            return read(ws, path, observed=observed)

        with mock.patch.object(writer, "snapshot", side_effect=observe), \
             mock.patch.object(wp, "check_initialized") as check:
            rc, out = writer.execute(args)
        check.assert_not_called()
        self.assertEqual(len(original), 1)
        for path, data in original.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertEqual(rc, 1, out)
        self.assertFalse(out["committed"] or out["changed"])
        self.assertIn("E_BINDING_CONFLICT", str(out["errors"]))

    def test_interrupted_postimage_uses_only_observed_bytes(self):
        self.adopt(tool("alpha"), rc=4)
        shared = self.bp.read_bytes(), self.mp.read_bytes()
        wid = json.loads(shared[0])["workspace_id"]
        write = osnorm.atomic_write_bytes
        for mode in ("first", "same", "replace", "recovery", "conflict", "persistent", "recovery-conflict"):
            for boundary in ("control", "snapshot", "captured", "return", "confirmed"):
                with self.subTest(mode=mode, boundary=boundary), mock.patch.dict(
                        os.environ, WORKSPACE_CONTEXT_SEED=mode + boundary):
                    path, _ = tc.bindings(self.ws, wid)
                    args = SimpleNamespace(action="bind", workspace=self.ws, id="alpha",
                                           target="one", apply=True, replace=True)
                    if mode in ("same", "replace", "recovery", "recovery-conflict"):
                        self.assertEqual(writer.execute(args)[0], 0)
                        if mode != "same":
                            args.target = "two"
                    conflict = mode in ("conflict", "persistent", "recovery-conflict")
                    writes, events = [], []

                    def publish(dest, data):
                        write(dest, data)
                        writes.append(data)
                        if conflict:
                            path.write_bytes(b"later")
                        if mode in ("recovery", "recovery-conflict"):
                            raise OSError("after replacement")

                    def trace(frame, event, value):
                        name = frame.f_code.co_name
                        if boundary == "snapshot":
                            hit = (frame.f_code is writer.snapshot.__code__ and event == "return"
                                   and frame.f_back.f_code.co_name == "matches" and frame.f_locals["path"] == path)
                        elif boundary == "confirmed":
                            hit = name == "confirm" and event == "return"
                        else:
                            hit = (name == "matches" and frame.f_back.f_code.co_name == "confirm"
                                   and event == ("line" if boundary == "captured" else "return")
                                   and path in frame.f_locals["observed"])
                        if hit:
                            events.append(frame.f_locals["observed"][path])
                            if mode in ("conflict", "recovery-conflict"):
                                path.write_bytes(writes[0])
                            if boundary != "control":
                                raise KeyboardInterrupt
                        return trace

                    with mock.patch.object(osnorm, "atomic_write_bytes", publish), \
                         mock.patch.object(wp, "check_initialized", wraps=wp.check_initialized) as check:
                        old = sys.gettrace()
                        try:
                            sys.settrace(trace)
                            rc, out = writer.execute(args)
                        finally:
                            sys.settrace(old)
                    self.assertEqual(len(writes), int(mode != "same"))
                    self.assertEqual(events, [b"later" if conflict else path.read_bytes()])
                    if mode == "persistent":
                        self.assertEqual(path.read_bytes(), b"later")
                    else:
                        self.assertEqual(json.loads(path.read_bytes())["bindings"]["alpha"]["target"], args.target)
                    self.assertEqual(shared, (self.bp.read_bytes(), self.mp.read_bytes()))
                    # First binding also needs the context identity after the read.
                    unproven = conflict or (mode == "first" and boundary in ("snapshot", "captured"))
                    expected = 1 if unproven else (0 if boundary == "control" else 4)
                    self.assertEqual((rc, out["committed"], out["changed"]),
                                     (expected, not unproven, not unproven and bool(writes)), out)
                    self.assertEqual(check.call_count, int(expected == 0))
                    if expected:
                        self.assertIsNone(out["certification_summary"])
                        self.assertIn("do not repeat", str(out["errors"]).lower())
                        self.assertIn("--check-initialized", str(out["errors"]))
                    if conflict:
                        self.assertIn("E_BINDING_CONFLICT", str(out["errors"]))

    def test_interrupt_after_proof_before_receipt(self):
        self._interrupt_publish("proof")

    def test_interrupt_at_publish_return(self):
        self._interrupt_publish("return")

    def test_interrupt_at_caller_next_line(self):
        self._interrupt_publish("caller")

    @unittest.skipUnless(os.name == "posix", "requires a POSIX SIGINT to the test child")
    def test_sigint_after_publish_preserves_cli_receipt(self):
        self.adopt(tool("alpha"), rc=4)
        before = snapshot(self.ws)
        path, _ = tc.bindings(self.ws, json.loads(self.bp.read_bytes())["workspace_id"])
        proc = osnorm.run_text([sys.executable, "-B", "-c", """
import os
import signal
import sys
import toolchain_write as writer

def interrupt(frame, event, arg):
    if frame.f_code is writer.publish.__code__ and event == 'return':
        os.kill(os.getpid(), signal.SIGINT)
    return interrupt

sys.settrace(interrupt)
raise SystemExit(writer.main(sys.argv[1:]))
""", "--workspace", str(self.ws), "bind", "--id", "alpha", "--target", "one", "--apply", "--json"],
                               cwd=str(self.ws / "scripts"), timeout=30)
        after = snapshot(self.ws)
        added = {path.relative_to(self.ws).as_posix()}
        self.assertEqual(after.keys() - before.keys(), added)
        self.assertLessEqual(before.items(), after.items())
        self.assertEqual(json.loads(path.read_bytes())["bindings"]["alpha"]["target"], "one")
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["committed"] and out["changed"])
        self.assertIsNone(out["certification_summary"])
        self.assertIn("--check-initialized", str(out["errors"]))
        cert = self.cli("workspace_preflight.py", "--check-initialized", "--contract=2")
        self.assertEqual(cert["state"], "initialized")
        self.assertFalse(self.cli("toolchain_write.py", "bind", "--id", "alpha", "--target", "one")
                         ["would_change"])
        self.assertEqual(snapshot(self.ws), after)

    def test_committed_recheck_failure(self):
        osnorm.write_text(self.input, '{"schema_version":2,"tools":[]}')
        args = SimpleNamespace(action="enable", input=self.input, workspace=self.ws, apply=True)
        with mock.patch.object(wp, "check_initialized", side_effect=RuntimeError):
            rc, out = writer.execute(args)
        self.assertEqual(rc, 4)
        self.assertTrue(out["committed"] and out["changed"])
        self.assertIsNone(out["certification_summary"])
        self.assertEqual(tc.check(self.ws)["status"], "ok")

    def test_failed_replace_keeps_binding(self):
        self.adopt(tool("srv"), rc=4)
        self.apply("bind", "--id", "srv", "--target", "one")
        path = next(self.ws.rglob("bindings.json"))
        before = path.read_bytes()
        args = SimpleNamespace(action="bind", workspace=self.ws, apply=True,
                               id="srv", target="two", replace=True)
        with mock.patch.object(osnorm, "atomic_write_bytes", side_effect=PermissionError):
            rc, out = writer.execute(args)
        self.assertEqual(rc, 1)
        self.assertFalse(out["changed"] or out["committed"])
        self.assertEqual(path.read_bytes(), before)

    def test_activation_with_missing_tool_and_conflicting_certification(self):
        write_boot(self.ws, default_boot(workspace_status="template"))
        self.adopt(tool("must"), rc=4)
        result = self.apply("activate", rc=4)
        self.assertTrue(result["committed"])
        self.assertEqual(result["certification_summary"]["missing"], ["toolchain.must"])
        args = SimpleNamespace(action="bind", workspace=self.ws, apply=True,
                               id="must", target="one", replace=False)
        report = wp.check_initialized(self.ws, contract=2)
        report.update(state="initialized", initialized=True, exit_code=0)
        with mock.patch.object(wp, "check_initialized", return_value=report):
            rc, out = writer.execute(args)
        self.assertEqual(rc, 4)
        self.assertTrue(out["committed"])
        self.assertIsNone(out["certification_summary"])

    def test_binding_independent_of_legacy_python(self):
        from tests.test_init_certification import bind_runtime
        boot = default_boot(workspace_status="template")
        bind_runtime(self.ws, boot, mode="mcp", runtime={"mcp_server": "s", "mcp_tool": "t"},
                     seed="device-A")
        path = next(self.ws.rglob("runtime.json"))
        before = path.read_bytes()
        self.adopt(tool("python", "mcp"), rc=4)
        self.assertEqual(tc.check(self.ws)["missing"], ["python"])
        self.apply("bind", "--id", "python", "--target", "service", rc=4)
        self.assertEqual(before, path.read_bytes())
        self.assertEqual(json.loads(osnorm.read_text(self.bp))["workspace_id"], boot["workspace_id"])

    def test_identity_unavailable_and_optional_unknown(self):
        self.adopt(tool("must"), tool("may", level="optional", fallback="manual"), rc=4)
        with mock.patch.dict(os.environ, WORKSPACE_CONTEXT_SEED=""):
            report = tc.check(self.ws)
            self.assertEqual(report["unknown"], ["must"])
            self.assertEqual(report["missing"], [])
            self.assertIn("manual", str(report["warnings"]))
            self.apply("bind", "--id", "must", "--target", "service", rc=1)
            self.assertFalse((self.ws / ".workspace/.local").exists())
            cert = wp.check_initialized(self.ws, 2)
            action, = cert["next_actions"]
            self.assertEqual(action["id"], "verify_required_tool")
            self.assertFalse(action["ask_user"])

    def test_failed_compensation_is_visible(self):
        osnorm.write_text(self.input, '{"schema_version":2,"tools":[]}')
        args = SimpleNamespace(action="enable", input=self.input, workspace=self.ws, apply=True)
        real = osnorm.atomic_write_bytes

        def fault(path, data):
            if path == self.bp:
                raise OSError
            real(path, data)

        with mock.patch.object(osnorm, "atomic_write_bytes", side_effect=fault), \
                mock.patch.object(Path, "unlink", side_effect=PermissionError):
            rc, out = writer.execute(args)
        self.assertEqual(rc, 1)
        self.assertIn("CONFLICT", str(out["errors"]))
        self.assertTrue(self.mp.exists())
        self.assertEqual(tc.check(self.ws)["status"], "error")
        self.assertIn("CONFLICT", str(self.apply(*self.enable, rc=1)["errors"]))

    def test_sync_real_receipts_and_p1_status(self):
        import template_sync
        from tests.test_toolchain import ToolchainCertificationTests, python_tool

        def compare(ws, state):
            before = snapshot(ws)
            cert = wp.check_initialized(ws, 2)
            with mock.patch.object(osnorm, "run_text", wraps=osnorm.run_text) as call:
                report = template_sync._runtime_migration_report(ws)
            call.assert_called_once()
            self.assertEqual(report["certification_state"], state)
            self.assertEqual(report["missing"], cert["missing"])
            self.assertEqual(report["next_actions"], cert["next_actions"])
            self.assertFalse(report["auto_migrate"])
            self.assertEqual(snapshot(ws), before)
            return report

        legacy = {"mode": "mcp", "runtime": {"mcp_server": "s", "mcp_tool": "t"}}
        for git in ("declined", "unconfigured"):
            write_boot(self.ws, default_boot(python=legacy, git={"status": git}))
            report = compare(self.ws, "uninitialized")
            self.assertTrue(report["runtime_migration_pending"])
        write_boot(self.ws, default_boot())
        self.adopt()
        compare(self.ws, "initialized")
        self.update(tool("alpha"))
        compare(self.ws, "uninitialized")
        self.mp.unlink()
        compare(self.ws, "error")
        p1 = ToolchainCertificationTests()
        self.addCleanup(p1.doCleanups)
        p1.setUp()
        p1.declare([python_tool()], profile="default")
        report = compare(p1.ws, "uninitialized")
        self.assertTrue(report["next_actions"][0]["status_only"])
        self.assertFalse(report["runtime_migration_pending"])

    def test_sync_and_d7_writer_preserve_v2(self):
        import template_sync
        write_boot(self.ws, default_boot(workspace_status="template"))
        self.adopt(rc=4)
        shared = [p.read_bytes() for p in (self.bp, self.mp)]
        self.cli("pyenv_init.py", "--mode", "mcp", "--mcp-server", "s", "--mcp-tool", "t", "--apply")
        self.assertEqual(shared, [p.read_bytes() for p in (self.bp, self.mp)])
        self.assertEqual(template_sync._runtime_migration_report(self.ws)["certification_state"],
                         "uninitialized")
        self.apply("activate")
        self.assertEqual(template_sync._runtime_migration_report(self.ws)["certification_state"],
                         "initialized")
        self.update(tool("missing"))
        expected = wp.check_initialized(self.ws, 2)
        sync = template_sync._runtime_migration_report(self.ws)
        self.assertEqual(sync["missing"], ["toolchain.missing"])
        self.assertEqual(sync["next_actions"], expected["next_actions"])
        self.assertFalse(sync["runtime_migration_pending"])
        with mock.patch.object(osnorm, "run_text", return_value=SimpleNamespace(
                returncode=1, stdout=json.dumps(dict(expected, state="initialized")))):
            self.assertEqual(template_sync._runtime_migration_report(self.ws)["certification_state"],
                             "unavailable")

    def test_post_replace_exception_keeps_commit(self):
        osnorm.write_text(self.input, '{"schema_version":2,"tools":[]}')
        args = SimpleNamespace(action="enable", input=self.input, workspace=self.ws, apply=True)
        real = osnorm.atomic_write_bytes

        def fault(path, data):
            real(path, data)
            if path == self.bp:
                raise OSError

        with mock.patch.object(osnorm, "atomic_write_bytes", side_effect=fault):
            rc, out = writer.execute(args)
        self.assertEqual(rc, 0, out)
        self.assertTrue(out["committed"])
        self.assertEqual(tc.check(self.ws)["status"], "ok")

    def test_four_clients_and_changed_actions(self):
        from tests.test_toolchain import ToolchainCertificationTests, python_tool

        p1 = ToolchainCertificationTests()
        self.addCleanup(p1.doCleanups)
        p1.setUp()
        p1.declare([python_tool()], profile="default")
        self.adopt(tool("alpha"), rc=4)
        for ws in (self.ws, p1.ws):
            shutil.copytree(SRC / ".workspace/hooks", ws / ".workspace/hooks")
            shutil.copyfile(SRC / "AGENT_RULES.md", ws / "AGENT_RULES.md")

        def event(client, ws=self.ws):
            hooks = ws / ".workspace/hooks"
            if client == "hermes":
                plugin = SRC / ".hermes/plugins/workspace-gate/__init__.py"
                # The plugin keeps a process-global hook loader pinned to its first workspace.
                simulate = """
import importlib.util
import os
import sys
spec = importlib.util.spec_from_file_location("test_hermes_gate", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod._resolve_session_cwd = lambda *_: os.getcwd()
print((mod._pre_llm_call(session_id="hermes") or {}).get("context", ""))
"""
                proc = osnorm.run_text([sys.executable, "-B", "-c", simulate, str(plugin)], cwd=ws)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                return proc.stdout
            dsh = client == "dsh"
            payload = {"client": client, "session_id": client, "cwd": str(ws),
                       "hook_event_name": "PostToolUse" if dsh else "SessionStart"}
            proc = osnorm.run_text([sys.executable, "-B", str(hooks / "hook.py"),
                                    "init_coach" if dsh else "session_start"], cwd=ws,
                                   input=json.dumps(payload), env={"GATE_CLIENT": client})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return proc.stdout

        clients = ("cc", "codex", "hermes", "dsh")
        tool_action = "resolve_required_tool(toolchain.project-python)"
        for git in ("declined", "unconfigured"):
            write_boot(p1.ws, default_boot(workspace_id=p1.wid, toolchain_contract=1, git={"status": git}))
            rc, report = p1.certify("--contract=2")
            self.assertEqual(rc, 3)
            diagnostic = next(a for a in report["next_actions"] if a.get("status_only"))
            self.assertEqual((diagnostic["for"], diagnostic["ask_user"], diagnostic["command"], diagnostic["skill"]),
                             ("toolchain.project-python", True, "", ""))
            for client in clients:
                with self.subTest(client=client, git=git):
                    text = event(client, p1.ws)
                    self.assertIn("status_only=" + tool_action, text)
                    self.assertEqual(text.count(tool_action), 1)
                    self.assertIn("P1 read-only", text)
                    self.assertIn("confirm with the user", text)
                    self.assertIn("no executable command", text)
                    self.assertNotIn("R4", text)
                    self.assertNotIn("--apply", text)
                    if git == "declined":
                        self.assertNotIn("use workspace-init skill", text)
                        self.assertNotIn("next_actions=", text)
                        self.assertNotIn("[workspace-init]", event(client, p1.ws))
                    else:
                        self.assertIn("next_actions=decide_git_repo(git.decision);", text)
                        self.assertIn("use workspace-init skill for normal missing items", text)

        for client in clients:
            self.update(tool("alpha"))
            with mock.patch.dict(os.environ, WORKSPACE_INIT_COACH="0"):
                self.assertNotIn("[workspace-init]", event(client))
            self.assertIn("resolve_required_tool(toolchain.alpha)", event(client))
            self.assertNotIn("[workspace-init]", event(client))
            self.update(tool("beta"))
            self.assertIn("resolve_required_tool(toolchain.beta)", event(client))
            self.update(tool("project-python"))
            normal = event(client)
            self.assertIn("next_actions=" + tool_action, normal)
            self.assertNotIn("status_only=", normal)
            self.update()
            self.assertNotIn("[workspace-init]", event(client))
        self.update(tool("beta", "local"))
        loop = self.ws / "loop"
        loop.symlink_to(loop)
        self.apply("bind", "--id", "beta", "--target", str(loop), rc=4)
        self.assertEqual(tc.check(self.ws)["unknown"], ["beta"])
        self.assertIn("verify_required_tool(toolchain.beta)", event("codex"))
        loop.unlink()
        self.assertIn("resolve_required_tool(toolchain.beta)", event("codex"))
        (self.ws / "scripts/workspace_preflight.py").unlink()
        self.assertNotIn("[workspace-init]", event("cc"))
        self.assertEqual(tc.check(self.ws)["missing"], ["beta"])
