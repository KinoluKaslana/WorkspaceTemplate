#!/usr/bin/env python3
"""R4 迁移引擎事务必修（9 项）回归。"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

os.environ.setdefault("PYTHONUTF8", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import local_state as ls  # noqa: E402
import osnorm  # noqa: E402
import workspace_preflight as wp  # noqa: E402
from tests.test_init_certification import (  # noqa: E402
    bind_runtime, cert, default_boot, env_with_seed, make_ws, run, write_boot)


class MigrationR4(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="r4-migration-")
        self.addCleanup(self.tmp.cleanup)
        self.env_patch = mock.patch.dict(
            os.environ, {"WORKSPACE_CONTEXT_SEED": "cert-suite-seed"})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.ws = make_ws(Path(self.tmp.name).resolve())

    def _legacy_s7(self, *, gate=False, bound=False):
        boot = default_boot(
            python={"mode": "local-venv", "version": "3.14.8",
                    "runtime": {"identifier": ".venv-314"}},
            git={"status": "declined"})
        if gate:
            boot["gate"] = {"status": "configured", "harness": ["hermes"]}
        write_boot(self.ws, boot)
        venv = self.ws / ".venv-314" / "bin"
        venv.mkdir(parents=True)
        (venv / "python").symlink_to(sys.executable)
        if bound:
            bind_runtime(self.ws, boot, mode="uv", rel=".venv-314",
                         runtime={"identifier": ".venv-314"})
        return boot

    def _legacy_s8(self):
        boot = default_boot(
            python={"mode": "mcp",
                    "runtime": {"mcp_server": "s", "mcp_tool": "t"}},
            git={"status": "declined"})
        write_boot(self.ws, boot)
        return boot

    def _apply(self):
        rc, data = run(self.ws, "--migrate-init", "--apply", "--json")
        self.assertEqual(rc, 0, data)
        return data

    def _call(self, fn, *args, **kwargs):
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"WORKSPACE_CONTEXT_SEED": "cert-suite-seed"}):
            with contextlib.redirect_stdout(buf):
                rc = fn(*args, **kwargs)
        try:
            return rc, json.loads(buf.getvalue())
        except ValueError:
            return rc, {"raw": buf.getvalue()}

    # 1 B42-1：ctx 只删拥有文件；用户文件与 unlink 失败如实报告
    def test_ctx_owned_file_removal_and_user_file_preserved(self):
        self._legacy_s8()
        data = self._apply()
        mid = data["migration"]
        manifest = json.loads(osnorm.read_text(self.ws / data["manifest"]))
        ctx = self.ws / ".workspace" / ".local" / "v1" / manifest["context_id"]
        (ctx / "user.txt").write_bytes(b"keep")
        real_unlink = Path.unlink

        def deny_runtime(path, *args, **kwargs):
            if Path(path).name == "runtime.json":
                raise OSError("injected unlink failure")
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", new=deny_runtime):
            rc, payload = self._call(
                wp._rollback_migration, self.ws,
                self.ws / ".workspace" / "bootstrap.json", mid)
        self.assertEqual(rc, 1, payload)
        self.assertEqual(payload.get("error"), "E_MIGRATE_ROLLBACK_CLEANUP_INCOMPLETE")
        self.assertTrue((ctx / "runtime.json").is_file())
        self.assertTrue((ctx / "user.txt").is_file())
        self.assertTrue((self.ws / payload["recovery_dir"]).is_dir())

    def test_ctx_user_file_survives_rollback(self):
        self._legacy_s8()
        data = self._apply()
        ctx = (self.ws / ".workspace" / ".local" / "v1"
               / json.loads(osnorm.read_text(self.ws / data["manifest"]))["context_id"])
        (ctx / "user.txt").write_bytes(b"keep")
        rc, payload = run(self.ws, "--migrate-init", "--rollback",
                          data["migration"], "--json")
        self.assertEqual(rc, 0, payload)
        self.assertTrue((ctx / "user.txt").is_file())
        self.assertFalse((ctx / "runtime.json").exists())

    def test_apply_ctx_unlink_failure_keeps_recovery_material(self):
        self._legacy_s8()
        real_write = wp.osnorm.write_text
        real_unlink = Path.unlink

        def fail_manifest(path, text, **kwargs):
            if str(path).endswith("manifest.json"):
                raise OSError("injected manifest failure")
            return real_write(path, text, **kwargs)

        def deny_runtime(path, *args, **kwargs):
            if Path(path).name == "runtime.json":
                raise OSError("injected unlink failure")
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(wp.osnorm, "write_text", side_effect=fail_manifest), \
                mock.patch.object(Path, "unlink", new=deny_runtime):
            rc, payload = self._call(wp.migrate_init, self.ws, apply=True)
        self.assertEqual(rc, 1, payload)
        self.assertFalse(payload.get("restore", {}).get("ok"), payload)
        mdir = self.ws / payload["recovery_dir"]
        self.assertTrue((mdir / "bootstrap.json.pre").is_file())
        self.assertTrue((mdir / "recovery.json").is_file())
        self.assertTrue(list((self.ws / ".workspace" / ".local" / "v1").rglob(
            "runtime.json")))

    # 2 B42-2：rollback 前校验 bootstrap 前像哈希
    def test_rollback_refuses_corrupt_bootstrap_pre(self):
        self._legacy_s8()
        data = self._apply()
        mdir = self.ws / ".workspace" / ".local" / "migrations" / data["migration"]
        post = (self.ws / ".workspace" / "bootstrap.json").read_bytes()
        (mdir / "bootstrap.json.pre").write_bytes(b"{")
        rc, payload = run(self.ws, "--migrate-init", "--rollback",
                          data["migration"], "--json")
        self.assertEqual(rc, 1, payload)
        self.assertEqual(payload.get("error"), "E_MIGRATE_ROLLBACK_CONFLICT")
        self.assertEqual((self.ws / ".workspace" / "bootstrap.json").read_bytes(), post)
        self.assertEqual((mdir / "bootstrap.json.pre").read_bytes(), b"{")

    # 3 B42-3：gate 前像先落盘，双故障后仍可定位原始字节
    def test_gate_preimage_survives_double_fault(self):
        self._legacy_s7(gate=True)
        hist = wp._gate_history_path(self.ws)
        hist.mkdir(parents=True)
        snap = hist / "preexisting.json"
        original = b'{"original": true}\n'
        snap.write_bytes(original)
        real_run = wp.osnorm.run_text
        failed = {"gate": False}

        def fake_run(argv, **kwargs):
            if any("gate_status.py" in str(a) for a in argv):
                snap.write_bytes(b"changed by gate")
                failed["gate"] = True
                raise KeyboardInterrupt
            return real_run(argv, **kwargs)

        real_bytes = wp.osnorm.write_bytes

        def fail_gate_restore(path, data, **kwargs):
            if failed["gate"] and Path(path) == snap:
                raise OSError("injected gate restore failure")
            return real_bytes(path, data, **kwargs)

        with mock.patch.object(wp.osnorm, "run_text", side_effect=fake_run), \
                mock.patch.object(wp.osnorm, "write_bytes", side_effect=fail_gate_restore):
            rc, payload = self._call(wp.migrate_init, self.ws, apply=True)
        self.assertEqual(rc, 1, payload)
        self.assertFalse(payload.get("restore", {}).get("ok"), payload)
        mdir = self.ws / payload["recovery_dir"]
        self.assertTrue((mdir / "bootstrap.json.pre").is_file())
        index = json.loads(osnorm.read_text(mdir / "gate-pre" / "index.json"))
        self.assertTrue(index)
        self.assertEqual((mdir / index[0]["pre_file"]).read_bytes(), original)

    def test_gate_nonzero_after_write_restores_scope(self):
        self._legacy_s7(gate=True)
        hist = wp._gate_history_path(self.ws)
        hist.mkdir(parents=True)
        snap = hist / "preexisting.json"
        original = b'{"original": true}\n'
        snap.write_bytes(original)
        new = hist / "created-by-gate.json"
        real_run = wp.osnorm.run_text

        def fake_run(argv, **kwargs):
            if any("gate_status.py" in str(a) for a in argv):
                snap.write_bytes(b"changed")
                new.write_bytes(b"created")
                return mock.Mock(returncode=1, stdout="", stderr="injected")
            return real_run(argv, **kwargs)

        with mock.patch.object(wp.osnorm, "run_text", side_effect=fake_run):
            rc, payload = self._call(wp.migrate_init, self.ws, apply=True)
        self.assertEqual(rc, 1, payload)
        self.assertTrue(payload.get("restore", {}).get("ok"), payload)
        self.assertEqual(snap.read_bytes(), original)
        self.assertFalse(new.exists())

    # 4 B42-4 / M5-a：bind 已发布但尚未返回时取消仍补偿 runtime
    def test_bind_published_then_cancel_restores_grandfather(self):
        self._legacy_s7()
        before = (self.ws / ".workspace" / "bootstrap.json").read_bytes()
        real_bind = ls.bind

        def bind_then_cancel(*args, **kwargs):
            real_bind(*args, **kwargs)
            raise KeyboardInterrupt

        with mock.patch.object(ls, "bind", side_effect=bind_then_cancel):
            rc, payload = self._call(wp.migrate_init, self.ws, apply=True)
        self.assertEqual(rc, 130, payload)
        self.assertTrue(payload.get("restore", {}).get("ok"), payload)
        self.assertEqual((self.ws / ".workspace" / "bootstrap.json").read_bytes(), before)
        self.assertFalse(list((self.ws / ".workspace" / ".local" / "v1").rglob(
            "runtime.json")))
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertIn("python:bootstrap-legacy", data["grandfathered"])

    # 5 M5-b：完整 manifest 发布后取消保留已提交清单
    def test_manifest_published_then_cancel_is_commit_point(self):
        self._legacy_s8()
        real_write = wp.osnorm.write_text

        def write_then_cancel(path, text, **kwargs):
            result = real_write(path, text, **kwargs)
            if str(path).endswith("manifest.json"):
                raise KeyboardInterrupt
            return result

        with mock.patch.object(wp.osnorm, "write_text", side_effect=write_then_cancel):
            rc, payload = self._call(wp.migrate_init, self.ws, apply=True)
        self.assertEqual(rc, 130, payload)
        self.assertTrue(payload.get("committed"), payload)
        mdir = self.ws / ".workspace" / ".local" / "migrations" / payload["migration"]
        self.assertTrue((mdir / "manifest.json").is_file())
        saved = json.loads(osnorm.read_text(self.ws / ".workspace" / "bootstrap.json"))
        self.assertNotIn("python", saved)

    # 6 M5-c：只恢复本 scope，其他 scope 的并发归档保留
    def test_gate_restore_does_not_touch_other_scope(self):
        self._legacy_s7(gate=True)
        other = self.ws / ".workspace" / ".hook-state" / "otherscope" / "gate-history"
        other.mkdir(parents=True)
        keep = other / "keep.json"
        keep.write_bytes(b"other scope")
        real_run = wp.osnorm.run_text

        def fake_run(argv, **kwargs):
            if any("gate_status.py" in str(a) for a in argv):
                return mock.Mock(returncode=1, stdout="", stderr="injected gate failure")
            return real_run(argv, **kwargs)

        with mock.patch.object(wp.osnorm, "run_text", side_effect=fake_run):
            rc, payload = self._call(wp.migrate_init, self.ws, apply=True)
        self.assertEqual(rc, 1, payload)
        self.assertTrue(payload.get("restore", {}).get("ok"), payload)
        self.assertEqual(keep.read_bytes(), b"other scope")

    # 7 S7：bind 成功后第二次探测失败，清 runtime 并回 grandfather
    def test_second_probe_failure_restores_grandfather(self):
        self._legacy_s7()
        before = (self.ws / ".workspace" / "bootstrap.json").read_bytes()
        real_probe = wp._runnable_venv
        calls = []

        def fail_second(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                return False, {"reason": "injected second probe failure"}
            return real_probe(*args, **kwargs)

        with mock.patch.object(wp, "_runnable_venv", side_effect=fail_second):
            rc, payload = self._call(wp.migrate_init, self.ws, apply=True)
        self.assertEqual(rc, 1, payload)
        self.assertTrue(payload.get("restore", {}).get("ok"), payload)
        self.assertEqual((self.ws / ".workspace" / "bootstrap.json").read_bytes(), before)
        self.assertFalse(list((self.ws / ".workspace" / ".local" / "v1").rglob(
            "runtime.json")))
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertIn("python:bootstrap-legacy", data["grandfathered"])

    # 8 4A：保留 BOUND runtime；切换后的 runtime 不覆盖并报冲突
    def test_4a_keeps_bound_runtime_and_switch_conflict(self):
        self._legacy_s7(bound=True)
        rt = next((self.ws / ".workspace" / ".local" / "v1").rglob("runtime.json"))
        before_rt = rt.read_bytes()
        data = self._apply()
        self.assertTrue(data["kept_existing_local_runtime"])
        self.assertEqual(rt.read_bytes(), before_rt)
        rc, payload = run(self.ws, "--migrate-init", "--rollback",
                          data["migration"], "--json")
        self.assertEqual(rc, 0, payload)
        self.assertEqual(rt.read_bytes(), before_rt)

    def test_written_runtime_switch_is_rollback_conflict(self):
        self._legacy_s8()
        data = self._apply()
        manifest = json.loads(osnorm.read_text(self.ws / data["manifest"]))
        ctx = self.ws / ".workspace" / ".local" / "v1" / manifest["context_id"]
        ident = ls.resolve_identity(env_with_seed(), ls.detect_platform_info())
        rid = ls.workspace_id_of(self.ws)
        switched = ls.bind(self.ws, rid, ident, "mcp", None, "3.14.10",
                           ephemeral=False, runtime={"mcp_server": "x", "mcp_tool": "y"})
        self.assertEqual(switched.get("status"), "BOUND")
        switched_bytes = (ctx / "runtime.json").read_bytes()
        rc, payload = run(self.ws, "--migrate-init", "--rollback",
                          data["migration"], "--json")
        self.assertEqual(rc, 1, payload)
        self.assertEqual(payload.get("error"), "E_MIGRATE_ROLLBACK_CONFLICT")
        self.assertEqual((ctx / "runtime.json").read_bytes(), switched_bytes)

    # 9 恢复材料：bootstrap 恢复失败保留 pre/recovery
    def test_restore_failure_keeps_recovery_material(self):
        self._legacy_s7()
        raw = (self.ws / ".workspace" / "bootstrap.json").read_bytes()
        ctx = self.ws / ".workspace" / ".local" / "v1" / str(uuid.uuid4())
        ctx.mkdir(parents=True)
        (ctx / "runtime.json").write_bytes(b"runtime")
        mdir = self.ws / ".workspace" / ".local" / "migrations" / "fault-recovery"
        mdir.mkdir(parents=True)
        (mdir / "bootstrap.json.pre").write_bytes(raw)
        (mdir / "recovery.json").write_text('{"schema_version":1}\n')
        real_bytes = wp.osnorm.write_bytes

        def fail_boot(path, data, **kwargs):
            if Path(path) == self.ws / ".workspace" / "bootstrap.json":
                raise OSError("injected bootstrap restore failure")
            return real_bytes(path, data, **kwargs)

        with mock.patch.object(wp.osnorm, "write_bytes", side_effect=fail_boot):
            result = wp._migrate_restore(
                self.ws, raw, ctx, True, True, True, b"old", None, mdir,
                {}, {}, set())
        self.assertFalse(result["ok"], result)
        self.assertTrue((mdir / "bootstrap.json.pre").is_file())
        self.assertTrue((mdir / "recovery.json").is_file())
        self.assertIn("bootstrap", result["failed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
