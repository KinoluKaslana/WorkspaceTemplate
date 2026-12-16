"""pwsh 写形态识别（dsh 在 Windows 上的 `pwsh` 工具）。

Windows 实测（2026-11-02，Windows PowerShell 5.1，经 win-host 远程执行）：
下列写法在真机上**都真的创建了文件**（f1–f9 + src.txt），因此都必须在未读状态被拦：
Set-Content / Out-File / Add-Content / New-Item -Value / `>` / `>>` / Tee-Object /
[IO.File]::WriteAllText / Copy-Item。

`cmd /c …` 因本机 PATH 命中 msys64 的 cmd，**未能实测成文件**：分类器仍按写意图拦，
但这里只断言「拦」，不断言「已验证会写」。`Set-Item` 实测 `NotSupported`（不写文件），
所以不断言 deny，而是断言 allow。
P11–P14 只读或无关命令 allow
P15 解释器（iex）在写意图不明时 fail-closed（deny）
"""
import json
import os

os.environ.setdefault("PYTHONUTF8", "1")   # 子进程 stdio 统一 UTF-8（Windows 默认不是）
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import osnorm  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / ".workspace" / "hooks"

WRITE_CMDS = [
    "Set-Content -Path 'f1.txt' -Value 'hi'",
    "'hi' | Out-File -FilePath 'f2.txt'",
    "Add-Content -Path 'f3.txt' -Value 'hi'",
    "New-Item -Path 'f4.txt' -ItemType File -Value 'hi' -Force",
    "'hi' > 'f5.txt'",
    "'hi' >> 'f6.txt'",
    "'hi' | Tee-Object -FilePath 'f7.txt'",
    "[IO.File]::WriteAllText('f8.txt','hi')",
    "Copy-Item 'src.txt' 'f9.txt'",
    'cmd /c "echo hi > f10.txt"',
]
ALLOW_CMDS = ["Get-Content 'f1.txt'", "ls", "Get-ChildItem -File", "Measure-Object",
              "2>&1 | Out-Null",
              "Get-Content AGENT_RULES.md # > AGENT_RULES.md",
              "Write-Output 'x > AGENT_RULES.md'",
              "Get-Content AGENT_RULES.md | Select-String 'Set-Content'"]

# 别名 / 脚本块 / .NET 写对象：不识别即绕过（与上面等价）；cmd 内层未在 Windows 实测
BYPASS_CMDS = [
    "sc f11.txt hi",
    "ac f12.txt hi",
    "cp src.txt f13.txt",
    "mv f11.txt f14.txt",
    "New-Object System.IO.StreamWriter('f16.txt')",
    "[IO.File]::OpenWrite('f17.txt')",
    # cmd 内层：分类器按写意图拦；本机 PATH 命中 msys64 的 cmd，Windows 上未能实测成文件
    'cmd /c "copy src.txt f18.txt"',
    'cmd /c "type nul > f19.txt"',
    "& 'Set-Content' -Path f20.txt -Value x",
    "1 | % { Set-Content -Path f21.txt -Value x }",
    "foreach ($i in 1..2) { Add-Content f22.txt $i }",
    # 换行分隔的第二条命令（多行脚本）
    "Get-Content AGENT_RULES.md\nSet-Content -Path f25.txt -Value x",
    # .NET 写 API 小写（PowerShell 不区分大小写）
    "[io.file]::writealltext('f26.txt','x')",
]


