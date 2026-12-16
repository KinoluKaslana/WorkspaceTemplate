#!/usr/bin/env python3
"""Track 2 process-level regression: generic read normalization for CC/dsh.

The real ``hook.py`` runs as a subprocess against a temporary workspace.  These
tests are intentionally *behavioural*: run them against Track 1's ``8511e6d``
(no ``clients.py`` / generic layer) and the CC root-fallback and dsh
``result.content`` cases must fail on the new assertions, not merely on an
import error.

Covered:
- CC: ``file.content`` only; root-level fallback rejected; ``file.truncated`` /
  ``is_error`` rejected; request/response path consistency; write chain.
- dsh: root ``content`` / ``result.content`` / ``data.content``; bare
  ``result`` / ``data`` rejected; envelope failure/truncation; resource object
  and array; ``content`` before ``text``; plain numbered string; write chain.
- unknown carriers (root arrays, unmapped tools) keep no evidence.

Run: ``python3 -m unittest tests.test_hook_clients -q``
"""
import json
import os

os.environ.setdefault("PYTHONUTF8", "1")
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / ".workspace" / "hooks"
PY = sys.executable

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(ROOT / "scripts"))
import gate_core as core  # noqa: E402
import osnorm  # noqa: E402

GATE_BODY = "line 1\nline 2\nline 3"
TOTAL = len(GATE_BODY.split("\n"))


def numbered(start: int = 1, end: int = TOTAL) -> str:
    lines = GATE_BODY.split("\n")
    return "\n".join(f"{i}: {lines[i - 1]}" for i in range(start, end + 1))


def dsh_wrapped(start: int = 1, end: int = TOTAL) -> str:
    return ("<path>/tmp/AGENT_RULES.md</path>\n<type>file</type>\n<content>\n"
            + numbered(start, end))


class HookCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="r6a-track2-")
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name) / "ws"
        (self.ws / ".workspace").mkdir(parents=True)
        shutil.copytree(HOOKS, self.ws / ".workspace" / "hooks")
        (self.ws / "scripts").mkdir(parents=True)
        for name in ("osnorm.py", "local_state.py"):
            shutil.copy2(ROOT / "scripts" / name, self.ws / "scripts" / name)
        (self.ws / ".workspace" / "bootstrap.json").write_bytes(
            b'{"schema_version": 1, "workspace_status": "active"}')
        self.sid = "r6a-track2-" + self._testMethodName
        self.gate = self.ws / "AGENT_RULES.md"
        self.gate.write_bytes(GATE_BODY.encode("utf-8"))

    def run_hook(self, event: str, client: str, **fields) -> subprocess.CompletedProcess:
        payload = {
            "cwd": str(self.ws),
            "session_id": self.sid,
            "hook_event_name": "PostToolUse" if event.startswith("post") else "PreToolUse",
            **fields,
        }
        env = {**os.environ, "GATE_CLIENT": client, "PYTHONDONTWRITEBYTECODE": "1"}
        proc = osnorm.run_text(
            [PY, "-B", str(self.ws / ".workspace/hooks/hook.py"), event],
            input=json.dumps(payload), env=env, cwd=str(self.ws), timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def decision(self, proc: subprocess.CompletedProcess) -> str:
        if not proc.stdout.strip():
            return ""
        return json.loads(proc.stdout).get("hookSpecificOutput", {}).get(
            "permissionDecision", "")

    def reads(self, client: str) -> dict:
        state = core.load_state(str(self.ws), client, core.scoped_id(self.sid, None))
        return state.get("reads", {})

    def entry(self, client: str) -> dict:
        return self.reads(client).get(core.reads_key(str(self.ws), core.GATE_FILE), {})

    # -- CC -------------------------------------------------------------
    def cc_response(self, *, content=GATE_BODY, **file_extra) -> dict:
        file = {"filePath": str(self.gate), "content": content,
                "startLine": 1, "numLines": TOTAL, "totalLines": TOTAL}
        file.update(file_extra)
        return {"type": "text", "file": file}

    def post_cc(self, response, *, file_path=None, offset=1, limit=TOTAL):
        return self.run_hook(
            "post_read", "cc", tool_name="Read",
            tool_input={"file_path": file_path or str(self.gate),
                        "offset": offset, "limit": limit},
            tool_response=response)

    def deny_cc_write(self):
        return self.decision(self.run_hook(
            "pre_write", "cc", tool_name="Write",
            tool_input={"file_path": str(self.gate), "content": "x"}))

    # -- dsh ------------------------------------------------------------
    def dsh_response(self, body: str) -> dict:
        return {"isError": False,
                "content": [{"type": "text", "text": body}]}

    def post_dsh(self, response, *, path=None, offset=None, limit=None):
        inp = {"file_path": path or str(self.gate)}
        if offset is not None:
            inp["offset"] = offset
        if limit is not None:
            inp["limit"] = limit
        return self.run_hook("post_read", "dsh", tool_name="read",
                             tool_input=inp, tool_response=response)

    def deny_dsh_write(self):
        return self.decision(self.run_hook(
            "pre_write", "dsh", tool_name="write",
            tool_input={"file_path": str(self.gate), "content": "x"}))


@unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
class CCFileContent(HookCase):
    def test_file_content_records_complete(self):
        self.post_cc(self.cc_response())
        entry = self.entry("cc")
        self.assertTrue(entry.get("complete"), entry)
        self.assertEqual(entry.get("coverage"), [[1, TOTAL]], entry)

    def test_root_level_fallback_rejected(self):
        """MF-1：file 无 content，根层 content 再完整也不得授证。"""
        response = {"type": "text", "content": GATE_BODY,
                    "file": {"filePath": str(self.gate), "startLine": 1,
                             "numLines": TOTAL, "totalLines": TOTAL}}
        self.post_cc(response)
        self.assertEqual(self.reads("cc"), {})
        self.assertEqual(self.deny_cc_write(), "deny")

    def test_root_text_fallback_rejected(self):
        response = {"type": "text", "text": GATE_BODY,
                    "file": {"filePath": str(self.gate), "startLine": 1,
                             "numLines": TOTAL, "totalLines": TOTAL}}
        self.post_cc(response)
        self.assertEqual(self.reads("cc"), {})

    def test_file_truncated_rejected(self):
        self.post_cc(self.cc_response(truncated=True))
        self.assertEqual(self.reads("cc"), {})
        self.assertEqual(self.deny_cc_write(), "deny")

    def test_file_is_error_rejected(self):
        self.post_cc(self.cc_response(is_error=True))
        self.assertEqual(self.reads("cc"), {})

    def test_path_mismatch_rejected(self):
        response = self.cc_response()
        response["file"]["filePath"] = str(self.ws / "other.md")
        self.post_cc(response)
        self.assertEqual(self.reads("cc"), {})

    def test_write_chain_deny_read_allow_revision_revoke(self):
        self.assertEqual(self.deny_cc_write(), "deny")
        self.post_cc(self.cc_response())
        self.assertTrue(self.entry("cc").get("complete"), self.entry("cc"))
        self.assertEqual(self.deny_cc_write(), "")
        self.gate.write_bytes((GATE_BODY + "\n<!-- bump -->\n").encode("utf-8"))
        self.assertEqual(self.deny_cc_write(), "deny")


@unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
class DshBodySources(HookCase):
    def test_root_content_records(self):
        self.post_dsh(self.dsh_response(dsh_wrapped()))
        entry = self.entry("dsh")
        self.assertEqual(entry.get("coverage"), [[1, TOTAL]], entry)

    def test_result_content_records(self):
        self.post_dsh({"isError": False, "result": {
            "content": [{"type": "text", "text": dsh_wrapped()}]}})
        entry = self.entry("dsh")
        self.assertEqual(entry.get("coverage"), [[1, TOTAL]], entry)

    def test_data_content_records(self):
        self.post_dsh({"data": {
            "content": [{"type": "text", "text": dsh_wrapped()}]}})
        entry = self.entry("dsh")
        self.assertEqual(entry.get("coverage"), [[1, TOTAL]], entry)

    def test_bare_result_rejected(self):
        self.post_dsh({"result": dsh_wrapped()})
        self.assertEqual(self.reads("dsh"), {})
        self.assertEqual(self.deny_dsh_write(), "deny")

    def test_bare_data_rejected(self):
        self.post_dsh({"data": dsh_wrapped()})
        self.assertEqual(self.reads("dsh"), {})

    def test_result_level_failure_rejected(self):
        self.post_dsh({"result": {"isError": True,
                                  "content": [{"type": "text", "text": dsh_wrapped()}]}})
        self.assertEqual(self.reads("dsh"), {})

    @unittest.skipIf(os.name == "nt", "dsh read evidence is POSIX-only")
    def test_non_text_selected_ancestor_keeps_workspace_unread(self):
        self.post_dsh({"result": {"type": "image", "content": dsh_wrapped()},
                       "data": {"content": dsh_wrapped()}})
        self.assertEqual(self.reads("dsh"), {})
        self.assertEqual(self.deny_dsh_write(), "deny")

    def test_truncated_rejected(self):
        self.post_dsh({"content": [{"type": "text", "text": dsh_wrapped()}],
                       "truncated": True})
        self.assertEqual(self.reads("dsh"), {})

    def test_explicit_null_type_rejected(self):
        self.post_dsh({"content": [{"type": None, "text": dsh_wrapped()}]})
        self.assertEqual(self.reads("dsh"), {})

    def test_resource_object_rejected(self):
        self.post_dsh({"content": [{"type": "resource",
                                    "content": [{"type": "text", "text": dsh_wrapped()}]}]})
        self.assertEqual(self.reads("dsh"), {})

    def test_resource_array_rejected(self):
        self.post_dsh({"content": [{"type": "resource", "resource": {}}]})
        self.assertEqual(self.reads("dsh"), {})

    def test_image_rejected(self):
        self.post_dsh({"content": [{"type": "image", "source": {}}]})
        self.assertEqual(self.reads("dsh"), {})

    def test_content_precedes_text(self):
        self.post_dsh({"content": dsh_wrapped(), "text": "wrong body"})
        entry = self.entry("dsh")
        self.assertEqual(entry.get("coverage"), [[1, TOTAL]], entry)

    def test_typeless_object_content_precedes_text(self):
        block = {"content": [{"type": "text", "text": dsh_wrapped()}],
                 "text": "wrong body"}
        self.post_dsh({"content": [block]})
        self.assertEqual(self.entry("dsh").get("coverage"), [[1, TOTAL]])

    def test_plain_numbered_string_records(self):
        self.post_dsh(dsh_wrapped())
        entry = self.entry("dsh")
        self.assertEqual(entry.get("coverage"), [[1, TOTAL]], entry)

    def test_partial_interval_records(self):
        text = dsh_wrapped(2, 3)
        self.post_dsh(self.dsh_response(text), offset=2, limit=2)
        entry = self.entry("dsh")
        self.assertEqual(entry.get("coverage"), [[2, 3]], entry)

    def test_root_array_is_unknown_not_evidence(self):
        self.post_dsh([{"type": "text", "text": dsh_wrapped()}])
        self.assertEqual(self.reads("dsh"), {})

    def test_relative_path_under_cwd_records(self):
        self.post_dsh(self.dsh_response(dsh_wrapped()), path="AGENT_RULES.md")
        self.assertEqual(self.entry("dsh").get("coverage"), [[1, TOTAL]])

    def test_relative_path_escape_rejected(self):
        outside = self.ws.parent / "outside"
        outside.mkdir(exist_ok=True)
        (outside / "AGENT_RULES.md").write_bytes(GATE_BODY.encode("utf-8"))
        self.post_dsh(self.dsh_response(dsh_wrapped()),
                      path="../outside/AGENT_RULES.md")
        self.assertEqual(self.reads("dsh"), {})

    def test_write_chain_deny_read_allow(self):
        self.assertEqual(self.deny_dsh_write(), "deny")
        self.post_dsh(self.dsh_response(dsh_wrapped()))
        self.assertTrue(self.entry("dsh").get("complete"), self.entry("dsh"))
        self.assertEqual(self.deny_dsh_write(), "")


@unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
class DshAncestorTypes(HookCase):
    """reviewer-1 v2 MF（自 fixer-1 移植）：显式非文本祖先拒绝 dsh 候选。"""

    def test_root_resource_ancestor_rejected(self):
        self.post_dsh({"type": "resource", "content": dsh_wrapped()})
        self.assertEqual(self.reads("dsh"), {})
        self.assertEqual(self.deny_dsh_write(), "deny")

    def test_result_image_ancestor_rejected(self):
        self.post_dsh({"result": {"type": "image",
                                  "content": dsh_wrapped()}})
        self.assertEqual(self.reads("dsh"), {})

    def test_data_null_ancestor_rejected(self):
        self.post_dsh({"data": {"type": None, "content": dsh_wrapped()}})
        self.assertEqual(self.reads("dsh"), {})

    def test_text_typed_ancestor_still_records(self):
        self.post_dsh({"result": {"type": "text",
                                  "content": dsh_wrapped()}})
        self.assertEqual(self.entry("dsh").get("coverage"), [[1, TOTAL]])


class UnmappedTools(HookCase):
    def test_dsh_unmapped_tool_no_evidence(self):
        self.run_hook("post_read", "dsh", tool_name="read_file",
                      tool_input={"file_path": str(self.gate)},
                      tool_response=self.dsh_response(dsh_wrapped()))
        self.assertEqual(self.reads("dsh"), {})


@unittest.skipIf(os.name == "nt", "Codex read evidence is POSIX-only")
class CodexLegacyReads(HookCase):
    def test_stdout_requires_a_string_even_when_blocks_match_disk(self):
        block = {"type": "text", "text": GATE_BODY}
        for index, stdout in enumerate((block, [block], GATE_BODY)):
            with self.subTest(stdout=stdout):
                self.sid = f"codex-stdout-{index}"
                self.run_hook("post_read", "codex", tool_name="Bash",
                              tool_input={"command": "cat AGENT_RULES.md"},
                              tool_response={"exit_code": 0, "stdout": stdout})
                if isinstance(stdout, str):
                    self.assertTrue(self.entry("codex").get("complete"))
                else:
                    self.assertEqual(self.reads("codex"), {})

    def test_normalization_precedes_target_resolution(self):
        import hook

        for response, accepted in (
                ({"exit_code": 0}, False),
                ({"exit_code": 1, "stdout": GATE_BODY}, False),
                ({"stdout": GATE_BODY}, False),
                ({"exit_code": 0, "stdout": GATE_BODY}, True)):
            with self.subTest(response=response):
                calls = []
                normalize = hook.clients.normalize_response
                realpath = os.path.realpath

                def record_normalize(*args):
                    calls.append("normalize")
                    return normalize(*args)

                def record_realpath(path, *args, **kwargs):
                    calls.append("realpath")
                    return realpath(path, *args, **kwargs)

                with (mock.patch.object(hook.clients, "normalize_response", record_normalize),
                      mock.patch.object(hook.os.path, "realpath", record_realpath),
                      mock.patch.object(hook.core, "find_workspace", return_value=None)):
                    hook._record_read(
                        {"hook_event_name": "PostToolUse", "tool_name": "Bash",
                         "session_id": self.sid,
                         "tool_input": {"command": "cat AGENT_RULES.md"},
                         "tool_response": response},
                        "codex", str(self.ws))
                self.assertEqual(calls, ["normalize", "realpath", "realpath"]
                                 if accepted else ["normalize"])


class CodexLegacyStdout(HookCase):
    """reviewer-1 Track 2 MF-3（自 fixer-1 移植的更细颗粒版本）：
    legacy dict stdout 仅字符串；对象/列表即使与磁盘同字节也不授证。"""

    def post_codex(self, response):
        return self.run_hook(
            "post_read", "codex", tool_name="Bash",
            tool_input={"command": "cat AGENT_RULES.md"},
            tool_response=response)

    def deny_codex_write(self):
        patch = "*** Begin Patch\n*** Add File: x.txt\n+x\n*** End Patch"
        return self.decision(self.run_hook(
            "pre_write", "codex", tool_name="apply_patch",
            tool_input={"command": patch}))

    def test_string_stdout_without_positive_status_is_not_ok(self):
        self.post_codex({"stdout": GATE_BODY})
        self.assertEqual(self.reads("codex"), {})

    def test_text_object_stdout_rejected(self):
        self.post_codex({"exit_code": 0,
                         "stdout": {"type": "text", "text": GATE_BODY}})
        self.assertEqual(self.reads("codex"), {})
        self.assertEqual(self.deny_codex_write(), "deny")

    def test_text_block_list_stdout_rejected(self):
        self.post_codex({"exit_code": 0,
                         "stdout": [{"type": "text", "text": GATE_BODY}]})
        self.assertEqual(self.reads("codex"), {})


@unittest.skipIf(os.name == "nt", "D13: Windows reads are unknown")
class CodexPathOrder(HookCase):
    """reviewer-1 Track 2 MF-4（自 fixer-1 移植）：
    unresolved 响应不得解析路径；正向候选 normalize 后才 realpath。"""

    def invoke(self, response):
        import importlib
        from unittest import mock
        hook = importlib.import_module("hook")
        events = []
        original_norm = hook._normalize_read
        original_realpath = os.path.realpath

        def normalize(*args, **kwargs):
            events.append("normalize")
            return original_norm(*args, **kwargs)

        def realpath(*args, **kwargs):
            events.append("realpath")
            return original_realpath(*args, **kwargs)

        payload = {"hook_event_name": "PostToolUse", "session_id": self.sid,
                   "tool_name": "Bash",
                   "tool_input": {"command": "cat AGENT_RULES.md"},
                   "tool_response": response}
        with mock.patch.object(hook, "_normalize_read", side_effect=normalize), \
                mock.patch.object(hook.os.path, "realpath", side_effect=realpath):
            hook._record_read(payload, "codex", str(self.ws))
        return events

    def test_unresolved_does_not_resolve_path(self):
        events = self.invoke({"exit_code": 0})   # missing stdout
        self.assertEqual(events, ["normalize"], events)
        self.assertEqual(self.reads("codex"), {})

    def test_positive_resolves_path_after_normalize(self):
        events = self.invoke({"exit_code": 0, "stdout": GATE_BODY})
        self.assertEqual(events[0], "normalize", events)
        self.assertIn("realpath", events)
        self.assertTrue(self.entry("codex").get("complete"), self.entry("codex"))


class WindowsReadsUnknown(HookCase):
    def test_all_clients_no_evidence_on_windows(self):
        """Track 2 冻结：Windows 下所有 client 读证 unknown（D13 承接）。"""
        import importlib
        from unittest import mock
        sys.path.insert(0, str(HOOKS))
        hook = importlib.import_module("hook")
        payload = {"hook_event_name": "PostToolUse", "session_id": self.sid,
                   "tool_name": "read",
                   "tool_input": {"file_path": str(self.gate)},
                   "tool_response": self.dsh_response(dsh_wrapped())}
        with mock.patch.object(hook.os, "name", "nt"):
            hook._record_read(payload, "dsh", str(self.ws))
        self.assertEqual(self.reads("dsh"), {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
