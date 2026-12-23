"""Workspace init coach（R2@3.8.7 / D7.1）—— **feature flag 默认关**。

作用：把 `workspace_preflight.py --check-initialized --json` 的三态投递给 Agent，
让「已初始化就不重复问、未初始化只补 missing、error 立即停」在 R3 切政策前先可测。

启用：仅 `WORKSPACE_INIT_COACH=1`。默认完全 no-op（不读认证器、不写状态文件）。

边界（与 BEHAVIOR-CONTRACT §4 一致）：
- advisory：**不 deny**、不自动执行 skill、不代替用户授权；
- **只投 `uninitialized` / `error`**：`initialized` 零注入（用户裁决 B；§15 仍由 Agent
  按 R114 独立核验，绝不短路）；
- 每会话按 state 和当前待办去重：`uninitialized → error → uninitialized` 往返不重投；
- 状态落本机分片 `.workspace/.hook-state/<scope>/init-coach.json`，复用
  `gate_core.machine_scope()` 与同源文件锁（R114）；
- 认证器超时/失败/JSON 不可解析 → 返回 None（不阻断，Agent 回退手动命令）；
- dsh 只有 `tools/post-execute`，本模块不声称 pre-prompt 注入。
"""
from __future__ import annotations

import hashlib
import json
import os
import runpy
import sys
import time
from pathlib import Path

_HOOK_DIR = str(Path(__file__).resolve().parent)
if _HOOK_DIR not in sys.path:
    sys.path.insert(0, _HOOK_DIR)
import osnorm_loader  # noqa: E402 - hooks 侧经装载器使用唯一 osnorm 实现

try:
    import gate_core as _gate_core
except ImportError:                       # pragma: no cover - 半同步实例
    _gate_core = None

ENV_FLAG = "WORKSPACE_INIT_COACH"
STATE_DIR_REL = Path(".workspace") / ".hook-state"
LEGACY_STATE_REL = Path(".workspace") / ".hook-state" / "init-coach.json"
TIMEOUT_SECONDS = 5.0
DELIVERED_STATES = frozenset({"uninitialized", "error"})


def enabled(env: dict | None = None) -> bool:
    env = os.environ if env is None else env
    return str(env.get(ENV_FLAG) or "") == "1"


def machine_scope(ws: Path) -> str:
    """复用 gate_core 的本机分片口径；不可用时退回 unknown（仍不写共享根）。"""
    if _gate_core is not None:
        try:
            scope = _gate_core.machine_scope(str(ws))
            if scope:
                return scope
        except Exception:                 # noqa: BLE001 - advisory
            pass
    return "unknown"


def _state_path(ws: Path) -> Path:
    return Path(ws) / STATE_DIR_REL / machine_scope(Path(ws)) / "init-coach.json"


def _normalize(raw: object) -> tuple[dict[str, list[str]], dict[str, int], int]:
    """统一成 `({session_id: [state,...]}, {session_id: activity_seq}, counter)`。

    新账本用持久化单调 `_seq`/`_counter`；旧 v2 `_seen`（wall clock）只用于迁移时
    按时间先后折算为 rank，之后不再依赖时钟（同时间戳/回拨不影响）。
    """
    states: dict[str, list[str]] = {}
    seq: dict[str, int] = {}
    counter = 0
    if not isinstance(raw, dict):
        return states, seq, counter
    for sid, value in raw.items():
        if not isinstance(sid, str) or sid.startswith("_"):
            continue
        if isinstance(value, str):
            values = [value]
        elif isinstance(value, (list, tuple, set)):
            values = [str(v) for v in value]
        else:
            values = []
        delivered = sorted({v for v in values if v in DELIVERED_STATES})
        if delivered:
            states[sid] = delivered
    raw_seq = raw.get("_seq")
    if isinstance(raw_seq, dict):
        for sid, value in raw_seq.items():
            try:
                seq[str(sid)] = int(value)
            except (TypeError, ValueError):
                pass
    else:
        raw_seen = raw.get("_seen")
        if isinstance(raw_seen, dict):
            numeric: dict[str, float] = {}
            for sid, value in raw_seen.items():
                try:
                    numeric[str(sid)] = float(value)
                except (TypeError, ValueError):
                    numeric[str(sid)] = 0.0
            ranks = {value: idx + 1 for idx, value in
                     enumerate(sorted(set(numeric.values())))}
            for sid, value in numeric.items():
                seq[sid] = ranks[value]
    try:
        counter = max(int(raw.get("_counter", 0)), max(seq.values(), default=0))
    except (TypeError, ValueError):
        counter = max(seq.values(), default=0)
    for sid in states:
        seq.setdefault(sid, 0)
    return states, seq, counter


