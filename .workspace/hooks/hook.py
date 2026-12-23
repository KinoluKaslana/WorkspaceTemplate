#!/usr/bin/env python3
"""Unified Claude Code/Codex workspace-gate hook adapter."""
from __future__ import annotations

import io
import json
import ntpath
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import gate_core as core
import wtarget
import cc_transcript
import clients
import osnorm_loader as _osnorm_loader


PATCH_HEADER = re.compile(r"\*\*\* (?:(?:Update|Add|Delete) File|Move to): (.+)")


class _PatchParseError(ValueError):
    """写目标无法静态确定（可读 deny）：文案原样输出，不包装成「内部错误」。

    覆盖两类来源：① Bash 里的显式 `apply_patch` 形态不可解析；② 原生
    `apply_patch` / `Write` / `Edit` 的 payload 本身缺字段或形态不合规。
    两者对模型都是「改法明确」的错误，因此必须给出可执行文案（R102/R103）。
    """


def _deny(reason: str, *, ws=None, client=None, sid=None, tool=None, targets=None,
          tool_use_id: str = "", code: str = "") -> None:
    """拒绝 + 一条 report-only 的 `gate-deny` 审计（v2.8.5）。

    拒绝证据此前只存在于客户端转录；审计里补一条，才能在 audit-<client>.jsonl
    里独立核验（作用域键含 .agent_id，子 agent 的拒绝不会记到父账户）。
    审计失败绝不影响 deny 输出。
    """
    if ws and client and sid:
        try:
            core.append_audit_event(ws, client, sid, {
                "type": "gate-deny",
                "tool": tool,
                "tool_use_id": tool_use_id,
                "targets": [str(t) for t in (targets or [])][:8],
                "reason_head": reason[:160],
                "reason_digest": core.sha256_hex(reason.encode("utf-8"))[:16],
            })
        except Exception:
            pass
    if code:
        reason = f"[workspace-gate:{code}] " + reason
    _emit_json({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }})


def _context(text: str, event_name: str) -> None:
    _emit_json({"hookSpecificOutput": {
        "hookEventName": event_name,
        "additionalContext": text,
    }})


def _init_coach_text(ws: str, sid: str) -> str | None:
    """R2@3.8.7：feature flag 默认关；任何失败都不阻断 hook。"""
    try:
        import init_coach
    except ImportError:
        return None
    try:
        return init_coach.context_for(Path(ws), sid)
    except Exception:                      # noqa: BLE001 - advisory，绝不阻断
        return None


def _emit_json(payload: dict) -> None:
    _osn().emit_stdout(json.dumps(payload, ensure_ascii=False) + "\n")


def _osn(ws_root=None) -> Any:
    """经装载器取 osnorm（**禁止裸 import**）。已装载时只做 N1 指纹复核。"""
    return _osnorm_loader.load(ws_root)


def _payload_ws_root(data: dict) -> str | None:
    """候选 ② 的 `ws_root`：payload 的 `cwd` 所属工作区根（找不到退回 cwd 本身）。

    payload 解析之后才有 cwd，所以 ② 只能在
    请求期算——这是 v1 把「三级解析」写成 import 期一次性解决时踩的坑（E1）。
    """
    cwd = data.get("cwd")
    if not isinstance(cwd, str) or not cwd.strip():
        return None
    try:
        cwd = _event_cwd(cwd)
    except (OSError, ValueError):
        return None
    try:
        return core.find_workspace(cwd) or cwd
    except Exception:  # 找根失败仍可用 cwd 试 ②
        return cwd


def _read_payload() -> Any:
    module = _osnorm_loader.bootstrap_module()
    if module is not None:
        return json.loads(module.read_stdin_text())

    # 配套模块缺失时先探测 cwd 来定位候选 ②。判定只使用经 osnorm 重读的原始字节。
    stream = sys.stdin
    raw = stream.buffer.read()
    hint = json.loads(raw.decode(stream.encoding or "utf-8", "replace") if stream.isatty() else raw)
    module = _osn(_payload_ws_root(hint) if isinstance(hint, dict) else None)
    return json.loads(module._read_stdin_text(io.BytesIO(raw)))


def _osnorm_unavailable(event: str, exc: "_osnorm_loader.OsnormUnavailable") -> None:
    """fail-closed 包络（§2.3）：写前事件 deny，其余只 advisory；纯 ASCII + rc=0。

    字段与 `_deny`（`hook.py` 顶部 PreToolUse 包络）逐字同构：`hookSpecificOutput` 下
    `hookEventName="PreToolUse"` / `permissionDecision="deny"` / `permissionDecisionReason`。
    `reason` 里的稳定标记（`osnorm-unavailable` + `<reason>`）是测试判死分支的依据。
    """
    detail = f"（{exc.reason}）" + (f"：{exc.detail}" if exc.detail else "")
    reason = "[workspace-gate:osnorm-unavailable] hooks 无法装载 osnorm" + detail
    if event in ("pre_write", "pre_bash"):
        payload = {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}
    else:
        payload = {"systemMessage": reason}
    # 不经任何编码判断：ASCII 转义 + 字节写，rc 恒 0。
    sys.stdout.buffer.write((json.dumps(payload, ensure_ascii=True) + "\n").encode("ascii"))
    sys.stdout.buffer.flush()


def _client(data: dict) -> str:
    explicit = data.get("client")
    if explicit in ("cc", "codex", "dsh"):
        return explicit
    tool = str(data.get("tool_name", ""))
    if tool in ("apply_patch", "Bash") or isinstance(data.get("turn_id"), str):
        return "codex"
    if isinstance(data.get("model"), str):
        return "codex"
    return "cc"


def _device_namespace(value: str) -> bool:
    """``\\\\?\\`` / ``\\\\.\\`` 设备命名空间前缀（DOS device / 扩展 UNC 路径）。

    Track 1 不处理这类非普通用户读路径，一律 fail-closed。
    """
    return value.replace("/", "\\")[:4] in ("\\\\?\\", "\\\\.\\")


def _unc_complete(drive: str) -> bool:
    """UNC 卷必须 server + share：去掉前两个分隔符后至少两个非空段。"""
    body = drive[2:].replace("\\", "/")
    return len([part for part in body.split("/") if part]) >= 2


def _cwd_fully_qualified(value: str, windows: bool | None = None) -> bool:
    """原始 cwd 是否「完全限定」——不依赖进程当前目录/盘符。

    POSIX：``os.path.isabs``。Windows：盘符 + 分隔符（``C:\\…`` / ``C:/…``）
    或**完整**普通 UNC（``\\\\server\\share\\…`` / ``//server/share/…``，必须
    server + share）；拒绝 ``\\foo``、``/foo``、``C:foo`` 等依赖当前盘符的
    单斜杠形态、缺共享名的 ``\\server`` / ``//server/``，以及 ``\\\\?\\`` /
    ``\\\\.\\`` 设备命名空间（``ntpath.splitdrive`` 判定；Python 3.10–3.12 的
    ``os.path.isabs`` 对这类输入返回 True，不可用作守卫）。``windows=None``
    按运行平台判定；纯函数，可注入平台做词法矩阵测试。
    """
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return os.path.isabs(value)
    if _device_namespace(value):
        return False  # v5：扩展/设备 UNC 一律拒绝
    drive, tail = ntpath.splitdrive(value)
    if not drive:
        return False
    if drive[:1] in ("\\", "/"):
        return _unc_complete(drive)  # v4：UNC 必须 server + share
    return bool(tail) and tail[0] in ("\\", "/")