class PwshWrites(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"
        (self.ws / ".workspace").mkdir(parents=True)
        shutil.copytree(HOOKS, self.ws / ".workspace" / "hooks")
        # R41：hooks 经装载器使用 scripts/osnorm.py —— 实例 fixture 必须带上，否则 fail-closed。
        (self.ws / "scripts").mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "scripts" / "osnorm.py", self.ws / "scripts" / "osnorm.py")
        # 治理文件按 **LF** 落到 fixture：门禁的内容锚定是**字节级全等**，且政策明确
        # 「行尾规范化差异按不可判定处理，不做哈希前归一化」（gate_core.py 模块头）。
        # 仓库用 `.gitattributes: * text=auto eol=lf` 钉死 LF，所以 LF 才是被支持的
        # 配置；若把 CRLF 检出原样拷进来，测到的是「检出事故」而不是判据 —— 在 Windows
        # 上表现为 `test_after_full_read_write_is_allowed` 假红（deny != allow）。
        rules = (ROOT / "AGENT_RULES.md").read_bytes().replace(b"\r\n", b"\n")
        (self.ws / "AGENT_RULES.md").write_bytes(rules)
        osnorm.write_text(self.ws / ".workspace" / "bootstrap.json", json.dumps({"workspace_status": "active", "python": {"mode": "mcp"},
                        "template": {"source_repo": "https://example.invalid/t"}}), newline="lf")

    def tearDown(self):
        self.tmp.cleanup()

    def decision(self, command: str):
        payload = {"client": "dsh", "dsh_tool": "pwsh", "hook_event_name": "PreToolUse",
                   "session_id": "pwsh-case", "cwd": str(self.ws), "tool_name": "Bash",
                   "tool_input": {"command": command}}
        p = osnorm.run_text([sys.executable, str(self.ws / ".workspace/hooks/hook.py"), "pre_bash"], input=json.dumps(payload), env={**os.environ, "GATE_CLIENT": "dsh"}, cwd=self.ws, errors="strict")
        out = p.stdout.strip()
        if not out:
            return "allow", ""
        data = json.loads(out)
        hso = data.get("hookSpecificOutput", {})
        return hso.get("permissionDecision", "allow"), hso.get("permissionDecisionReason", "")

    def test_writes_are_denied(self):
        for cmd in WRITE_CMDS:
            with self.subTest(cmd=cmd):
                decision, reason = self.decision(cmd)
                self.assertEqual(decision, "deny", f"{cmd} -> {decision}")
                self.assertIn("守门", reason)

    def test_bypass_forms_are_denied(self):
        for cmd in BYPASS_CMDS:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decision(cmd)[0], "deny", cmd)

    def test_reads_are_allowed(self):
        for cmd in ALLOW_CMDS:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decision(cmd)[0], "allow", cmd)

    def test_interpreter_fails_closed(self):
        decision, reason = self.decision("iex (Get-Content x.ps1)")
        self.assertEqual(decision, "deny")
        self.assertIn("无法静态确定", reason)

    @unittest.skipIf(os.name == "nt", "D13: Windows read evidence is unknown")
    def test_after_full_read_write_is_allowed(self):
        raw = osnorm.read_text(self.ws / "AGENT_RULES.md", bom=False, newline="preserve")
        lines = raw.split("\n")
        physical = len(lines) - 1 if raw.endswith("\n") else len(lines)
        numbered = "\n".join(f"{i + 1}: {l}" for i, l in enumerate(lines[:physical]))
        target = str(self.ws / "AGENT_RULES.md")
        text = (f"<path>{target}</path>\n<type>file</type>\n<content>\n{numbered}\n\n"
                f"(End of file - total {physical} lines)\n</content>")
        post = {"client": "dsh", "hook_event_name": "PostToolUse", "session_id": "pwsh-case",
                "cwd": str(self.ws), "tool_name": "read",
                "tool_input": {"file_path": target, "offset": 1, "limit": physical},
                "tool_response": {"isError": False, "content": [{"type": "text", "text": text}]}}
        osnorm.run_text([sys.executable, str(self.ws / ".workspace/hooks/hook.py"), "post_read"], input=json.dumps(post), env={**os.environ, "GATE_CLIENT": "dsh"}, cwd=self.ws, errors="strict")
        decision, reason = self.decision("Set-Content -Path 'after.txt' -Value 'hi'")
        self.assertEqual(decision, "allow", f"完整读取治理文件后仍被拦（{reason}）")


if __name__ == "__main__":
    unittest.main(verbosity=2)