def _load_legacy(osn, ws: Path) -> dict[str, list[str]]:
    """旧布局根 `.hook-state/init-coach.json`：只读兼容并迁入 `<scope>/`。"""
    path = Path(ws) / LEGACY_STATE_REL
    if not path.is_file():
        return {}
    try:
        return _normalize(json.loads(osn.read_text(path)))[0]
    except (OSError, ValueError, UnicodeError):
        return {}


def _save_states(osn, path: Path, data: dict[str, list[str]],
                 seq: dict[str, int], counter: int, signatures: dict) -> None:
    """原子写；失败只放弃本次去重记录，不影响注入（advisory）。"""
    payload = dict(data)
    payload["_seq"] = {sid: seq.get(sid, 0) for sid in data}
    payload["_counter"] = counter
    payload["_actions"] = {sid: signatures[sid] for sid in data if sid in signatures}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        osn.write_text(path, json.dumps(payload, ensure_ascii=False, sort_keys=True),
                       newline="lf")
    except OSError:
        pass



def certification(osn, ws: Path) -> dict | None:
    """子进程跑认证器：隔离、超时、失败均不影响调用方。"""
    script = Path(ws) / "scripts" / "workspace_preflight.py"
    if not script.is_file():
        return None
    try:
        # Use only the hook distribution. Never resolve a module by name from
        # the request cwd, PYTHONPATH or a previous workspace's sys.modules.
        path = Path(_HOOK_DIR).parents[1] / "scripts" / "certification_contract.py"
        if path.is_symlink() or not path.is_file() or path.resolve() != path:
            return None
        contract = runpy.run_path(str(path))
        if contract.get("CONTRACT_API") != "certification/1":
            return None
        validate = contract["valid_check"]
        decode = osn.strict_json_loads
        if not callable(decode) or not callable(validate):
            return None
        proc = osn.run_text(
            [sys.executable, "-B", str(script), "--workspace", str(ws),
             "--check-initialized", "--contract=2", "--json"],
            cwd=str(ws), timeout=TIMEOUT_SECONDS, errors="strict",
        )
        data = decode(proc.stdout)
        if validate(data, proc.returncode) is True and data["state"] in DELIVERED_STATES:
            return data
    except (Exception, SystemExit):  # broken/mixed distribution or unusable receipt
        return None
    return None


