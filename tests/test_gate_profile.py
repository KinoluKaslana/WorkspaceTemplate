#!/usr/bin/env python3
"""R6b: local gate profiles (`extends` built-in) + Codex 0.177 exec/exec_command + gate-profile helper.

Coverage:
- local profile loading/extends/override/input.command/select_transport; all
  malformed/missing/local-extends/invalid cases fail closed;
- Codex exec fixture (top-level content-block array -> serialized_envelope via
  the same normalize_response) and exec_command (structured dict);
- no local profile -> no read evidence + write deny; after helper generates
  `.workspace/gate.clients/codex.json` -> full read ledger + write allow;
- helper diagnose/generate/validate/offline: redaction, atomic/idempotent,
  replace-tool guard, invalid fixture no-write, no core/TEMPLATE_FILES diff;
- Track 1 Bash + CC/dsh/Hermes regressions stay green (other suites).

Run: ``python3 -m unittest tests.test_gate_profile -q``
"""
import json
import os

os.environ.setdefault("PYTHONUTF8", "1")
import hashlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / ".workspace" / "hooks"
SCRIPTS = ROOT / "scripts"
PY = sys.executable

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(SCRIPTS))
import clients  # noqa: E402
import gate_core as core  # noqa: E402
import osnorm  # noqa: E402
import verify_rules  # noqa: E402

FIXTURE_EXEC = ROOT / "tests" / "fixtures" / "codex-0177-exec.json"
FIXTURE_CMD = ROOT / "tests" / "fixtures" / "codex-0177-exec-command.json"
GATE_BODY = "# 通用 Workspace Agent 规则\n\n测试夹具\n"
HELPER = ROOT / "scripts" / "gate_profile.py"


def _load_fixture(path: Path) -> dict:
    return json.loads(path.read_bytes().decode("utf-8"))


EXEC_RULE = {
    "transport": ["serialized_envelope"],
    "input": {"command": ["cmd"]},
    "response": {
        "body": ["output"],
        "success": ["exit_code"],
        "unwrap": None,
        "serialized": {"envelope": {"required": ["exit_code", "output"]}},
    },
}
CMD_RULE = {
    "transport": ["structured"],
    "input": {"command": ["cmd"]},
    "response": {"body": ["output"], "success": ["exit_code"], "unwrap": None},
}


def _local_doc(tools: dict, *, pid: str = "codex", extends: str = "codex") -> dict:
    return {
        "schema": 1,
        "id": pid,
        "description": "test local profile",
        "extends": extends,
        "tools": tools,
    }