def _read_target_kind(value: str, windows: bool | None = None) -> str:
    """Codex Bash 读目标三分类（不依赖 hook 进程目录/盘符）。

    - ``qualified``：完全限定（POSIX 绝对；Windows 盘符+分隔符或完整普通 UNC）；
    - ``relative``：普通相对（不以分隔符开头、无盘符前缀），按事件 cwd 拼接；
    - ``unresolvable``：根相对（``\\x`` / ``/x``）、盘符相对（``C:x``）、
      不完整 UNC、``\\\\?\\`` / ``\\\\.\\`` 设备命名空间——不得交给
      ``_absolute`` 用进程目录/盘符解析。
    """
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return "qualified" if os.path.isabs(value) else "relative"
    if _device_namespace(value):
        return "unresolvable"  # v5：扩展/设备 UNC 一律拒绝
    drive, tail = ntpath.splitdrive(value)
    if drive:
        if drive[:1] in ("\\", "/"):
            return "qualified" if _unc_complete(drive) else "unresolvable"
        return "qualified" if (bool(tail) and tail[0] in ("\\", "/")) \
            else "unresolvable"
    if value[:1] in ("\\", "/"):
        return "unresolvable"
    return "relative"


def _codex_bash_read_supported(windows: bool | None = None) -> bool:
    """Codex Bash 读证是否支持当前平台。

    Track 1 v5b（§9.4 停止规则）：Windows 读证关闭——string/dict 同径在路径
    解析前即无证据，Windows 路径细节移交 D13；POSIX 正常授证。
    ``windows=None`` 按运行平台判定；纯函数可注入平台做测试。
    """
    if windows is None:
        windows = os.name == "nt"
    return not windows


def _event_cwd(cwd: str) -> str:
    """Use the same lexical event cwd for live hooks and offline evidence."""
    return os.path.abspath(os.path.expanduser(cwd))


def _session(data: dict) -> tuple[str, str]:
    """返回 (作用域键, cwd)。作用域键 = session；子 agent 再拼 `.agent_id`。

    v2.7.0：CC 的主线程与子 agent 共用同一 session_id（实测），只看 session
    会把子 agent 的读写并进父会话；把 agent_id 并入键后各自独立记账。
    """
    sid = data.get("session_id")
    cwd = data.get("cwd")
    if not isinstance(sid, str) or not sid or not isinstance(cwd, str) or not cwd:
        raise ValueError("missing session identity")
    # Track 1 v2/v3：保留原始 cwd 是否「完全限定」的证据。abspath 会用 hook
    # 进程目录/盘符把相对或盘符依赖的 cwd 补成绝对，Codex Bash 读证不得以该
    # 合成目录为准（相对/盘符依赖读无可信执行目录 → 无读证）。
    data["_cwd_was_abs"] = _cwd_fully_qualified(cwd)
    return core.scoped_id(sid, data.get("agent_id")), _event_cwd(cwd)


def _absolute(path: object, cwd: str) -> str:
    if not isinstance(path, str) or not path.strip():
        raise _PatchParseError(
            "写入目标路径缺失或为空，无法确定要写哪个文件；"
            "请在 Write/Edit 的 file_path 或 apply_patch 的文件头给出明确路径")
    value = os.path.expanduser(path.strip())
    if not os.path.isabs(value):
        value = os.path.join(cwd, value)
    return os.path.normpath(os.path.abspath(value))


def _write_targets(data: dict, client: str, cwd: str) -> list[str]:
    inp = data.get("tool_input")
    if not isinstance(inp, dict):
        raise _PatchParseError(
            "tool_input 缺失或不是对象，无法确定写入目标；"
            "请单独调用写入工具（不要与其他调用合并）")
    # Branch on payload shape, not client: a Bash-dispatched apply_patch (cc or
    # codex) is reassigned to tool_input={"command": <patch>}, while CC's native
    # Write/Edit carries file_path. This keeps a CC Bash patch parseable without
    # moving its ledger off client="cc" (its read evidence is recorded under cc).
    if client == "dsh":
        # dsh（DeepSeek Harness）：写工具实参名未在真实回合中验证，按已知候选
        # （file_path / path）容错读取；两者都缺即拒绝，不猜目标。
        path = inp.get("file_path") or inp.get("path")
        if not isinstance(path, str) or not path.strip():
            raise _PatchParseError(
                "dsh 写工具未提供可识别的目标路径（file_path / path 均为空）；"
                "请单独调用写入工具并给出明确路径")
        return [_absolute(path, cwd)]
    if "command" in inp:
        patch = inp.get("command")
        if not isinstance(patch, str):
            raise _PatchParseError(
                "apply_patch 的 command 不是字符串，无法确定写入目标；"
                "请把 patch 作为带引号的 heredoc 传入")
        lines = patch.splitlines()
        if not lines or lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
            raise _PatchParseError(
                "apply_patch 必须包含完整的 `*** Begin Patch` 与 `*** End Patch` 外壳；"
                "当前形态无法静态确定目标，请单独调用 apply_patch")
        paths = []
        for line in lines[1:-1]:
            if not line.startswith("*** "):
                continue
            if line == "*** End of File":
                continue
            match = PATCH_HEADER.fullmatch(line)
            if not match:
                raise _PatchParseError(
                    f"apply_patch 的文件头无法解析：{line.strip()[:80]}；"
                    "请使用 `*** Update File:` / `*** Add File:` / `*** Delete File:`")
            path = match.group(1)
            if path != path.strip() or any(ord(c) < 32 for c in path) or path.startswith("~"):
                raise _PatchParseError(
                    f"apply_patch 目标路径含首尾空格、控制字符或 `~` 前缀：{path[:80]!r}；"
                    "请改用干净的工作区相对路径或绝对路径")
            paths.append(_absolute(path, cwd))
        if not paths:
            raise _PatchParseError(
                "apply_patch 未包含任何文件头（`*** Update File:` / `*** Add File:` / "
                "`*** Delete File:`），无法确定写入目标")
        return paths
    return [_absolute(inp.get("file_path"), cwd)]


def _literal_shell_words(command: str) -> list[str] | None:
    """Small literal-only shell subset; shlex alone does not model expansion."""
    quote = None
    for char in command:
        if quote == "'":
            if char == "'":
                quote = None
        elif char in "$`\\":
            return None
        elif quote == '"':
            if char == '"':
                quote = None
        elif char in "'\"":
            quote = char
        elif char in ";&|<>(){}*?[]~#\n\r":
            return None
    if quote:
        return None
    try:
        return shlex.split(command)
    except ValueError:
        return None


_HEX = set("0123456789abcdefABCDEF")
_OCT = set("01234567")


