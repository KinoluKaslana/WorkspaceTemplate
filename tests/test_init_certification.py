#!/usr/bin/env python3
"""R2@3.8.7（D7.1）认证器回归：三态、五项判据、13 类 fail-closed、S1–S11、机械入口。

运行：python3 -B tests/test_init_certification.py
"""
import contextlib
import io
import json
import os
import re

os.environ.setdefault("PYTHONUTF8", "1")
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import uuid
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parent.parent
SCRIPT = SRC / "scripts" / "workspace_preflight.py"
SEED_ENV = {"WORKSPACE_CONTEXT_SEED": "cert-suite-seed"}
CHECK_KEYS = ("bootstrap", "workspace_status", "python_runtime", "git", "readme")

sys.path.insert(0, str(SRC / "scripts"))
import local_state as ls  # noqa: E402
import osnorm  # noqa: E402
import workspace_preflight as wp  # noqa: E402


def copy_scripts(ws: Path) -> None:
    (ws / "scripts").mkdir(parents=True, exist_ok=True)
    for name in ("workspace_preflight.py", "certification_contract.py",
                 "workspace_runtime.py", "local_state.py", "osnorm.py",
                 "repo_identity.py", "gate_status.py", "pyenv_init.py", "toolchain.py"):
        shutil.copyfile(SRC / "scripts" / name, ws / "scripts" / name)


def default_boot(**overrides) -> dict:
    boot = {
        "schema_version": 1,
        "workspace_status": "active",
        "template": {"source_repo": "https://example.com/template.git"},
        "git": {"status": "declined"},
        "readme": {"status": "undecided"},
    }
    boot.update(overrides)
    return boot


def write_boot(ws: Path, boot: dict, *, bom: bool = False, crlf: bool = False) -> None:
    text = json.dumps(boot, ensure_ascii=False, indent=2) + "\n"
    if crlf:
        text = text.replace("\n", "\r\n")
    data = text.encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    (ws / ".workspace" / "bootstrap.json").write_bytes(data)


def make_ws(tmp: Path, name: str = "ws") -> Path:
    ws = tmp / name
    (ws / ".workspace" / "skills").mkdir(parents=True)
    (ws / "skills").mkdir()
    (ws / "notes").mkdir()
    copy_scripts(ws)
    write_boot(ws, default_boot())
    return ws


def env_with_seed(seed: str = "cert-suite-seed") -> dict:
    return {**os.environ, "WORKSPACE_CONTEXT_SEED": seed, "PYTHONUTF8": "1"}


def run(ws: Path, *args, env=None) -> tuple[int, dict]:
    proc = osnorm.run_text(
        [sys.executable, "-B", str(ws / "scripts" / "workspace_preflight.py"),
         "--workspace", str(ws), *args],
        cwd=str(ws), env=env or env_with_seed(), errors="replace")
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = {"raw": proc.stdout, "err": proc.stderr}
    return proc.returncode, data


def cert(ws: Path, env=None) -> tuple[int, dict]:
    return run(ws, "--check-initialized", "--json", env=env)


def git_init(ws: Path, origin: str | None = None) -> None:
    subprocess.run(["git", "init", "-q", str(ws)], check=True, capture_output=True)
    if origin:
        subprocess.run(["git", "-C", str(ws), "remote", "add", "origin", origin],
                       check=True, capture_output=True)


def bind_runtime(ws: Path, boot: dict, *, mode: str = "local-venv",
                 rel: str = ".venv-314", runtime: dict | None = None,
                 seed: str = "cert-suite-seed") -> str:
    """在本机状态里绑定运行时；返回 workspace_id。"""
    wid = boot.get("workspace_id") or str(uuid.uuid4())
    boot["workspace_id"] = wid
    write_boot(ws, boot)
    if mode in ("local-venv", "uv"):
        venv = ws / rel / "bin"
        venv.mkdir(parents=True, exist_ok=True)
        exe = venv / "python"
        if not exe.exists():
            exe.symlink_to(sys.executable)
    ident = ls.resolve_identity(env_with_seed(seed), ls.detect_platform_info())
    if ident is None:
        raise unittest.SkipTest("本机身份不可得")
    payload = runtime if runtime is not None else {"identifier": rel}
    res = ls.bind(ws, wid, ident, mode, None if mode == "mcp" else rel,
                  "3.14.10", ephemeral=False, runtime=payload)
    if res.get("status") != "BOUND":
        raise AssertionError(res)
    return wid


def snapshot(ws: Path) -> dict:
    return {str(p.relative_to(ws)): p.read_bytes()
            for p in sorted(ws.rglob("*")) if p.is_file()}


class CertBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="init-cert-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ws = make_ws(self.root)

    def _layout(self, ws: Path, env=None) -> tuple[int, dict]:
        proc = osnorm.run_text(
            [sys.executable, "-B", str(ws / "scripts" / "workspace_preflight.py"),
             "--workspace", str(ws), "--layout-only"],
            cwd=str(ws), env=env or env_with_seed(), errors="replace")
        try:
            return proc.returncode, json.loads(proc.stdout)
        except ValueError:
            return proc.returncode, {"raw": proc.stdout, "err": proc.stderr}

    def assert_error(self, data: dict, code: str) -> None:
        self.assertEqual(data.get("state"), "error", data)
        self.assertFalse(data.get("initialized"), data)
        self.assertIn(code, {e.get("code") for e in data.get("errors", [])}, data)
        self.assertEqual(data.get("next_actions"), [], data)