def _template_fingerprints() -> dict:
    out = {}
    for rel in verify_rules.TEMPLATE_FILES:
        path = ROOT / rel
        if path.is_file():
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class LocalProfileLoading(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="r6b-profile-")
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name) / "ws"
        (self.ws / ".workspace").mkdir(parents=True)

    def write_local(self, doc: dict | str, name: str = "codex.json"):
        d = self.ws / ".workspace" / "gate.clients"
        d.mkdir(parents=True, exist_ok=True)
        target = d / name
        if isinstance(doc, str):
            target.write_bytes(doc.encode("utf-8"))
        else:
            target.write_bytes(json.dumps(doc, ensure_ascii=False).encode("utf-8"))
        return target

    def test_extends_merges_and_inherits_builtin(self):
        self.write_local(_local_doc({"exec": EXEC_RULE, "exec_command": CMD_RULE}))
        profile = clients.load_profile("codex", workspace=self.ws)
        self.assertEqual(sorted(profile["tools"]), ["Bash", "exec", "exec_command"])
        self.assertEqual(profile["tools"]["Bash"]["input"], {"command": ["command"]})
        self.assertEqual(profile["tools"]["exec"], EXEC_RULE)

    def test_local_tool_override_replaces_the_rule(self):
        override = {
            "transport": ["structured"],
            "input": {"command": ["command"]},
            "response": {"body": ["stdout"], "success": [], "unwrap": None},
        }
        self.write_local(_local_doc({"Bash": override}))
        profile = clients.load_profile("codex", workspace=self.ws)
        self.assertEqual(profile["tools"], {"Bash": override})

    def test_input_command_extraction(self):
        self.write_local(_local_doc({"exec": EXEC_RULE}))
        profile = clients.load_profile("codex", workspace=self.ws)
        self.assertEqual(clients.tool_command(profile, "exec", {"cmd": "cat A"}),
                         "cat A")
        self.assertIsNone(clients.tool_command(profile, "exec", {"command": "cat A"}))
        self.assertIsNone(clients.tool_command(profile, "exec", {"cmd": 1}))
        self.assertEqual(clients.tool_command(profile, "Bash", {"command": "cat A"}),
                         "cat A")

    def test_select_transport_carriers(self):
        self.write_local(_local_doc({"exec": EXEC_RULE, "exec_command": CMD_RULE}))
        profile = clients.load_profile("codex", workspace=self.ws)
        self.assertEqual(clients.select_transport(profile, "exec", []),
                         "serialized_envelope")
        self.assertEqual(clients.select_transport(profile, "exec", "{}"),
                         "serialized_envelope")
        self.assertEqual(clients.select_transport(profile, "exec_command", {}),
                         "structured")
        self.assertEqual(clients.select_transport(profile, "Bash", "body"),
                         "plain_text")
        self.assertEqual(clients.select_transport(profile, "Bash", []), "unknown")
        self.assertEqual(clients.select_transport(profile, "nope", "body"), "unknown")

    def test_missing_extends_rejected(self):
        doc = _local_doc({"exec": EXEC_RULE})
        del doc["extends"]
        self.write_local(doc)
        with self.assertRaises(clients.ProfileError):
            clients.load_profile("codex", workspace=self.ws)

    def test_unknown_or_local_only_extends_rejected(self):
        self.write_local(_local_doc({"exec": EXEC_RULE}, extends="missing"))
        with self.assertRaises(clients.ProfileError):
            clients.load_profile("codex", workspace=self.ws)
        self.write_local(_local_doc({"x": EXEC_RULE}, pid="localonly",
                                    extends="codex"), name="localonly.json")
        self.write_local(_local_doc({"exec": EXEC_RULE}, extends="localonly"))
        with self.assertRaises(clients.ProfileError):
            clients.load_profile("codex", workspace=self.ws)

    def test_invalid_local_profile_does_not_fall_back(self):
        for text in ("not json", "{", json.dumps({"schema": 1, "id": "codex",
                                                  "description": "x", "extends": "codex",
                                                  "tools": {}}),
                     json.dumps(_local_doc({"exec": {
                         "transport": ["magic"], "input": {"command": ["cmd"]},
                         "response": {"body": ["output"], "success": [],
                                      "unwrap": None}}}))):
            with self.subTest(text=text[:30]):
                self.write_local(text)
                with self.assertRaises(clients.ProfileError):
                    clients.load_profile("codex", workspace=self.ws)

    def test_local_profile_path_rejects_symlink_components(self):
        # R6b 缝合（自 fixer-2 移植）：gate.clients 目录或 profile 文件为符号
        # 链接时拒绝加载（lstat 判定），不得借链接把本地 profile 指向工作区外。
        outside = self.ws.parent / "outside"
        outside.mkdir()
        gate_dir = self.ws / ".workspace" / "gate.clients"
        gate_dir.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(clients.ProfileError):
            clients.load_profile("codex", workspace=self.ws)
        gate_dir.unlink()
        gate_dir.mkdir()
        (gate_dir / "codex.json").symlink_to(outside / "codex.json")
        with self.assertRaises(clients.ProfileError):
            clients.load_profile("codex", workspace=self.ws)

    @unittest.skipUnless(os.name == "posix", "POSIX directory names and symlinks")
    def test_local_profile_rejects_control_characters_in_workspace_path(self):
        self.write_local(_local_doc({"exec": EXEC_RULE}))
        clean_alias = self.ws.with_name("clean-alias")
        clean_alias.symlink_to(self.ws, target_is_directory=True)
        self.assertIn("exec", clients.load_local_profile("codex", clean_alias)["tools"])

        controlled = self.ws.with_name("workspace-\x7f-name")
        self.ws.rename(controlled)
        clean_alias.unlink()
        clean_alias.symlink_to(controlled, target_is_directory=True)
        for workspace in (controlled, clean_alias):
            with self.subTest(alias=workspace == clean_alias):
                with self.assertRaisesRegex(clients.ProfileError, "本地 profile 路径非法") as error:
                    clients.load_local_profile("codex", workspace)
                self.assertNotIn("\x7f", str(error.exception))

    def test_id_mismatch_and_duplicate_members_rejected(self):
        self.write_local(_local_doc({"exec": EXEC_RULE}, pid="other"))
        with self.assertRaises(clients.ProfileError):
            clients.load_profile("codex", workspace=self.ws)
        raw = ('{"schema":1,"id":"codex","description":"x","extends":"codex",'
               '"tools":{"exec":{"transport":["structured"],'
               '"response":{"body":["output"],"body":["stdout"],"success":[],'
               '"unwrap":null}}}}')
        self.write_local(raw)
        with self.assertRaises(clients.ProfileError):
            clients.load_profile("codex", workspace=self.ws)

    def test_oversize_local_profile_rejected(self):
        doc = _local_doc({"exec": EXEC_RULE})
        raw = json.dumps(doc)
        self.write_local(raw + " " * (clients.MAX_PROFILE_BYTES + 1))
        with self.assertRaises(clients.ProfileError):
            clients.load_profile("codex", workspace=self.ws)

    def test_builtin_unchanged_without_local(self):
        profile = clients.load_profile("codex", workspace=self.ws)
        self.assertEqual(sorted(profile["tools"]), ["Bash"])
        self.assertEqual(profile, clients.load_builtin_profile("codex"))

    def test_gate_clients_not_in_template_files(self):
        self.assertFalse(any(".workspace/gate.clients" in item
                             for item in verify_rules.TEMPLATE_FILES))