def _decode_ansi_c(text: str) -> str | None:
    """解码 bash ANSI-C $'...' 内层。

    支持 \\a \\b \\e \\E \\f \\n \\r \\t \\v \\\\ \\' \\" \\? \\nnn(八进制)
    \\xHH \\uHHHH \\UHHHHHHHH \\cX。任何不支持的转义/残缺 → None（宁不猜）。
    """
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        if i + 1 >= n:
            return None  # 行尾孤立反斜杠
        e = text[i + 1]
        if e == "a":
            out.append("\a"); i += 2
        elif e == "b":
            out.append("\b"); i += 2
        elif e in ("e", "E"):
            out.append("\x1b"); i += 2
        elif e == "f":
            out.append("\f"); i += 2
        elif e == "n":
            out.append("\n"); i += 2
        elif e == "r":
            out.append("\r"); i += 2
        elif e == "t":
            out.append("\t"); i += 2
        elif e == "v":
            out.append("\v"); i += 2
        elif e in ("\\", "'", '"', "?"):
            out.append(e); i += 2
        elif e in _OCT:
            j = i + 1
            while j < n and j < i + 4 and text[j] in _OCT:
                j += 1
            val = int(text[i + 1:j], 8)
            if val > 255:
                return None
            out.append(chr(val)); i = j
        elif e == "x":
            j = i + 2
            while j < n and j < i + 4 and text[j] in _HEX:
                j += 1
            digits = text[i + 2:j]
            if not digits:
                return None
            out.append(chr(int(digits, 16))); i = j
        elif e == "u":
            digits = text[i + 2:i + 6]
            if len(digits) != 4 or not all(ch in _HEX for ch in digits):
                return None
            out.append(chr(int(digits, 16))); i += 6
        elif e == "U":
            digits = text[i + 2:i + 10]
            if len(digits) != 8 or not all(ch in _HEX for ch in digits):
                return None
            cp = int(digits, 16)
            if cp > 0x10FFFF:
                return None
            out.append(chr(cp)); i += 10
        elif e == "c":
            if i + 2 >= n:
                return None
            out.append(chr(ord(text[i + 2]) & 0x1F)); i += 3
        else:
            return None
    return "".join(out)



_SHELL_WRAPPERS = {"bash", "sh", "zsh"}
_SHELL_FLAGS = {"-c", "-lc"}


def _strip_shell_wrap(command: str, depth: int = 0) -> str:
    """剥掉客户端的 shell 包装（`/usr/bin/zsh -lc "cat …"`），最多 3 层。

    只接受「恰 3 词 + exe ∈ {bash,sh,zsh} + flag ∈ {-c,-lc}」的字面形态；
    其余（含 `$`/反引号/反斜杠/引号不闭合/词数不符）一律原样返回——识别不到
    就不授证，避免把「包一层壳」当成绕过读证据的手段。
    """
    if depth >= 3 or not isinstance(command, str):
        return command
    words = _literal_shell_words(command)
    if not words or len(words) != 3:
        return command
    exe = os.path.basename(words[0])
    if exe in _SHELL_WRAPPERS and words[1] in _SHELL_FLAGS:
        return _strip_shell_wrap(words[2], depth + 1)
    return command

def _bash_patch(command: object, depth: int = 0) -> str | None:
    """Literal heredoc/argument and bash|sh -c|-lc only; never evaluate shell.

    None is outside write coverage. Explicit apply_patch in unsupported syntax
    is denied, including compound commands/cd, redirections and dynamic input.
    This is NOT a general shell parser or a boundary against concealed writes.
    """
    if not isinstance(command, str) or depth > 8:
        raise _PatchParseError("Bash 命令缺失或嵌套过深，无法静态确定 apply_patch 目标")
    command = command.strip()
    words = _literal_shell_words(command)
    if words:
        exe = Path(words[0]).name
        if exe in ("bash", "sh") and len(words) == 3 and words[1] in ("-c", "-lc"):
            return _bash_patch(words[2], depth + 1)
        if exe in ("cat", "ls", "read"):
            return None
        if exe == "apply_patch":
            if len(words) != 2:
                raise _PatchParseError(
                    "显式 apply_patch 只接受一个字面 patch 参数，无法静态确定目标；"
                    "请改用带引号 heredoc 的单条 apply_patch 调用")
            return words[1]
    # W6：apply_patch $'…'（ANSI-C 引用）——先解码再按字面 patch 处理；
    # 解码失败给出可读 ValueError（不再落「内部错误」）。
    ansi = re.fullmatch(
        r"[ \t]*(?:[A-Za-z0-9_./-]*/)?apply_patch[ \t]+\$'((?:[^'\\]|\\.)*)'[ \t]*",
        command)
    if ansi:
        decoded = _decode_ansi_c(ansi.group(1))
        if decoded is None:
            raise _PatchParseError("explicit apply_patch has unsupported ANSI-C escape")
        return decoded
    # Decode literal executable spelling even in unsupported shell forms
    # (e.g. app'ly_patch' < file). Tokens only detect intent, never grant credit.
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()")
        lexer.whitespace_split = True
        explicit = any(Path(token).name == "apply_patch" for token in lexer)
    except ValueError:
        explicit = False
    if not explicit and not re.search(r"(?<![\w.-])apply_patch(?![\w.-])", command):
        return None
    match = re.fullmatch(
        r"(?:[A-Za-z0-9_./-]*/)?apply_patch[ \t]*<<[ \t]*"
        r"(?P<quote>['\"]?)(?P<delimiter>[A-Za-z_][A-Za-z_0-9]*)(?P=quote)[ \t]*\n"
        r"(?P<body>.*?)\n(?P=delimiter)", command, re.DOTALL)
    if not match:
        raise _PatchParseError(
            "显式 apply_patch 处于不支持的 shell 形态（与其他命令用 && / ; / cd 串联、"
            "或经重定向输入），无法静态确定目标；请单独调用 apply_patch"
            "（不要加 mkdir / cd 等前缀命令）")
    body = match['body']
    if match['delimiter'] in body.splitlines():
        raise _PatchParseError("apply_patch 出现多个 heredoc 终止符，无法静态确定目标")
    if not match['quote'] and re.search(r"[$`\\]", body):
        raise _PatchParseError(
            "apply_patch 使用会展开的 heredoc（$ ` \\），无法静态确定目标；"
            "请改用带引号的 <<'PATCH'")
    return body


def _failed_response(obj: dict) -> bool:
    """Reject explicit failure, ambiguity, and conflicting status fields."""
    for key in ("is_error", "isError", "interrupted", "truncated"):
        if key in obj and obj[key] is not False:
            return True
    if "success" in obj and obj["success"] is not True:
        return True
    if obj.get("error") not in (None, "", False):
        return True
    for key in ("exit_code", "exitCode"):
        if key in obj and (type(obj[key]) is not int or obj[key] != 0):
            return True
    return False


DSH_NUM = re.compile(r"^(\d+): ?(.*)$")
DSH_SHOWING = re.compile(
    r"^\(Showing lines (\d+)-(\d+) of (\d+)\. Use offset=\d+ to continue\.??\)$")
DSH_EOF = re.compile(r"^\(End of file - total (\d+) lines?\.?\)$")