def text_for(result: dict) -> str:
    state = result.get("state")
    actions = [a for a in (result.get("next_actions") or []) if isinstance(a, dict)]
    normal = [a for a in actions if not a.get("status_only")]
    readonly = [a for a in actions if a.get("status_only")]
    migration = any(a["id"] == "runtime_migration_pending" for a in readonly)
    diagnostics = [a for a in readonly if a["id"] == "resolve_required_tool"]
    if state == "uninitialized" and (normal or diagnostics):
        parts = ["[workspace-init] state=uninitialized"]
        if normal:
            todo = ", ".join(f"{a['id']}({a['for']})" for a in normal)
            hints = " ".join(dict.fromkeys(a.get("reason", "") for a in normal))
            parts.append(f"next_actions={todo}; use workspace-init skill for normal missing items; {hints}")
        if diagnostics:
            tools = ", ".join(f"{a['id']}({a['for']})" for a in diagnostics)
            parts.append(f"status_only={tools}; P1 read-only diagnostic; confirm with the user "
                         "how to install or bind the missing tools; no executable command")
        if migration:
            parts.append("status_only=python_runtime.local_binding (toolchain.local_binding); "
                         "R4 migration pending; no executable command")
        return "; ".join(parts) + "; do not re-ask satisfied; error => stop."
    missing = ",".join(str(x) for x in (result.get("missing") or [])) or "-"
    if state == "error":
        codes = ",".join(str(item.get("code"))
                         for item in (result.get("errors") or []) if item.get("code")) or "-"
        return (f"[workspace-init] state=error; errors={codes}; missing={missing}; "
                "next: use workspace-init skill; do not re-ask satisfied; "
                "error => stop. 停止初始化写入，原样报告 errors[]，不得跑 workspace-init 覆盖现场。")
    if migration:
        so = "python_runtime.local_binding (toolchain.local_binding)"
        return (f"[workspace-init] state=uninitialized; missing={missing}; "
                f"status_only={so}; next: R4 migration pending; no executable command "
                "(command empty); do not run workspace-init or bind automatically for "
                "status-only items; do not re-ask satisfied; error => stop. "
                "R2 只诊断该状态，迁移由 R4 提供。")
    return (f"[workspace-init] state=uninitialized; missing={missing}; "
            "next: use workspace-init skill; do not re-ask satisfied; error => stop. "
            "只按 next_actions 补齐缺失项；ask_user=false 的项不要重问用户。")


def context_for(ws: Path, session_id: str = "") -> str | None:
    """返回要注入的文本；flag 关、initialized、每 state 已投、任何失败都返回 None。"""
    if not enabled() or not session_id:
        return None
    if _gate_core is None:
        return None
    try:
        osn = osnorm_loader.load(Path(ws))
    except osnorm_loader.OsnormUnavailable:
        return None
    result = certification(osn, Path(ws))
    if result is None:
        return None
    state = str(result.get("state"))
    if state not in DELIVERED_STATES:
        # 用户裁决 B：initialized 零上下文注入（§15 仍由 Agent 独立核验）
        return None
    path = _state_path(Path(ws))
    lock_cls = getattr(_gate_core, "_StateLock", None)
    try:
        lock = lock_cls(str(ws), "dsh", "init-coach") if lock_cls else None
        if lock is not None:
            with lock:
                return _deliver_once(osn, Path(ws), path, session_id, state, result)
        return _deliver_once(osn, Path(ws), path, session_id, state, result)
    except OSError:
        return None


def _deliver_once(osn, ws: Path, path: Path, session_id: str, state: str,
                  result: dict) -> str | None:
    try:
        raw = json.loads(osn.read_text(path))
    except (OSError, ValueError):
        raw = {}
    states, seq, counter = _normalize(raw)
    signatures = raw.get("_actions") if isinstance(raw, dict) else None
    if not isinstance(signatures, dict):
        signatures = {}
    legacy = _load_legacy(osn, ws)
    for sid, values in legacy.items():
        merged = set(states.get(sid) or []) | set(values)
        states[sid] = sorted(merged)
        seq.setdefault(sid, 0)
    delivered = set(states.get(session_id) or [])
    fresh = state not in delivered
    if state == "uninitialized":
        keys = sorted((a["id"], a["for"]) for a in result["next_actions"])
        signature = hashlib.sha256(json.dumps([sorted(result["missing"]), keys]).encode()).hexdigest()
        fresh |= signatures.get(session_id, signature) != signature
        signatures[session_id] = signature
    delivered.add(state)
    states[session_id] = sorted(delivered)
    # 持久化单调活动序号：不依赖 wall clock；当前会话本次一定是最大序号。
    counter += 1
    seq[session_id] = counter
    # 有界账本：按活动序号淘汰最旧，当前会话永不淘汰。
    if len(states) > 200:
        others = sorted((sid for sid in states if sid != session_id),
                        key=lambda sid: (seq.get(sid, 0), sid))
        for sid in others[:len(states) - 200]:
            states.pop(sid, None)
            seq.pop(sid, None)
    _save_states(osn, path, states, seq, counter, signatures)
    legacy_path = Path(ws) / LEGACY_STATE_REL
    if legacy_path.is_file():
        try:
            legacy_path.unlink()
        except OSError:
            pass
    return text_for(result) if fresh else None
