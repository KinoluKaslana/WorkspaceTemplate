#!/usr/bin/env python3
"""gate-profile helper: diagnose / generate / validate / offline-check local profiles.

Stdlib-only (plus the repo's own `osnorm` text-I/O single implementation).
The helper only ever writes `<workspace>/.workspace/gate.clients/<id>.json`
(atomic write); it never edits Template core, built-in profiles, `TEMPLATE_FILES`,
`TOOLS.md` or notes.  Output is machine-readable JSON and never contains payload
response bodies, command text or credential values.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import osnorm  # noqa: E402

osnorm.configure_stdio()

MAX_FIXTURE_BYTES = 2 * 1024 * 1024
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
_TEXT_TYPES = ("text", "input_text", "output_text")
_DIAGNOSTIC_TYPES = (*_TEXT_TYPES, "resource", "image")
_BODY_KEYS = ("output", "stdout", "content", "text")
_SUCCESS_KEYS = ("exit_code", "exitCode")
_COMMAND_KEYS = ("cmd", "command")


class HelperError(ValueError):
    """Fail-closed helper error (never contains payload body values)."""


def _emit(obj: object, rc: int = 0) -> int:
    osnorm.emit_stdout(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n")
    return rc


def _load_workspace_module(workspace: Path, name: str):
    path = workspace / ".workspace/hooks" / f"{name}.py"
    if not path.is_file():
        raise HelperError(f"workspace 缺少 .workspace/hooks/{name}.py")
    spec = importlib.util.spec_from_file_location(f"_gate_profile_{name}", path)
    if spec is None or spec.loader is None:
        raise HelperError(f"无法加载 workspace {name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    except ImportError as exc:
        raise HelperError(f"workspace {name} 依赖缺失") from exc
    finally:
        sys.path.pop(0)
    return module


def _read_json(path: Path) -> object:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise HelperError(f"无法读取 fixture: {type(exc).__name__}") from exc
    if len(raw) > MAX_FIXTURE_BYTES:
        raise HelperError("fixture 超过大小上限")
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HelperError(f"fixture 不是合法 JSON: {type(exc).__name__}") from exc


def _load_fixture(path: Path) -> tuple[dict, dict, str]:
    raw = path.read_bytes() if path.is_file() else b""
    if not raw:
        raise HelperError("fixture 不存在或为空")
    data = _read_json(path)
    digest = hashlib.sha256(raw).hexdigest()
    if isinstance(data, dict) and isinstance(data.get("payload"), dict):
        expected = data.get("expected") if isinstance(data.get("expected"), dict) else {}
        return data["payload"], expected, digest
    if isinstance(data, dict) and "tool_response" in data:
        return data, {}, digest
    raise HelperError("fixture 需包含 payload 对象或标准事件字段")


def _value_digest(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _label(value: object) -> str | None:
    return value if isinstance(value, str) and _IDENT_RE.fullmatch(value) else None


def _safe_label(value: object) -> str:
    """R6b 二次缝合（自 fixer-1 移植）：诊断只输出已验证标签。

    合法标识符/已知类型原样；未知字符串 → ``unknown``；非字符串 → ``non_string``。
    任何情况下都不回显原始值（防泄漏 payload 中的嵌套标记）。
    """
    if isinstance(value, str):
        return value if _IDENT_RE.fullmatch(value) else "unknown"
    return "non_string"


def _field_names(mapping: dict) -> list[str]:
    return sorted(name for name in mapping if _label(name) is not None)


def _shape_summary(payload: dict) -> dict:
    inp = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    response = payload.get("tool_response")
    summary: dict = {
        "client": _safe_label(payload.get("client")),
        "tool": _safe_label(payload.get("tool_name")),
        "tool_input_keys": _field_names(inp),
        "command_fields": [k for k in _COMMAND_KEYS if k in inp],
        "response_carrier": type(response).__name__,
        "response_sha256": _value_digest(response),
    }
    if isinstance(response, list):
        blocks = []
        for item in response:
            if isinstance(item, str):
                blocks.append({"kind": "str", "length": len(item),
                               "sha256": hashlib.sha256(item.encode("utf-8")).hexdigest()})
            elif isinstance(item, dict):
                label = item.get("type")
                entry = {
                    "kind": "dict",
                    "type": (label if isinstance(label, str) and label in _DIAGNOSTIC_TYPES
                             else "non_string" if not isinstance(label, str)
                             else "unknown"),
                    "keys": _field_names(item),
                }
                text = item.get("text")
                if isinstance(text, str):
                    entry["length"] = len(text)
                    entry["sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
                    try:
                        parsed = json.loads(text)
                    except (ValueError, UnicodeDecodeError):
                        parsed = None
                    if isinstance(parsed, dict):
                        entry["json_keys"] = _field_names(parsed)
                blocks.append(entry)
            else:
                blocks.append({"kind": type(item).__name__})
        summary["blocks"] = blocks
    elif isinstance(response, dict):
        summary["response_keys"] = _field_names(response)
        for key in _BODY_KEYS:
            value = response.get(key)
            if isinstance(value, str):
                summary["body_key"] = key
                summary["body_length"] = len(value)
                summary["body_sha256"] = hashlib.sha256(value.encode("utf-8")).hexdigest()
                break
    elif isinstance(response, str):
        summary["response_length"] = len(response)
        summary["response_text_sha256"] = hashlib.sha256(response.encode("utf-8")).hexdigest()
    return summary


def _success_field(obj: dict) -> str | None:
    for key in _SUCCESS_KEYS:
        value = obj.get(key)
        if type(value) is int:
            return key
    if isinstance(obj.get("success"), bool):
        return "success"
    return None


def _body_field(obj: dict) -> tuple[str, object] | None:
    for key in _BODY_KEYS:
        if key in obj:
            return key, obj[key]
    return None


def _command_field(payload: dict) -> str:
    inp = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    for key in _COMMAND_KEYS:
        if key in inp:
            value = inp[key]
            if not isinstance(value, str):
                raise HelperError(f"命令字段 {key!r} 不是字符串，需产品任务包")
            return key
    raise HelperError("未找到命令输入字段（cmd/command），需产品任务包")


def _infer_rule(payload: dict) -> dict:
    tool = payload.get("tool_name")
    if not isinstance(tool, str) or not tool:
        raise HelperError("fixture 缺 tool_name，需产品任务包")
    command_field = _command_field(payload)
    response = payload.get("tool_response")
    if isinstance(response, str):
        rule = {
            "transport": ["plain_text"],
            "input": {"command": [command_field]},
            "response": {"body": [], "success": [], "unwrap": None},
        }
        return rule
    if isinstance(response, list):
        texts: list[str] = []
        for item in response:
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, dict):
                block_type = item.get("type")
                if block_type not in _TEXT_TYPES:
                    raise HelperError("response 含非文本块，需新解包器/产品任务包")
                text = item.get("text")
                if not isinstance(text, str):
                    raise HelperError("文本载体块缺 text，需产品任务包")
                texts.append(text)
            else:
                raise HelperError("response 块类型不受支持，需产品任务包")
        candidates = []
        for text in texts:
            try:
                parsed = json.loads(text)
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(parsed, dict):
                continue
            body = _body_field(parsed)
            success = _success_field(parsed)
            if body is None or not isinstance(body[1], str) or success is None:
                continue
            candidates.append((parsed, body[0], success))
        if not candidates:
            raise HelperError("未找到可声明的序列化包络（需新解包器/产品任务包）")
        signatures = {(body_key, success_key, tuple(sorted(k for k in parsed
                                                            if _IDENT_RE.fullmatch(str(k)))))
                      for parsed, body_key, success_key in candidates}
        if len(signatures) != 1:
            raise HelperError("fixture 存在多个不同包络形态（歧义），需产品任务包")
        parsed, body_key, success_key = candidates[0]
        required = sorted(str(k) for k in parsed if _IDENT_RE.fullmatch(str(k)))
        if body_key not in required:
            required.append(body_key)
        rule = {
            "transport": ["serialized_envelope"],
            "input": {"command": [command_field]},
            "response": {
                "body": [body_key],
                "success": [success_key],
                "unwrap": None,
                "serialized": {"envelope": {"required": required}},
            },
        }
        return rule
    if isinstance(response, dict):
        body = _body_field(response)
        success = _success_field(response)
        if body is None or success is None:
            raise HelperError("dict response 缺少可声明正文/成功字段，需产品任务包")
        body_key, body_value = body
        unwrap = None if isinstance(body_value, str) else "content_blocks"
        rule = {
            "transport": ["structured"],
            "input": {"command": [command_field]},
            "response": {
                "body": [body_key],
                "success": [success],
                "unwrap": unwrap,
            },
        }
        return rule
    raise HelperError("未知 response 形态，需产品任务包")


def _evaluation_dirs(hook, workspace: Path, cwd: object,
                     replay_arg: str | None) -> tuple[str, str | None]:
    """Keep local events at the live hook cwd and opt in to archive replay."""
    if not isinstance(cwd, str) or not hook._cwd_fully_qualified(cwd):
        raise HelperError("fixture 事件 cwd 必须为绝对路径")
    if osnorm.has_control_chars(cwd):
        raise HelperError("fixture 事件 cwd 不得含控制字符（C0/DEL/C1）")
    event_cwd = hook._event_cwd(cwd)
    if osnorm.is_within(event_cwd, str(workspace)):
        if replay_arg is not None:
            raise HelperError("工作区内事件沿用原 cwd，无需 --replay-cwd")
        return event_cwd, None
    if replay_arg is None:
        raise HelperError("工作区外 fixture 需要显式 --replay-cwd")
    replay_cwd = osnorm.resolve_path(str(workspace), replay_arg, require_within=True,
                                     must_exist=True, reject_control_chars=True)
    if replay_cwd is not None and os.path.isdir(replay_cwd):
        return event_cwd, replay_cwd
    if not replay_arg or osnorm.has_control_chars(replay_arg):
        raise HelperError("--replay-cwd 需为有效目录路径")
    raise HelperError("--replay-cwd 需解析为所选工作区内的目录")


def _evaluate(hook, workspace: Path, client: str, profile: dict, payload: dict,
              expected: dict, *, local_tools: set[str], event_cwd: str,
              replay_cwd: str | None) -> dict:
    tool = payload.get("tool_name")
    inp = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    response = payload.get("tool_response")
    norm = hook._normalize_read(client, tool, inp, response, profile=profile)
    recorded = False
    local_tool = isinstance(tool, str) and tool in local_tools
    try:
        if (client == "codex" and isinstance(tool, str)
                and payload.get("hook_event_name", "PostToolUse") == "PostToolUse"
                and not hook._failed_response(payload)
                and (replay_cwd is None or not local_tool or tool == "Bash"
                     or hook._codex_workdir_matches(inp, event_cwd))):
            if replay_cwd is not None and "workdir" in inp:
                inp = {**inp, "workdir": replay_cwd}
            info = hook._codex_read_info(profile, tool, inp, norm, replay_cwd or event_cwd,
                                         local_tool=local_tool)
            root = str(workspace)
            if info is not None and hook.core.find_workspace(info["path"]) == root:
                state = {"reads": {}, "revocations": []}
                recorded = any(hook.core.record_read(state, root, gate, client, info)["recorded"]
                               for gate in hook.core.load_conf(root)["gate_files"])
    except hook._osnorm_loader.OsnormUnavailable as exc:
        raise HelperError("workspace hook 路径工具不可用") from exc
    expected_body = None
    if isinstance(expected, dict):
        read = expected.get("read")
        if isinstance(read, dict) and isinstance(read.get("body"), str):
            expected_body = read["body"]
    matches = None
    if expected_body is not None:
        matches = norm.get("body") == expected_body
    return {
        "transport": norm.get("transport"),
        "cwd_mode": "event" if replay_cwd is None else "replay",
        # R6b 三次缝合（自 fixer-1 移植口径）：replay 显式报告当前工作区事件
        # （event）与外地归档重放（replay）两种语义，可复跑。
        "replay": {
            "mode": "event" if replay_cwd is None else "replay",
            "event_cwd": _report_path(event_cwd),
            "replay_cwd": _report_path(replay_cwd),
            "workspace": _report_path(str(workspace)),
        },
        "recorded": recorded,
        "ok": norm.get("ok"),
        "failed": norm.get("failed"),
        "truncated": norm.get("truncated"),
        "exit_code": norm.get("exit_code"),
        "body_present": norm.get("body") is not None,
        "body_matches_expected": matches,
        "unresolved": None if recorded else "no-read-evidence",
    }

_SAFE_CONTROL_PATH = "<control-char-path>"


def _report_path(value: str | None) -> str | None:
    """Report/exchange path mapping（R6b v6 缝合：fixer-2 早期拒绝 + fixer-1 安全占位）。

    - 正常路径走 osnorm.canonical_path（词法 canonical、不解析 symlink、恒 `/`）；
    - 含 C0/DEL/C1 的路径用静态占位，绝不向 stdout/stderr 回显实际控制字符
      或解析后的原始路径（`_workspace` 的 reject_control_chars 已在前置拒绝，
      此占位是纵深防御——任何到达报告层的控制字符路径都被替换）。
    """
    if value is None:
        return None
    if osnorm.has_control_chars(value):
        return _SAFE_CONTROL_PATH
    try:
        return osnorm.canonical_path(value)
    except osnorm.PathFormError:
        return value


def _workspace(arg: str) -> Path:
    path = osnorm.resolve_path(os.curdir, arg or os.curdir, require_within=False,
                              reject_control_chars=True)
    if path is None:
        raise HelperError("workspace 路径非法")
    return Path(path)


def _client_id(payload: dict, arg: str | None) -> str:
    client = arg or payload.get("client")
    if not isinstance(client, str) or not client:
        raise HelperError("无法确定 client；请传 --client")
    return client


def _builtin_ids(clients) -> list[str]:
    return sorted(clients.load_all().keys())


def _cmd_diagnose(args) -> int:
    ws = _workspace(args.workspace)
    clients = _load_workspace_module(ws, "clients")
    payload, _expected, digest = _load_fixture(Path(args.fixture))
    summary = _shape_summary(payload)
    client = summary["client"]
    result: dict = {
        "ok": True,
        "action": "diagnose",
        "fixture_sha256": digest,
        "shape": summary,
        "local_profile": {"path": f".workspace/gate.clients/{client}.json"
                          if isinstance(client, str) else None,
                          "exists": False, "valid": False},
        "effective_profile": {"loaded": False, "tool_declared": False},
        "safe_to_generate": False,
    }
    if isinstance(client, str) and _IDENT_RE.fullmatch(client):
        try:
            local = clients.load_local_profile(client, ws)
        except clients.ProfileError as exc:
            result["ok"] = False
            result["local_profile"] = {"path": f".workspace/gate.clients/{client}.json",
                                       "exists": True, "valid": False,
                                       "error": str(exc)}
            return _emit(result, 1)
        if local is not None:
            result["local_profile"] = {"path": f".workspace/gate.clients/{client}.json",
                                       "exists": True, "valid": True}
        try:
            profile = clients.load_profile(client, workspace=ws)
            tool = payload.get("tool_name")
            result["effective_profile"] = {
                "loaded": True,
                "tool_declared": isinstance(tool, str) and tool in profile["tools"],
            }
        except clients.ProfileError as exc:
            result["ok"] = False
            result["effective_profile"] = {"loaded": False, "tool_declared": False,
                                           "error": str(exc)}
            return _emit(result, 1)
    try:
        rule = _infer_rule(payload)
    except HelperError as exc:
        result["ok"] = False
        result["product_task_package"] = {
            "reason": str(exc),
            "fixture_sha256": digest,
            "expected": "新增解包器/核心能力或声明新传输；skill 不自行改核心",
        }
        return _emit(result, 1)
    result["safe_to_generate"] = True
    result["suggested_rule"] = rule
    result["extends"] = client if client in _builtin_ids(clients) else None
    return _emit(result, 0)


def _cmd_generate(args) -> int:
    ws = _workspace(args.workspace)
    hook = _load_workspace_module(ws, "hook")
    clients = hook.clients
    payload, expected, digest = _load_fixture(Path(args.fixture))
    client = _client_id(payload, args.client)
    tool = payload.get("tool_name")
    if not isinstance(tool, str) or not tool:
        raise HelperError("fixture 缺 tool_name")
    rule = _infer_rule(payload)
    builtins = _builtin_ids(clients)
    existing = clients.load_local_profile(client, ws)
    if existing is not None:
        extends = existing["extends"]
        description = existing["description"]
        tools = dict(existing["tools"])
    else:
        extends = args.extends or (client if client in builtins else None)
        if extends not in builtins:
            raise HelperError("本地 profile 需 extends 一个内置 profile；请传 --extends")
        description = f"local gate profile for {client} (generated by gate-profile)"
        tools = {}
    changed = tools.get(tool) != rule
    if changed and tool in tools and not args.replace_tool:
        raise HelperError("目标工具已声明且规则不同；需显式 --replace-tool")
    tools[tool] = rule
    doc = {
        "schema": 1,
        "id": client,
        "description": description,
        "extends": extends,
        "tools": tools,
    }
    encoded = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    proposed = clients.decode_profile_bytes(encoded) if changed else doc
    effective = clients.resolve_local_profile(proposed)
    event_cwd, replay_cwd = _evaluation_dirs(hook, ws, payload.get("cwd"), args.replay_cwd)
    offline = _evaluate(hook, ws, client, effective, payload, expected, local_tools=set(tools),
                        event_cwd=event_cwd, replay_cwd=replay_cwd)
    if not offline["recorded"] or offline.get("body_matches_expected") is False:
        raise HelperError("生成的 profile 在 fixture 上未产生读证/正文不匹配；未写文件")
    rel = f".workspace/gate.clients/{client}.json"
    if not changed:
        return _emit({"ok": True, "action": "generate", "changed": False,
                      "written": False, "profile_path": rel, "client": client,
                      "tool": tool, "tools": sorted(tools),
                      "effective_tools": sorted(effective["tools"]), "offline": offline}, 0)
    if args.dry_run:
        return _emit({"ok": True, "action": "generate", "changed": True,
                      "written": False, "dry_run": True, "profile_path": rel,
                      "client": client, "tool": tool, "tools": sorted(tools),
                      "effective_tools": sorted(effective["tools"]),
                      "offline": offline, "profile": doc}, 0)
    target = ws / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    osnorm.atomic_write_bytes(target, encoded)
    return _emit({"ok": True, "action": "generate", "changed": True,
                  "written": True, "profile_path": rel, "client": client,
                  "tool": tool, "tools": sorted(tools),
                  "effective_tools": sorted(effective["tools"]),
                  "offline": offline, "fixture_sha256": digest}, 0)


def _cmd_validate(args) -> int:
    ws = _workspace(args.workspace)
    clients = _load_workspace_module(ws, "clients")
    if args.profile:
        path = Path(args.profile)
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise HelperError(f"无法读取 profile: {type(exc).__name__}") from exc
        data = clients.decode_profile_bytes(raw)
        profile = clients.validate_profile(data)
        if "extends" in profile:
            profile = clients.resolve_local_profile(profile)
        return _emit({"ok": True, "action": "validate", "id": profile["id"],
                      "tools": sorted(profile["tools"])}, 0)
    if not args.client:
        raise HelperError("validate 需要 --client 或 --profile")
    profile = clients.load_profile(args.client, workspace=ws)
    return _emit({"ok": True, "action": "validate", "id": profile["id"],
                  "tools": sorted(profile["tools"])}, 0)


def _cmd_offline(args) -> int:
    ws = _workspace(args.workspace)
    hook = _load_workspace_module(ws, "hook")
    clients = hook.clients
    payload, expected, digest = _load_fixture(Path(args.fixture))
    client = _client_id(payload, args.client)
    builtin = clients.load_builtin_profile(client)
    event_cwd, replay_cwd = _evaluation_dirs(hook, ws, payload.get("cwd"), args.replay_cwd)
    baseline = _evaluate(hook, ws, client, builtin, payload, expected, local_tools=set(),
                         event_cwd=event_cwd, replay_cwd=replay_cwd)
    try:
        local = clients.load_local_profile(client, ws)
        effective_profile = clients.resolve_local_profile(local) if local is not None else builtin
    except clients.ProfileError as exc:
        return _emit({"ok": False, "action": "offline", "fixture_sha256": digest,
                      "client": client, "error": str(exc), "baseline": baseline}, 1)
    effective = _evaluate(hook, ws, client, effective_profile, payload, expected,
                          local_tools=set(local["tools"]) if local is not None else set(),
                          event_cwd=event_cwd, replay_cwd=replay_cwd)
    ok = bool(effective["recorded"] and effective.get("body_matches_expected") is not False)
    return _emit({"ok": ok, "action": "offline", "fixture_sha256": digest,
                  "client": client, "baseline": baseline, "effective": effective}, 0 if ok else 1)


def _cmd_gate_status(args) -> int:
    ws = _workspace(args.workspace)
    script = ws / "scripts" / "gate_status.py"
    if not script.is_file():
        raise HelperError("workspace 缺少 scripts/gate_status.py")
    proc = osnorm.run_text(
        [sys.executable, str(script), "--require", args.harness,
         "--ttl-minutes", str(args.ttl_minutes)],
        cwd=str(ws), timeout=60)
    return _emit({"ok": proc.returncode == 0, "action": "gate-status",
                  "harness": args.harness, "returncode": proc.returncode,
                  "output_head": (proc.stdout + proc.stderr)[:1000]},
                 0 if proc.returncode == 0 else 1)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="gate-profile helper (local profiles)")
    sub = ap.add_subparsers(dest="action", required=True)

    def add_common(p):
        p.add_argument("--workspace", default=".")

    p_diag = sub.add_parser("diagnose", help="inspect a sanitized fixture")
    add_common(p_diag)
    p_diag.add_argument("--fixture", required=True)
    p_diag.set_defaults(func=_cmd_diagnose)

    p_gen = sub.add_parser("generate", help="generate/update a local profile")
    add_common(p_gen)
    p_gen.add_argument("--fixture", required=True)
    p_gen.add_argument("--client")
    p_gen.add_argument("--extends")
    p_gen.add_argument("--replace-tool", action="store_true")
    p_gen.add_argument("--dry-run", action="store_true")
    p_gen.set_defaults(func=_cmd_generate)

    p_val = sub.add_parser("validate", help="validate local/effective profile")
    add_common(p_val)
    p_val.add_argument("--client")
    p_val.add_argument("--profile")
    p_val.set_defaults(func=_cmd_validate)

    p_off = sub.add_parser("offline", help="replay a fixture against builtin vs effective")
    add_common(p_off)
    p_off.add_argument("--fixture", required=True)
    p_off.add_argument("--client")
    p_off.set_defaults(func=_cmd_offline)
    for parser in (p_gen, p_off):
        parser.add_argument("--replay-cwd",
                            help="replay directory for an external fixture, relative to --workspace or absolute within it")

    p_st = sub.add_parser("gate-status", help="run workspace gate_status check")
    add_common(p_st)
    p_st.add_argument("--harness", required=True)
    p_st.add_argument("--ttl-minutes", type=int, default=30)
    p_st.set_defaults(func=_cmd_gate_status)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except (HelperError, ValueError, OSError, KeyError) as exc:
        # clients.ProfileError subclasses ValueError; all messages are static
        # (no payload body/command values are ever placed in exceptions).
        return _emit({"ok": False, "action": args.action, "error": str(exc)}, 1)


if __name__ == "__main__":
    raise SystemExit(main())