def _dsh_read_body(value: object, offset: int | None = None) -> tuple[str, int, int] | None:
    """dsh read 正文带 `<path>/<type>/<content>` 包装与 `N: ` 行号前缀。

    区间以正文的 ASCII 行号推断；尾注存在时作为权威区间。只接受连续行号，且显式
    offset 必须与推断起点一致；任何不符 → None（不授证，方向安全）。
    """
    raw = _dsh_text(value)
    if not raw:
        return None
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    marker = "<content>\n"
    body = raw.split(marker, 1)[1] if marker in raw else raw
    lines = body.split("\n")
    while lines and (not lines[-1].strip() or lines[-1].strip() == "</content>"):
        lines.pop()
    authoritative = None
    if lines:
        trailer = lines[-1].strip()
        shown = DSH_SHOWING.fullmatch(trailer)
        eof = DSH_EOF.fullmatch(trailer)
        if shown:
            authoritative = (int(shown.group(1)), int(shown.group(2)))
            lines.pop()
        elif eof:
            authoritative = (None, int(eof.group(1)))
            lines.pop()
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return None
    first = DSH_NUM.match(lines[0])
    if not first:
        return None
    start = int(first.group(1))
    if offset is not None and offset != start:
        return None
    want = start
    out = []
    for line in lines:
        mm = DSH_NUM.match(line)
        if not mm or int(mm.group(1)) != want:
            return None
        out.append(mm.group(2))
        want += 1
    end = want - 1
    if authoritative:
        auth_start, auth_end = authoritative
        if (auth_start is not None and auth_start != start) or auth_end != end:
            return None
        start, end = auth_start or start, auth_end
    return "\n".join(out), start, end


def _dsh_text(value: object, depth: int = 0) -> str | None:
    """从 dsh 的 tool_response 里尽力取出正文（形状未在真实回合验证，按候选容错）。

    候选：字符串；{content|text|output|stdout: str}；[{type:'text', text: str}]；
    以上嵌在 {result|data: ...} 里。取不到就返回 None（不入账，方向安全）。
    """
    if depth > 3:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("content", "text", "output", "stdout", "result", "data"):
            got = _dsh_text(value.get(key), depth + 1)
            if got:
                return got
        return None
    if isinstance(value, list):
        parts = [_dsh_text(v, depth + 1) for v in value]
        joined = "".join(p for p in parts if p)
        return joined or None
    return None




def _profile_for(client: str) -> dict | None:
    """Load the effective profile for this workspace (local extends built-in).

    The workspace root is the hook's own workspace (``clients.WORKSPACE_ROOT``),
    so no filesystem lookup happens before normalization.  ``None`` means the
    effective profile is unusable (fail closed, no read evidence); an invalid
    local profile never falls back to the built-in one.
    """
    try:
        return clients.load_profile(client)
    except clients.ProfileError:
        return None


def _read_transport(profile: dict, tool: object, response: object) -> str:
    """Adapter transport choice: profile allow table + carrier type."""
    return clients.select_transport(profile, tool, response)


def _normalize_read(client: str, tool: object, inp: object,
                    response: object, *, profile: dict | None = None) -> dict | None:
    """Build the standard event and run the single generic normalizer.

    ``None`` means the profile is unusable (fail closed, no read evidence).
    """
    if profile is None:
        profile = _profile_for(client)
        if profile is None:
            return None
    event = {"transport": _read_transport(profile, tool, response),
             "tool": tool, "tool_input": inp, "response": response}
    return clients.normalize_response(profile, event)


def _posix_read_target(path: object, cwd: str) -> str | None:
    """POSIX 读目标：realpath；相对路径必须 under realpath(cwd)。

    Track 2 对 CC/dsh 的路径口径与 Codex Track 1 对齐（Windows 全部 unknown，
    见 `_record_read` 顶部）。解析不出/逃逸 → ``None``（不授证）。
    """
    if not isinstance(path, str) or not path.strip():
        return None
    raw = os.path.expanduser(path.strip())
    return _osn().resolve_path(cwd, raw)


def _has_control_char(value: str) -> bool:
    return _osn().has_control_chars(value)


def _codex_workdir_matches(inp: dict, cwd: str) -> bool:
    """An explicit execution directory must resolve to the event directory."""
    if "workdir" not in inp:
        return True
    workdir = inp["workdir"]
    if not isinstance(workdir, str) or not os.path.isabs(workdir):
        return False
    osnorm = _osn()
    actual = osnorm.resolve_path(os.curdir, workdir, reject_control_chars=True)
    return actual is not None and actual == osnorm.resolve_path(os.curdir, cwd, require_within=False)


def _codex_read_info(profile: dict, tool: str, inp: dict, norm: dict | None,
                     cwd: str, *, local_tool: bool) -> dict | None:
    """Build the same content-anchor input for live and offline Codex reads."""
    # R6b v4：事件 cwd 二次控制字符校验。workdir 守卫只覆盖显式 workdir；
    # 不带 workdir 的事件（内置 Bash / 无 workdir 的本地工具）其 cwd 直接参与
    # 路径解析，含 C0/DEL/C1 的 cwd 一律无读证（与 workdir 同口径，防安全别名）。
    if not _codex_bash_read_supported() or norm is None or norm.get("body") is None:
        return None
    if _has_control_char(cwd):
        return None
    if norm["transport"] != "plain_text" and norm.get("ok") is not True:
        return None
    command = clients.tool_command(profile, tool, inp)
    if isinstance(command, str):
        command = _strip_shell_wrap(command)
    words = _literal_shell_words(command) if isinstance(command, str) else None
    if not words:
        return None
    info = {"read_ok": True, "tool_response": norm["body"]}
    if len(words) == 2 and words[0] == "cat":
        path = words[1]
    elif len(words) == 4 and words[:2] == ["sed", "-n"]:
        interval = re.fullmatch(r"([1-9][0-9]{0,8}),([1-9][0-9]{0,8})p", words[2])
        if not interval:
            return None
        start, end = map(int, interval.groups())
        if end < start:
            return None
        path = words[3]
        info.update(offset=start, limit=end - start + 1, strict_interval=True)
    else:
        return None
    if (not path or path != path.strip() or path.startswith(("-", "~"))
            or _read_target_kind(path) == "unresolvable"):
        return None
    if local_tool and tool != "Bash" and not _codex_workdir_matches(inp, cwd):
        return None
    # Preserve symlink/.. resolution order and contain relative targets.
    target = _osn().resolve_path(cwd, path, reject_control_chars=True)
    if target is None:
        return None
    info["path"] = target
    return info