class ThreeStates(CertBase):
    def test_initialized_full(self):
        boot = default_boot(git={"status": "initialized"},
                            readme={"status": "generated-auto", "mode": "auto",
                                    "decided_at": "2026-12-01T00:00:00"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/derived.git")
        bind_runtime(self.ws, boot)
        osnorm.write_text(self.ws / "README.md", "# x\n", newline="lf")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertEqual(data["state"], "initialized")
        self.assertTrue(data["initialized"])
        self.assertEqual(data["exit_code"], 0)
        self.assertEqual(data["missing"], [])
        self.assertEqual(data["errors"], [])
        self.assertEqual(data["next_actions"], [])
        self.assertEqual(set(data["checks"]), set(CHECK_KEYS))
        self.assertTrue(all(data["checks"][k]["status"] == "ok" for k in CHECK_KEYS))

    def test_uninitialized_new_clone(self):
        write_boot(self.ws, default_boot(
            workspace_status="template", python={"mode": "unconfigured"},
            git={"status": "unconfigured"}, readme={"status": "undecided"}))
        git_init(self.ws, "https://example.com/template.git")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertEqual(data["state"], "uninitialized")
        self.assertFalse(data["initialized"])
        self.assertEqual(data["missing"],
                         ["workspace_status", "python_runtime", "git.decision"])
        self.assertEqual(len(data["next_actions"]), 3)
        self.assertEqual(data["checks"]["readme"]["status"], "n/a")
        self.assertIn("template_origin_detected: confirm user intent before workspace-init",
                      data["warnings"])
        self.assertTrue(all(a["ask_user"] for a in data["next_actions"]))

    def test_error_corrupt_bootstrap(self):
        osnorm.write_text(self.ws / ".workspace" / "bootstrap.json", "{", newline="lf")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_BOOTSTRAP_CORRUPT")


class FiveConjuncts(CertBase):
    def _bind_ready(self, **boot_overrides):
        boot = default_boot(**boot_overrides)
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        return boot

    def test_python_missing_is_uninitialized(self):
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertIn("python_runtime", data["missing"])
        action = next(a for a in data["next_actions"] if a["for"] == "python_runtime")
        self.assertTrue(action["ask_user"])

    def test_venv_missing_rebuild_not_ask(self):
        boot = default_boot()
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        shutil.rmtree(self.ws / ".venv-314")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertIn("python_runtime.venv", data["missing"])
        action = next(a for a in data["next_actions"]
                      if a["for"] == "python_runtime.venv")
        self.assertFalse(action["ask_user"])

    def test_readme_only_after_git_initialized(self):
        boot = default_boot(git={"status": "initialized"},
                            readme={"status": "undecided"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/derived.git")
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertEqual(data["missing"], ["readme.decision"])
        action = next(a for a in data["next_actions"] if a["for"] == "readme.decision")
        self.assertTrue(action["ask_user"])

    def test_readme_n_a_when_git_not_initialized(self):
        boot = default_boot(git={"status": "declined"},
                            readme={"status": "undecided"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertEqual(data["checks"]["readme"]["status"], "n/a")

    def test_workspace_status_template_missing(self):
        boot = default_boot(workspace_status="template")
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertIn("workspace_status", data["missing"])


class FailClosed13(CertBase):
    def test_c1_bootstrap_missing(self):
        (self.ws / ".workspace" / "bootstrap.json").unlink()
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_BOOTSTRAP_MISSING")

    def test_c1_bootstrap_symlink(self):
        boot = self.ws / ".workspace" / "bootstrap.json"
        outside = self.root / "outside.json"
        osnorm.write_text(outside, osnorm.read_text(boot), newline="lf")
        boot.unlink()
        try:
            boot.symlink_to(outside)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"本机不支持符号链接：{exc}")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_BOOTSTRAP_IO")

    def test_c2_bootstrap_utf8_error(self):
        (self.ws / ".workspace" / "bootstrap.json").write_bytes(b"\xff\xfe\x00")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_BOOTSTRAP_CORRUPT")

    def test_c2_bootstrap_top_level_not_object(self):
        osnorm.write_text(self.ws / ".workspace" / "bootstrap.json", "[]", newline="lf")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_BOOTSTRAP_CORRUPT")

    def test_c3_schema_bool_true(self):
        boot = default_boot()
        boot["schema_version"] = True
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_BOOTSTRAP_SCHEMA")

    def test_c3_schema_missing(self):
        boot = default_boot()
        boot.pop("schema_version")
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_BOOTSTRAP_SCHEMA")

    def test_c4_workspace_status_invalid(self):
        boot = default_boot(workspace_status="weird")
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_WORKSPACE_STATUS_INVALID")

    def test_c5_workspace_id_fullmatch_positive_and_newline(self):
        boot = default_boot(
            workspace_id="11111111-2222-3333-4444-555555555555",
            python={"mode": "local-venv", "version": "3.14.8",
                    "runtime": {"identifier": ".venv-314"}},
            git={"status": "declined"})
        write_boot(self.ws, boot)
        (self.ws / ".venv-314" / "bin").mkdir(parents=True)
        (self.ws / ".venv-314" / "bin" / "python").symlink_to(sys.executable)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        boot["workspace_id"] = "11111111-2222-3333-4444-555555555555\n"
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_WORKSPACE_ID_INVALID")

    def test_c2_local_v1_file_is_invalid_root(self):
        (self.ws / ".workspace" / ".local").mkdir(parents=True)
        (self.ws / ".workspace" / ".local" / "v1").write_bytes(b"not a dir")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_LOCAL_STATE_ROOT_INVALID")
        self.assertEqual(data["next_actions"], [])

    def _bound_with_old_python(self) -> Path:
        boot = default_boot(
            python={"mode": "local-venv", "version": "3.14.8",
                    "runtime": {"identifier": ".venv-314"}},
            git={"status": "declined"})
        write_boot(self.ws, boot)
        (self.ws / ".venv-314" / "bin").mkdir(parents=True)
        (self.ws / ".venv-314" / "bin" / "python").symlink_to(sys.executable)
        bind_runtime(self.ws, boot, mode="local-venv", rel=".venv-314")
        return self.ws

    def _assert_carrier_error_all_entries(self, ws: Path) -> None:
        rc, data = cert(ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_LOCAL_STATE_ROOT_INVALID")
        rc, layout = self._layout(ws)
        self.assertEqual(rc, 1, layout)
        self.assertEqual(layout.get("error"), "E_LOCAL_STATE_ROOT_INVALID")
        _, pre = run(ws, "--json")
        row = next(i for i in pre["items"] if i["id"] == "python")
        self.assertEqual(row["status"], "mismatch", row)
        self.assertIn("不得回退", row["action"])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0,
                     "root 不受 chmod 限制")
    @unittest.skipIf(os.name == "nt", "POSIX shell stub / chmod semantics")
    def test_n1_permission_denied_local_and_v1_all_entries(self):
        for target, mode in ((".local", 0o000), (".local", 0o100),
                             (".local/v1", 0o000)):
            ws = make_ws(self.root, "perm-" + target.replace("/", "-") + str(mode))
            boot = default_boot(
                python={"mode": "local-venv", "version": "3.14.8",
                        "runtime": {"identifier": ".venv-314"}},
                git={"status": "declined"})
            write_boot(ws, boot)
            (ws / ".venv-314" / "bin").mkdir(parents=True)
            (ws / ".venv-314" / "bin" / "python").symlink_to(sys.executable)
            bind_runtime(ws, boot)
            path = ws / ".workspace" / target
            path.chmod(mode)
            self.addCleanup(lambda p=path: p.chmod(0o755) if p.exists() else None)
            self._assert_carrier_error_all_entries(ws)

    def test_n1_identity_unavailable_propagates_to_layout_and_preflight(self):
        ws = self._bound_with_old_python()
        env = env_with_seed("")
        rc, data = cert(ws, env=env)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_IDENTITY_UNAVAILABLE")
        rc, layout = self._layout(ws, env=env)
        self.assertEqual(rc, 1, layout)
        self.assertEqual(layout.get("error"), "E_IDENTITY_UNAVAILABLE")
        _, pre = run(ws, "--json", env=env)
        row = next(i for i in pre["items"] if i["id"] == "python")
        self.assertEqual(row["status"], "mismatch", row)
        self.assertEqual(row["recorded"].get("error_code"), "E_IDENTITY_UNAVAILABLE")

    def test_initialized_does_not_short_circuit_gate(self):
        ws = self._bound_with_old_python()
        rc, data = cert(ws)
        self.assertEqual(rc, 0, data)
        self.assertTrue(data["initialized"])
        proc = osnorm.run_text(
            [sys.executable, "-B", str(ws / "scripts" / "gate_status.py"),
             "--require", "dsh", "--record"],
            cwd=str(ws), env=env_with_seed(), errors="replace")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertFalse(list((ws / ".workspace").rglob("gate.json")))

    def test_n1_true_unbound_still_configures(self):
        boot = default_boot(
            python={"mode": "local-venv", "version": "3.14.8",
                    "runtime": {"identifier": ".venv-314"}},
            git={"status": "declined"})
        write_boot(self.ws, boot)
        (self.ws / ".venv-314" / "bin").mkdir(parents=True)
        (self.ws / ".venv-314" / "bin" / "python").symlink_to(sys.executable)
        bind_runtime(self.ws, boot, seed="other-machine")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertEqual(data["missing"], ["python_runtime"])
        rc, layout = self._layout(self.ws)
        self.assertEqual(rc, 3, layout)
        self.assertEqual(layout.get("mode"), "unconfigured")
        _, pre = run(self.ws, "--json")
        row = next(i for i in pre["items"] if i["id"] == "python")
        self.assertEqual(row["status"], "mismatch", row)
        self.assertIn("询问", row["action"])

    def test_c2_empty_v1_dir_and_archive_remain_compatible(self):
        boot = default_boot(
            python={"mode": "local-venv", "version": "3.14.8",
                    "runtime": {"identifier": ".venv-314"}},
            git={"status": "declined"})
        write_boot(self.ws, boot)
        (self.ws / ".venv-314" / "bin").mkdir(parents=True)
        (self.ws / ".venv-314" / "bin" / "python").symlink_to(sys.executable)
        (self.ws / ".workspace" / ".local" / "v1").mkdir(parents=True)
        (self.ws / ".workspace" / ".local" / "migrations").mkdir(parents=True)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertIn("python:bootstrap-legacy", data["grandfathered"])

    def test_c3_mcp_metadata_must_be_nonempty_strings_bound(self):
        boot = default_boot(git={"status": "declined"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot, mode="mcp",
                     runtime={"mcp_server": "s", "mcp_tool": "t"})
        rt = next((self.ws / ".workspace" / ".local").rglob("runtime.json"))
        data = json.loads(osnorm.read_text(rt))
        data["runtime"]["mcp_server"] = True
        data["runtime"]["mcp_tool"] = [1]
        osnorm.write_text(rt, json.dumps(data), newline="lf")
        rc, result = cert(self.ws)
        self.assertEqual(rc, 1, result)
        self.assert_error(result, "E_MCP_METADATA_MISSING")

    def test_c3_mcp_metadata_must_be_nonempty_strings_legacy(self):
        write_boot(self.ws, default_boot(
            python={"mode": "mcp",
                    "runtime": {"mcp_server": True, "mcp_tool": [1]}}))
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_MCP_METADATA_MISSING")

    def test_c5_workspace_id_invalid(self):
        boot = default_boot(workspace_id="not-a-uuid")
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_WORKSPACE_ID_INVALID")

    def test_c5_identity_unavailable(self):
        rc, data = cert(self.ws, env=env_with_seed(""))
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_IDENTITY_UNAVAILABLE")

    def test_c6_local_corrupt(self):
        boot = default_boot()
        wid = bind_runtime(self.ws, boot)
        ident = ls.resolve_identity(env_with_seed(), ls.detect_platform_info())
        cid = ls.context_id(wid, ident)
        osnorm.write_text(
            self.ws / ".workspace" / ".local" / "v1" / cid / "runtime.json",
            "{bad", newline="lf")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_LOCAL_RUNTIME_CORRUPT")

    def test_c6_root_mismatch_no_fallback(self):
        boot = default_boot(python={"mode": "local-venv",
                                    "runtime": {"identifier": ".venv-314"}})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        moved = self.root / "moved"
        shutil.move(str(self.ws), str(moved))
        self.ws = moved
        # 旧 bootstrap.python 存在也不得回退洗白
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_LOCAL_RUNTIME_CORRUPT")

    def test_c7_venv_path_traversal(self):
        boot = default_boot(python={"mode": "local-venv",
                                    "runtime": {"identifier": "../evil"}})
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_RUNTIME_IDENTIFIER_INVALID")

    def test_c8_venv_broken_rc(self):
        boot = default_boot(python={"mode": "local-venv",
                                    "runtime": {"identifier": ".venv-314"}})
        write_boot(self.ws, boot)
        (self.ws / ".venv-314" / "bin").mkdir(parents=True)
        stub = self.ws / ".venv-314" / "bin" / "python"
        osnorm.write_text(stub, "#!/bin/sh\nexit 1\n", newline="lf")
        stub.chmod(0o755)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_VENV_BROKEN")

    @unittest.skipIf(os.name == "nt", "POSIX shell stub / chmod semantics")
    def test_c8_python_too_old(self):
        boot = default_boot(python={"mode": "local-venv",
                                    "runtime": {"identifier": ".venv-314"}})
        write_boot(self.ws, boot)
        (self.ws / ".venv-314" / "bin").mkdir(parents=True)
        stub = self.ws / ".venv-314" / "bin" / "python"
        osnorm.write_text(stub, "#!/bin/sh\necho 3.9.1\\|0\n", newline="lf")
        stub.chmod(0o755)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_PYTHON_TOO_OLD")

    def test_c9_mcp_with_venv(self):
        boot = default_boot()
        bind_runtime(self.ws, boot, mode="mcp",
                     runtime={"mcp_server": "s", "mcp_tool": "t"})
        (self.ws / ".venv-314").mkdir()
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_MCP_VENV_CONFLICT")

    def test_c9_mcp_missing_metadata(self):
        boot = default_boot()
        bind_runtime(self.ws, boot, mode="mcp", runtime={})
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_MCP_METADATA_MISSING")

    def test_c10_git_status_invalid(self):
        boot = default_boot(git={"status": "maybe"})
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_GIT_STATUS_INVALID")

    def test_c11_git_initialized_without_dotgit(self):
        boot = default_boot(git={"status": "initialized"})
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_GIT_MISSING_DOTGIT")

    def test_c11_git_template_residue(self):
        boot = default_boot(git={"status": "initialized"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/template.git")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_GIT_TEMPLATE_RESIDUE")

    def test_c12_declined_retains_dotgit(self):
        boot = default_boot(git={"status": "declined"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/derived.git")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_GIT_DECLINED_DOTGIT_PRESENT")

    def test_c12_test_copy_remote_url_rejected(self):
        boot = default_boot(git={"status": "declined",
                                 "decision_source": "test-copy:sandbox_provision"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/derived.git")
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_GIT_DECLINED_DOTGIT_PRESENT")

    def test_c13_readme_bad_status(self):
        boot = default_boot(readme={"status": "whatever"})
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_README_STATUS_INVALID")

    def test_c13_readme_missing_decided_at(self):
        boot = default_boot(git={"status": "declined"},
                            readme={"status": "generated-auto", "mode": "auto"})
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_README_MISSING_DECIDED_AT")

    def test_c13_readme_falsey_status_is_invalid(self):
        for bad in (False, True, 0, [], {}, ""):
            for git_status in ("declined", "initialized"):
                ws = make_ws(self.root, f"readme-{git_status}-{type(bad).__name__}-"
                                        f"{len(str(bad))}")
                boot = default_boot(git={"status": git_status},
                                    readme={"status": bad})
                write_boot(ws, boot)
                if git_status == "initialized":
                    git_init(ws, "https://example.com/derived.git")
                rc, data = cert(ws)
                self.assertEqual(rc, 1, data)
                self.assert_error(data, "E_README_STATUS_INVALID")

    def test_c10_git_falsey_status_is_invalid(self):
        for bad in (False, True, 0, [], {}, ""):
            ws = make_ws(self.root, f"git-{type(bad).__name__}-{len(str(bad))}")
            write_boot(ws, default_boot(git={"status": bad}))
            rc, data = cert(ws)
            self.assertEqual(rc, 1, data)
            self.assert_error(data, "E_GIT_STATUS_INVALID")

    def test_c13_readme_mode_mismatch(self):
        boot = default_boot(git={"status": "declined"},
                            readme={"status": "generated-auto", "mode": "provided",
                                    "decided_at": "2026-12-01T00:00:00"})
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_README_MODE_MISMATCH")


class MigrationMatrix(CertBase):
    def test_s1_template_clone(self):
        write_boot(self.ws, default_boot(
            workspace_status="template", python={"mode": "unconfigured"},
            git={"status": "unconfigured"}))
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertEqual(data["state"], "uninitialized")

    def test_s2_only_git_undecided(self):
        boot = default_boot(git={"status": "unconfigured"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertEqual(data["missing"], ["git.decision"])

    def test_s3_standard_instance(self):
        boot = default_boot(git={"status": "initialized"},
                            readme={"status": "declined", "mode": "declined",
                                    "decided_at": "2026-12-01T00:00:00"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/derived.git")
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)

    def test_s4_pure_file_workspace(self):
        boot = default_boot(git={"status": "declined"},
                            readme={"status": "undecided"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertEqual(data["grandfathered"], [])

    def test_s5_test_copy_retained(self):
        origin = self.root / "template-src"
        origin.mkdir()
        subprocess.run(["git", "init", "-q", str(origin)], check=True,
                       capture_output=True)
        boot = default_boot(git={"status": "declined",
                                 "decision_source": "test-copy:sandbox_provision"})
        write_boot(self.ws, boot)
        git_init(self.ws, str(origin))
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertIn("test_copy_git_retained", data["warnings"])

    def test_s6_readme_missing_after_old_repo(self):
        boot = default_boot(git={"status": "initialized"},
                            readme={"status": "undecided"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/derived.git")
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertEqual(data["missing"], ["readme.decision"])

    def test_s7_legacy_bootstrap_grandfather(self):
        boot = default_boot(
            python={"mode": "local-venv", "version": "3.14.8",
                    "runtime": {"identifier": ".venv-314"}},
            git={"status": "initialized"},
            readme={"status": "generated-auto", "mode": "auto",
                    "decided_at": "2026-12-01T00:00:00"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/derived.git")
        (self.ws / ".venv-314" / "bin").mkdir(parents=True)
        (self.ws / ".venv-314" / "bin" / "python").symlink_to(sys.executable)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertIn("python:bootstrap-legacy", data["grandfathered"])
        self.assertIn("legacy_bootstrap_python_should_migrate", data["warnings"])

    def test_s8_legacy_mcp_local_binding(self):
        boot = default_boot(
            python={"mode": "mcp",
                    "runtime": {"mcp_server": "s", "mcp_tool": "t"}})
        write_boot(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertIn("python_runtime.local_binding", data["missing"])
        action = next(a for a in data["next_actions"]
                      if a["for"] == "python_runtime.local_binding")
        self.assertEqual(action["id"], "runtime_migration_pending")
        self.assertFalse(action["ask_user"])
        self.assertEqual(action["command"], "")
        self.assertTrue(action["status_only"])

    def test_s9_bound_mcp(self):
        boot = default_boot(git={"status": "declined"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot, mode="mcp",
                     runtime={"mcp_server": "s", "mcp_tool": "t"})
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertIn("mcp_tool_requires_session_check", data["warnings"])

    def test_s10_cross_machine_unbound(self):
        boot = default_boot(python={"mode": "local-venv",
                                    "runtime": {"identifier": ".venv-314"}})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot, seed="other-machine")
        boot.pop("python", None)
        write_boot(self.ws, boot)
        # 本机换种子后看不到他机 context 目录：只能按本机身份重新绑定
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertIn("python_runtime", data["missing"])

    def test_s10_cross_machine_with_legacy_python_is_not_initialized(self):
        boot = default_boot(
            python={"mode": "local-venv", "version": "3.14.8",
                    "runtime": {"identifier": ".venv-314"}},
            git={"status": "declined"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot, seed="other-machine")
        # bind_runtime 保留了旧 python 节；本机 seed 看不到他机 context
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertEqual(data["missing"], ["python_runtime"])
        action = next(a for a in data["next_actions"] if a["for"] == "python_runtime")
        self.assertTrue(action["ask_user"])
        self.assertEqual(data["grandfathered"], [])

    def test_s11_corrupt_runtime(self):
        boot = default_boot()
        wid = bind_runtime(self.ws, boot)
        ident = ls.resolve_identity(env_with_seed(), ls.detect_platform_info())
        cid = ls.context_id(wid, ident)
        rt = self.ws / ".workspace" / ".local" / "v1" / cid / "runtime.json"
        osnorm.write_text(rt, "{bad", newline="lf")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_LOCAL_RUNTIME_CORRUPT")


class Entries(CertBase):
    def test_record_git_initialized(self):
        boot = default_boot(git={"status": "declined"},
                            readme={"status": "declined", "mode": "declined",
                                    "decided_at": "2026-12-01T00:00:00"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/derived.git")
        bind_runtime(self.ws, boot)
        rc, data = run(self.ws, "--record-git", "initialized")
        self.assertEqual(rc, 0, data)
        saved = json.loads(osnorm.read_text(
            self.ws / ".workspace" / "bootstrap.json"))
        self.assertEqual(saved["git"]["status"], "initialized")
        self.assertEqual(saved["git"]["remote"], "https://example.com/derived.git")
        self.assertTrue(saved["git"]["initialized_at"])
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)

    def test_record_git_refuses_template_origin(self):
        boot = default_boot(git={"status": "declined"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/template.git")
        rc, data = run(self.ws, "--record-git", "initialized")
        self.assertEqual(rc, 1, data)
        self.assertEqual(data.get("error"), "E_GIT_TEMPLATE_RESIDUE")

    def test_record_git_empty_or_unknown_is_usage_error(self):
        before = (self.ws / ".workspace" / "bootstrap.json").read_bytes()
        for value in ("", "bogus"):
            rc, data = run(self.ws, "--record-git", value)
            self.assertEqual(rc, 2, (value, data))
            self.assertEqual(data.get("error"), "E_USAGE")
            self.assertEqual((self.ws / ".workspace" / "bootstrap.json").read_bytes(),
                             before)
        rc, data = run(self.ws, "--record-git", "")
        self.assertEqual(rc, 2, data)

    def test_record_git_declined_requires_no_dotgit(self):
        boot = default_boot(git={"status": "unconfigured"})
        write_boot(self.ws, boot)
        git_init(self.ws, "https://example.com/derived.git")
        rc, data = run(self.ws, "--record-git", "declined")
        self.assertEqual(rc, 1, data)
        self.assertEqual(data.get("error"), "E_GIT_DECLINED_DOTGIT_PRESENT")

    def test_require_initialized_alias(self):
        rc, data = run(self.ws, "--require-initialized", "--json")
        self.assertEqual(rc, 1, data)
        boot = default_boot(git={"status": "declined"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        rc, data = run(self.ws, "--require-initialized", "--json")
        self.assertEqual(rc, 0, data)
        self.assertTrue(data["initialized"])

    def test_usage_error_when_modes_mixed(self):
        proc = osnorm.run_text(
            [sys.executable, "-B", str(self.ws / "scripts" / "workspace_preflight.py"),
             "--workspace", str(self.ws), "--check-initialized", "--layout-only"],
            cwd=str(self.ws), env=env_with_seed(), errors="replace")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_certification_does_not_write(self):
        boot = default_boot()
        write_boot(self.ws, boot)
        before = snapshot(self.ws)
        cert(self.ws)
        after = snapshot(self.ws)
        self.assertEqual(before, after)


class Portability(CertBase):
    def test_bom_and_crlf(self):
        boot = default_boot(git={"status": "declined"})
        write_boot(self.ws, boot, bom=True, crlf=True)
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)

    def test_non_ascii_and_space_path(self):
        ws = make_ws(self.root, "工作 区 with spaces")
        boot = default_boot(git={"status": "declined"})
        write_boot(ws, boot)
        bind_runtime(ws, boot)
        rc, data = cert(ws)
        self.assertEqual(rc, 0, data)

    def test_read_only_bootstrap_cert_and_write_failure(self):
        boot = default_boot(git={"status": "unconfigured"})
        write_boot(self.ws, boot)
        p = self.ws / ".workspace" / "bootstrap.json"
        before = p.read_bytes()
        p.chmod(0o444)
        self.addCleanup(lambda: p.chmod(0o644))
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        self.assertEqual(p.read_bytes(), before)
        rc, data = run(self.ws, "--record-git", "declined")
        self.assertEqual(rc, 1, data)
        self.assertEqual(data.get("error"), "E_BOOTSTRAP_IO")
        self.assertEqual(p.read_bytes(), before)


class EndToEnd(CertBase):
    def test_new_workspace_init_flow(self):
        write_boot(self.ws, default_boot(
            workspace_status="template", python={"mode": "unconfigured"},
            git={"status": "unconfigured"},
            readme={"status": "undecided"}))
        git_init(self.ws, "https://example.com/template.git")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 3, data)
        # §0.3：抹除模板 .git 后记录 declined
        shutil.rmtree(self.ws / ".git")
        rc, data = run(self.ws, "--record-git", "declined")
        self.assertEqual(rc, 0, data)
        # §0.1：按原模式绑定本机运行时（非 git 激活修复）
        proc = osnorm.run_text(
            [sys.executable, "-B", str(self.ws / "scripts" / "pyenv_init.py"),
             "--workspace", str(self.ws), "--mode", "venv", "--apply", "--json"],
            cwd=str(self.ws), env=env_with_seed(), errors="replace")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertEqual(data["state"], "initialized")
        self.assertIn("workspace_status", {k for k in CHECK_KEYS})

    def test_gate_status_still_independent_on_initialized(self):
        boot = default_boot(git={"status": "declined"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        proc = osnorm.run_text(
            [sys.executable, "-B", str(self.ws / "scripts" / "gate_status.py"),
             "--workspace", str(self.ws), "--require", "dsh",
             "--ttl-minutes", "30", "--json"],
            cwd=str(self.ws), env=env_with_seed(), errors="replace")
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        probe = json.loads(proc.stdout)
        self.assertIn("dsh", probe.get("missing", []))


class DocsStageBoundary(unittest.TestCase):
    def _slice(self, path: Path, start: str, end: str) -> str:
        text = osnorm.read_text(path)
        begin = text.index(start)
        finish = text.index(end, begin)
        return text[begin:finish]

    def test_r2_docs_state_mechanical_facts_not_r3_obligations(self):
        targets = {
            "UPGRADE §5.1": self._slice(SRC / "UPGRADE.md",
                                        "### 5.1", "### 5.2"),
            "docs/tools §5.1": self._slice(SRC / "docs" / "tools.md",
                                            "## 5.1", "## 5.5"),
            "docs/dsh §2.1": self._slice(SRC / "docs" / "dsh.md",
                                          "### 2.1", "## 3."),
            "docs/next-actions": osnorm.read_text(SRC / "docs" / "next-actions.md"),
        }
        for name, text in targets.items():
            self.assertIsNone(re.search(r"必须|不得|应当|禁止", text), name)
        self.assertIn("R3", targets["UPGRADE §5.1"])
        self.assertIn("R3", targets["docs/next-actions"])
        self.assertIn("现行模板政策头", targets["UPGRADE §5.1"])
        self.assertIn("普通可执行动作", targets["docs/next-actions"])
        r3 = self._slice(SRC / "UPGRADE.md", "### 5.2", "## 常见失败")
        self.assertIn("R3（D7.2）", r3)
        self.assertIn("runtime_migration_pending", r3)
        self.assertIsNotNone(re.search(r"必须|不得", r3))


class InitCoach(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(SRC / ".workspace" / "hooks"))
        import init_coach
        import gate_core
        self.coach = init_coach
        self.gate_core = gate_core
        self._old_seed = os.environ.get("WORKSPACE_CONTEXT_SEED")
        os.environ["WORKSPACE_CONTEXT_SEED"] = "cert-suite-seed"
        os.environ["WORKSPACE_INIT_COACH"] = "1"
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        if self._old_seed is None:
            os.environ.pop("WORKSPACE_CONTEXT_SEED", None)
        else:
            os.environ["WORKSPACE_CONTEXT_SEED"] = self._old_seed
        os.environ.pop("WORKSPACE_INIT_COACH", None)

    def _ws(self, state: str) -> Path:
        tmp = tempfile.TemporaryDirectory(prefix="coach-")
        self.addCleanup(tmp.cleanup)
        ws = make_ws(Path(tmp.name))
        if state == "error":
            osnorm.write_text(ws / ".workspace" / "bootstrap.json", "{", newline="lf")
        elif state == "initialized":
            boot = default_boot(git={"status": "declined"})
            write_boot(ws, boot)
            bind_runtime(ws, boot)
        return ws

    def _scoped_state(self, ws: Path) -> Path:
        scope = self.gate_core.machine_scope(str(ws))
        return ws / ".workspace" / ".hook-state" / scope / "init-coach.json"

    def test_flag_off_is_noop(self):
        ws = self._ws("uninitialized")
        os.environ.pop("WORKSPACE_INIT_COACH", None)
        self.assertIsNone(self.coach.context_for(ws, "sess-off"))
        self.assertFalse(self._scoped_state(ws).exists())

    def test_initialized_is_silent(self):
        """用户裁决 B：initialized 零上下文注入，也不写状态文件。"""
        ws = self._ws("initialized")
        self.assertIsNone(self.coach.context_for(ws, "sess-init"))
        self.assertIsNone(self.coach.context_for(ws, "sess-init"))
        self.assertFalse(self._scoped_state(ws).exists())

    def test_once_per_state_and_error_says_stop(self):
        ws = self._ws("error")
        text = self.coach.context_for(ws, "sess-error")
        self.assertIn("state=error", text)
        self.assertIn("stop", text.lower())
        self.assertIsNone(self.coach.context_for(ws, "sess-error"))

    def test_state_file_is_scoped(self):
        ws = self._ws("uninitialized")
        text = self.coach.context_for(ws, "sess-scope")
        self.assertIn("state=uninitialized", text)
        path = self._scoped_state(ws)
        self.assertTrue(path.is_file(), path)
        self.assertFalse((ws / ".workspace" / ".hook-state" / "init-coach.json").exists())
        raw = json.loads(osnorm.read_text(path))
        self.assertEqual(raw.get("sess-scope"), ["uninitialized"])

    def test_round_trip_states_not_redelivered(self):
        ws = self._ws("uninitialized")
        self.assertIn("state=uninitialized", self.coach.context_for(ws, "sess-rt"))
        osnorm.write_text(ws / ".workspace" / "bootstrap.json", "{", newline="lf")
        self.assertIn("state=error", self.coach.context_for(ws, "sess-rt"))
        write_boot(ws, default_boot())
        self.assertIsNone(self.coach.context_for(ws, "sess-rt"))
        raw = json.loads(osnorm.read_text(self._scoped_state(ws)))
        self.assertEqual(raw.get("sess-rt"), ["error", "uninitialized"])

    def _s8_ws(self, *, template: bool = False) -> Path:
        tmp = tempfile.TemporaryDirectory(prefix="coach-s8-")
        self.addCleanup(tmp.cleanup)
        ws = make_ws(Path(tmp.name))
        boot = default_boot(
            python={"mode": "mcp",
                    "runtime": {"mcp_server": "s", "mcp_tool": "t"}},
            git={"status": "declined"})
        if template:
            boot["workspace_status"] = "template"
            boot["git"] = {"status": "unconfigured"}
        write_boot(ws, boot)
        if template:
            git_init(ws, "https://example.com/template.git")
        return ws

    def test_s8_status_only_coach_text(self):
        ws = self._s8_ws()
        before = (ws / ".workspace" / "bootstrap.json").read_bytes()
        text = self.coach.context_for(ws, "sess-s8")
        self.assertIn("status_only=python_runtime.local_binding", text)
        self.assertIn("R4", text)
        self.assertIn("no executable command", text)
        self.assertNotIn("use workspace-init skill", text)
        self.assertEqual((ws / ".workspace" / "bootstrap.json").read_bytes(), before)
        self.assertFalse(list((ws / ".workspace" / ".local").rglob("runtime.json")))

    def test_s8_mixed_actions_keep_normal_route_and_mark_status_only(self):
        ws = self._s8_ws()
        boot = default_boot(
            python={"mode": "mcp",
                    "runtime": {"mcp_server": "s", "mcp_tool": "t"}},
            git={"status": "unconfigured"})
        write_boot(ws, boot)
        text = self.coach.context_for(ws, "sess-mixed")
        self.assertIn("status_only=python_runtime.local_binding", text)
        self.assertIn("use workspace-init skill for normal missing items", text)
        self.assertIn("R4", text)

    def test_s8_template_origin_does_not_flip_status_only_ask_user(self):
        ws = self._s8_ws(template=True)
        rc, data = cert(ws)
        self.assertEqual(rc, 3, data)
        status = next(a for a in data["next_actions"]
                      if a["id"] == "runtime_migration_pending")
        self.assertFalse(status["ask_user"])
        self.assertTrue(status["status_only"])
        for action in data["next_actions"]:
            if action["id"] != "runtime_migration_pending":
                self.assertTrue(action["ask_user"], action)

    def test_hook_and_hermes_s8_text_do_not_write_or_bind(self):
        ws = self._s8_ws()
        shutil.copytree(SRC / ".workspace" / "hooks", ws / ".workspace" / "hooks")
        shutil.copy2(SRC / "AGENT_RULES.md", ws / "AGENT_RULES.md")
        before = (ws / ".workspace" / "bootstrap.json").read_bytes()
        env = {**env_with_seed(), "WORKSPACE_INIT_COACH": "1", "GATE_CLIENT": "codex"}
        payload = {"client": "codex", "cwd": str(ws), "session_id": "sess-hook-s8",
                   "hook_event_name": "SessionStart"}
        proc = osnorm.run_text(
            [sys.executable, str(ws / ".workspace" / "hooks" / "hook.py"),
             "session_start"],
            cwd=str(ws), env=env, input=json.dumps(payload), errors="replace")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip() or "{}")
        ctx = out.get("hookSpecificOutput", {}).get("additionalContext", "")
        self.assertIn("R4", ctx)
        self.assertNotIn("use workspace-init skill", ctx)
        self.assertEqual((ws / ".workspace" / "bootstrap.json").read_bytes(), before)
        self.assertFalse(list((ws / ".workspace" / ".local").rglob("runtime.json")))

        dsh_payload = {"client": "dsh", "cwd": str(ws),
                       "session_id": "sess-dsh-s8", "hook_event_name": "PostToolUse"}
        proc2 = osnorm.run_text(
            [sys.executable, str(ws / ".workspace" / "hooks" / "hook.py"),
             "init_coach"],
            cwd=str(ws), env=env, input=json.dumps(dsh_payload), errors="replace")
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        out2 = json.loads(proc2.stdout.strip() or "{}")
        ctx2 = out2.get("hookSpecificOutput", {}).get("additionalContext", "")
        self.assertIn("R4", ctx2)
        self.assertNotIn("use workspace-init skill", ctx2)
        self.assertEqual((ws / ".workspace" / "bootstrap.json").read_bytes(), before)

    def test_ledger_evicts_by_recency_not_id_order(self):
        ws = self._ws("uninitialized")
        path = self._scoped_state(ws)
        path.parent.mkdir(parents=True, exist_ok=True)
        old = {f"s{i:03d}": ["uninitialized"] for i in range(200)}
        osnorm.write_text(path, json.dumps(old), newline="lf")
        self.assertIn("state=uninitialized", self.coach.context_for(ws, "a-recent"))
        self.assertIsNone(self.coach.context_for(ws, "a-recent"))
        self.assertIn("state=uninitialized", self.coach.context_for(ws, "zz-next"))
        self.assertIsNone(self.coach.context_for(ws, "a-recent"))
        raw = json.loads(osnorm.read_text(path))
        self.assertIn("a-recent", raw)
        self.assertIn("zz-next", raw)

    def test_ledger_uses_monotonic_seq_with_equal_seen(self):
        ws = self._ws("uninitialized")
        path = self._scoped_state(ws)
        path.parent.mkdir(parents=True, exist_ok=True)
        old = {f"zz-old-{i:03d}": ["uninitialized"] for i in range(200)}
        old["_seen"] = {sid: 9999999999.0 for sid in old}
        osnorm.write_text(path, json.dumps(old), newline="lf")
        self.assertIn("state=uninitialized", self.coach.context_for(ws, "a-recent"))
        self.assertIn("state=uninitialized", self.coach.context_for(ws, "zz-next"))
        self.assertIsNone(self.coach.context_for(ws, "a-recent"))
        raw = json.loads(osnorm.read_text(path))
        self.assertIn("a-recent", raw)
        self.assertIn("zz-next", raw)
        self.assertIn("_seq", raw)
        self.assertNotIn("_seen", raw)

    def test_legacy_root_state_is_migrated(self):
        ws = self._ws("uninitialized")
        legacy = ws / ".workspace" / ".hook-state" / "init-coach.json"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        osnorm.write_text(legacy, json.dumps({"sess-old": "uninitialized"}),
                          newline="lf")
        self.assertIsNone(self.coach.context_for(ws, "sess-old"))
        scoped = self._scoped_state(ws)
        self.assertTrue(scoped.is_file())
        raw = json.loads(osnorm.read_text(scoped))
        self.assertEqual(raw.get("sess-old"), ["uninitialized"])
        self.assertFalse(legacy.exists())


class ContractMetadata(unittest.TestCase):
    def test_contract_key_coverage(self):
        meta = json.loads(osnorm.read_text(SRC / ".workspace" / "clauses.meta.json"))
        self.assertEqual(len(meta), 136)
        covered = {item.get("certified_by") for item in meta.values()
                   if item.get("certified_by")}
        self.assertTrue(set(wp.INIT_CHECK_KEYS) - {"bootstrap"} <= covered,
                        sorted(covered))
        self.assertEqual(sum(item.get("certified_by") == "python_runtime"
                             for item in meta.values()), 10)
        for rid, item in meta.items():
            if item.get("certified_by") == "python_runtime":
                self.assertEqual(item.get("certified_by_v2"), "toolchain", rid)
            if "sunk_to" in item:
                paths = item["sunk_to"] if isinstance(item["sunk_to"], list) else [
                    item["sunk_to"]]
                for rel in paths:
                    self.assertTrue((SRC / rel).is_file(), (rid, rel))
                    self.assertTrue(rel.startswith(".workspace/skills/"), (rid, rel))


class NextActionsContract(unittest.TestCase):
    def _doc_ids(self) -> set[str]:
        text = osnorm.read_text(SRC / "docs" / "next-actions.md")
        return set(re.findall(r"^\|\s*`([a-z_]+)`\s*\|", text, re.M))

    def test_registry_matches_doc(self):
        self.assertEqual(set(wp.NEXT_ACTION_IDS), self._doc_ids())

    def test_specs_are_complete(self):
        allowed_for = {"workspace_status", "python_runtime", "python_runtime.venv",
                       "python_runtime.local_binding", "git.decision", "readme.decision", "toolchain"}
        for id_, spec in wp.NEXT_ACTIONS.items():
            required = {"for", "ask_user", "skill", "command", "reason"}
            self.assertTrue(required <= set(spec), id_)
            self.assertTrue(set(spec) <= required | {"status_only"}, id_)
            self.assertIn(spec["for"], allowed_for, id_)
            self.assertIsInstance(spec["ask_user"], bool, id_)
            if id_ != "resolve_required_tool":
                self.assertTrue(spec["skill"], id_)
            self.assertTrue(spec["reason"], id_)
            if spec.get("status_only"):
                self.assertEqual(spec["command"], "", id_)
            else:
                self.assertTrue(spec["command"], id_)

    def test_status_only_action_has_no_executable_command(self):
        spec = wp.NEXT_ACTIONS["runtime_migration_pending"]
        self.assertTrue(spec["status_only"])
        self.assertEqual(spec["command"], "")
        action = wp._action("runtime_migration_pending")
        self.assertEqual(action["command"], "")
        self.assertNotIn("--migrate-init", action["command"])
        self.assertNotIn("--apply", action["command"])

    def test_unknown_id_is_rejected(self):
        with self.assertRaises(ValueError):
            wp._action("not_a_registered_action")

    def test_all_emitted_ids_are_registered(self):
        tmp = tempfile.TemporaryDirectory(prefix="next-actions-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        emitted: set[str] = set()

        def collect(ws):
            _, data = cert(ws)
            for action in data["next_actions"]:
                emitted.add(action["id"])
                self.assertIn(action["id"], wp.NEXT_ACTION_IDS)
                if "template_origin_detected" not in data["warnings"]:
                    self.assertEqual(action, wp._action(action["id"]))

        # 新克隆：activate + configure + git
        ws = make_ws(root, "clone")
        write_boot(ws, default_boot(workspace_status="template",
                                    python={"mode": "unconfigured"},
                                    git={"status": "unconfigured"}))
        collect(ws)
        # 未配置运行时
        ws = make_ws(root, "nopy")
        write_boot(ws, default_boot())
        collect(ws)
        # 旧 MCP
        ws = make_ws(root, "mcp")
        write_boot(ws, default_boot(
            python={"mode": "mcp", "runtime": {"mcp_server": "s", "mcp_tool": "t"}}))
        collect(ws)
        # 已登记但 venv 缺失
        ws = make_ws(root, "novenv")
        boot = default_boot()
        write_boot(ws, boot)
        bind_runtime(ws, boot)
        shutil.rmtree(ws / ".venv-314")
        collect(ws)
        # 建仓后 README 未决
        ws = make_ws(root, "readme")
        boot = default_boot(git={"status": "initialized"},
                            readme={"status": "undecided"})
        write_boot(ws, boot)
        git_init(ws, "https://example.com/derived.git")
        bind_runtime(ws, boot)
        collect(ws)
        self.assertEqual(emitted, {"activate_workspace", "configure_python",
                                   "rebuild_venv", "runtime_migration_pending",
                                   "decide_git_repo", "decide_readme"})


class FailClosedEdges(CertBase):
    def _corrupt_runtime(self) -> str:
        boot = default_boot()
        wid = bind_runtime(self.ws, boot)
        ident = ls.resolve_identity(env_with_seed(), ls.detect_platform_info())
        cid = ls.context_id(wid, ident)
        rt = self.ws / ".workspace" / ".local" / "v1" / cid / "runtime.json"
        osnorm.write_text(rt, "{bad", newline="lf")
        return cid

    def test_layout_only_corrupt_runtime_rc1(self):
        self._corrupt_runtime()
        rc, data = self._layout(self.ws)
        self.assertEqual(rc, 1, data)
        self.assertEqual(data.get("error"), "E_LOCAL_RUNTIME_CORRUPT")
        self.assertEqual(data.get("local_status"), "CORRUPT")

    def test_layout_only_root_mismatch_rc1(self):
        boot = default_boot()
        bind_runtime(self.ws, boot)
        moved = self.root / "moved"
        shutil.move(str(self.ws), str(moved))
        self.ws = moved
        rc, data = self._layout(self.ws)
        self.assertEqual(rc, 1, data)
        self.assertEqual(data.get("error"), "E_LOCAL_RUNTIME_CORRUPT")

    def test_default_preflight_python_row_explains_corruption(self):
        self._corrupt_runtime()
        _, data = run(self.ws, "--json")
        row = next(i for i in data["items"] if i["id"] == "python")
        self.assertEqual(row["status"], "mismatch", row)
        self.assertIn("runtime.json", row["action"])
        self.assertIn("不得回退", row["action"])

    def test_python_section_must_be_object_or_null(self):
        write_boot(self.ws, default_boot(python="not-a-dict"))
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_PYTHON_SECTION_INVALID")

    def test_empty_venv_directory_is_broken(self):
        write_boot(self.ws, default_boot(
            python={"mode": "local-venv", "runtime": {"identifier": ".venv-314"}}))
        (self.ws / ".venv-314").mkdir()
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_VENV_BROKEN")

    def test_bound_empty_venv_is_broken(self):
        boot = default_boot()
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        (self.ws / ".venv-314" / "bin" / "python").unlink()
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_VENV_BROKEN")

    def test_git_toplevel_must_equal_workspace_root(self):
        repo = self.root / "parent-repo"
        repo.mkdir()
        other = self.root / "other-worktree"
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True,
                       capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "core.worktree",
                        str(other)], check=True, capture_output=True)
        ws = make_ws(self.root, "sub")
        osnorm.write_text(ws / ".git", f"gitdir: {repo / '.git'}\n", newline="lf")
        write_boot(ws, default_boot(git={"status": "initialized"}))
        rc, data = cert(ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_GIT_TOPLEVEL_MISMATCH")

    def test_dangling_dotgit_symlink_is_error(self):
        boot = default_boot(git={"status": "declined"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        (self.ws / ".git").symlink_to(self.root / "missing-git-target")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 1, data)
        self.assert_error(data, "E_GIT_UNREADABLE")
        self.assertEqual(data["next_actions"], [])
        rc, data = run(self.ws, "--record-git", "declined")
        self.assertEqual(rc, 1, data)
        self.assertEqual(data.get("error"), "E_GIT_UNREADABLE")

    def test_no_dotgit_declined_is_positive_control(self):
        boot = default_boot(git={"status": "declined"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)

    def test_symlinked_workspace_path_is_positive_control(self):
        boot = default_boot(git={"status": "declined"})
        write_boot(self.ws, boot)
        bind_runtime(self.ws, boot)
        link = self.root / "ws-link"
        try:
            link.symlink_to(self.ws, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"本机不支持目录符号链接：{exc}")
        rc, data = cert(link)
        self.assertEqual(rc, 0, data)

    def test_legal_git_worktree_gitfile_is_positive_control(self):
        repo = self.root / "worktree-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True,
                       capture_output=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t",
                        "-c", "user.email=t@example.invalid", "commit", "-q",
                        "--allow-empty", "-m", "base"], check=True,
                       capture_output=True)
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin",
                        "https://example.com/derived.git"], check=True,
                       capture_output=True)
        wt = self.root / "linked-wt"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q",
                        str(wt), "HEAD"], check=True, capture_output=True)
        self.addCleanup(lambda: subprocess.run(
            ["git", "-C", str(repo), "worktree", "remove", "--force", str(wt)],
            capture_output=True))
        (wt / ".workspace").mkdir(parents=True)
        copy_scripts(wt)
        boot = default_boot(
            git={"status": "initialized"},
            readme={"status": "declined", "mode": "declined",
                    "decided_at": "2026-12-01T00:00:00"})
        write_boot(wt, boot)
        bind_runtime(wt, boot)
        rc, data = cert(wt)
        self.assertEqual(rc, 0, data)
        self.assertTrue((wt / ".git").is_file())

    def test_migrations_archive_does_not_block_grandfather(self):
        boot = default_boot(
            python={"mode": "local-venv", "version": "3.14.8",
                    "runtime": {"identifier": ".venv-314"}},
            git={"status": "declined"})
        write_boot(self.ws, boot)
        (self.ws / ".venv-314" / "bin").mkdir(parents=True)
        (self.ws / ".venv-314" / "bin" / "python").symlink_to(sys.executable)
        archive = (self.ws / ".workspace" / ".local" / "migrations"
                   / "20261210T000000Z")
        archive.mkdir(parents=True)
        osnorm.write_text(archive / "manifest.json", "{}", newline="lf")
        rc, data = cert(self.ws)
        self.assertEqual(rc, 0, data)
        self.assertIn("python:bootstrap-legacy", data["grandfathered"])




if __name__ == "__main__":
    unittest.main(verbosity=2)
