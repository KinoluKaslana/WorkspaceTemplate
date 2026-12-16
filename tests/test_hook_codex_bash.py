#!/usr/bin/env python3
"""Track 1：Codex 0.177 Bash 字符串读（clean c93bfdb 最小补丁）的进程级回归。

基线事实（PROBE-CODEX-0177 + ADVISOR-PROBE-RECONCILE）：Codex CLI 0.177 的 hooks
只把 shell 调用报告为 ``tool_name="Bash"``，``tool_response`` 是纯 stdout/stderr
字符串；``tool_input`` 只有 ``command``（workdir 丢失）。本文件用真实 hook.py
子进程 + 临时工作区验证最小补丁：``cat`` 与 ``sed -n`` 的纯字符串 response 都按
原文做内容锚定；不跑 json_text、不把字符串当 envelope、不合成 exit_code=0/ok；
dict ``{exit_code, stdout}`` 兼容路径保留；exec/exec_command 不授证（Track 1 不
支持）；模板代码不出现传输层厂商名。

运行：``python3 -m unittest tests.test_hook_codex_bash -q``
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

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / ".workspace" / "hooks"
PY = sys.executable
TOOL = "apply" + "_patch"

sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(ROOT / "scripts"))
import gate_core as core  # noqa: E402
import osnorm  # noqa: E402

GATE_BODY = "# 通用 Workspace Agent 规则\n\n测试夹具\n"

JSON_LINE_GATE = '第一行\n{"a": 1}\n第三行\n'

FIVE_FIELD_GATE = ('第一行\n{"chunk_id": "a716de", "wall_time_seconds": 0.00002, '
                   '"exit_code": 0, "original_token_count": 9, '
                   '"output": "# 通用 Workspace Agent 规则"}\n第三行\n')


class HookCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="r6a-track1-")
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name) / "ws"
        (self.ws / ".workspace").mkdir(parents=True)
        shutil.copytree(HOOKS, self.ws / ".workspace" / "hooks")
        (self.ws / "scripts").mkdir(parents=True)
        for name in ("osnorm.py", "local_state.py"):
            shutil.copy2(ROOT / "scripts" / name, self.ws / "scripts" / name)
        (self.ws / ".workspace" / "bootstrap.json").write_text(
            '{"schema_version": 1, "workspace_status": "active"}')
        self.sid = "r6a-track1-" + self._testMethodName
        self.gate = self.ws / "AGENT_RULES.md"
        self.write_gate(GATE_BODY)

    def write_gate(self, body: str) -> None:
        (self.ws / "AGENT_RULES.md").write_bytes(body.encode("utf-8"))

    def run_hook(self, event: str, **fields) -> subprocess.CompletedProcess:
        payload = {"cwd": str(self.ws), "session_id": self.sid,
                   "hook_event_name": "PostToolUse" if event.startswith("post")
                   else "PreToolUse", **fields}
        env = {**os.environ, "GATE_CLIENT": "codex", "PYTHONDONTWRITEBYTECODE": "1"}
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

    def reads(self) -> dict:
        state = core.load_state(str(self.ws), "codex",
                                core.scoped_id(self.sid, None))
        return state.get("reads", {})

    def gate_entry(self) -> dict:
        return self.reads().get(core.reads_key(str(self.ws), core.GATE_FILE), {})

    def post_bash(self, cmd: str, response, tool: str = "Bash",
                  event: str = "post_bash") -> subprocess.CompletedProcess:
        return self.run_hook(event, tool_name=tool,
                             tool_input={"command": cmd},
                             tool_response=response)

    def patch(self) -> str:
        return "*** Begin Patch\n*** Add File: x.txt\n+x\n*** End Patch"


@unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
class CodexBashStringReads(HookCase):
    def test_cat_plain_string_records_full(self):
        """T1：原生 Bash cat 全文 + 纯字符串 response → 记 complete，内容锚定。"""
        raw = self.gate.read_bytes().decode("utf-8")
        self.post_bash("cat AGENT_RULES.md", raw)
        entry = self.gate_entry()
        self.assertTrue(entry.get("complete"), entry)
        total = len(self.gate.read_bytes().split(b"\n"))
        self.assertEqual(entry.get("coverage"), [[1, total]], entry)

    def test_cat_json_line_records_raw(self):
        """T2：cat 读到第 2 行为 `{"a":1}` 的全文 → 记；不因 JSON 解析丢证。"""
        self.write_gate(JSON_LINE_GATE)
        self.post_bash("cat AGENT_RULES.md", JSON_LINE_GATE)
        entry = self.gate_entry()
        self.assertTrue(entry.get("complete"), entry)

    def test_cat_five_field_envelope_line_records_raw(self):
        """T3：cat 读到完整五字段 envelope 同形行 → 仍按 raw 原文记，不解析。"""
        self.write_gate(FIVE_FIELD_GATE)
        self.post_bash("cat AGENT_RULES.md", FIVE_FIELD_GATE)
        entry = self.gate_entry()
        self.assertTrue(entry.get("complete"), entry)

    def test_cat_empty_or_stderr_not_recorded(self):
        """T4：cat 空串 / stderr 文本 → 不记读（内容锚定拒绝）。"""
        for response in ("", "cat: AGENT_RULES.md: No such file or directory\n"):
            with self.subTest(response=response):
                self.post_bash("cat AGENT_RULES.md", response)
                self.assertEqual(self.reads(), {})

    def test_cat_partial_body_not_recorded_and_write_denied(self):
        """T4：cat 只返回部分正文 → 不记读；后续写前 deny。"""
        raw = self.gate.read_bytes().decode("utf-8")
        self.post_bash("cat AGENT_RULES.md", raw.split("\n")[0] + "\n")
        self.assertEqual(self.reads(), {})
        deny = self.run_hook("pre_write", tool_name=TOOL,
                             tool_input={"command": self.patch()})
        self.assertEqual(self.decision(deny), "deny")

    def test_sed_json_line_records_exact_interval(self):
        """T5：sed -n 2,2p + 第 2 行为 JSON → 记 [[2,2]]（原文，不解析）。"""
        self.write_gate(JSON_LINE_GATE)
        self.post_bash("sed -n 2,2p AGENT_RULES.md", '{"a": 1}\n')
        entry = self.gate_entry()
        self.assertEqual(entry.get("coverage"), [[2, 2]], entry)

    def test_sed_plain_interval_still_records(self):
        """T5：普通 sed 区间仍记（baseline 既有行为，防回退）。"""
        lines = ["line %d" % i for i in range(1, 6)]
        self.write_gate("\n".join(lines) + "\n")
        self.post_bash("sed -n 1,2p AGENT_RULES.md", "line 1\nline 2\n")
        entry = self.gate_entry()
        self.assertEqual(entry.get("coverage"), [[1, 2]], entry)

    def test_sed_wrong_interval_content_not_recorded(self):
        """T6：sed 返回错正文/错区间 → 不记。"""
        self.write_gate(JSON_LINE_GATE)
        self.post_bash("sed -n 2,2p AGENT_RULES.md", "完全不对\n")
        self.assertEqual(self.reads(), {})

    def test_sed_error_text_not_recorded(self):
        """T6：sed 只返回错误文本 → 不记。"""
        self.post_bash("sed -n 2,2p AGENT_RULES.md",
                       "sed: can't read AGENT_RULES.md\n")
        self.assertEqual(self.reads(), {})

    def test_cat_dict_response_still_records(self):
        """T7：dict {exit_code:0, stdout} 兼容路径不回退。"""
        raw = self.gate.read_bytes().decode("utf-8")
        self.post_bash("cat AGENT_RULES.md", {"exit_code": 0, "stdout": raw})
        entry = self.gate_entry()
        self.assertTrue(entry.get("complete"), entry)


@unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
class CodexBashWriteChain(HookCase):
    def test_unread_deny_cat_allow_revision_revoke(self):
        """T8：未读 deny → 完整 cat 后 allow → 修订后撤销。"""
        deny = self.run_hook("pre_write", tool_name=TOOL,
                             tool_input={"command": self.patch()})
        self.assertEqual(self.decision(deny), "deny")
        raw = self.gate.read_bytes().decode("utf-8")
        self.post_bash("cat AGENT_RULES.md", raw)
        self.assertTrue(self.gate_entry().get("complete"), self.gate_entry())
        allow = self.run_hook("pre_write", tool_name=TOOL,
                              tool_input={"command": self.patch()})
        self.assertEqual(self.decision(allow), "")
        self.write_gate(raw + "\n<!-- bump -->\n")
        deny2 = self.run_hook("pre_write", tool_name=TOOL,
                              tool_input={"command": self.patch()})
        self.assertEqual(self.decision(deny2), "deny")


@unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
class CodexBashCompat(HookCase):
    def test_transport_shaped_string_event_records_same(self):
        """T9：传输层同形事件（client=codex, tool_name=Bash, tool_response=str）
        与原生同样记；模板代码不出现传输层厂商名。"""
        raw = self.gate.read_bytes().decode("utf-8")
        self.post_bash("cat AGENT_RULES.md", raw)
        entry = self.gate_entry()
        self.assertTrue(entry.get("complete"), entry)
        hook_src = (self.ws / ".workspace" / "hooks" / "hook.py").read_bytes()
        vendor = b"pa" + b"seo"
        self.assertNotIn(vendor, hook_src)

    def test_exec_tool_names_not_recorded(self):
        """T10：tool_name=exec/exec_command → 不记（Track 1 不支持，不报错）。"""
        raw = self.gate.read_bytes().decode("utf-8")
        for tool in ("exec", "exec_command"):
            with self.subTest(tool=tool):
                self.post_bash("cat AGENT_RULES.md", raw, tool=tool,
                               event="post_read")
                self.assertEqual(self.reads(), {}, tool)


@unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
class CodexBashRelativeCwd(HookCase):
    """Track 1 v2：相对 cwd 无读证（不得用 hook 进程目录补绝对执行目录）。"""

    def post_with_cwd(self, cwd_value: str) -> subprocess.CompletedProcess:
        raw = self.gate.read_bytes().decode("utf-8")
        payload = {"cwd": cwd_value, "session_id": self.sid,
                   "hook_event_name": "PostToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "cat AGENT_RULES.md"},
                   "tool_response": raw}
        env = {**os.environ, "GATE_CLIENT": "codex", "PYTHONDONTWRITEBYTECODE": "1"}
        proc = osnorm.run_text(
            [PY, "-B", str(self.ws / ".workspace/hooks/hook.py"), "post_bash"],
            input=json.dumps(payload), env=env, cwd=str(self.ws), timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def deny_write(self) -> None:
        deny = self.run_hook("pre_write", tool_name=TOOL,
                             tool_input={"command": self.patch()})
        self.assertEqual(self.decision(deny), "deny")

    def test_dot_cwd_relative_cat_no_evidence_and_deny(self):
        """v2：cwd="." + 相对 cat + 完整匹配正文 → 无读证 + 写前 deny。

        三态：干净基线拒绝；Track 1 v1 记 [[1,total]] complete + allow
        （_session 用 hook 进程目录补成绝对）；v2 无读证 + deny。
        """
        self.post_with_cwd(".")
        self.assertEqual(self.reads(), {})
        self.deny_write()

    def test_parent_relative_cwd_relative_cat_no_evidence_and_deny(self):
        """v2：cwd="../<tmp>" + 相对 cat + 完整匹配正文 → 无读证 + deny。"""
        self.post_with_cwd(".." + os.sep + self.ws.name)
        self.assertEqual(self.reads(), {})
        self.deny_write()

    def test_absolute_cwd_relative_cat_records(self):
        """v2 正例：可信绝对 cwd 下的相对 cat 保留。"""
        self.post_with_cwd(str(self.ws))
        entry = self.gate_entry()
        self.assertTrue(entry.get("complete"), entry)


class CwdFullyQualified(unittest.TestCase):
    """Track 1 v3：_cwd_fully_qualified 的 POSIX 词法矩阵。

    v5b（§9.4 停止规则）：Windows 路径分类移出 Track 1（Windows 读证关闭，
    见 CodexBashPlatform）；本矩阵只保留显式 windows=False 的 POSIX 判定。
    """

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "track1_hook", str(HOOKS / "hook.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.hook = module

    def test_posix_matrix(self):
        qualify = self.hook._cwd_fully_qualified
        self.assertFalse(qualify(".", windows=False))
        self.assertFalse(qualify("../tmp", windows=False))
        self.assertTrue(qualify("/tmp", windows=False))


class ReadTargetKind(unittest.TestCase):
    """Track 1 v4：_read_target_kind 的 POSIX 读目标分类矩阵。

    v5b（§9.4）：Windows 分类移出 Track 1；本矩阵只保留显式 windows=False
    的 POSIX 判定（qualified/relative）。
    """

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "track1_hook", str(HOOKS / "hook.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.hook = module

    def test_posix_matrix(self):
        kind = self.hook._read_target_kind
        self.assertEqual(kind("team/file", windows=False), "relative")
        self.assertEqual(kind("/team/file", windows=False), "qualified")


class CodexBashPlatform(unittest.TestCase):
    """Track 1 v5b（§9.4 停止规则）：Windows → unknown（无读证），POSIX 正常。

    Windows 命名空间/UNC/盘符分类测试移出 Track 1（D13 参考）。
    """

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "track1_hook", str(HOOKS / "hook.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.hook = module

    def test_windows_unsupported(self):
        self.assertIs(self.hook._codex_bash_read_supported(windows=True), False)

    def test_posix_supported(self):
        self.assertIs(self.hook._codex_bash_read_supported(windows=False), True)




@unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
class CodexBashRealTarget(HookCase):
    """Track 1 v5/v5b：读证目标用 realpath 归属（symlink / .. / 根 cwd）。"""

    def mini_workspace(self, base: Path, rel_dir: str) -> Path:
        ws_dir = base / rel_dir
        (ws_dir / ".workspace").mkdir(parents=True)
        (ws_dir / ".workspace" / "bootstrap.json").write_text(
            '{"schema_version": 1, "workspace_status": "active"}')
        shutil.copytree(HOOKS, ws_dir / ".workspace" / "hooks")
        (ws_dir / "scripts").mkdir()
        for name in ("osnorm.py", "local_state.py"):
            shutil.copy2(ROOT / "scripts" / name, ws_dir / "scripts" / name)
        (ws_dir / "AGENT_RULES.md").write_bytes(self.gate.read_bytes())
        return ws_dir

    def gate_entry_at(self, ws_dir: Path) -> dict:
        state = core.load_state(str(ws_dir), "codex",
                                core.scoped_id(self.sid, None))
        return state.get("reads", {}).get(
            core.reads_key(str(ws_dir), core.GATE_FILE), {})

    def post_with_cwd(self, cwd_value: str, command: str) -> subprocess.CompletedProcess:
        raw = self.gate.read_bytes().decode("utf-8")
        payload = {"cwd": cwd_value, "session_id": self.sid,
                   "hook_event_name": "PostToolUse", "tool_name": "Bash",
                   "tool_input": {"command": command},
                   "tool_response": raw}
        env = {**os.environ, "GATE_CLIENT": "codex", "PYTHONDONTWRITEBYTECODE": "1"}
        proc = osnorm.run_text(
            [PY, "-B", str(self.ws / ".workspace/hooks/hook.py"), "post_bash"],
            input=json.dumps(payload), env=env, cwd=str(self.ws), timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def test_symlink_to_other_governance_file_records_real_target(self):
        """v5：symlink 指向另一治理文件（同字节，cwd 内子工作区）→ 记 real
        目标，不记词法目标。"""
        other = self.mini_workspace(self.ws, "other")
        (self.ws / "alias.md").symlink_to(other / "AGENT_RULES.md")
        raw = self.gate.read_bytes().decode("utf-8")
        self.post_bash("cat alias.md", raw)
        entry = self.gate_entry_at(other)
        self.assertTrue(entry.get("complete"), entry)
        self.assertEqual(self.reads(), {})

    def test_parent_escape_target_not_recorded_and_deny(self):
        """v5/v5b：`..` 逃出 cwd 的相对读（同字节治理文件在外层工作区）→ 不记 + deny。"""
        outside = self.mini_workspace(self.ws.parent, "outside")
        raw = self.gate.read_bytes().decode("utf-8")
        self.post_bash("cat ../outside/AGENT_RULES.md", raw)
        self.assertEqual(self.reads(), {})
        self.assertEqual(self.gate_entry_at(outside), {})
        deny = self.run_hook("pre_write", tool_name=TOOL,
                             tool_input={"command": self.patch()})
        self.assertEqual(self.decision(deny), "deny")

    def test_symlink_parent_combo_records_real_target(self):
        """v5b：symlink+`..` 组合按文件系统解析顺序归到 real 目标（samefile）。

        夹具：ws/outer-sym → ws/b/c（嵌套真实目录）；读目标
        `outer-sym/../AGENT_RULES.md`。词法折叠 → ws/AGENT_RULES.md；文件系统
        解析 → ws/b/AGENT_RULES.md（真实 shell 同目标）。三态：v5 先 normpath
        折叠记本工作区账本（错误归属）；v5b 按原始路径 realpath 记 ws/b 账本。
        """
        inner = self.mini_workspace(self.ws, "b")
        (inner / "c").mkdir()
        (self.ws / "outer-sym").symlink_to(inner / "c")
        raw = self.gate.read_bytes().decode("utf-8")
        self.post_bash("cat outer-sym/../AGENT_RULES.md", raw)
        entry = self.gate_entry_at(inner)
        self.assertTrue(entry.get("complete"), entry)
        self.assertEqual(self.reads(), {})

    def test_root_cwd_absolute_and_relative_targets_record(self):
        """v5b：根 cwd `/` 下有效绝对/相对子路径正常记（commonpath 根安全）。

        三态：v5 对已带分隔符的真实 cwd 再拼 os.sep → `//` 前缀，绝对与相对
        均被拒（reviewer-1 v5 必修 3）；v5b 绝对路径直接 realpath、相对路径
        commonpath([real, "/"]) == "/" → 记。
        """
        rel_from_root = str(self.gate).lstrip(os.sep)
        self.post_with_cwd("/", "cat " + rel_from_root)
        entry = self.gate_entry()
        self.assertTrue(entry.get("complete"), entry)
        self.post_with_cwd("/", "cat '%s'" % str(self.gate))
        self.assertTrue(self.gate_entry().get("complete"), self.gate_entry())

    def test_plain_relative_and_absolute_positives_keep_recording(self):
        """v5/v5b：普通相对/绝对正例在 realpath 归属下不回退。

        绝对目标命令对路径加引号（'cat '<path>''，单引号形态 literal 解析器
        可接受）；反斜杠 Windows 盘符路径不做 POSIX 命令测试（Windows 已
        unknown）。
        """
        raw = self.gate.read_bytes().decode("utf-8")
        self.post_bash("cat AGENT_RULES.md", raw)
        entry = self.gate_entry()
        self.assertTrue(entry.get("complete"), entry)
        self.post_bash("cat '%s'" % str(self.gate), raw)
        self.assertTrue(self.gate_entry().get("complete"), self.gate_entry())


if __name__ == "__main__":
    unittest.main(verbosity=2)
