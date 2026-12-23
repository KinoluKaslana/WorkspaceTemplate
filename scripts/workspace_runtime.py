"""Shared read-only bootstrap and historical Python evidence for D7 and D9."""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from pathlib import Path, PureWindowsPath

import osnorm


def sh(*args: str, cwd: Path | None = None, timeout: float | None = None) -> tuple[int, str]:
    """跑一个外部命令并取输出。

    - 统一 UTF-8：Windows 默认 cp1252，解释器输出非 ASCII 时会 UnicodeDecodeError；
    - 兜住 OSError：目标文件不是本平台可执行格式（例如 Windows 上的 `bin/python` 脚本、
      或没有执行权限的普通文件）时，只应**降级**（版本未知），不该让整个预检崩掉。
    """
    try:
        p = osnorm.run_text(list(args), cwd=str(cwd) if cwd else None,
                            errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return 127, f"{type(e).__name__}: {e}"
    return p.returncode, (p.stdout or p.stderr or "").strip()


VENV_INTERPRETERS = (("bin", "python"), ("bin", "python3"),
                     ("Scripts", "python.exe"), ("Scripts", "python3.exe"))


def venv_interpreter(venv_dir: Path) -> Path | None:
    """venv 里的解释器：POSIX 是 `bin/python`，Windows 是 `Scripts/python.exe`。

    只认 `bin/python` 会把所有 Windows/MINGW 工作区判成 mismatch——路径布局是平台事实，
    不是用户配错。按顺序取第一个真实存在的候选。
    """
    for parts in VENV_INTERPRETERS:
        cand = venv_dir.joinpath(*parts)
        if cand.is_file():
            return cand
    return None


def venv_layout(venv_dir: Path) -> str:
    """返回解释器所在布局：`posix` / `windows` / `none`。"""
    for parts in VENV_INTERPRETERS:
        if venv_dir.joinpath(*parts).is_file():
            return "windows" if parts[0] == "Scripts" else "posix"
    return "none"


def _local_state_module(ws: Path):
    """Use the distributed sibling, without adding the inspected workspace to sys.path."""
    import local_state as _ls
    return _ls


_VERSION_PROBE = ("import sys;v=sys.version_info;"
                  "print('%d.%d.%d|%d'%(v[0],v[1],v[2],int(v>=(3,10))))")


def _init_check(source: str = "", recorded=None, actual=None,
                detail: str = "", status: str = "n/a") -> dict:
    return {"status": status, "source": source, "recorded": recorded,
            "actual": actual, "detail": detail}


def _rel_text(ws: Path, path: Path) -> str:
    """把本机路径相对工作区化（认证 JSON 不泄漏宿主绝对路径）。

    不能 `resolve()`：venv 的 `bin/python` 常是 symlink，解析后会跳出工作区，
    反而把宿主解释器绝对路径写进 `checks`。
    """
    try:
        rel = os.path.relpath(str(path), str(ws))
        if rel != ".." and not rel.startswith(".." + os.sep):
            return Path(rel).as_posix()
    except (OSError, ValueError):
        pass
    return str(path)


def _venv_relpath_problem(value: object) -> str | None:
    """venv 标识必须是工作区相对路径：拒绝空、`.`/`..` 越界、绝对路径与盘符。

    与 `local_state._venv_relpath_problem` 同一判据（认证器可能在旧实例里缺
    `local_state.py`，不能把认证降级成 import 依赖）。
    """
    if not isinstance(value, str):
        return "not-a-string"
    if not value or value != value.strip():
        return "empty-or-padded"
    if value in (".", ".."):
        return "dot"
    if ".." in Path(value).parts or ".." in PureWindowsPath(value).parts:
        return "parent-traversal"
    if Path(value).is_absolute() or PureWindowsPath(value).is_absolute():
        return "absolute"
    win = PureWindowsPath(value)
    if win.drive or win.root:
        return "windows-rooted"
    if value.startswith(("/", "\\")):
        return "rooted"
    return None


def _load_bootstrap_checked(ws: Path, *, require_schema: bool = True) -> tuple[dict | None, dict | None]:
    """读 bootstrap：任何不可读/损坏/非法版本都返回结构化 `(None, error)`。

    B.2（D7.1）：旧实现直接 `json.loads(read_text(...))`，损坏 JSON 抛 traceback；
    这里显式捕获 `(OSError, UnicodeError, json.JSONDecodeError)` 并输出稳定的
    `E_BOOTSTRAP_*` 错误码，供认证器与机械入口共用。
    """
    p = Path(ws) / ".workspace" / "bootstrap.json"
    if p.parent.is_symlink() or p.is_symlink():
        return None, {"code": "E_BOOTSTRAP_IO", "field": "bootstrap",
                      "detail": "bootstrap.json 是符号链接，拒绝读取（可能指向工作区外）"}
    if not p.exists():
        return None, {"code": "E_BOOTSTRAP_MISSING", "field": "bootstrap",
                      "detail": "缺 .workspace/bootstrap.json：根载体缺失，绝不猜「未初始化」"}
    if not p.is_file():
        return None, {"code": "E_BOOTSTRAP_IO", "field": "bootstrap",
                      "detail": "bootstrap.json 不是常规文件"}
    try:
        text = osnorm.read_text(p, bom=True)
    except OSError as exc:
        return None, {"code": "E_BOOTSTRAP_IO", "field": "bootstrap",
                      "detail": f"bootstrap.json 不可读：{type(exc).__name__}: {exc}"}
    except UnicodeError as exc:
        return None, {"code": "E_BOOTSTRAP_CORRUPT", "field": "bootstrap",
                      "detail": f"bootstrap.json 不是 UTF-8：{exc}"}
    try:
        def unique(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError("duplicate bootstrap key")
            return obj

        data = json.loads(text, object_pairs_hook=unique)
        json.dumps(data, allow_nan=False)
    except (ValueError, RecursionError) as exc:
        return None, {"code": "E_BOOTSTRAP_CORRUPT", "field": "bootstrap",
                      "detail": f"bootstrap.json JSON 损坏：{exc}"}
    if not isinstance(data, dict):
        return None, {"code": "E_BOOTSTRAP_CORRUPT", "field": "bootstrap",
                      "detail": "bootstrap.json 顶层必须是对象"}
    if "schema_version" in data:
        sv = data["schema_version"]
        # `True == 1`、`1.0 == 1`：只认精确整数 1
        if type(sv) is not int or sv != 1:
            if require_schema:
                return None, {"code": "E_BOOTSTRAP_SCHEMA", "field": "bootstrap",
                              "detail": f"schema_version 非法（只接受整数 1）：{sv!r}"}
            # 普通 preflight 保留旧行为：交给 bootstrap_schema 行报 mismatch，不中断整轮
    elif require_schema:
        # 认证器 fail-closed；普通 preflight 保留旧行为（缺字段只 WARN，不阻断）
        return None, {"code": "E_BOOTSTRAP_SCHEMA", "field": "bootstrap",
                      "detail": "bootstrap 缺 schema_version（只接受整数 1）"}
    template = data.get("template", {})
    if not isinstance(template, dict) or not isinstance(template.get("source_repo", ""), str):
        return None, {"code": "E_TEMPLATE_INVALID", "field": "bootstrap",
                      "detail": "bootstrap.template 或来源字段无效"}
    return data, None


def _probe_python(exe: Path) -> dict:
    """实跑解释器并取版本 + `>=3.10` 标志；只查文件存在是不够的（B.3）。"""
    rc, out = sh(str(exe), "-B", "-I", "-S", "-c", _VERSION_PROBE, timeout=5)
    text = (out or "").strip()
    version = None
    min_310 = False
    if "|" in text:
        head, _, flag = text.partition("|")
        version = head.strip() or None
        min_310 = flag.strip() == "1"
    ok = rc == 0 and version is not None and min_310
    return {"rc": rc, "version": version, "min_310": min_310, "ok": ok,
            "output": text[-200:]}


def _venv_dirs(ws: Path) -> list[str]:
    return sorted(p.name for p in Path(ws).glob(".venv-*") if p.is_dir())


def _mcp_meta_missing(runtime: object) -> list[str]:
    """MCP 元数据只认非空字符串；bool/list/数字等一律视为缺失。"""
    if not isinstance(runtime, dict):
        return ["mcp_server", "mcp_tool"]
    missing = []
    for key in ("mcp_server", "mcp_tool"):
        value = runtime.get(key)
        if not isinstance(value, str) or not value.strip():
            missing.append(key)
    return missing


def _probe_dir(path: Path) -> tuple[str, str]:
    """lstat + listdir：区分真正缺失与权限/非目录/不可枚举。"""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "missing", "ENOENT"
    except PermissionError as exc:
        return "inaccessible", f"权限拒绝：{exc}"
    except OSError as exc:
        return "inaccessible", f"{type(exc).__name__}: {exc}"
    if stat.S_ISLNK(st.st_mode):
        return "inaccessible", "是符号链接（载体路径不允许软链）"
    if not stat.S_ISDIR(st.st_mode):
        return "inaccessible", "存在但不是目录"
    try:
        os.listdir(path)
    except PermissionError as exc:
        return "inaccessible", f"目录不可枚举：{exc}"
    except OSError as exc:
        return "inaccessible", f"目录不可枚举：{type(exc).__name__}: {exc}"
    return "dir", ""


def _classify_local_carrier(ws: Path) -> dict:
    """共享分类：`.local` / `.local/v1` 载体形状 + 空 ctx 兼容。

    认证、`--layout-only`、默认 preflight 都只从这里取“是否有本机绑定状态”：
      - MISSING：`.local`/`v1` 真正不存在（含仅 `migrations` 归档）；
      - EMPTY：`v1` 是目录但没有非空绑定（空 ctx/空目录，兼容 grandfather）；
      - BOUND：`v1` 下有 runtime.json 或非空 context；
      - INVALID_ROOT：`.local`/`v1` 是文件、软链、权限不可搜索/不可枚举或其他 OSError。
    """
    local = Path(ws) / ".workspace" / ".local"
    local_kind, local_detail = _probe_dir(local)
    if local_kind == "missing":
        return {"status": "MISSING", "detail": "ENOENT"}
    if local_kind != "dir":
        return {"status": "INVALID_ROOT",
                "detail": f".workspace/.local 不可访问：{local_detail}"}
    v1 = local / "v1"
    v1_kind, v1_detail = _probe_dir(v1)
    if v1_kind == "missing":
        return {"status": "MISSING", "detail": "ENOENT"}
    if v1_kind != "dir":
        return {"status": "INVALID_ROOT",
                "detail": f".workspace/.local/v1 不可访问：{v1_detail}"}
    return {"status": "BOUND" if _local_binding_present(ws) else "EMPTY"}



def valid_workspace_id(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(
        r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value, re.I))


def _local_binding_present(ws: Path) -> bool:
    """`.local/v1/` 下是否有非空绑定状态（runtime.json 或非空 context 目录）。

    迁移归档 `.local/migrations/` 与空 context 目录（失败发布的残渣）不触发
    `E_WORKSPACE_ID_INVALID`；S7 grandfather 与 S8 的 rc=3 不被归档区污染。
    """
    v1 = Path(ws) / ".workspace" / ".local" / "v1"
    if not v1.is_dir():
        return False
    try:
        children = list(v1.iterdir())
    except OSError:
        return True
    for child in children:
        if child.name == "runtime.json":
            return True
        if child.is_dir():
            # 空 context 目录是失败发布残渣，不算“非空绑定状态”
            try:
                if any(child.iterdir()):
                    return True
            except OSError:
                return True
    return False


def _check_python_binding(ws, boot, check, err, miss, warnings, grandfathered,
                          *, probe_runtime=True):
    """D7 binding evidence, also used by the D9 Python adapter."""
    wid = boot.get("workspace_id")
    wid_present = "workspace_id" in boot
    if wid_present and not valid_workspace_id(wid):
        err("E_WORKSPACE_ID_INVALID", "python_runtime",
            f"workspace_id 非法 UUID：{wid!r}")
        check.update(status="error", recorded=wid,
                                        detail="workspace_id 非法，本机上下文无法定位")
        wid = None
    if wid is None and _local_binding_present(ws):
        # 仅“运行时绑定区”有内容才算有状态；`.local/migrations` 归档区不参与身份判定
        err("E_WORKSPACE_ID_INVALID", "python_runtime",
            "存在 .workspace/.local/v1 运行时绑定状态但 bootstrap 缺合法 workspace_id")
        check.update(status="error",
                                        actual={"local_v1": ".workspace/.local/v1"},
                                        detail="本机绑定状态存在但缺 workspace_id")
    carrier = _classify_local_carrier(ws)
    local_root_invalid = carrier["status"] == "INVALID_ROOT"
    if local_root_invalid:
        err("E_LOCAL_STATE_ROOT_INVALID", "python_runtime",
            f"{carrier.get('detail')}（禁止折成无绑定/回退旧 bootstrap.python）")
        check.update(
            status="error", source="local-state",
            actual={"carrier": carrier["status"],
                    "detail": carrier.get("detail")},
            detail="本机状态根载体非法")
    reason = "no-local-state" if carrier["status"] in ("MISSING", "EMPTY") else "no-self-state"
    local: dict = {"status": "no-local-state", "reason": reason}
    ident = None
    _ls = None
    try:
        _ls = _local_state_module(ws)
    except ImportError:
        _ls = None
    if _ls is not None and not local_root_invalid:
        # 契约 fail-closed ⑤：本机身份不可解析一律 error（不得静默当作「新工作区」）。
        ident = _ls.resolve_identity(os.environ, _ls.detect_platform_info())
        if ident is None:
            local = {"status": "IDENTITY_UNAVAILABLE", "reason": "identity-unavailable"}
        elif wid:
            if carrier["status"] in ("EMPTY", "MISSING"):
                # 空 context/仅归档是兼容态：不送 read_state（否则 missing-runtime 误报
                # CORRUPT），保持 no-local 以便 S7/S8 grandfather
                pass
            else:
                try:
                    local = _ls.read_state(ws, wid, ident, ephemeral=False)
                except (OSError, ValueError) as exc:
                    local = {"status": "CORRUPT",
                             "reason": f"{type(exc).__name__}: {exc}"}

    local_status = local.get("status")
    local_reason = local.get("reason")
    if local_root_invalid:
        pass
    elif local_status == "IDENTITY_UNAVAILABLE":
        err("E_IDENTITY_UNAVAILABLE", "python_runtime",
            "本机机器身份不可解析（machine-id/MachineGuid/本机种子均不可得）")
        check.update(status="error", source="local-state",
                                        actual={"local_status": "IDENTITY_UNAVAILABLE"},
                                        detail="身份不可解析，禁止回退旧 bootstrap.python")
    elif local_status == "CORRUPT" or local_reason == "root-mismatch":
        err("E_LOCAL_RUNTIME_CORRUPT", "python_runtime",
            f"本机 runtime.json 损坏或 root_binding 失配（{local_reason}）："
            "禁止回退 bootstrap.python 洗白")
        check.update(
            status="error", source="local-state",
            actual={"local_status": local_status, "reason": local_reason},
            detail="corrupt-runtime-json-no-legacy-fallback")
    elif local_status == "BOUND":
        data = local.get("data") or {}
        mode = data.get("mode")
        runtime = data.get("runtime") or {}
        if not isinstance(runtime, dict):
            runtime = {}
        if mode == "mcp":
            meta_missing = _mcp_meta_missing(runtime)
            venvs = _venv_dirs(ws)
            if venvs:
                err("E_MCP_VENV_CONFLICT", "python_runtime",
                    f"mode=mcp 却存在本地 venv 目录：{venvs}")
                check.update(
                    status="error", source="local-state",
                    recorded={"mode": mode}, actual={"venvs": venvs},
                    detail="MCP 模式不得同时建本地 venv")
            elif meta_missing:
                err("E_MCP_METADATA_MISSING", "python_runtime",
                    f"mode=mcp 缺元数据：{meta_missing}")
                check.update(
                    status="error", source="local-state",
                    recorded={"mode": mode}, actual={"runtime": runtime},
                    detail="MCP 模式必须登记 mcp_server/mcp_tool")
            else:
                check.update(
                    status="ok", source="local-state",
                    recorded={"mode": mode, "runtime": runtime},
                    actual={"layout": "n/a", "mcp_server": runtime.get("mcp_server"),
                            "mcp_tool": runtime.get("mcp_tool")})
                warnings.append("mcp_tool_requires_session_check")
        else:
            rel = data.get("venv_relpath")
            problem = _venv_relpath_problem(rel) if _ls is not None else "no-local-state"
            if problem is not None:
                err("E_RUNTIME_IDENTIFIER_INVALID", "python_runtime",
                    f"venv_relpath 非法（{problem}）：{rel!r}")
                check.update(
                    status="error", source="local-state",
                    recorded={"mode": mode, "venv_relpath": rel},
                    detail="venv 相对路径越界或缺失")
            else:
                venv_dir = Path(ws) / rel
                exe = venv_interpreter(venv_dir)
                if exe is None:
                    if venv_dir.is_dir():
                        # 空/半截 venv 目录：不是“跨机未建目录”，按损坏 fail-closed
                        err("E_VENV_BROKEN", "python_runtime",
                            f"登记的 venv 目录存在但找不到解释器：{rel}")
                        check.update(
                            status="error", source="local-state",
                            recorded={"mode": mode, "identifier": rel},
                            actual={"venv": rel, "layout": "none",
                                    "interpreter": None},
                            detail="venv 目录存在但解释器缺失")
                    else:
                        check.update(
                            status="uninitialized", source="local-state",
                            recorded={"mode": mode, "identifier": rel},
                            actual={"venv": rel, "layout": "none"},
                            detail="登记的 venv 目录/解释器不存在")
                        miss("python_runtime.venv", "rebuild_venv")
                elif probe_runtime:
                    probe = _probe_python(exe)
                    if probe["rc"] != 0:
                        err("E_VENV_BROKEN", "python_runtime",
                            f"解释器存在但执行失败（rc={probe['rc']}）：{_rel_text(ws, exe)}")
                        check.update(
                            status="error", source="local-state",
                            recorded={"mode": mode, "identifier": rel},
                            actual={"interpreter": _rel_text(ws, exe),
                                    "version": probe["version"], "rc": probe["rc"]},
                            detail="venv interpreter rc != 0")
                    elif not probe["min_310"]:
                        err("E_PYTHON_TOO_OLD", "python_runtime",
                            f"解释器版本 <3.10：{probe['version']}")
                        check.update(
                            status="error", source="local-state",
                            recorded={"mode": mode, "identifier": rel},
                            actual={"interpreter": _rel_text(ws, exe),
                                    "version": probe["version"], "min_310": False},
                            detail="Python 版本低于 3.10")
                    else:
                        check.update(
                            status="ok", source="local-state",
                            recorded={"mode": mode, "identifier": rel,
                                      "version": data.get("version")},
                            actual={"layout": venv_layout(venv_dir),
                                    "interpreter": _rel_text(ws, exe),
                                    "version": probe["version"], "min_310": True})
                        if isinstance(boot.get("python"), dict):
                            warnings.append("legacy_bootstrap_python_present")
    elif not probe_runtime:
        pass
    elif (local_status in ("UNBOUND", "no-local-state")
          and local_reason != "root-mismatch"
          and _local_binding_present(ws)):
        # 他机已有实质 .local/v1 绑定、本机 UNBOUND：旧 python 不得把本机洗成 initialized
        check.update(
            status="uninitialized", source="local-state",
            recorded={"local_status": local_status, "reason": local_reason},
            actual={"foreign_binding": True},
            detail="他机绑定存在但本机未绑：按本机身份重新配置，不回退旧 bootstrap.python")
        miss("python_runtime", "configure_python")
    elif local_status in ("UNBOUND", "no-local-state") and local_reason != "root-mismatch":
        # 旧工作区（无实质 .local/v1 绑定）：仅「物理 venv 可跑」的本地模式受限 grandfather
        legacy = boot.get("python")
        legacy_section_invalid = ("python" in boot and legacy is not None
                                  and not isinstance(legacy, dict))
        legacy_mode = legacy.get("mode") if isinstance(legacy, dict) else None
        if legacy_section_invalid:
            err("E_PYTHON_SECTION_INVALID", "python_runtime",
                f"bootstrap.python 必须是对象或 null：{type(legacy).__name__}")
            check.update(
                status="error", source="bootstrap(legacy)",
                recorded={"python_type": type(legacy).__name__},
                detail="bootstrap.python 结构非法")
        elif legacy_mode in ("uv", "local-venv", "venv"):
            mode = "local-venv" if legacy_mode == "venv" else legacy_mode
            ident_text = ((legacy.get("runtime") or {}).get("identifier") or "").strip()
            problem = _venv_relpath_problem(ident_text) if ident_text else "empty"
            if problem is not None:
                err("E_RUNTIME_IDENTIFIER_INVALID", "python_runtime",
                    f"bootstrap.python.runtime.identifier 非法（{problem}）")
                check.update(
                    status="error", source="bootstrap(legacy)",
                    recorded={"mode": legacy_mode, "identifier": ident_text},
                    detail="旧运行时标识不是工作区相对路径")
            else:
                venv_dir = Path(ws) / ident_text
                exe = venv_interpreter(venv_dir)
                if exe is None:
                    if venv_dir.is_dir():
                        err("E_VENV_BROKEN", "python_runtime",
                            f"旧记录的 venv 目录存在但找不到解释器：{ident_text}")
                        check.update(
                            status="error", source="bootstrap(legacy)",
                            recorded={"mode": mode, "identifier": ident_text},
                            actual={"venv": ident_text, "layout": "none",
                                    "interpreter": None},
                            detail="旧 venv 目录存在但解释器缺失")
                    else:
                        check.update(
                            status="uninitialized", source="bootstrap(legacy)",
                            recorded={"mode": mode, "identifier": ident_text},
                            actual={"venv": ident_text, "layout": "none"},
                            detail="旧记录指向的 venv 不存在")
                        miss("python_runtime.venv", "rebuild_venv")
                else:
                    probe = _probe_python(exe)
                    if probe["rc"] != 0:
                        err("E_VENV_BROKEN", "python_runtime",
                            f"旧解释器存在但执行失败（rc={probe['rc']}）")
                        check.update(
                            status="error", source="bootstrap(legacy)",
                            recorded={"mode": mode, "identifier": ident_text},
                            actual={"interpreter": _rel_text(ws, exe),
                                    "rc": probe["rc"]},
                            detail="legacy venv interpreter rc != 0")
                    elif not probe["min_310"]:
                        err("E_PYTHON_TOO_OLD", "python_runtime",
                            f"旧解释器版本 <3.10：{probe['version']}")
                        check.update(
                            status="error", source="bootstrap(legacy)",
                            recorded={"mode": mode, "identifier": ident_text},
                            actual={"interpreter": _rel_text(ws, exe),
                                    "version": probe["version"], "min_310": False},
                            detail="legacy Python < 3.10")
                    else:
                        check.update(
                            status="ok", source="bootstrap(legacy)",
                            recorded={"mode": mode, "identifier": ident_text,
                                      "version": legacy.get("version")},
                            actual={"layout": venv_layout(venv_dir),
                                    "interpreter": _rel_text(ws, exe),
                                    "version": probe["version"], "min_310": True},
                            detail="grandfathered-physical-venv")
                        grandfathered.append("python:bootstrap-legacy")
                        warnings.append("legacy_bootstrap_python_should_migrate")
        elif legacy_mode == "mcp":
            venvs = _venv_dirs(ws)
            if venvs:
                err("E_MCP_VENV_CONFLICT", "python_runtime",
                    f"bootstrap.python.mode=mcp 却存在本地 venv：{venvs}")
                check.update(
                    status="error", source="bootstrap(legacy)",
                    recorded={"mode": "mcp"}, actual={"venvs": venvs},
                    detail="MCP 模式不得同时建本地 venv")
            else:
                runtime = (legacy.get("runtime") or {}) if isinstance(legacy, dict) else {}
                if not isinstance(runtime, dict):
                    runtime = {}
                meta_missing = _mcp_meta_missing(runtime)
                if meta_missing:
                    err("E_MCP_METADATA_MISSING", "python_runtime",
                        f"bootstrap.python.mode=mcp 缺元数据：{meta_missing}")
                    check.update(
                        status="error", source="bootstrap(legacy)",
                        recorded={"mode": "mcp"}, actual={"runtime": runtime},
                        detail="MCP 模式必须登记 mcp_server/mcp_tool")
                else:
                    check.update(
                        status="uninitialized", source="bootstrap(legacy)",
                        recorded={"mode": "mcp", "runtime": runtime},
                        actual={"local_binding": False},
                        detail="旧 MCP 记录尚未下沉到本机 runtime.json")
                    miss("python_runtime.local_binding", "runtime_migration_pending")
        elif legacy_mode in (None, "unconfigured"):
            check.update(
                status="uninitialized", source="bootstrap(legacy)" if legacy is not None
                else "none", recorded={"mode": legacy_mode},
                actual={"configured": False},
                detail="运行时未配置")
            miss("python_runtime", "configure_python")
        else:
            err("E_PYTHON_MODE_INVALID", "python_runtime",
                f"bootstrap.python.mode 非法：{legacy_mode!r}")
            check.update(
                status="error", source="bootstrap(legacy)",
                recorded={"mode": legacy_mode}, detail="非法运行时模式")
    else:
        err("E_LOCAL_RUNTIME_CORRUPT", "python_runtime",
            f"本机状态不可用：{local_status}/{local_reason}")
        check.update(status="error", source="local-state",
                                        actual={"local_status": local_status,
                                                "reason": local_reason})

    return local_status