class _HookCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="r6b-hook-")
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name) / "ws"
        (self.ws / ".workspace").mkdir(parents=True)
        shutil.copytree(HOOKS, self.ws / ".workspace" / "hooks")
        (self.ws / "scripts").mkdir(parents=True)
        for name in ("osnorm.py", "local_state.py"):
            shutil.copy2(SCRIPTS / name, self.ws / "scripts" / name)
        (self.ws / ".workspace" / "bootstrap.json").write_bytes(
            b'{"schema_version": 1, "workspace_status": "active"}')
        (self.ws / "AGENT_RULES.md").write_bytes(GATE_BODY.encode("utf-8"))
        self.sid = "r6b-" + self._testMethodName

    def run_hook(self, event: str, **fields):
        payload = {
            "cwd": str(self.ws),
            "session_id": self.sid,
            "hook_event_name": "PostToolUse" if event.startswith("post") else "PreToolUse",
            **fields,
        }
        env = {**os.environ, "GATE_CLIENT": "codex", "PYTHONDONTWRITEBYTECODE": "1"}
        proc = osnorm.run_text(
            [PY, "-B", str(self.ws / ".workspace/hooks/hook.py"), event],
            input=json.dumps(payload), env=env, cwd=str(self.ws), timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def decision(self, proc) -> str:
        if not proc.stdout.strip():
            return ""
        return json.loads(proc.stdout).get("hookSpecificOutput", {}).get(
            "permissionDecision", "")

    def reads(self) -> dict:
        state = core.load_state(str(self.ws), "codex", core.scoped_id(self.sid, None))
        return state.get("reads", {})

    def entry(self) -> dict:
        return self.reads().get(core.reads_key(str(self.ws), core.GATE_FILE), {})

    def post_fixture(self, fixture: Path, *, sid_suffix: str = ""):
        payload = dict(_load_fixture(fixture)["payload"])
        payload["cwd"] = str(self.ws)
        payload["session_id"] = self.sid + sid_suffix
        payload["hook_event_name"] = "PostToolUse"
        # R6b 缝合（workdir 守卫口径）：fixture 的 workdir 是采集时路径；本地
        # exec 类工具要求 workdir 解析后与事件 cwd 一致，重放时改写为工作区根。
        if isinstance(payload.get("tool_input"), dict) and "workdir" in payload["tool_input"]:
            payload["tool_input"] = {**payload["tool_input"], "workdir": str(self.ws)}
        env = {**os.environ, "GATE_CLIENT": "codex", "PYTHONDONTWRITEBYTECODE": "1"}
        proc = osnorm.run_text(
            [PY, "-B", str(self.ws / ".workspace/hooks/hook.py"), "post_read"],
            input=json.dumps(payload), env=env, cwd=str(self.ws), timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def entry_for(self, sid: str) -> dict:
        state = core.load_state(str(self.ws), "codex", core.scoped_id(sid, None))
        return state.get("reads", {}).get(core.reads_key(str(self.ws), core.GATE_FILE), {})

    def patch(self) -> str:
        return "*** Begin Patch\n*** Add File: x.txt\n+x\n*** End Patch"

    def deny_write(self) -> str:
        return self.decision(self.run_hook(
            "pre_write", tool_name="apply_patch",
            tool_input={"command": self.patch()}))


class CodexExecIntegration(_HookCase):
    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_helper_and_hook_resolve_relative_reads_from_event_subdirectory(self):
        nested = self.ws / "subdir"
        nested.mkdir()
        (nested / "AGENT_RULES.md").write_bytes((self.ws / "AGENT_RULES.md").read_bytes())
        fixture = self.ws.parent / "subdirectory-event.json"
        payload = _load_fixture(FIXTURE_EXEC)["payload"]
        local = self.ws / ".workspace/gate.clients/codex.json"
        payload.update(cwd=str(self.ws), hook_event_name="PostToolUse")
        payload["tool_input"]["workdir"] = str(self.ws)
        fixture.write_bytes(json.dumps(payload).encode("utf-8"))
        helper = [PY, "-B", str(HELPER)]
        args = ["--workspace", str(self.ws), "--fixture", str(fixture)]
        initial = osnorm.run_text([*helper, "generate", *args], timeout=30)
        self.assertEqual(initial.returncode, 0, initial.stdout)
        original = local.read_bytes()
        config = self.ws / ".workspace/gate.custom.json"
        variants = (
            ("relative-to-nongate", "cat AGENT_RULES.md", "AGENT_RULES.md", False),
            ("absolute-root-gate", f'cat "{self.ws / "AGENT_RULES.md"}"',
             "AGENT_RULES.md", True),
            ("relative-to-configured-gate", "cat AGENT_RULES.md", "subdir/AGENT_RULES.md", True),
        )
        for label, command, gate_file, accepted in variants:
            with self.subTest(label=label):
                config.write_bytes(json.dumps({"gate_files": [gate_file]}).encode("utf-8"))
                sid = f"{self.sid}-{label}"
                payload.update(cwd=str(nested), session_id=sid,
                               tool_input={"cmd": command, "workdir": str(nested)})
                fixture.write_bytes(json.dumps(payload).encode("utf-8"))
                offline = osnorm.run_text([*helper, "offline", *args], timeout=30)
                generated = osnorm.run_text([*helper, "generate", *args], timeout=30)
                self.run_hook("post_read", **payload)
                state = core.load_state(str(self.ws), "codex", core.scoped_id(sid, None))
                reads = state.get("reads", {})
                self.assertEqual(set(reads), {core.reads_key(str(self.ws), gate_file)} if accepted else set())
                self.assertEqual(local.read_bytes(), original)
                self.assertEqual(offline.returncode, 0 if accepted else 1, offline.stdout)
                self.assertEqual(generated.returncode, 0 if accepted else 1, generated.stdout)
                effective = json.loads(offline.stdout)["effective"]
                self.assertIs(effective["recorded"], accepted)

    def test_without_local_profile_exec_not_recorded_and_write_denied(self):
        self.post_fixture(FIXTURE_EXEC)
        self.assertEqual(self.reads(), {})
        self.assertEqual(self.deny_write(), "deny")

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_generated_profile_exec_records_and_write_allowed(self):
        gen = osnorm.run_text(
            [PY, "-B", str(HELPER), "generate", "--workspace", str(self.ws),
             "--fixture", str(FIXTURE_EXEC), "--replay-cwd", "."],
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)
        self.assertEqual(gen.returncode, 0, gen.stdout + gen.stderr)
        out = json.loads(gen.stdout)
        self.assertTrue(out["ok"], out)
        self.assertTrue((self.ws / ".workspace/gate.clients/codex.json").is_file())
        self.assertNotIn("测试夹具", gen.stdout)
        self.post_fixture(FIXTURE_EXEC)
        entry = self.entry()
        self.assertTrue(entry.get("complete"), entry)
        self.assertEqual(entry.get("coverage"), [[1, len(GATE_BODY.split("\n"))]])
        self.assertEqual(self.deny_write(), "")

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_exec_command_fixture_records_interval(self):
        for fixture in (FIXTURE_EXEC, FIXTURE_CMD):
            gen = osnorm.run_text(
                [PY, "-B", str(HELPER), "generate", "--workspace", str(self.ws),
                 "--fixture", str(fixture), "--replay-cwd", "."],
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)
            self.assertEqual(gen.returncode, 0, gen.stdout + gen.stderr)
        self.post_fixture(FIXTURE_CMD)
        entry = self.entry()
        self.assertEqual(entry.get("coverage"), [[1, 2]], entry)

    def test_cmd_field_is_required_for_exec(self):
        self.ws.joinpath(".workspace/gate.clients").mkdir(parents=True)
        (self.ws / ".workspace/gate.clients/codex.json").write_bytes(
            json.dumps(_local_doc({"exec": EXEC_RULE})).encode("utf-8"))
        payload = dict(_load_fixture(FIXTURE_EXEC)["payload"])
        payload["tool_input"] = {"command": "cat AGENT_RULES.md"}
        payload["cwd"] = str(self.ws)
        payload["session_id"] = self.sid
        payload["hook_event_name"] = "PostToolUse"
        env = {**os.environ, "GATE_CLIENT": "codex", "PYTHONDONTWRITEBYTECODE": "1"}
        osnorm.run_text([PY, "-B", str(self.ws / ".workspace/hooks/hook.py"), "post_read"],
                        input=json.dumps(payload), env=env, cwd=str(self.ws), timeout=30)
        self.assertEqual(self.reads(), {})

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_local_exec_workdir_must_match_event_cwd(self):
        # R6b 缝合（自 fixer-2 移植）：本地 exec 类工具携带 workdir 时，必须
        # 绝对、无控制字符，且 realpath 与事件 cwd 一致；否则无读证，且不落
        # 到任何工作区账本（跨目录取证防护）。workdir==cwd 时正常记账。
        gen = osnorm.run_text(
            [PY, "-B", str(HELPER), "generate", "--workspace", str(self.ws),
             "--fixture", str(FIXTURE_EXEC), "--replay-cwd", "."],
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)
        self.assertEqual(gen.returncode, 0, gen.stdout + gen.stderr)
        outside = self.ws.parent / "other"
        (outside / ".workspace").mkdir(parents=True)
        (outside / ".workspace/bootstrap.json").write_bytes(
            b'{"schema_version": 1, "workspace_status": "active"}')
        fixture = _load_fixture(FIXTURE_EXEC)["payload"]
        for inp in ({"cmd": "cat AGENT_RULES.md", "workdir": str(outside)},
                    {"cmd": "cat AGENT_RULES.md", "workdir": "relative"},
                    {"cmd": "cat AGENT_RULES.md", "workdir": "a\x01b"}):
            with self.subTest(inp=inp):
                self.run_hook("post_read", tool_name="exec", tool_input=inp,
                              tool_response=fixture["tool_response"])
                self.assertEqual(self.reads(), {})
        self.run_hook("post_read", tool_name="exec",
                      tool_input={"cmd": "cat AGENT_RULES.md",
                                  "workdir": str(self.ws)},
                      tool_response=fixture["tool_response"])
        self.assertTrue(self.entry().get("complete"), self.entry())
        state = core.load_state(str(outside), "codex", core.scoped_id(self.sid, None))
        self.assertEqual(state.get("reads", {}), {})

    @unittest.skipIf(os.name == "nt", "POSIX read evidence and directory names")
    def test_exec_rejects_del_even_in_matching_absolute_workdir(self):
        # 二次缝合：workdir/路径控制字符范围 C0 + DEL + C1（自 fixer-2；C1 子例补测）。
        for char in (chr(127), chr(0x9F)):
            with self.subTest(char=ord(char)):
                source = self.ws
                self.ws = source.rename(source.with_name(source.name + char))
                path = self.ws / ".workspace/gate.clients/codex.json"
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(json.dumps(_local_doc({"exec": EXEC_RULE})).encode("utf-8"))
                self.post_fixture(FIXTURE_EXEC)
                self.assertEqual(self.reads(), {})
                self.ws = self.ws.rename(source)
        self.post_fixture(FIXTURE_EXEC)
        self.assertTrue(self.entry().get("complete"))

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_offline_and_hook_agree_on_workdir_command_and_disk_anchor(self):
        local = self.ws / ".workspace/gate.clients/codex.json"
        fixture = self.ws.parent / "observation.json"
        observation = _load_fixture(FIXTURE_EXEC)
        payload = observation["payload"]
        payload.update(cwd=str(self.ws), hook_event_name="PostToolUse", session_id=self.sid)
        outside = self.ws.parent / "outside"
        (outside / ".workspace").mkdir(parents=True)
        (outside / ".workspace/bootstrap.json").write_bytes(b'{"workspace_status":"active"}')
        (outside / "AGENT_RULES.md").write_bytes(GATE_BODY.encode("utf-8"))
        variants = (
            ("relative", {"cmd": "cat AGENT_RULES.md", "workdir": "."}, GATE_BODY),
            ("outside", {"cmd": "cat AGENT_RULES.md", "workdir": str(outside)}, GATE_BODY),
            ("control", {"cmd": "cat AGENT_RULES.md", "workdir": str(self.ws) + chr(1)}, GATE_BODY),
            ("command", {"cmd": "cat absent.md", "workdir": str(self.ws)}, GATE_BODY),
            ("body", {"cmd": "cat AGENT_RULES.md", "workdir": str(self.ws)}, "different"),
        )

        def helper(action):
            proc = osnorm.run_text([PY, "-B", str(HELPER), action,
                                    "--workspace", str(self.ws), "--fixture", str(fixture)],
                                   timeout=30)
            return proc.returncode, json.loads(proc.stdout)

        for label, inp, body in variants:
            with self.subTest(label=label):
                if local.exists():
                    local.unlink()
                payload["tool_input"] = inp
                (self.ws / "AGENT_RULES.md").write_bytes(body.encode("utf-8"))
                fixture.write_bytes(json.dumps(observation).encode("utf-8"))
                rc, result = helper("generate")
                self.assertEqual(rc, 1, result)
                self.assertFalse(local.exists())

        loc = {"cmd": "cat AGENT_RULES.md", "workdir": str(self.ws)}
        payload["tool_input"] = loc
        (self.ws / "AGENT_RULES.md").write_bytes(GATE_BODY.encode("utf-8"))
        fixture.write_bytes(json.dumps(observation).encode("utf-8"))
        rc, result = helper("generate")
        self.assertEqual(rc, 0, result)
        saved = local.read_bytes()
        for label, inp, body in (*variants, ("matching", loc, GATE_BODY)):
            with self.subTest(label=label, existing=True):
                payload["tool_input"] = inp
                (self.ws / "AGENT_RULES.md").write_bytes(body.encode("utf-8"))
                fixture.write_bytes(json.dumps(observation).encode("utf-8"))
                accepted = label == "matching"
                rc, result = helper("offline")
                self.assertEqual(rc, 0 if accepted else 1, result)
                self.assertIs(result["effective"]["recorded"], accepted)
                rc, result = helper("generate")
                self.assertEqual(rc, 0 if accepted else 1, result)
                self.assertEqual(local.read_bytes(), saved)
                self.assertEqual(self.reads(), {})
                self.run_hook("post_read", **payload)
                self.assertIs(bool(self.entry().get("complete")), accepted)
        state = core.load_state(str(outside), "codex", core.scoped_id(self.sid, None))
        self.assertEqual(state.get("reads", {}), {})

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_control_char_event_cwd_rejected_without_workdir(self):
        # R6b v4：事件 cwd 二次控制字符校验——workdir 守卫不覆盖「无 workdir」
        # 事件（内置 Bash/无 workdir 的本地工具）；含 DEL 的 cwd 在真实 hook
        # 无读证（helper 侧见 GateProfileHelper.test_control_char_event_cwd_rejected_by_helper）。
        source = self.ws
        self.ws = source.rename(source.with_name(source.name + chr(127)))
        self.run_hook("post_read", cwd=str(self.ws), tool_name="Bash",
                      tool_input={"command": "cat AGENT_RULES.md"},
                      tool_response=GATE_BODY)
        self.assertEqual(self.reads(), {})
        self.ws = self.ws.rename(source)

    @unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
    def test_absolute_path_to_control_char_gate_target_rejected(self):
        # R6b v4：词法干净的绝对路径经 symlink 指向 DEL 名工作区的治理文件——
        # 词法检查与 containment 都不拦（绝对路径归属交 find_workspace），v3 会
        # 把读证记进 DEL 工作区账本；realpath 目标二次校验 C0/DEL/C1 拒绝。
        # 干净正例对照仍记读。
        del_ws = self.ws.parent / ("other" + chr(127))
        (del_ws / ".workspace").mkdir(parents=True)
        (del_ws / ".workspace" / "bootstrap.json").write_bytes(
            b'{"schema_version": 1, "workspace_status": "active"}')
        (del_ws / "AGENT_RULES.md").write_bytes(GATE_BODY.encode("utf-8"))
        alias = self.ws / "alias.md"
        alias.symlink_to(del_ws / "AGENT_RULES.md")
        self.run_hook("post_read", tool_name="Bash",
                      tool_input={"command": f"cat '{alias}'"},
                      tool_response=GATE_BODY)
        state = core.load_state(str(del_ws), "codex", core.scoped_id(self.sid, None))
        self.assertEqual(state.get("reads", {}), {})
        self.assertEqual(self.reads(), {})
        self.run_hook("post_read", tool_name="Bash",
                      tool_input={"command": "cat AGENT_RULES.md"},
                      tool_response=GATE_BODY)
        self.assertTrue(self.entry().get("complete"), self.entry())

    @unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
    def test_exec_failures_truncation_and_mismatch_rejected(self):
        gen = osnorm.run_text(
            [PY, "-B", str(HELPER), "generate", "--workspace", str(self.ws),
             "--fixture", str(FIXTURE_EXEC), "--replay-cwd", "."],
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)
        self.assertEqual(gen.returncode, 0, gen.stdout + gen.stderr)
        payload = _load_fixture(FIXTURE_EXEC)["payload"]
        envelope = {"chunk_id": "a", "wall_time_seconds": 0.0, "exit_code": 0,
                    "original_token_count": 9, "output": GATE_BODY}
        cases = {
            "nonzero_exit": [{"type": "input_text", "text": json.dumps(
                {**envelope, "exit_code": 1})}],
            "truncated": [{"type": "input_text", "text": json.dumps(envelope),
                           "truncated": True}],
            "wrong_body": [{"type": "input_text", "text": json.dumps(
                {**envelope, "output": "wrong"})}],
            "resource": [{"type": "resource", "resource": {}}],
            "malformed": [{"type": "input_text", "text": "not json"}],
            "dict_carrier": {"exit_code": 0, "output": GATE_BODY},
        }
        for index, (name, response) in enumerate(cases.items()):
            with self.subTest(case=name):
                sid = f"{self.sid}-{index}"
                doc = dict(payload)
                doc["tool_response"] = response
                doc["cwd"] = str(self.ws)
                doc["session_id"] = sid
                doc["hook_event_name"] = "PostToolUse"
                env = {**os.environ, "GATE_CLIENT": "codex",
                       "PYTHONDONTWRITEBYTECODE": "1"}
                osnorm.run_text(
                    [PY, "-B", str(self.ws / ".workspace/hooks/hook.py"), "post_read"],
                    input=json.dumps(doc), env=env, cwd=str(self.ws), timeout=30)
                self.assertEqual(self.entry_for(sid), {}, name)

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_unknown_tool_and_bash_track1_preserved(self):
        gen = osnorm.run_text(
            [PY, "-B", str(HELPER), "generate", "--workspace", str(self.ws),
             "--fixture", str(FIXTURE_EXEC), "--replay-cwd", "."],
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)
        self.assertEqual(gen.returncode, 0, gen.stdout + gen.stderr)
        run = self.run_hook("post_read", tool_name="unknown_tool",
                            tool_input={"command": "cat AGENT_RULES.md"},
                            tool_response=GATE_BODY)
        self.assertEqual(run.returncode, 0)
        self.assertEqual(self.reads(), {})
        self.run_hook("post_read", tool_name="Bash",
                      tool_input={"command": "cat AGENT_RULES.md"},
                      tool_response=GATE_BODY)
        self.assertTrue(self.entry().get("complete"), self.entry())


class GateProfileHelper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="r6b-helper-")
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name) / "ws"
        (self.ws / ".workspace").mkdir(parents=True)
        shutil.copytree(HOOKS, self.ws / ".workspace" / "hooks")
        (self.ws / "scripts").mkdir()
        for name in ("osnorm.py", "local_state.py"):
            shutil.copy2(SCRIPTS / name, self.ws / "scripts" / name)
        (self.ws / ".workspace" / "bootstrap.json").write_bytes(
            b'{"schema_version": 1, "workspace_status": "active"}')
        (self.ws / "AGENT_RULES.md").write_bytes(GATE_BODY.encode("utf-8"))

    def helper(self, *args, workspace=None):
        if workspace is None:
            workspace = self.ws
        proc = osnorm.run_text(
            [PY, "-B", str(HELPER), *args, "--workspace", str(workspace)],
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)
        try:
            data = json.loads(proc.stdout) if proc.stdout.strip() else {}
        except ValueError:
            data = {}
        return proc, data

    def local_path(self) -> Path:
        return self.ws / ".workspace/gate.clients/codex.json"

    def run_archived(self, action, fixture, *args):
        return self.helper(action, "--fixture", str(fixture), "--replay-cwd", ".", *args)

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_external_fixture_requires_an_explicit_contained_replay_cwd(self):
        nested = self.ws / "replay"
        nested.mkdir()
        (nested / "AGENT_RULES.md").write_bytes((self.ws / "AGENT_RULES.md").read_bytes())
        (self.ws / ".workspace/gate.custom.json").write_bytes(
            b'{"gate_files": ["replay/AGENT_RULES.md"]}')
        for replay_args in ((), ("--replay-cwd", ".."), ("--replay-cwd", ".")):
            with self.subTest(replay_args=replay_args):
                proc, _ = self.helper("generate", "--fixture", str(FIXTURE_EXEC), *replay_args)
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertFalse(self.local_path().exists())
        proc, result = self.helper("generate", "--fixture", str(FIXTURE_EXEC),
                                   "--replay-cwd", "replay")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(result["offline"]["cwd_mode"], "replay")
        proc, result = self.helper("offline", "--fixture", str(FIXTURE_EXEC),
                                   "--replay-cwd", "replay")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(result["effective"]["recorded"])
        self.assertEqual(result["effective"]["cwd_mode"], "replay")
        proc, _ = self.helper("offline", "--fixture", str(FIXTURE_EXEC))
        self.assertEqual(proc.returncode, 1, proc.stdout)

        fixture = self.ws.parent / "observation.json"
        payload = _load_fixture(FIXTURE_EXEC)["payload"]
        payload["tool_input"]["workdir"] = "."
        fixture.write_bytes(json.dumps(payload).encode("utf-8"))
        proc, result = self.helper("offline", "--fixture", str(fixture), "--replay-cwd", "replay")
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertFalse(result["effective"]["recorded"])

        payload.update(cwd=str(self.ws))
        payload["tool_input"]["workdir"] = str(self.ws)
        fixture.write_bytes(json.dumps(payload).encode("utf-8"))
        for action in ("generate", "offline"):
            with self.subTest(action=action):
                proc, _ = self.helper(action, "--fixture", str(fixture), "--replay-cwd", "replay")
                self.assertEqual(proc.returncode, 1, proc.stdout)

    @unittest.skipIf(os.name == "nt", "POSIX read evidence and directory symlinks")
    def test_archive_replay_rejects_control_characters_in_resolved_directory(self):
        fixture = self.ws.parent / "archive.json"
        payload = _load_fixture(FIXTURE_EXEC)["payload"]
        payload["tool_input"].pop("workdir")
        fixture.write_bytes(json.dumps(payload).encode("utf-8"))
        config = self.ws / ".workspace/gate.custom.json"
        original = json.dumps(_local_doc({"exec_command": CMD_RULE})).encode("utf-8")
        local = self.local_path()
        local.parent.mkdir()

        clean = self.ws / "clean"
        clean.mkdir()
        (clean / "AGENT_RULES.md").write_bytes(GATE_BODY.encode("utf-8"))
        (self.ws / "clean-alias").symlink_to(clean, target_is_directory=True)
        config.write_bytes(b'{"gate_files": ["clean/AGENT_RULES.md"]}')
        for path in ("clean", "clean-alias"):
            with self.subTest(path=path):
                local.write_bytes(original)
                args = ("--fixture", str(fixture), "--replay-cwd", path)
                proc, generated = self.helper("generate", *args)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertTrue(generated["written"])
                self.assertEqual(generated["offline"]["replay"]["replay_cwd"], str(clean.resolve()))
                proc, offline = self.helper("offline", *args)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertTrue(offline["effective"]["recorded"])
                self.assertEqual(offline["effective"]["replay"]["replay_cwd"], str(clean.resolve()))
        with_exec = local.read_bytes()

        for point in (0x01, 0x7F, 0x9F):
            control = chr(point)
            directory = self.ws / f"target-{control}-dir"
            directory.mkdir()
            (directory / "AGENT_RULES.md").write_bytes(GATE_BODY.encode("utf-8"))
            clean_alias = self.ws / f"alias-{point:02x}"
            clean_alias.symlink_to(directory, target_is_directory=True)
            config.write_bytes(json.dumps({"gate_files": [f"{directory.name}/AGENT_RULES.md"]})
                               .encode("utf-8"))
            for action, before in (("generate", original), ("offline", with_exec)):
                for path in (directory, clean_alias):
                    with self.subTest(codepoint=point, action=action, alias=path == clean_alias):
                        local.write_bytes(before)
                        proc, data = self.helper(action, "--fixture", str(fixture),
                                                 "--replay-cwd", path.name)
                        self.assertEqual(proc.returncode, 1)
                        self.assertFalse(data["ok"])
                        self.assertFalse(data.get("written", False))
                        self.assertNotIn(control, proc.stdout + proc.stderr)
                        self.assertNotIn("replay_cwd", proc.stdout + proc.stderr)
                        self.assertEqual(local.read_bytes(), before)

    @unittest.skipIf(os.name == "nt", "POSIX directory names and symlinks")
    def test_offline_rejects_control_characters_in_resolved_workspace(self):
        fixture = self.ws.parent / "workspace-event.json"
        payload = _load_fixture(FIXTURE_EXEC)["payload"]
        for codepoint in (None, 0x7F, 0x9F):
            with self.subTest(codepoint=codepoint):
                workspace = self.ws
                suffix = "clean"
                if codepoint is not None:
                    suffix = f"{codepoint:x}"
                    workspace = self.ws.with_name(f"target-{chr(codepoint)}-{suffix}")
                    shutil.copytree(self.ws, workspace)
                alias = self.ws.with_name(f"alias-{suffix}")
                alias.symlink_to(workspace, target_is_directory=True)
                payload["cwd"] = str(alias)
                payload["tool_input"]["workdir"] = str(alias)
                fixture.write_bytes(json.dumps(payload).encode("utf-8"))
                proc, result = self.helper("offline", "--fixture", str(fixture), workspace=alias)
                self.assertEqual(proc.returncode, 1)
                self.assertFalse(result["ok"])
                if codepoint is None:
                    for profile in (result["baseline"], result["effective"]):
                        self.assertFalse(profile["recorded"])
                        self.assertEqual(profile["replay"], {
                            "mode": "event",
                            "event_cwd": osnorm.canonical_path(str(alias)),
                            "replay_cwd": None,
                            "workspace": osnorm.canonical_path(str(workspace.resolve())),
                        })
                else:
                    control = chr(codepoint)
                    resolved = str(workspace.resolve())
                    for channel, output in (("stdout", proc.stdout), ("stderr", proc.stderr)):
                        with self.subTest(channel=channel):
                            self.assertEqual((control in output, resolved in output), (False, False))
                    self.assertEqual(result.get("error"), "workspace 路径非法")

    def test_diagnose_redacts_payload_body(self):
        proc, data = self.helper("diagnose", "--fixture", str(FIXTURE_EXEC))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(data["ok"], data)
        self.assertTrue(data["safe_to_generate"], data)
        self.assertEqual(data["shape"]["tool"], "exec")
        for secret in ("测试夹具", "Script completed", "cat AGENT_RULES.md",
                       "chunk_id\":\"a716de"):
            self.assertNotIn(secret, proc.stdout)

    def test_diagnose_redacts_unknown_and_non_string_block_types(self):
        fixture = Path(self.tmp.name) / "unknown.json"
        payload = _load_fixture(FIXTURE_EXEC)["payload"]
        marker = "synthetic-private-block-marker"
        # 二次缝合（自 fixer-1 移植口径）：未知字符串 → "unknown"；非字符串 → "non_string"。
        for raw_type, expected in ((marker, "unknown"),
                                   ({"tag": [marker]}, "non_string"),
                                   (7, "non_string")):
            with self.subTest(kind=type(raw_type).__name__):
                payload["tool_response"] = [{"type": raw_type, "text": "synthetic"}]
                fixture.write_bytes(json.dumps(payload).encode("utf-8"))
                proc, result = self.helper("diagnose", "--fixture", str(fixture))
                self.assertEqual(proc.returncode, 1)
                self.assertNotIn(marker, proc.stdout + proc.stderr)
                self.assertEqual(result["shape"]["blocks"][0]["type"], expected)
                self.assertIn("product_task_package", result)

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_generate_does_not_replace_profile_that_would_exceed_byte_limit(self):
        doc = _local_doc({"exec_command": CMD_RULE})
        size = 65500
        overhead = len((json.dumps({**doc, "description": ""}, ensure_ascii=False,
                                   indent=2) + "\n").encode("utf-8"))
        chars, extra = divmod(size - overhead, 3)
        doc["description"] = "界" * chars + "x" * extra
        original = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        self.assertEqual(len(original), size)
        path = self.local_path()
        path.parent.mkdir()
        path.write_bytes(original)
        proc, _ = self.helper("validate", "--client", "codex")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        for extra_args in ((), ("--dry-run",)):
            with self.subTest(extra_args=extra_args):
                proc, data = self.run_archived("generate", FIXTURE_EXEC, *extra_args)
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertFalse(data.get("written", False))
                self.assertEqual(path.read_bytes(), original)
        proc, _ = self.helper("validate", "--client", "codex")
        self.assertEqual(proc.returncode, 0, proc.stdout)

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_generate_then_offline_flips_and_is_idempotent(self):
        proc, data = self.run_archived("offline", FIXTURE_EXEC)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertFalse(data["baseline"]["recorded"])
        self.assertFalse(data["effective"]["recorded"])

        proc, data = self.run_archived("generate", FIXTURE_EXEC)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(data["written"], data)
        self.assertTrue(self.local_path().is_file())
        self.assertNotIn("测试夹具", proc.stdout)
        doc = json.loads(self.local_path().read_bytes().decode("utf-8"))
        self.assertEqual(doc["extends"], "codex")
        self.assertEqual(doc["id"], "codex")
        self.assertEqual(doc["tools"]["exec"]["transport"], ["serialized_envelope"])
        self.assertEqual(doc["tools"]["exec"]["input"]["command"], ["cmd"])

        proc, data = self.run_archived("offline", FIXTURE_EXEC)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(data["baseline"]["recorded"] is False)
        self.assertTrue(data["effective"]["recorded"])
        self.assertTrue(data["effective"]["body_matches_expected"])
        self.assertNotIn("测试夹具", proc.stdout)

        proc, data = self.run_archived("generate", FIXTURE_EXEC)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertFalse(data["changed"])
        self.assertFalse(data["written"])

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_preserves_other_tools_and_guards_replace(self):
        self.run_archived("generate", FIXTURE_EXEC)
        self.run_archived("generate", FIXTURE_CMD)
        doc = json.loads(self.local_path().read_bytes().decode("utf-8"))
        self.assertEqual(sorted(doc["tools"]), ["exec", "exec_command"])
        before = self.local_path().read_bytes()
        doc["tools"]["exec"]["response"]["body"] = ["stdout"]
        self.local_path().write_bytes(json.dumps(doc).encode("utf-8"))
        changed = self.local_path().read_bytes()
        proc, data = self.run_archived("generate", FIXTURE_EXEC)
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertFalse(data.get("ok", False))
        self.assertEqual(self.local_path().read_bytes(), changed)
        proc, data = self.run_archived("generate", FIXTURE_EXEC, "--replace-tool")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(data["written"])
        self.assertNotEqual(self.local_path().read_bytes(), changed)

    @unittest.skipIf(os.name == "nt", "POSIX read evidence")
    def test_dry_run_and_invalid_fixture_do_not_write(self):
        proc, data = self.run_archived("generate", FIXTURE_EXEC, "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(data["changed"])
        self.assertFalse(data["written"])
        self.assertFalse(self.local_path().exists())
        bad = Path(self.tmp.name) / "bad.json"
        bad.write_bytes(json.dumps({"payload": {
            "client": "codex", "tool_name": "exec",
            "tool_input": {"cmd": "cat A"},
            "tool_response": [{"type": "resource", "resource": {}}],
        }}).encode("utf-8"))
        proc, data = self.helper("generate", "--fixture", str(bad))
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertFalse(data.get("ok", False))
        self.assertFalse(self.local_path().exists())

    @unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
    def test_synthetic_symlink_dotdot_cwd_folds_like_hook_session(self):
        # R6b v4（N1 类已知合成输入边界）：helper 的 event_cwd 归一
        # （abspath+expanduser）与真实 hook `_session` 逐字一致——合成 cwd 含
        # symlink+`..` 时两边同样折叠（真实 CLI 入口交付已解析 cwd，见
        # reviewer-1 Track1 N1 附注）。断言报告字段与 hook 会话归一相等。
        import importlib
        hook = importlib.import_module("hook")
        sub = self.ws / "a" / "b"
        sub.mkdir(parents=True)
        (self.ws / "sym").symlink_to(sub, target_is_directory=True)
        raw_cwd = f"{self.ws}/sym/../"
        _, session_cwd = hook._session({"session_id": "s", "cwd": raw_cwd})
        self.assertEqual(session_cwd, os.path.abspath(os.path.expanduser(raw_cwd)))
        payload = dict(_load_fixture(FIXTURE_EXEC)["payload"])
        payload["cwd"] = raw_cwd
        payload["tool_input"] = {**payload["tool_input"], "workdir": session_cwd}
        fixture = self.ws.parent / "synthetic-cwd.json"
        fixture.write_bytes(json.dumps(payload).encode("utf-8"))
        proc, result = self.helper("offline", "--fixture", str(fixture))
        self.assertEqual(result["baseline"]["replay"]["event_cwd"], session_cwd)
        self.assertEqual(result["effective"]["replay"]["event_cwd"], session_cwd)
        self.assertEqual(result["baseline"]["replay"]["mode"], "event")

    @unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
    def test_replay_report_fields_distinguish_event_and_archive(self):
        # replay_cwd,workspace} 与 cwd_mode 一致，区分当前工作区事件与归档重放。
        (self.ws / ".workspace/gate.clients").mkdir()
        (self.ws / ".workspace/gate.clients/codex.json").write_bytes(
            json.dumps(_local_doc({"exec": EXEC_RULE})).encode("utf-8"))
        sub = self.ws / "sub"
        sub.mkdir()
        (sub / "AGENT_RULES.md").write_bytes((self.ws / "AGENT_RULES.md").read_bytes())
        payload = dict(_load_fixture(FIXTURE_EXEC)["payload"])
        payload["cwd"] = str(sub)
        payload["tool_input"] = {**payload["tool_input"], "workdir": str(sub),
                                 "cmd": f"cat '{self.ws}/AGENT_RULES.md'"}
        fixture = self.ws.parent / "event-cwd.json"
        fixture.write_bytes(json.dumps(payload).encode("utf-8"))
        proc, result = self.helper("offline", "--fixture", str(fixture))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        eff = result["effective"]
        self.assertTrue(eff["recorded"], eff)
        self.assertEqual(eff["cwd_mode"], "event")
        self.assertEqual(eff["replay"]["mode"], "event")
        self.assertEqual(eff["replay"]["event_cwd"], str(sub))
        self.assertIsNone(eff["replay"]["replay_cwd"])
        self.assertEqual(eff["replay"]["workspace"], str(self.ws))
        # 外地归档 fixture：显式 --replay-cwd 才重放，report 标 replay。
        proc, result = self.helper("offline", "--fixture", str(FIXTURE_EXEC),
                                   "--replay-cwd", ".")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        eff = result["effective"]
        self.assertTrue(eff["recorded"], eff)
        self.assertEqual(eff["cwd_mode"], "replay")
        self.assertEqual(eff["replay"]["mode"], "replay")
        self.assertEqual(eff["replay"]["event_cwd"],
                         _load_fixture(FIXTURE_EXEC)["payload"]["cwd"])
        self.assertEqual(eff["replay"]["replay_cwd"], str(self.ws))
        self.assertEqual(eff["replay"]["workspace"], str(self.ws))

    def test_control_char_event_cwd_rejected_by_helper(self):
        # 保持 workspace 根路径干净，单独验证事件 cwd 的控制字符检查。
        event_cwd = self.ws / ("sub" + chr(127))
        event_cwd.mkdir()
        payload = {"hook_event_name": "PostToolUse", "session_id": "s", "client": "codex",
                   "tool_name": "Bash",
                   "tool_input": {"command": "cat AGENT_RULES.md"},
                   "tool_response": GATE_BODY, "cwd": str(event_cwd)}
        fixture = self.ws.parent / "del-cwd.json"
        fixture.write_bytes(json.dumps(payload).encode("utf-8"))
        proc, result = self.helper("offline", "--fixture", str(fixture))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertEqual(result.get("error"), "fixture 事件 cwd 不得含控制字符（C0/DEL/C1）")
        self.assertFalse(result.get("effective", {}).get("recorded"))

    def test_report_path_redacts_control_char_paths(self):
        # R6b v6（自 fixer-1 移植口径）：报告路径映射——正常路径 canonical、
        # 含控制字符路径安全占位。正常流程已被 `_workspace` 早期拒绝，此占位
        # 是纵深防御（任何到达报告层的控制字符路径都不回显）。
        import importlib.util
        spec = importlib.util.spec_from_file_location("gate_profile_mod",
                                                      SCRIPTS / "gate_profile.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod._report_path(str(self.ws)),
                         osnorm.canonical_path(str(self.ws)))
        self.assertEqual(mod._report_path("/x" + chr(127)), "<control-char-path>")
        self.assertEqual(mod._report_path("/x" + chr(0x9F)), "<control-char-path>")
        self.assertEqual(mod._report_path("/x" + chr(1)), "<control-char-path>")
        self.assertIsNone(mod._report_path(None))

    def test_validate_ok_and_invalid(self):
        self.local_path().parent.mkdir()
        self.local_path().write_bytes(json.dumps(_local_doc({"exec": EXEC_RULE})).encode("utf-8"))
        proc, data = self.helper("validate", "--client", "codex")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["tools"], ["Bash", "exec"])
        self.local_path().write_bytes(b'{"schema": 1, "id": "codex"')
        proc, data = self.helper("validate", "--client", "codex")
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertFalse(data.get("ok", False))

    def test_helper_touches_no_template_or_central_files(self):
        before = _template_fingerprints()
        for args in (("diagnose", "--fixture", str(FIXTURE_EXEC)),
                     ("generate", "--fixture", str(FIXTURE_EXEC), "--replay-cwd", "."),
                     ("validate", "--client", "codex"),
                     ("offline", "--fixture", str(FIXTURE_EXEC), "--replay-cwd", ".")):
            self.helper(*args)
        after = _template_fingerprints()
        self.assertEqual(before, after)
        self.assertFalse((ROOT / ".workspace" / "gate.clients").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