def _record_read(data: dict, client: str, cwd: str) -> None:

    if os.name == "nt":
        # Track 2 冻结：Windows 下所有 client 读证 unknown（D13 承接）。
        return
    if data.get("_cwd_was_abs") is False:
        # 原始 cwd 非绝对（`_session` 已用 hook 进程目录补成绝对）时，相对路径
        # 没有可信执行目录 → 无读证（CC/dsh 与 Codex Track 1 同口径）。
        return
    if data.get("hook_event_name") != "PostToolUse" or _failed_response(data):
        return
    tool = data.get("tool_name")
    if client == "dsh":
        if tool != "read":
            return
        inp = data.get("tool_input")
        if not isinstance(inp, dict):
            return
        path = inp.get("path") or inp.get("file_path")
        if not isinstance(path, str) or not path.strip():
            return
        off0 = inp.get("offset")
        if off0 is not None and (type(off0) is not int or off0 < 1):
            return
        norm = _normalize_read(client, tool, inp, data.get("tool_response"))
        if norm is None or norm.get("body") is None:
            return                       # 未声明/失败/截断 → 无读证（方向安全）
        parsed = _dsh_read_body(norm["body"], off0)
        if parsed is None:
            return                       # 形态不符 → 不记账（方向安全）
        body, inferred_start, inferred_end = parsed
        target = _posix_read_target(path, cwd)
        if target is None:
            return
        try:
            # bom=False：与原 `Path.read_text(encoding="utf-8")` 一致（不剥 BOM）；
            # newline 默认 "lf" 与 open() 的 universal newlines 等价。
            total = len(_osn(target).read_text(target, bom=False, errors="replace").split("\n"))
        except OSError:
            return
        off = inp.get("offset", inferred_start)
        lim = inp.get("limit")
        if type(off) is not int or off < 1:
            return
        if lim is not None and (type(lim) is not int or lim < 1):
            return
        # EOF 哨兵：split("\n") 末尾多一行空行；物理行数要减去它，
        # 否则「读到最后一行」会被判成不完整（gate_core 会在 end==total-1 时自动升格）。
        physical = total - 1 if (total > 1 and Path(target).read_bytes().endswith(b"\n")) else total
        end = inferred_end
        if lim is not None and end != min(physical, off + lim - 1):
            return
        # 非 EOF 区间恒补自身行终止符：gate_core 的 expected 对这个区间**无条件**补 LF。
        # 只在 body 不以 LF 结尾时补，会让「区间末行是空行」的读永远对不上（真实事故：
        # 分次读 1..130 + 131..EOF 永远累加不上，违反 R98「分次可累加」）。
        if end < total:
            body += "\n"
        read_info = {"read_ok": True, "path": target, "offset": off,
                     "limit": end - off + 1, "total_lines": total,
                     "tool_response": body}
        # 落到与 cc/codex 相同的记账路径
        ws = core.find_workspace(read_info["path"])
        if not ws:
            return
        conf = core.load_conf(ws)
        skey = core.scoped_id(data["session_id"], data.get("agent_id"))
        with core._StateLock(ws, client, skey):
            st = core.load_state(ws, client, skey)
            for gate_rel in conf["gate_files"]:
                result = core.record_read(st, ws, gate_rel, client, read_info)
                if result.get("recorded"):
                    events = st.get("events") if isinstance(st.get("events"), list) else []
                    events.append({"type": "read", "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                                   "file": gate_rel, "start": off, "end": end})
                    st["events"] = events[-50:]
                    break
            core.save_state(ws, client, skey, st)
        return
    if client == "cc" and tool != "Read":
        return
    if client == "codex" and not _codex_bash_read_supported():
        # Track 1 v5b（§9.4 停止规则）：Windows 上一律无读证（string/dict
        # 同径，路径解析前即 return）；Windows 路径细节移交 D13。
        return
    inp = data.get("tool_input")
    if not isinstance(inp, dict):
        return
    if client == "cc":
        response = data.get("tool_response")
        if (not isinstance(response, dict) or response.get("type") != "text"
                or _failed_response(response)):
            return
        file = response.get("file")
        if not isinstance(file, dict):
            return
        norm = _normalize_read(client, tool, inp, response)
        if norm is None or norm.get("body") is None:
            return
        # MF-1 绑定：正文只能来自 file.content，且 file 元数据容器必须参与
        # 状态判定；根层候选永远不是正文源（cc.json 不声明）。
        if norm.get("chosen_path") != "file.content":
            return
        if not any(item is file for item in (norm.get("containers") or ())):
            return
        path = _posix_read_target(file.get("filePath"), cwd)
        if path is None or path != _posix_read_target(inp.get("file_path"), cwd):
            return
        start, count, total = (file.get(k) for k in ("startLine", "numLines", "totalLines"))
        if any(type(n) is not int or n < 1 for n in (start, count, total)):
            return
        request_start = inp.get("offset", 1)
        if type(request_start) is not int or request_start < 1 or start != request_start:
            return
        if "limit" in inp:
            limit = inp["limit"]
            if type(limit) is not int or limit < 1 or count > limit:
                return
        if start + count - 1 > total:
            return
        read_info = {
            "path": path,
            "offset": start,
            "limit": count,
            "total_lines": total,
            "tool_response": norm["body"],
            "read_ok": True,
        }
    elif client == "codex":
        try:
            local = clients.load_local_profile(client, clients.WORKSPACE_ROOT)
            codex_profile = (clients.resolve_local_profile(local) if local is not None
                             else clients.load_builtin_profile(client))
        except clients.ProfileError:
            return
        if not isinstance(tool, str) or tool not in codex_profile["tools"]:
            return
        norm = _normalize_read(client, tool, inp, data.get("tool_response"),
                               profile=codex_profile)
        read_info = _codex_read_info(codex_profile, tool, inp, norm, cwd,
                                     local_tool=local is not None and tool in local["tools"])
        if read_info is None:
            return
    else:
        return
    ws = core.find_workspace(read_info["path"])
    if not ws:
        return
    conf = core.load_conf(ws)
    recorded = False
    skey = core.scoped_id(data["session_id"], data.get("agent_id"))
    with core._StateLock(ws, client, skey):
        state = core.load_state(ws, client, skey)
        for gate_rel in conf["gate_files"]:
            result = core.record_read(state, ws, gate_rel, client, read_info)
            if result.get("recorded"):
                recorded = True
                break
            last_reason = result.get("reason")
        core.save_state(ws, client, skey, state)
        if not recorded:
            core.log(ws, f"post_read not recorded: {last_reason}")
    if recorded and client == "codex":
        owner = core.find_workspace(cwd)
        if owner:
            core.remember_read_workspace(owner, ws, client, skey)


def _cc_attribution(ws: str, client: str, sid: str, cwd: str, data: dict, source: str) -> None:
    """CC 的 Bash 写事后归因（**不订阅** Bash）：转录回放 → would_deny 复算。

    report-only：只往审计槽追加 `cc-bash-write` / `cc-bash-gap`，任何异常仅记 log，
    绝不影响判定、输出或退出码。转录只读 payload 精确给出的路径（cc_transcript 校验）。
    """
    if client != "cc":
        return
    try:
        path = data.get("transcript_path")
        if not isinstance(path, str) or not path.strip():
            core.append_audit_event(ws, client, sid, {
                "type": "cc-bash-gap", "reason": "no-transcript-path", "source": source})
            return
        cached = cc_transcript.load_state(ws, sid)
        result = cc_transcript.analyze(ws, sid, path, cwd, start_offset=cached["offset"],
                                       pending=cached.get("pending") or {},
                                       books=cached.get("books") or {})
        for record in result.get("events", []):
            core.append_audit_event(ws, client, sid, record)
        cc_transcript.save_state(ws, sid, int(result.get("offset") or 0),
                                 result.get("stats", {}), result.get("pending") or {},
                                 result.get("books") or {})
    except Exception as exc:  # 审计失败不得影响生命周期输出
        core.log(ws, f"cc_attribution failed: {type(exc).__name__}: {exc}")


def _template_anchor_gate(ws: str) -> dict:
    """W4：运行 template_anchor.py（timeout 10）。advisory，绝不产生 deny 决策。"""
    anchor_script = Path(__file__).resolve().parent / "template_anchor.py"
    try:
        # 恒捕获 + UTF-8 由 osnorm.run_text 固定；子进程 stderr 不参与判定（原逻辑只看 stdout）。
        proc = _osn(ws).run_text(
            [sys.executable, "-B", str(anchor_script), "--workspace", ws, "--json"],
            errors="replace", timeout=10)
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "completion-gate 超时（10s）",
                "systemMessage": "[workspace-gate] 完成声明门禁：template_anchor 超时（10s）"}
    except Exception as exc:
        return {"ok": False, "reason": f"completion-gate 无法运行：{exc}",
                "systemMessage": f"[workspace-gate] 完成声明门禁：无法运行 template_anchor（{exc}）"}
    ok = False
    reason = f"template_anchor exit={proc.returncode}"
    try:
        payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        if isinstance(payload, dict):
            ok = bool(payload.get("ok"))
            reason = payload.get("reason", reason)
    except Exception:
        pass
    msg = ("[workspace-gate] 完成声明门禁：clean"
           if ok else f"[workspace-gate] 完成声明门禁：未通过（{reason}）")
    return {"ok": ok, "reason": reason, "systemMessage": msg}


def _literal_options(args: list[str], *, short_flags: str = "", short_values: str = "",
                     long_flags: tuple[str, ...] = (), long_values: tuple[str, ...] = (),
                     numeric_short: str = "", numeric_long: tuple[str, ...] = (),
                     count_sign: str = "") -> bool:
    """只用于接线活动。逐个消费字面选项及其值，未知选项、缺值和非数字计数不续期。"""
    remaining = iter(args)
    for arg in remaining:
        if arg == "--":
            break
        if arg == "-" or not arg.startswith("-"):
            continue
        if arg.startswith("--"):
            name, sep, value = arg.partition("=")
            if arg in long_flags:
                continue
            if name not in long_values:
                return False
            if not sep:
                value = next(remaining, "")
            numeric = name in numeric_long
        else:
            # 短选项可以组合，带值选项消费剩余字符或下一个词。
            for pos, char in enumerate(arg[1:], 1):
                if char in short_flags:
                    continue
                if char not in short_values:
                    return False
                value = arg[pos + 1:] or next(remaining, "")
                numeric = char in numeric_short
                break
            else:
                continue
        if numeric:
            if count_sign and value.startswith(count_sign):
                value = value[1:]
            if not re.fullmatch(r"[0-9]+", value):
                return False
        elif not value or value.startswith("-"):
            return False
    return True


def _read_options(exe: str, args: list[str]) -> bool:
    if exe == "sed":
        # 只认字面 p 脚本，允许管道输入和多个文件，文件位置不能追加 -i/-e/-f。
        if len(args) < 2 or args[0] != "-n":
            return False
        match = re.fullmatch(r"([1-9][0-9]{0,8})(?:,([1-9][0-9]{0,8}))?p", args[1])
        if not match or (match[2] and int(match[2]) < int(match[1])):
            return False
        return all(a == "-" or (a.strip() and not a.startswith("-")) for a in args[2:])
    if exe == "git":
        # 只认 grep 子命令，不接受全局选项、-O 或 --textconv。
        if len(args) < 2 or args[0] != "grep":
            return False
        return _literal_options(
            args[1:], short_flags="aIinlLhHcvwEFGPpWoz",
            long_flags=("--line-number", "--fixed-strings", "--ignore-case", "--word-regexp",
                        "--extended-regexp", "--basic-regexp", "--perl-regexp",
                        "--files-with-matches", "--files-without-match", "--count",
                        "--invert-match", "--only-matching", "--null", "--show-function",
                        "--function-context", "--text", "--no-color", "--no-textconv",
                        "--cached", "--no-index", "--untracked"))
    if exe == "rg":
        return _literal_options(
            args, short_flags="nFiISwvlHhN", short_values="egC", numeric_short="C",
            long_flags=("--hidden", "--fixed-strings", "--line-number", "--no-ignore", "--files"),
            long_values=("--glob", "--context"), numeric_long=("--context",))
    if exe == "cat":
        return _literal_options(
            args, short_flags="nbsveETuAt",
            long_flags=("--number", "--number-nonblank", "--squeeze-blank",
                        "--show-tabs", "--show-ends", "--show-nonprinting",
                        "--show-all"))
    if exe in ("head", "tail"):
        # 兼容首参数 -N；显式计数允许 head 的 -N 和 tail 的 +N。
        if args and re.fullmatch(r"-[0-9]+", args[0]):
            args = args[1:]
        return _literal_options(
            args, short_flags="qv", short_values="nc",
            long_flags=("--quiet", "--silent", "--verbose"),
            long_values=("--lines", "--bytes"),
            numeric_short="nc", numeric_long=("--lines", "--bytes"),
            count_sign="-" if exe == "head" else "+")
    if exe == "wc":
        return _literal_options(
            args, short_flags="lwcmL",
            long_flags=("--lines", "--words", "--bytes", "--chars",
                        "--max-line-length"))
    if exe == "nl":
        return _literal_options(
            args, short_values="bdfhilnsvw",
            long_values=("--body-numbering", "--header-numbering",
                         "--footer-numbering", "--starting-line-number",
                         "--line-increment", "--join-blank-lines",
                         "--number-width", "--number-format",
                         "--number-separator", "--section-delimiter"),
            numeric_short="ilvw",
            numeric_long=("--starting-line-number", "--line-increment",
                          "--join-blank-lines", "--number-width"))
    # --color 的值只能用等号附着，不能把下一个路径或未知选项当成颜色值。
    colors = ("--color", "--color=always", "--color=auto", "--color=never")
    if exe == "grep":
        return _literal_options(
            args, short_flags="nFivwxEGPlLoqscHhIrazbZR",
            short_values="efmABC", numeric_short="mABC",
            long_flags=colors + ("--colour", "--colour=always", "--colour=auto", "--colour=never",
                        "--line-number", "--fixed-strings", "--ignore-case",
                        "--invert-match", "--word-regexp", "--line-regexp",
                        "--extended-regexp", "--basic-regexp", "--perl-regexp",
                        "--files-with-matches", "--files-without-match",
                        "--count", "--only-matching", "--quiet", "--silent",
                        "--no-messages", "--recursive",
                        "--dereference-recursive", "--with-filename",
                        "--no-filename", "--text", "--null", "--byte-offset"),
            long_values=("--regexp", "--file", "--max-count",
                         "--after-context", "--before-context", "--context",
                         "--include", "--exclude", "--exclude-dir"),
            numeric_long=("--max-count", "--after-context",
                          "--before-context", "--context"))
    if exe == "ls":
        return _literal_options(
            args, short_flags="aAlhrtSd1FqpgoucnxCsmiRkL",
            short_values="wTI", numeric_short="wT",
            long_flags=colors + ("--all", "--almost-all",
                        "--human-readable", "--recursive", "--reverse",
                        "--directory", "--size", "--inode",
                        "--numeric-uid-gid", "--classify",
                        "--group-directories-first"),
            long_values=("--sort", "--time",
                         "--format", "--hide", "--ignore",
                         "--indicator-style", "--quoting-style", "--width",
                         "--tabsize", "--block-size", "--time-style"),
            numeric_long=("--width", "--tabsize"))
    return False


def _read_stage(stage: str, depth: int) -> bool:
    words = _literal_shell_words(stage)
    if not words:
        return False
    match = re.fullmatch(r"(?:/(?:usr/)?bin/)?([a-z]+)", words[0])
    if not match:
        return False
    exe = match[1]
    if exe in _SHELL_WRAPPERS:
        return (depth < 3 and len(words) == 3 and words[1] in _SHELL_FLAGS
                and _literal_probe_read(words[2], depth + 1))
    return _read_options(exe, words[1:])


def _literal_probe_read(command: str, depth: int = 0) -> bool:
    """只切分引号外的管道。各段仍须通过字面量检查，空段、|| 和动态语法均失败。"""
    start = 0
    for token in re.finditer(r"""'[^']*'|"[^"]*"|\|""", command):
        if token[0] == "|":
            if not _read_stage(command[start:token.start()], depth):
                return False
            start = token.end()
    return _read_stage(command[start:], depth)


def _codex_activity(ws: str, event: str, data: dict) -> None:
    """仅在 PreToolUse 正常分派后记接线证据（包括正常拒写），不记命令或身份。"""
    if data.get("hook_event_name") != "PreToolUse" or not data["_cwd_was_abs"]:
        return
    if not os.path.isdir(data["cwd"]):
        return
    for key in ("session_id", "agent_id", "tool_use_id"):
        value = data.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip() or not value.isprintable()):
            return
    inp = data.get("tool_input")
    command = inp.get("command") if isinstance(inp, dict) else None
    if not isinstance(command, str) or not command.strip() or "\x00" in command:
        return
    if event == "pre_bash":
        # 含核验线索时，只有逐段确认的字面读取可以续期。
        literal = command.casefold().translate(str.maketrans("", "", "'\"\x60\\\r\n"))
        if (re.search(r"gate[_-]status|workspace_preflight|--ttl-minutes|--require[=\s]+codex", literal)
                and not _literal_probe_read(command)):
            return
    elif data.get("tool_name") != "apply_patch":
        return
    try:
        if core.load_conf(ws)["enabled"] and core.workspace_is_taken_over(ws):
            core.log(ws, "pre_tool_use client=codex")
    except Exception:
        pass  # 与 core.log 一致，接线记录失败不得改变已作出的判定。


def handle(event: str, data: dict) -> None:
    dispatch = event
    client = _client(data)
    sid, cwd = _session(data)
    # W2 指纹锚：先 anchor_check（可能撤销读许可并落审计），再 reconcile，
    # 保证同一改动只产生一条 revision-changed + 一条 unsanctioned-gatefile-change。
    if event in ("pre_bash", "pre_write", "stop", "session_end"):
        owner = core.find_workspace(cwd)
        if owner:
            core.anchor_check(owner, client, sid, event)
    if client == "codex" and event in ("pre_bash", "pre_write", "stop"):
        owner = core.find_workspace(cwd)
        if owner:
            core.reconcile_session_reads(owner, client, sid,
                                         "Stop" if event == "stop" else "PreToolUse")
    if event == "subagent_stop":
        ws = core.find_workspace(cwd)
        if ws:
            core.append_audit_event(ws, client, sid, {
                "type": "agent-stop",
                "agent_id": data.get("agent_id"),
                "agent_type": data.get("agent_type"),
                "transcript": (data.get("agent_transcript_path") or "")[:200],
            })
            # v2.8.4：子 agent 的 shell 写同样只能事后归因——按 agent_transcript_path
            # 单独回放子转录（作用域键已含 .agent_id，账本与主会话互不覆盖）。
            agent_tp = data.get("agent_transcript_path")
            if client == "cc" and isinstance(agent_tp, str) and agent_tp.strip():
                _cc_attribution(ws, client, sid, cwd,
                                {**data, "transcript_path": agent_tp}, "subagent_stop")
            with core._StateLock(ws, client, sid):
                core._append_audit(ws, client, core.load_state(ws, client, sid))
        _emit_json({})
        return
    if event == "subagent_start":
        ws = core.find_workspace(cwd)
        if ws:
            with core._StateLock(ws, client, sid):
                st = core.load_state(ws, client, sid)
                st.setdefault("agents", {})
                core.save_state(ws, client, sid, st)
            core.append_audit_event(ws, client, sid, {
                "type": "agent-start",
                "agent_id": data.get("agent_id"),
                "agent_type": data.get("agent_type"),
                "parent_session_id": data.get("session_id"),
            })
        _emit_json({})
        return
    if event == "stop":
        # W3：客户端无关差集审计 + W4 完成声明门禁（均 report-only / advisory）。
        # 恒不 deny：从不声明完成或请求续轮。
        ws = core.find_workspace(cwd)
        if ws:
            core.worktree_audit(ws, client, sid, "stop")
            _cc_attribution(ws, client, core.split_scoped_id(sid)[0], cwd, data, "stop")
            gate = _template_anchor_gate(ws)
            core.append_audit_event(ws, client, sid, {
                "type": "completion-gate",
                "ok": bool(gate.get("ok")),
                "reason": gate.get("reason", ""),
            })
            _emit_json({"systemMessage": gate.get("systemMessage", "")})
            return
        _emit_json({})
        return
    if event in ("pre_bash", "post_bash"):
        if client not in ("cc", "codex", "dsh") or data.get("tool_name") != "Bash":
            raise ValueError("Bash dispatch identity mismatch")
        inp = data.get("tool_input")
        command = inp.get("command") if isinstance(inp, dict) else None
        cmd_str = _strip_shell_wrap(command) if isinstance(command, str) else ""
        patch = _bash_patch(cmd_str)
        if patch is not None:
            data = {**data, "tool_input": {"command": patch}}
            event = "pre_write" if event == "pre_bash" else "post_write"
        elif event == "pre_bash":
            # W1 接线：patch 之外的 Bash 按 wtarget.classify 分派。
            # write → pre_write（逐目标路由 + deny）；interpreter_wrapper 未读 → deny；
            # 其余 unresolved → 审计放行（unresolved-command）。CC 不订阅 Bash，此分支实际不达。
            ws = core.find_workspace(cwd)
            gate_files: list[str] = []
            if ws:
                conf = core.load_conf(ws)
                gate_files = [core._norm_join(ws, g) for g in conf["gate_files"]]
            is_pwsh = str(data.get("dsh_tool") or "").lower() == "pwsh"
            res = (wtarget.classify_pwsh(cmd_str, cwd, gate_files)
                   if is_pwsh else wtarget.classify(cmd_str, cwd, gate_files))
            if res["kind"] == "write" and res["targets"]:
                result = core.evaluate_pre_write(cwd, client, sid, res["targets"])
                if result.get("action") == "deny":
                    _deny(result["reason"], ws=ws, client=client, sid=sid, tool="Bash",
                          targets=res["targets"], tool_use_id=data.get("tool_use_id") or "",
                          code=("no-read" if client == "dsh" else ""))
            elif res.get("class") == "interpreter_wrapper":
                owner = ws or cwd
                req = core.evaluate_read_required(owner, client, sid)
                if req.get("action") == "deny":
                    _deny(req["reason"], ws=ws, client=client, sid=sid, tool="Bash",
                          tool_use_id=data.get("tool_use_id") or "",
                          code=("no-read" if client == "dsh" else ""))
            elif is_pwsh and res["kind"] == "unresolved":
                # PowerShell 是解释器：写意图存在但目标不可静态确定 → fail-closed
                _deny("PowerShell 写目标无法静态确定（命令含写意图但解析不出目标）。"
                      "请把赋值与操作写进同一条命令（`$d = 'C:\\path'; Remove-Item $d`），"
                      "或直接用绝对路径；命令内改写过 $env:* 时同样无法静态判定。",
                      ws=ws, client=client, sid=sid, tool="pwsh",
                      tool_use_id=data.get("tool_use_id") or "",
                      code=("unresolved" if client == "dsh" else ""))
            elif ws and res["kind"] == "unresolved":
                core.append_audit_event(ws, client, sid, {
                    "type": "unresolved-command",
                    "tool_use_id": data.get("tool_use_id") or data.get("turn_id") or "",
                    "client": client,
                    "digest": core.sha256_hex(cmd_str.encode("utf-8"))[:16],
                    "class": res["class"],
                })
            if client == "codex" and ws and cmd_str.strip():
                _codex_activity(ws, dispatch, data)
            return
        else:
            # post_bash + patch is None
            if client == "codex":
                ws = core.find_workspace(cwd)
                if ws:
                    conf = core.load_conf(ws)
                    gfs = [core._norm_join(ws, g) for g in conf["gate_files"]]
                    res = wtarget.classify(cmd_str, cwd, gfs)
                    if res.get("kind") == "write" and res.get("targets"):
                        core.evaluate_post_write(ws, client, sid, res["targets"])
                        return
                event = "post_read"
            else:
                # CC 的 Bash stdout 被截断，无法做内容锚定；绝不记账。
                # 不能偷偷走 post_read（会破坏 CC「只认 Read」的记账契约）。
                return
    # Boundaries belong to cwd's workspace, including failed/unsupported reads.
    # Activity changes lifecycle, never permission.
    if event in ("pre_write", "post_write", "post_read"):
        owner = core.find_workspace(cwd)
        if owner:
            core.note_activity(owner, client, sid)
    if event == "session_start":
        ws = core.find_workspace(cwd)
        if ws:
            core.anchor_baseline(ws, client, sid)
            # 接线证据：gate_status 只认 `client=` 行。没有这一行，只读会话（从不写盘）会被判「未接线」，
            # 而事实上 hook 已经在跑——那是假阴性，不是安全侧。
            core.log(ws, f"session_start client={client} session={sid}")
        result = (core.evaluate_session_start(ws, client, sid, data.get("permission_mode"))
                  if ws else {"action": "none"})
        texts = [result["text"]] if result.get("action") == "context" else []
        # dsh 无 pre-prompt：coach 只走 tools/post-execute 的 init_coach 事件
        coach = _init_coach_text(ws, sid) if (ws and client in ("cc", "codex")) else None
        if coach:
            texts.append(coach)
        if texts:
            _context("\n\n".join(texts), "SessionStart")
    elif event == "prompt_submit":
        ws = core.find_workspace(cwd)
        result = core.evaluate_prompt_submit(ws, client, sid) if ws else {"action": "none"}
        texts = [result["text"]] if result.get("action") == "context" else []
        # dsh 无 pre-prompt：coach 只走 tools/post-execute 的 init_coach 事件
        coach = _init_coach_text(ws, sid) if (ws and client in ("cc", "codex")) else None
        if coach:
            texts.append(coach)
        if texts:
            _context("\n\n".join(texts), "UserPromptSubmit")
    elif event == "pre_write":
        targets = _write_targets(data, client, cwd)
        # cwd is only a hint; core discovers each target's own workspace.
        # Never skip the core merely because the first target is outside.
        result = core.evaluate_pre_write(cwd, client, sid, targets)
        if result.get("action") == "deny":
            _deny(result["reason"], ws=core.find_workspace(cwd), client=client, sid=sid,
                  tool=data.get("tool_name"), targets=targets,
                  tool_use_id=data.get("tool_use_id") or "",
                  code="no-read" if client == "dsh" else "")
        if client == "codex" and owner:
            _codex_activity(owner, dispatch, data)
    elif event == "post_read":
        _record_read(data, client, cwd)
    elif event == "post_write":
        targets = _write_targets(data, client, cwd)
        grouped = {}
        for target in targets:
            ws = core.find_workspace(target)
            if ws:
                grouped.setdefault(ws, []).append(target)
        for ws, paths in sorted(grouped.items()):
            core.evaluate_post_write(ws, client, sid, paths)
            core.log(ws, f"post_write client={client} session={sid} targets={paths}")
    elif event in ("post_shell", "post_tool"):
        # 盲区事后可见：shell 写没法静态判全（变量间接 / awk 重定向 = 已声明盲区），
        # 未知工具也可能写。这两类之后做一次差集审计，磁盘上有「没有对应 gate-commit 的变化」
        # 就记 unobserved-write。report-only，不 deny。
        ws = core.find_workspace(cwd)
        if ws:
            core.worktree_audit(ws, client, sid, event)
        _emit_json({})
    elif event == "init_coach":
        # R2@3.8.7：dsh 唯一可注入点（post-execute）；feature flag 默认关，advisory。
        ws = core.find_workspace(cwd)
        text = _init_coach_text(ws, sid) if ws else None
        if text:
            _context(text, "PostToolUse")
        else:
            _emit_json({})
    elif event == "session_end":
        ws = core.find_workspace(cwd)
        if ws:
            if client == "codex":
                core.reconcile_session_reads(ws, client, sid, "SessionEnd")
            # W3：先落 worktree-change（report-only），再 evaluate_session_end
            # 把累积事件一并 flush 进 audit-<client>.jsonl。
            core.worktree_audit(ws, client, sid, "session_end")
            _cc_attribution(ws, client, core.split_scoped_id(sid)[0], cwd, data, "session_end")
            core.evaluate_session_end(ws, client, sid, data.get("completed"),
                                      data.get("interrupted"), reason=data.get("reason"))
    else:
        raise ValueError("unknown event")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    event = argv[0] if argv else ""
    try:
        data = _read_payload()
        if not isinstance(data, dict):
            raise ValueError("payload must be object")
        # 部署配置经 GATE_CLIENT 显式声明客户端；payload 探测（_client）仅作兜底。
        # 实测依据（2026-09-17 /tmp/payload-dumps/session_end-*.json）：Codex SessionEnd
        # payload 无 turn_id/model，纯字段探测会误判为 cc，导致账本前缀分裂。
        env_client = os.environ.get("GATE_CLIENT")
        if env_client in ("cc", "codex", "dsh"):
            data["client"] = env_client
        # 装载器（§2）：只要走到判定就必须有 osnorm。不可用 → fail-closed 包络后返回，
        # 绝不落进 handle()（否则「缺 osnorm」会被写成「已通过」的证据）。
        _osn(_payload_ws_root(data))
        handle(event, data)
    except _osnorm_loader.OsnormUnavailable as exc:
        _osnorm_unavailable(event, exc)
        return 0
    except _PatchParseError as exc:
        # 可读 deny 文案：apply_patch 形态无法静态确定，不包装成「内部错误」。
        message = str(exc)
    except Exception as exc:
        message = f"Workspace gate 内部错误；请人工检查。({type(exc).__name__})"
    else:
        return 0

    # Only configured PreToolUse dispatches can return a deny decision.
    # Use argv, not payload metadata: JSON/identity parsing may itself fail.
    try:
        if event in ("pre_write", "pre_bash"):
            _deny(message)
        else:
            # Lifecycle/post-tool failures are advisory, never tool decisions
            # or requests to continue a turn (including Stop/SessionEnd).
            _emit_json({"systemMessage": message})
    except _osnorm_loader.OsnormUnavailable as exc:
        _osnorm_unavailable(event, exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
