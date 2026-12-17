#!/usr/bin/env python3
"""跨设备预检：核对「登记的事实」与「这台机器上的实际状态」。

为什么需要：工作区在多台设备上各自克隆，**路径、模板克隆、venv、hostname 都可能不同**。
按另一台机器的路径写死的事实，会让所有辅助工具（verify_rules / docs_index / hook / skill）
在这台机器上静默失效。本脚本把差异摊开，交给用户裁决，**不自动改写记录**。

检查项（每项给 recorded / actual / status / action）：
  host            当前主机名
  bootstrap_schema bootstrap 结构版本（只接受整数 1；缺失 warn / 其它 mismatch）
  workspace_root  TOOLS §1 是否登记了本机路径、是否与当前 cwd 一致
  python          本机 runtime.json（旧工作区回退 bootstrap.python）记录的 venv 是否存在、版本是否一致
  template_runtime 模板正主树是否误配本机 Python 运行时（仅 warning）
  gate            本机 gate.json 结论 vs 运行期证据（§15；configured 但 TTL 内无证据 = mismatch）
  template_clone  template.local_clone 是否存在、remote 是否与 source_repo 一致、HEAD 分支
  skills          目录 ↔ REGISTRY.md ↔ TOOLS.md 三方一致
  template_files  TEMPLATE_FILES 是否齐全
  text_encoding   模板层/用户可编辑文件的 BOM 与换行（WARN，附一条 --fix 命令）
  notes_index     notes/INDEX.md 是否存在
  docs_index      docs/ 存在时索引是否新鲜（不存在则 n/a）
  git             remote / 当前分支 / 上游 / ahead-behind / 脏文件数 / .hook-state 与 .local 是否被忽略

用法：python3 scripts/workspace_preflight.py [--workspace .] [--json] [--strict]
退出码：0 无 mismatch；1 有 mismatch（--strict 时 warning 也算）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import shutil
import re
import stat
import socket
import subprocess
import sys
from pathlib import Path, PureWindowsPath

if __name__ == "__main__":
    sys.dont_write_bytecode = True

# 文本 I/O、子进程解码与 stdio 契约的单一实现：osnorm。脚本直跑（sys.path[0]=scripts/）
# 与被 importlib 按文件加载两种入口都要能解析兄弟模块，所以先把脚本目录钉进 sys.path。
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import osnorm  # noqa: E402 - 依赖上面的 sys.path 注入

from repo_identity import classify as classify_repo

osnorm.configure_stdio()


OK, WARN, BAD, NA = "ok", "warn", "mismatch", "n/a"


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


def resolve_venv_dir(ws: Path, ident: str) -> Path:
    r"""把 bootstrap 里的 `runtime.identifier` 解析成 venv 目录。

    支持三种写法：venv 目录名（相对工作区）、POSIX 绝对路径、Windows 盘符路径（`D:\ws\.venv-314`）。
    解析口径只此一处——preflight 的 python 项与 `--layout-only` 都走它。
    """
    ident = (ident or "").strip()
    if re.match(r"^[A-Za-z]:[\\/]", ident):
        return Path(ident.replace("\\", "/"))
    path = Path(ident) if ident else ws
    if ident and not path.is_absolute():
        path = ws / ident
    return path


def describe_layout(venv_dir: Path) -> dict:
    """只读诊断：这个 venv 目录里解释器在哪、是什么版本。

    **布局是本机派生事实，永远现算**——不接受外部传入的布局/解释器路径
    （那会把"现场核验"降级成"信任一份可能过期或被伪造的快照"）。
    """
    exe = venv_interpreter(venv_dir)
    out = {
        "venv": str(venv_dir),
        "layout": venv_layout(venv_dir),
        "interpreter": str(exe) if exe else None,
        "version": None,
        "candidates": [f"{a}/{b}" for a, b in VENV_INTERPRETERS],
        "source": "probed-on-host",
    }
    if exe:
        rc, ver = sh(str(exe), "-c", "import sys;print(sys.version.split()[0])")
        # 只有真正跑成功才认这个版本；跑不起来（不是本平台可执行格式 / 没权限）就留 None，
        # 不把错误文本冒充成版本号。
        out["version"] = (ver or None) if rc == 0 else None
    return out


def item(id_: str, recorded, actual, status: str, action: str = "") -> dict:
    return {"id": id_, "recorded": recorded, "actual": actual, "status": status, "action": action}


def norm_url(u: str) -> str:
    u = (u or "").rstrip("/")
    return u[:-4] if u.endswith(".git") else u


def _origin_push_urls(ws: Path) -> list[str]:
    """读取 origin 的全部 push URL；无仓库/无 remote 时返回空列表。"""
    rc, out = sh("git", "-C", str(ws), "remote", "get-url", "--push", "--all", "origin")
    return [line.strip() for line in out.splitlines() if line.strip()] if rc == 0 else []


def _local_state_module(ws: Path):
    """按文件分发位置导入 `local_state.py`（旧实例缺该脚本时由调用方降级）。"""
    scripts = Path(ws) / "scripts"
    if (scripts / "local_state.py").is_file() and str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import local_state as _ls
    return _ls


def _python_state(ws: Path, boot: dict) -> dict:
    """运行时状态：本机 `.local` 优先（python.mode 已下沉），bootstrap.python 仅旧位置兼容。

    B.1/N1：载体分类（`_classify_local_carrier`）与认证共享；INVALID_ROOT /
    NO_WORKSPACE_ID / CORRUPT / root-mismatch 显式返回 local_status，绝不回退
    `bootstrap.python`；MISSING/EMPTY 才允许旧 grandfather。
    """
    carrier = _classify_local_carrier(ws)
    if carrier["status"] == "INVALID_ROOT":
        return {"mode": None, "runtime": {}, "version": None, "source": "local-state",
                "local_status": "INVALID_ROOT",
                "error_code": "E_LOCAL_STATE_ROOT_INVALID",
                "reason": carrier.get("detail")}
    if carrier["status"] in ("MISSING", "EMPTY"):
        legacy = boot.get("python")
        if isinstance(legacy, dict):
            return {**legacy, "source": "bootstrap(legacy)"}
        return {"source": "none"}
    try:
        _ls = _local_state_module(ws)
    except ImportError:
        _ls = None
    if _ls is None:
        return {"mode": None, "runtime": {}, "version": None, "source": "local-state",
                "local_status": "CORRUPT", "error_code": "E_LOCAL_RUNTIME_CORRUPT",
                "reason": "local_state.py missing"}
    wid = _ls.workspace_id_of(Path(ws))
    if not wid:
        return {"mode": None, "runtime": {}, "version": None, "source": "local-state",
                "local_status": "NO_WORKSPACE_ID",
                "error_code": "E_WORKSPACE_ID_INVALID",
                "reason": "本机绑定存在但 bootstrap 缺合法 workspace_id"}
    try:
        ident = _ls.resolve_identity(os.environ, _ls.detect_platform_info())
        if ident is None:
            return {"mode": None, "runtime": {}, "version": None, "source": "local-state",
                    "local_status": "IDENTITY_UNAVAILABLE",
                    "error_code": "E_IDENTITY_UNAVAILABLE",
                    "reason": "identity-unavailable"}
        res = _ls.read_state(Path(ws), wid, ident, ephemeral=False)
        status = res.get("status")
        if status == "BOUND":
            data = res.get("data") or {}
            return {"mode": data.get("mode"), "runtime": data.get("runtime") or {},
                    "version": data.get("version"), "source": "local-state"}
        if status == "CORRUPT" or res.get("reason") == _ls.R_ROOT_MISMATCH:
            return {"mode": None, "runtime": {}, "version": None,
                    "source": "local-state", "local_status": status,
                    "error_code": "E_LOCAL_RUNTIME_CORRUPT",
                    "reason": res.get("reason")}
        return {"mode": None, "runtime": {}, "version": None, "source": "local-state",
                "local_status": status, "reason": res.get("reason")}
    except (OSError, ValueError) as exc:
        return {"mode": None, "runtime": {}, "version": None,
                "source": "local-state", "local_status": "ERROR",
                "error_code": "E_LOCAL_RUNTIME_CORRUPT",
                "reason": f"{type(exc).__name__}: {exc}"}

def _gate_record(ws: Path) -> dict:
    """只读取本机分片的结论，并报告来源。"""
    try:
        from gate_status import gate_record_path

        data = json.loads(osnorm.read_text(gate_record_path(ws)))
        if isinstance(data, dict):
            return {**data, "source": "gate.json"}
    except (ImportError, OSError, ValueError):
        pass
    return {"source": "none"}


# ============================================================ D7.1 认证器与机械入口
#
# 契约（R2@3.8.7）：唯一认证入口在本脚本内，不新建独立认证脚本，复用这里的
# `VENV_INTERPRETERS` / `resolve_venv_dir`。认证是**只读、离线、幂等**的：
# 零写盘（绝不调 ensure_workspace_id）、不跑 git fetch、不跑编码/索引扫描。
INIT_SCHEMA_VERSION = 1
INIT_CHECK_KEYS_V1 = ("bootstrap", "workspace_status", "python_runtime", "git", "readme")
INIT_CHECK_KEYS_V2 = ("bootstrap", "workspace_status", "toolchain", "git", "readme")
INIT_CONTRACT_CHECK_KEYS = {1: INIT_CHECK_KEYS_V1, 2: INIT_CHECK_KEYS_V2}
INIT_CHECK_KEYS = INIT_CHECK_KEYS_V1
INIT_EXIT_CODES = {"initialized": 0, "uninitialized": 3, "error": 1}
README_STATES = {"undecided", "generated-auto", "generated-provided", "declined"}
README_MODE_BY_STATUS = {"generated-auto": "auto", "generated-provided": "provided",
                         "declined": "declined"}
OBLIGATIONS_REMAINING = (
    "R24: 主 Agent 任务开始前完整读取 AGENT_RULES.md（及存在的 *.custom.md）并常驻上下文",
    "R114: 受管写入前按当前 harness 运行 scripts/gate_status.py --require <harness> --ttl-minutes 30",
    "R96: 任务模式声明完成前执行 .workspace/skills/delivery-closure/ 闭环",
)
_VERSION_PROBE = ("import sys;v=sys.version_info;"
                  "print('%d.%d.%d|%d'%(v[0],v[1],v[2],int(v>=(3,10))))")
_CANONICAL_ROLE = "canonical-template"
TOOL_VERSION = "4.3.8.7"

# next_actions 的单一注册表：所有实际发出的 action 必须从这里构造（禁止散落字符串）。
# 用户裁决 A：id 用具体动作动词；新增动作 = 注册表 + docs/next-actions.md + 测试。
NEXT_ACTIONS = {
    "activate_workspace": {
        "for": "workspace_status",
        "ask_user": False,
        "skill": "workspace-init",
        "command": "python3 scripts/pyenv_init.py --mode uv|venv|mcp --apply",
        "reason": "完成运行时绑定后由 pyenv_init 机械翻 workspace_status=active，不重问用户",
    },
    "configure_python": {
        "for": "python_runtime",
        "ask_user": True,
        "skill": "workspace-init",
        "command": "python3 scripts/pyenv_init.py --mode uv|venv|mcp --apply",
        "reason": "按 §0 询问用户三选一（uv 默认 / 手动 venv / MCP），再绑定本机运行时",
    },
    "rebuild_venv": {
        "for": "python_runtime.venv",
        "ask_user": False,
        "skill": "workspace-init",
        "command": "python3 scripts/pyenv_init.py --mode uv|venv --apply",
        "reason": "本机已登记模式但 venv 缺失：按原模式重建，不重问用户",
    },
    "runtime_migration_pending": {
        "for": "python_runtime.local_binding",
        "ask_user": False,
        "skill": "legacy-workspace-upgrade",
        "command": "",
        "status_only": True,
        "reason": "旧 bootstrap.python=mcp 尚未绑定本机；R4 迁移引擎已提供"
                  "（--migrate-init，默认 dry-run、显式 --apply），本动作仍为 "
                  "status-only：不产生可执行命令，也不自动迁移",
    },
    "decide_git_repo": {
        "for": "git.decision",
        "ask_user": True,
        "skill": "workspace-init",
        "command": "python3 scripts/workspace_preflight.py --record-git initialized|declined",
        "reason": "按 §0.3 核验/抹除模板 .git 后询问用户立即建仓（initialized）或暂不建仓（declined）",
    },
    "decide_readme": {
        "for": "readme.decision",
        "ask_user": True,
        "skill": "workspace-init",
        "command": "python3 scripts/workspace_preflight.py --record-readme auto|provided|declined",
        "reason": "建仓后必须询问用户是否重构 README，再记录用户选择的方式",
    },
    "resolve_required_tool": {
        "for": "toolchain",
        "ask_user": True,
        "skill": "",
        "command": "",
        "status_only": True,
        "reason": "确认所缺的必需工具及本机安装或绑定方式",
    },
}
NEXT_ACTION_IDS = frozenset(NEXT_ACTIONS)
NEXT_ACTION_FOR_KEYS = frozenset(spec["for"] for spec in NEXT_ACTIONS.values())


def _init_check(source: str = "", recorded=None, actual=None,
                detail: str = "", status: str = "n/a") -> dict:
    return {"status": status, "source": source, "recorded": recorded,
            "actual": actual, "detail": detail}



def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


def _now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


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
    if p.is_symlink():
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
        data = json.loads(text)
    except json.JSONDecodeError as exc:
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


def _git_origin(ws: Path) -> tuple[bool, str]:
    """返回 `(可读, origin)`；`rc==1` 表示合法地没有 origin。"""
    rc, out = sh("git", "-C", str(ws), "config", "--local", "--get",
                 "remote.origin.url")
    if rc == 0:
        return True, out.strip()
    if rc == 1 and not out.strip():
        return True, ""
    return False, ""


def _git_config_value(ws: Path, key: str) -> str:
    rc, out = sh("git", "-C", str(ws), "config", "--local", "--get", key)
    return out.strip() if rc == 0 else ""


def _git_top_error(err, checks: dict, top_ok: bool, top: str, dotgit: bool,
                  *, decision_source: str = "") -> None:
    """记录 `.git` 存在但工作树根不可解析/不属于本工作区的结构化错误。"""
    recorded = {"status": "declined", "decision_source": decision_source} \
        if decision_source else {"dotgit": dotgit}
    if not top_ok:
        err("E_GIT_UNREADABLE", "git",
            "存在 .git 但 git rev-parse --show-toplevel 失败（悬空/损坏 .git）")
        checks["git"].update(status="error", actual={"dotgit": dotgit},
                             recorded=recorded, detail="git 工作树根不可解析")
    else:
        err("E_GIT_TOPLEVEL_MISMATCH", "git",
            f"git 工作树根不是当前工作区：{top!r}")
        checks["git"].update(status="error",
                             actual={"dotgit": dotgit, "toplevel": top},
                             recorded=recorded,
                             detail="`.git` 指向父目录/其他工作树")


def _git_default_branch(ws: Path) -> str:
    rc, out = sh("git", "-C", str(ws), "symbolic-ref", "--short", "HEAD")
    return out.strip() if rc == 0 else ""


def _has_dotgit(ws: Path) -> bool:
    """当前工作区自身是否有 `.git` 实体：目录、worktree gitfile，或悬空软链（lstat）。"""
    dot = Path(ws) / ".git"
    return dot.exists() or dot.is_symlink()


def _git_toplevel(ws: Path) -> tuple[bool, str]:
    """`git rev-parse --show-toplevel`：证明 `.git` 真的属于当前工作区根。

    父目录的 `.git`、损坏的 `.git` 文件或不完整的仓库都可能让 git 命令成功但
    toplevel 指向别处；认证器不能把这种“看起来有 .git”当 initialized。
    """
    rc, out = sh("git", "-C", str(ws), "rev-parse", "--show-toplevel")
    return (rc == 0 and bool(out.strip())), out.strip()


def _is_local_dir_origin(origin: str) -> bool:
    """测试副本例外只认「本机真实存在的本地目录」：远端 URL/不存在路径一律拒绝。"""
    if not origin or "://" in origin or "@" in origin:
        return False
    text = origin.replace("\\", "/")
    if not (text.startswith("/") or re.match(r"^[A-Za-z]:/", text)):
        return False
    try:
        return Path(origin).expanduser().is_dir()
    except OSError:
        return False


def _action(id_: str) -> dict:
    """从 `NEXT_ACTIONS` 构造 action；未知 id 直接抛错（测试也会拒绝）。"""
    try:
        spec = NEXT_ACTIONS[id_]
    except KeyError as exc:
        raise ValueError(f"unknown next_action id: {id_!r}") from exc
    action = {"id": id_, "for": spec["for"], "ask_user": spec["ask_user"],
              "skill": spec["skill"], "command": spec["command"],
              "reason": spec["reason"], "summary": spec["reason"]}
    if spec.get("status_only"):
        action["status_only"] = True
    return action


def _finish_certification(ws: Path, checks: dict, missing: list[str],
                          grandfathered: list[str], errors: list[dict],
                          warnings: list[str], next_actions: list[dict],
                          template_origin: bool = False) -> dict:
    """由五项判据派生 `initialized`；`state=error` 时清空 next_actions。"""
    initialized = (not errors and all(checks[k]["status"] in ("ok", "n/a")
                                      for k in INIT_CHECK_KEYS))
    state = "error" if errors else ("initialized" if initialized else "uninitialized")
    if errors:
        next_actions = []
    elif template_origin:
        # 模板正主/全新 https 克隆：任何动作先由用户确认意图，禁止静默跑 workspace-init
        for item in next_actions:
            if item.get("status_only"):
                continue
            item["ask_user"] = True
            item["reason"] = (item["reason"] + "（检测到模板 origin：先确认用户意图，"
                              "不得在正主目录执行初始化）")
            item["summary"] = item["reason"]
    return {
        "schema_version": INIT_SCHEMA_VERSION,
        "workspace": str(ws),
        "state": state,
        "initialized": bool(initialized),
        "exit_code": INIT_EXIT_CODES[state],
        "checks": checks,
        "missing": missing,
        "grandfathered": grandfathered,
        "errors": errors,
        "warnings": warnings,
        "next_actions": next_actions,
        "obligations_remaining": list(OBLIGATIONS_REMAINING),
    }


def _project_runtime_fields(result: dict, source: str, target: str) -> None:
    """Translate only the protocol namespace in a field reference."""
    def project(key: str) -> str:
        prefix, dot, suffix = key.partition(".")
        return target + dot + suffix if prefix == source else key

    result["missing"] = [project(key) for key in result["missing"]]
    for error in result["errors"]:
        error["field"] = project(error["field"])
    for action in result["next_actions"]:
        action["for"] = project(action["for"])


def _contract_output(result: dict, contract: int, inspection=None) -> dict:
    if contract == 1:
        _project_runtime_fields(result, "toolchain", "python_runtime")
        return result

    checks = result["checks"]
    python = checks.pop("python_runtime")
    checks["toolchain"] = python
    if inspection is None:
        # Error serialization stays available even in a partial distribution.
        capabilities = {
            "python-runtime": {"status": "unknown", "reason": "toolchain not assessed"},
            "git-cli": {"status": "unknown", "reason": "toolchain not assessed"},
            "mcp-session": {"status": "unknown", "reason": "toolchain not assessed"},
            "host-runner": {"status": "available", "reason": "Python certification process is running"},
            "mechanical-certification": {"status": "unavailable", "reason": "certification did not complete"},
            "gate": {"status": "unknown", "reason": "requires separate harness evidence"},
            "hooks": {"status": "unknown", "reason": "requires separate harness hook evidence"},
        }
        scope, profile = "host-runner-only", None
    else:
        capabilities, scope, profile = inspection.capabilities, inspection.scope, inspection.profile

    if inspection is not None and inspection.check is not None:
        checks["toolchain"] = inspection.check
    elif inspection is not None and checks["bootstrap"]["status"] == "ok":
        recorded = python.get("recorded") or {}
        if python["status"] == "ok":
            profile = "legacy"
            offline = recorded.get("mode") == "mcp"
            capabilities["python-runtime"] = {
                "status": "unknown" if offline else "available",
                "reason": "MCP session unverified" if offline else "D7 local Python probe passed",
            }
            if not offline:
                scope = "local"
            result["warnings"].append("legacy_toolchain_compatibility")
        elif python["status"] != "n/a":
            capabilities["python-runtime"] = {
                "status": "unavailable", "reason": "D7 runtime unavailable",
            }
        checks["toolchain"] = {
            "status": python["status"], "source": python.get("source", ""),
            "recorded": {"profile": profile}, "actual": {"tools": []},
            "detail": "D7 compatibility assessment",
        }
    result["checks"] = {key: checks[key] for key in INIT_CHECK_KEYS_V2}
    result.update(schema_version=2, profile=profile, capabilities=capabilities,
                  verification_scope=scope, gate="separate_check_required")
    _project_runtime_fields(result, "python_runtime", "toolchain")

    # Display prose can mention the retired wire label. Preserve paths,
    # recorded data, tool identifiers, and all other structured values.
    result["warnings"] = [warning.replace("python_runtime", "toolchain")
                          for warning in result["warnings"]]
    for row in (*result["checks"].values(), *result["errors"]):
        row["detail"] = row["detail"].replace("python_runtime", "toolchain")
    return result


def _check_python_binding(ws, boot, check, err, miss, warnings, grandfathered,
                          *, probe_runtime=True):
    """D7 binding evidence, also used by the D9 Python adapter."""
    wid = boot.get("workspace_id")
    wid_present = "workspace_id" in boot
    if wid_present and not (isinstance(wid, str) and
                            re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
                                         r"[0-9a-f]{4}-[0-9a-f]{12}", wid, re.I)):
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
    local: dict = {"status": "no-local-state", "reason": _local_state_reason(ws)}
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
                        miss("python_runtime.venv", _action("rebuild_venv"))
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
        miss("python_runtime", _action("configure_python"))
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
                        miss("python_runtime.venv", _action("rebuild_venv"))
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
                    miss("python_runtime.local_binding", _action("runtime_migration_pending"))
        elif legacy_mode in (None, "unconfigured"):
            check.update(
                status="uninitialized", source="bootstrap(legacy)" if legacy is not None
                else "none", recorded={"mode": legacy_mode},
                actual={"configured": False},
                detail="运行时未配置")
            miss("python_runtime", _action("configure_python"))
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


def check_initialized(ws: Path, contract: int = 1) -> dict:
    """五项合取认证：bootstrap / workspace_status / python_runtime / git / readme。

    只读：不创建 `.local`、不补 `workspace_id`、不改 `workspace_status`。
    任何自相矛盾/不可读/伪造输入一律 `state=error`（13 类 fail-closed）。
    """
    ws = Path(ws).expanduser().resolve()
    checks = {k: _init_check() for k in INIT_CHECK_KEYS}
    missing: list[str] = []
    grandfathered: list[str] = []
    errors: list[dict] = []
    warnings: list[str] = []
    next_actions: list[dict] = []
    template_origin = False

    def err(code: str, field: str, detail: str) -> None:
        errors.append({"code": code, "field": field, "detail": detail})

    def miss(key: str, action: dict | None = None) -> None:
        if key not in missing:
            missing.append(key)
        if action is not None:
            next_actions.append(action)

    toolchain_result = None
    requires_v2 = False

    def finish():
        if requires_v2 and not errors:
            err("E_CONTRACT_UPGRADE_REQUIRED", "python_runtime",
                "声明采用 D9 工具链，请使用 --contract=2")
            missing.clear()
            warnings.clear()
        actions = next_actions
        if toolchain_result is not None and toolchain_result.declared:
            actions = [action for action in actions if action["id"] != "activate_workspace"]
        result = _finish_certification(ws, checks, missing, grandfathered, errors,
                                       warnings, actions, template_origin)
        return _contract_output(result, contract, toolchain_result)

    boot, boot_err = _load_bootstrap_checked(ws)
    if boot_err is not None:
        err(boot_err["code"], "bootstrap", boot_err["detail"])
        checks["bootstrap"].update(status="error", source=".workspace/bootstrap.json",
                                   detail=boot_err["detail"])
        for key in INIT_CHECK_KEYS[1:]:
            checks[key].update(status="n/a", detail="bootstrap 不可用，未继续判定")
        return finish()
    checks["bootstrap"].update(
        status="ok", source=".workspace/bootstrap.json",
        recorded={"schema_version": boot.get("schema_version")},
        actual={"readable": True, "valid_json": True},
    )

    # ---- 1) workspace_status -------------------------------------------------
    ws_status = boot.get("workspace_status")
    if not isinstance(ws_status, str) or ws_status not in ("template", "active"):
        err("E_WORKSPACE_STATUS_INVALID", "workspace_status",
            f"workspace_status 非法（只允许 template|active）：{ws_status!r}")
        checks["workspace_status"].update(status="error",
                                          source="bootstrap.workspace_status",
                                          recorded=ws_status,
                                          detail="非法/缺失的 workspace_status")
    elif ws_status == "template":
        checks["workspace_status"].update(status="uninitialized",
                                          source="bootstrap.workspace_status",
                                          recorded="template", actual="template",
                                          detail="尚未完成初始化")
        miss("workspace_status", _action("activate_workspace"))
    else:
        checks["workspace_status"].update(status="ok", source="bootstrap.workspace_status",
                                          recorded="active", actual="active")

    # ---- 2) toolchain / D7 Python binding -------------------------------------
    local_status = None
    if (contract == 2 or "toolchain_contract" in boot or "toolchain_manifest_sha256" in boot
            or os.path.lexists(ws / ".workspace/toolchains.json")):
        try:
            import toolchain
        except ImportError:
            detail = "工具链认证模块缺失或无法加载，请核对模板分发文件"
            err("E_TOOLCHAIN_MODULE_MISSING", "toolchain", detail)
            checks["python_runtime"].update(status="error", source="scripts/toolchain.py", detail=detail)
            return finish()

        python_check = _init_check()

        def python_evidence(probe_runtime):
            nonlocal local_status
            python_errors = []
            local_status = _check_python_binding(
                ws, boot, python_check,
                lambda code, _field, _detail: python_errors.append(
                    {"code": code, "field": "toolchain", "detail": "本机运行时或工作区身份记录无效"}),
                lambda *_: None, [], [], probe_runtime=probe_runtime)
            # Invalid binding metadata is a configuration error at either level.
            structural_errors = [
                item for item in python_errors
                if not probe_runtime or item["code"] not in {"E_VENV_BROKEN", "E_PYTHON_TOO_OLD"}
            ]
            return python_check, structural_errors

        toolchain_result = toolchain.inspect(ws, boot, python_evidence)
        warnings.extend(toolchain_result.warnings)
        # Probe failures describe valid D9 tools. v1 can expose declaration
        # and binding errors, but cannot represent those tools or their health.
        requires_v2 = (contract == 1 and toolchain_result.declared
                       and not toolchain_result.v1_expressible
                       and all(error["code"] == "E_TOOLCHAIN_PROBE_FAILED"
                               for error in toolchain_result.errors))
        if requires_v2:
            checks["python_runtime"] = _init_check(status="error", source=toolchain.MANIFEST)
        elif contract == 1 and toolchain_result.v1_expressible:
            # Project the evidence already obtained for the verified declaration.
            checks["python_runtime"].update(python_check)
        elif toolchain_result.check is not None:
            checks["python_runtime"].update(toolchain_result.check)
            errors.extend(toolchain_result.errors)
            for key in toolchain_result.missing:
                action = _action("resolve_required_tool")
                action["for"] = key
                miss(key, action)
    if toolchain_result is None or toolchain_result.check is None:
        local_status = _check_python_binding(
            ws, boot, checks["python_runtime"], err, miss, warnings, grandfathered)

    # ---- 3) git --------------------------------------------------------------
    git_sec = boot.get("git")
    git_status = git_sec.get("status") if isinstance(git_sec, dict) else None
    dotgit = _has_dotgit(ws)
    origin = ""
    origin_ok = True
    top_ok, top = (True, "")
    if dotgit:
        origin_ok, origin = _git_origin(ws)
        top_ok, top = _git_toplevel(ws)
    top_valid = bool(dotgit and top_ok and
                     os.path.realpath(top) == os.path.realpath(str(ws)))
    source_repo = ((boot.get("template") or {}).get("source_repo") or "").strip()
    origin_kind = (classify_repo(origin, source_repo, base=ws)
                   if origin and origin_ok and top_valid else None)
    template_origin = (ws_status == "template" and origin_kind == "template")
    if template_origin:
        warnings.append("template_origin_detected: confirm user intent before workspace-init")
    if not isinstance(git_sec, dict):
        err("E_GIT_STATUS_INVALID", "git", "bootstrap.git 必须是对象")
        checks["git"].update(status="error", recorded=git_sec,
                             detail="缺 git 节或不是对象")
    elif git_status is None or git_status == "unconfigured":
        if dotgit and not top_valid:
            _git_top_error(err, checks, top_ok, top, dotgit)
        else:
            checks["git"].update(status="uninitialized", source="bootstrap.git+filesystem",
                                 recorded={"status": git_status},
                                 actual={"dotgit": dotgit,
                                         "origin_kind": origin_kind or ""},
                                 detail="git_undecided")
            miss("git.decision", _action("decide_git_repo"))
    elif git_status == "declined":
        if not dotgit:
            checks["git"].update(status="ok", source="bootstrap.git+filesystem",
                                 recorded={"status": "declined"},
                                 actual={"dotgit": False})
        else:
            decision_source = str(git_sec.get("decision_source") or "")
            if not top_valid:
                _git_top_error(err, checks, top_ok, top, dotgit,
                               decision_source=decision_source)
                return finish()
            test_copy = (decision_source == "test-copy:sandbox_provision"
                         and _is_local_dir_origin(origin)
                         and local_status == "BOUND")
            if test_copy:
                checks["git"].update(
                    status="ok", source="bootstrap.git+filesystem",
                    recorded={"status": "declined",
                              "decision_source": decision_source},
                    actual={"dotgit": True, "origin_kind": "local-dir",
                            "origin": origin},
                    detail="test-copy 受控例外：保留本地克隆 .git")
                warnings.append("test_copy_git_retained")
            else:
                err("E_GIT_DECLINED_DOTGIT_PRESENT", "git",
                    "git.status=declined 但 .git 仍在（普通工作区必须删除，"
                    "或由 test-copy:sandbox_provision 受控例外保留）")
                checks["git"].update(
                    status="error", source="bootstrap.git+filesystem",
                    recorded={"status": "declined",
                              "decision_source": decision_source},
                    actual={"dotgit": True, "origin_kind": origin_kind or ""},
                    detail="declined 残留 .git")
    elif git_status == "initialized":
        if not dotgit:
            err("E_GIT_MISSING_DOTGIT", "git",
                "git.status=initialized 但磁盘缺 .git")
            checks["git"].update(status="error", actual={"dotgit": False},
                                 detail="initialized 缺 .git")
        elif not top_valid:
            _git_top_error(err, checks, top_ok, top, dotgit)
        elif not origin_ok:
            err("E_GIT_UNREADABLE", "git",
                "存在 .git 但 git config 不可读，无法核验 origin")
            checks["git"].update(status="error", actual={"dotgit": True},
                                 detail="git config 不可读")
        elif origin and origin_kind == "template":
            err("E_GIT_TEMPLATE_RESIDUE", "git",
                "git.status=initialized 但 origin 仍指向模板正主")
            checks["git"].update(
                status="error", recorded={"status": "initialized", "remote": origin},
                actual={"dotgit": True, "origin_kind": "template"},
                detail="模板 origin 残留")
        elif origin and origin_kind is None:
            err("E_GIT_ORIGIN_INVALID", "git",
                f"origin 无法归一化，不能证明已脱离模板正主：{origin!r}")
            checks["git"].update(
                status="error", recorded={"status": "initialized", "remote": origin},
                actual={"dotgit": True, "origin_kind": "unparsed"},
                detail="origin 不可判")
        else:
            checks["git"].update(status="ok", source="bootstrap.git+filesystem",
                                 recorded={"status": "initialized",
                                           "remote": origin or ""},
                                 actual={"dotgit": True,
                                         "origin_kind": origin_kind or "none"})
            if not origin:
                warnings.append("pure_local_git")
    else:
        err("E_GIT_STATUS_INVALID", "git",
            f"git.status 非法（只允许 initialized|declined|unconfigured）：{git_status!r}")
        checks["git"].update(status="error", recorded={"status": git_status},
                             detail="非法 git 状态")

    # ---- 4) readme（条件判据） ----------------------------------------------
    rd = boot.get("readme")
    readme_status = "undecided"
    if rd is None:
        rd = {}
    if not isinstance(rd, dict):
        err("E_README_SECTION_INVALID", "readme", "bootstrap.readme 必须是对象")
        checks["readme"].update(status="error", recorded=rd,
                                detail="readme 节不是对象")
    else:
        raw_readme_status = rd.get("status")
        readme_status = "undecided" if raw_readme_status is None else raw_readme_status
        if not isinstance(readme_status, str) or readme_status not in README_STATES:
            err("E_README_STATUS_INVALID", "readme",
                f"readme.status 非法：{readme_status!r}")
            checks["readme"].update(status="error", recorded=rd,
                                    detail="非法 readme 状态")
        else:
            field_errors: list[dict] = []
            if readme_status != "undecided":
                decided_at = rd.get("decided_at")
                if not (isinstance(decided_at, str) and decided_at.strip()):
                    field_errors.append({
                        "code": "E_README_MISSING_DECIDED_AT", "field": "readme",
                        "detail": f"readme.status={readme_status} 但缺 decided_at"})
                expected_mode = README_MODE_BY_STATUS.get(readme_status)
                if expected_mode is not None and rd.get("mode") != expected_mode:
                    field_errors.append({
                        "code": "E_README_MODE_MISMATCH", "field": "readme",
                        "detail": f"readme.status={readme_status} 与 mode="
                                  f"{rd.get('mode')!r} 不一致"})
            for item in field_errors:
                err(item["code"], "readme", item["detail"])
            if field_errors:
                checks["readme"].update(status="error", recorded=rd,
                                        detail=field_errors[0]["detail"])
            elif git_status == "initialized":
                if readme_status == "undecided":
                    checks["readme"].update(
                        status="uninitialized", source="bootstrap.readme",
                        recorded={"status": "undecided"},
                        actual={"required": True},
                        detail="git=initialized 后必须记录 README 决策")
                    miss("readme.decision", _action("decide_readme"))
                else:
                    readme_file = (ws / "README.md").is_file()
                    checks["readme"].update(
                        status="ok", source="bootstrap.readme", recorded=rd,
                        actual={"required": True, "readme_md_exists": readme_file})
                    if not readme_file:
                        warnings.append("readme_file_missing")
            else:
                checks["readme"].update(
                    status="n/a", source="bootstrap.readme", recorded=rd,
                    actual={"required": False,
                            "reason": f"git.status={git_status}"},
                    detail="not-required-until-git-initialized")

    # ---- 5) 旧 gate 位置只提示，不与 §15 混判 --------------------------------
    if "gate" in boot:
        warnings.append("legacy_bootstrap_gate")
    if isinstance(boot.get("template"), dict):
        pass

    return finish()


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



def _local_state_reason(ws: Path) -> str:
    """只看运行时绑定区 `.local/v1/`；迁移归档 `.local/migrations/` 不算本机状态。"""
    return ("no-local-state" if _classify_local_carrier(ws)["status"]
            in ("MISSING", "EMPTY") else "no-self-state")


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


def _print_certification(result: dict, as_json: bool) -> None:
    if as_json:
        osnorm.emit_stdout(json.dumps(result, ensure_ascii=False) + "\n")
        return
    osnorm.emit_stdout(f'state: {result["state"]}  initialized: {result["initialized"]}  '
                       f'exit_code: {result["exit_code"]}\n')
    for key, row in result["checks"].items():
        osnorm.emit_stdout(f'  {key:16s} {row["status"]:14s} {row.get("detail", "")}\n')
    if result["missing"]:
        osnorm.emit_stdout("missing: " + ", ".join(result["missing"]) + "\n")
    if result["errors"]:
        for item in result["errors"]:
            osnorm.emit_stdout(f'  error {item["code"]}: {item["detail"]}\n')
    if result["warnings"]:
        osnorm.emit_stdout("warnings: " + ", ".join(result["warnings"]) + "\n")


def _json_fail(code: str, detail: str, *, field: str = "workspace",
               rc: int = 1) -> int:
    osnorm.emit_stdout(json.dumps({"error": code, "field": field, "detail": detail,
                                   "exit_code": rc}, ensure_ascii=False) + "\n")
    return rc


def record_git(ws: Path, target: str, decision_source: str = "") -> int:
    """机械写 `bootstrap.git`：不手改 JSON，不伪造 `initialized`。

    - `initialized`：必须已存在 `.git`，origin 不得仍指向模板正主，canonical-template
      本地锁直接拒绝；
    - `declined`：普通工作区必须没有 `.git`；仅测试副本可在
      `decision_source=test-copy:sandbox_provision` + 本地目录 origin + 本机 BOUND
      时保留 `.git`。
    """
    ws = Path(ws).expanduser().resolve()
    target = (target or "").strip().lower()
    if target not in ("initialized", "declined"):
        return _json_fail("E_USAGE", "只接受 initialized|declined", rc=2)
    boot, boot_err = _load_bootstrap_checked(ws)
    if boot_err is not None:
        return _json_fail(boot_err["code"], boot_err["detail"], field="bootstrap")
    dotgit = (ws / ".git").exists() or (ws / ".git").is_symlink()
    role = _git_config_value(ws, "workspace.role") if dotgit else ""
    if role == _CANONICAL_ROLE:
        return _json_fail("E_CANONICAL_TEMPLATE_PROTECTED",
                          "本机 git config 标记为 canonical-template：禁止改写 git 决策")
    if dotgit:
        # M3：任何写决策前先证明 `.git` 属于当前工作区根（空 .git/ 或父仓穿透都拒）
        top_ok, top = _git_toplevel(ws)
        if not top_ok:
            return _json_fail("E_GIT_UNREADABLE",
                              "存在 .git 但 git rev-parse --show-toplevel 失败"
                              "（空/损坏 .git 不能写 initialized）", field="git")
        if os.path.realpath(top) != os.path.realpath(str(ws)):
            return _json_fail("E_GIT_TOPLEVEL_MISMATCH",
                              f"git 工作树根不是当前工作区：{top!r}", field="git")
    origin_ok, origin = _git_origin(ws) if dotgit else (True, "")
    source_repo = ((boot.get("template") or {}).get("source_repo") or "").strip()
    origin_kind = (classify_repo(origin, source_repo, base=ws)
                   if origin and origin_ok else None)
    if target == "initialized":
        if not dotgit:
            return _json_fail("E_GIT_MISSING_DOTGIT",
                              "git.status=initialized 需要先存在 .git（跑 git init）")
        if not origin_ok:
            return _json_fail("E_GIT_UNREADABLE", "存在 .git 但 git config 不可读")
        if origin and origin_kind == "template":
            return _json_fail("E_GIT_TEMPLATE_RESIDUE",
                              "origin 仍指向模板正主；先改为派生仓或移除模板 .git")
        if origin and origin_kind is None:
            return _json_fail("E_GIT_ORIGIN_INVALID",
                              f"origin 无法归一化：{origin!r}")
        new_git = {"status": "initialized", "remote": origin or "",
                   "initialized_at": _now_iso()}
        branch = _git_default_branch(ws)
        if branch:
            new_git["default_branch"] = branch
    else:
        ds = (decision_source or "").strip()
        if dotgit:
            if ds != "test-copy:sandbox_provision":
                return _json_fail(
                    "E_GIT_DECLINED_DOTGIT_PRESENT",
                    "普通工作区 declined 不得保留 .git；测试副本需 "
                    "--decision-source test-copy:sandbox_provision 且 origin 为本机目录")
            if not _is_local_dir_origin(origin):
                return _json_fail("E_GIT_DECLINED_DOTGIT_PRESENT",
                                  "测试副本例外要求 origin 是本机真实存在的本地目录")
            _ls = _local_state_module(ws)
            wid = _ls.workspace_id_of(ws)
            ident = _ls.resolve_identity(os.environ, _ls.detect_platform_info())
            if not wid or ident is None:
                return _json_fail("E_GIT_DECLINED_DOTGIT_PRESENT",
                                  "测试副本例外要求本机 runtime.json 已 BOUND")
            if _ls.read_state(ws, wid, ident, ephemeral=False).get("status") != "BOUND":
                return _json_fail("E_GIT_DECLINED_DOTGIT_PRESENT",
                                  "测试副本例外要求本机 runtime.json 已 BOUND")
        new_git = {"status": "declined", "declined_at": _now_iso()}
        if ds:
            new_git["decision_source"] = ds
    boot["git"] = new_git
    try:
        osnorm.write_text(ws / ".workspace" / "bootstrap.json",
                          json.dumps(boot, ensure_ascii=False, indent=2) + "\n",
                          newline="lf")
    except OSError as exc:
        return _json_fail("E_BOOTSTRAP_IO", f"写 bootstrap.git 失败：{exc}",
                          field="git")
    osnorm.emit_stdout(json.dumps({"schema_version": INIT_SCHEMA_VERSION,
                                   "workspace": str(ws), "git": new_git,
                                   "changed": True}, ensure_ascii=False) + "\n")
    return 0


def _migration_id() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _migrate_manifest_dir(ws: Path, migration_id: str) -> Path:
    if not re.match(r"^[0-9]{8}T[0-9]{6}Z(?:-[0-9]+)?$", migration_id or ""):
        raise ValueError(f"非法迁移编号：{migration_id!r}")
    return ws / ".workspace" / ".local" / "migrations" / migration_id


def _clean_runtime(boot_python: dict) -> dict:
    """只保留不含明文绝对路径的运行时元数据（local_state.bind 的硬约束）。"""
    runtime = boot_python.get("runtime")
    if not isinstance(runtime, dict):
        return {}
    keep = ("identifier", "uv_version", "mcp_server", "mcp_tool")
    return {k: runtime[k] for k in keep if runtime.get(k) is not None}


def _runnable_venv(ws: Path, rel: str) -> tuple[bool, dict]:
    problem = _venv_relpath_problem(rel)
    if problem is not None:
        return False, {"reason": problem}
    exe = venv_interpreter(Path(ws) / rel)
    if exe is None:
        return False, {"reason": "interpreter-missing"}
    probe = _probe_python(exe)
    return bool(probe["ok"]), {"interpreter": _rel_text(ws, exe), **probe}


def _gate_history_path(ws: Path) -> Path:
    """本机当前 scope 的 gate-history；组合事务只拥有这个具体目标路径。"""
    try:
        from gate_status import gate_record_path
        return gate_record_path(ws).parent / "gate-history"
    except Exception:                     # noqa: BLE001 - 旧实例无 gate_status 时退到主 scope
        return Path(ws) / ".workspace" / ".hook-state" / "unknown" / "gate-history"


def _gate_state(ws: Path, history: Path | None = None) -> tuple[dict[Path, bytes], set[Path]]:
    """指定 gate-history 的文件/目录快照（用于组合事务归属追踪）。

    不接受“全局扫描”：其他 scope 的并发归档不归本事务所有，不能被补偿删除/覆盖。
    """
    files: dict[Path, bytes] = {}
    dirs: set[Path] = set()
    hist = Path(history) if history is not None else _gate_history_path(ws)
    if not hist.is_dir():
        return files, dirs
    dirs.add(hist)
    for item in hist.rglob("*"):
        if item.is_dir():
            dirs.add(item)
        elif item.is_file():
            try:
                files[item] = item.read_bytes()
            except OSError:
                files[item] = b""
    return files, dirs


def _gate_pre_snapshot(ws: Path, mdir: Path,
                       history: Path) -> tuple[dict[Path, bytes], set[Path],
                                                 dict[Path, tuple[str, bytes]]]:
    """在 gate 子步骤可能改写前，把该 scope 既有归档前像落盘到迁移目录。

    即使 gate 子步骤随后失败/取消、manifest 尚未发布，恢复目录也已有原始字节。
    """
    files, dirs = _gate_state(ws, history)
    pre_dir = mdir / "gate-pre"
    pre_dir.mkdir(parents=True, exist_ok=True)
    mapping: dict[Path, tuple[str, bytes]] = {}
    index = []
    for idx, (path, data) in enumerate(sorted(files.items(), key=lambda kv: str(kv[0]))):
        rel = f"gate-pre/pre-{idx}.bin"
        osnorm.write_bytes(mdir / rel, data)
        mapping[path] = (rel, data)
        index.append({"path": _rel_text(ws, path), "pre_file": rel,
                      "pre_sha256": _sha256_bytes(data)})
    osnorm.write_text(mdir / "gate-pre" / "index.json",
                      json.dumps(index, ensure_ascii=False, indent=2) + "\n",
                      newline="lf")
    return files, dirs, mapping


def _gate_restore(created: dict[Path, bytes], rewritten: dict[Path, tuple[bytes, bytes]],
                  created_dirs: set[Path]) -> tuple[bool, list[dict]]:
    """只撤销本事务新建的 gate 快照 / 恢复本次改写的既有字节；保留预存文件。"""
    ok = True
    steps: list[dict] = []
    warnings: list[str] = []

    def record(name: str, fn) -> None:
        nonlocal ok
        try:
            fn()
            steps.append({"step": name, "ok": True})
        except Exception as exc:          # noqa: BLE001 - 失败要逐项报告
            ok = False
            steps.append({"step": name, "ok": False,
                          "detail": f"{type(exc).__name__}: {exc}"})

    for path, post in sorted(created.items(), key=lambda kv: str(kv[0])):
        def undo(path=path, post=post):
            if path.is_file():
                if path.read_bytes() != post:
                    raise RuntimeError("created gate snapshot was modified; left in place")
                path.unlink()
        record(f"gate-created:{path.name}", undo)
    for path, (pre, post) in sorted(rewritten.items(), key=lambda kv: str(kv[0])):
        def undo(path=path, pre=pre, post=post):
            if not path.is_file() or path.read_bytes() != post:
                raise RuntimeError("rewritten gate snapshot changed; not overwritten")
            osnorm.write_bytes(path, pre)
        record(f"gate-rewritten:{path.name}", undo)
    for d in sorted(created_dirs, key=lambda p: len(p.parts), reverse=True):
        def undo(d=d):
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
        record(f"gate-dir:{d.name}", undo)
    return ok, steps


def _gate_artifacts(ws: Path, mdir: Path, created: dict[Path, bytes],
                    rewritten: dict[Path, tuple[bytes, bytes]],
                    created_dirs: set[Path],
                    pre_map: dict[Path, tuple[str, bytes]] | None = None) -> dict:
    """把 gate 归属写进 manifest；优先引用已落盘的子步骤前像。"""
    entries = {"created": [], "rewritten": [], "created_dirs": []}
    if rewritten:
        (mdir / "gate-pre").mkdir(parents=True, exist_ok=True)
    for path, post in sorted(created.items(), key=lambda kv: str(kv[0])):
        entries["created"].append({"path": _rel_text(ws, path),
                                   "post_sha256": _sha256_bytes(post)})
    for idx, (path, (pre, post)) in enumerate(
            sorted(rewritten.items(), key=lambda kv: str(kv[0]))):
        saved = (pre_map or {}).get(path)
        if saved is not None:
            pre_rel, saved_pre = saved
            if saved_pre != pre:
                raise RuntimeError(f"gate 前像在快照后变化：{path}")
        else:
            pre_rel = f"gate-pre/fallback-{idx}.bin"
            osnorm.write_bytes(mdir / pre_rel, pre)
        entries["rewritten"].append({
            "path": _rel_text(ws, path),
            "pre_sha256": _sha256_bytes(pre),
            "post_sha256": _sha256_bytes(post),
            "pre_file": pre_rel,
        })
    entries["created_dirs"] = sorted(_rel_text(ws, d) for d in created_dirs)
    return entries


def _runtime_written_from_manifest(manifest: dict) -> bool | None:
    """旧 manifest 无 runtime_written 时：能证明未写 runtime 的按共享回滚，否则冲突。"""
    if "runtime_written" in manifest:
        return bool(manifest.get("runtime_written"))
    actions = manifest.get("actions") or []
    if manifest.get("kept_existing_local_runtime"):
        return False
    if "bind-runtime" not in actions:
        return False
    return None


def _rollback_validate_gate(ws: Path, mdir: Path, manifest: dict) -> str | None:
    artifacts = manifest.get("gate_artifacts")
    if not isinstance(artifacts, dict):
        return None
    for item in artifacts.get("created") or []:
        path = ws / str(item.get("path"))
        post = item.get("post_sha256")
        if path.is_file() and _sha256_bytes(path.read_bytes()) != post:
            return f"新建 gate 快照已被修改：{item.get('path')}"
    for item in artifacts.get("rewritten") or []:
        path = ws / str(item.get("path"))
        if not path.is_file():
            return f"改写 gate 快照缺失：{item.get('path')}"
        if _sha256_bytes(path.read_bytes()) != item.get("post_sha256"):
            return f"改写 gate 快照已被修改：{item.get('path')}"
        pre_file = mdir / str(item.get("pre_file"))
        if not pre_file.is_file() or _sha256_bytes(pre_file.read_bytes()) != item.get("pre_sha256"):
            return f"gate 前像缺失/失配：{item.get('pre_file')}"
    return None


def _rollback_apply_gate(ws: Path, mdir: Path, manifest: dict) -> None:
    artifacts = manifest.get("gate_artifacts")
    if not isinstance(artifacts, dict):
        return
    for item in artifacts.get("created") or []:
        path = ws / str(item.get("path"))
        if path.is_file() and _sha256_bytes(path.read_bytes()) == item.get("post_sha256"):
            path.unlink()
    for item in artifacts.get("rewritten") or []:
        path = ws / str(item.get("path"))
        pre_file = mdir / str(item.get("pre_file"))
        if path.is_file() and pre_file.is_file():
            osnorm.write_bytes(path, pre_file.read_bytes())
    for rel in sorted(artifacts.get("created_dirs") or [], key=len, reverse=True):
        d = ws / rel
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()


def _remove_created_ctx(ctx_dir: Path, runtime_sha: str | None = None) -> dict:
    """只删除本事务拥有的 runtime；绝不递归删除可能已含用户文件的 ctx。

    返回 `{"ok", "cleanup_incomplete", "warnings", "runtime_removed", "dir_removed"}`。
    `ok=False` 表示清理未能安全完成（调用方不得谎报 rc=0）；用户文件保留属于
    `cleanup_incomplete=True` 但 `ok=True` 的可报告状态。
    """
    result = {"ok": True, "cleanup_incomplete": False, "warnings": [],
              "runtime_removed": False, "dir_removed": False}
    if not ctx_dir.exists():
        return result
    runtime = ctx_dir / "runtime.json"

    def _owned() -> bool | None:
        if runtime_sha is None:
            return None
        try:
            return runtime.is_file() and _sha256_bytes(runtime.read_bytes()) == runtime_sha
        except OSError:
            return None

    try:
        list(ctx_dir.iterdir())
    except OSError as exc:
        if _owned() is True:
            try:
                runtime.unlink()
                result["runtime_removed"] = True
            except OSError as unlink_exc:
                result["warnings"].append(f"runtime_unlink_failed: {unlink_exc}")
                result["ok"] = False
        result.update(cleanup_incomplete=True,
                      warnings=result["warnings"] + [
                          f"ctx_enumeration_failed: {type(exc).__name__}: {exc}"])
        result["ok"] = False
        return result

    # 只处理精确的 runtime 路径；未知/用户文件一律保留。
    if runtime.is_file():
        owned = _owned()
        if owned is True:
            try:
                runtime.unlink()
                result["runtime_removed"] = True
            except OSError as exc:
                result["warnings"].append(f"runtime_unlink_failed: {exc}")
                result["ok"] = False
        elif owned is None:
            result["warnings"].append("runtime_ownership_unconfirmed: preserved")
            result["ok"] = False
        else:
            result["warnings"].append("runtime_changed: preserved")
            result["ok"] = False

    # 仅当目录已经为空时删除目录；枚举后新增的文件不会被删除。
    try:
        if any(ctx_dir.iterdir()):
            result["cleanup_incomplete"] = True
            result["warnings"].append("ctx_preserved_user_files")
        else:
            ctx_dir.rmdir()
            result["dir_removed"] = True
    except OSError as exc:
        result["cleanup_incomplete"] = True
        result["warnings"].append(f"ctx_finalize_failed: {type(exc).__name__}: {exc}")
        result["ok"] = False
    return result


def _migrate_restore(ws: Path, raw: bytes, ctx_dir: Path | None, ctx_existed: bool,
                     runtime_written: bool, runtime_existed: bool,
                     runtime_backup: bytes | None, runtime_sha: str | None,
                     mdir: Path | None, gate_created: dict[Path, bytes],
                     gate_rewritten: dict[Path, tuple[bytes, bytes]],
                     gate_created_dirs: set[Path]) -> dict:
    """补偿：恢复活跃文件；只有全部必要恢复成功才清理未发布迁移目录。"""
    ok = True
    steps: list[dict] = []
    warnings: list[str] = []

    def record(name: str, fn) -> bool:
        nonlocal ok
        try:
            fn()
            steps.append({"step": name, "ok": True})
            return True
        except Exception as exc:          # noqa: BLE001 - 逐项报告
            ok = False
            steps.append({"step": name, "ok": False,
                          "detail": f"{type(exc).__name__}: {exc}"})
            return False

    record("bootstrap", lambda: osnorm.write_bytes(
        ws / ".workspace" / "bootstrap.json", raw))
    if runtime_written and ctx_dir is not None:
        if not ctx_existed:
            ctx_result = _remove_created_ctx(ctx_dir, runtime_sha)
            steps.append({"step": "ctx-dir", "ok": ctx_result["ok"],
                          "cleanup_incomplete": ctx_result["cleanup_incomplete"],
                          "warnings": ctx_result["warnings"]})
            ok = ok and ctx_result["ok"]
            warnings.extend(ctx_result["warnings"])
        elif runtime_existed and runtime_backup is not None:
            record("runtime", lambda: osnorm.write_bytes(
                ctx_dir / "runtime.json", runtime_backup))
        elif not runtime_existed:
            record("runtime", lambda: (ctx_dir / "runtime.json").unlink()
                   if (ctx_dir / "runtime.json").is_file() else None)
    gate_ok, gate_steps = _gate_restore(gate_created, gate_rewritten, gate_created_dirs)
    steps.extend(gate_steps)
    ok = ok and gate_ok
    if ok and mdir is not None:
        record("migration-dir", lambda: shutil.rmtree(mdir) if mdir.exists() else None)
    return {"ok": ok, "steps": steps, "warnings": warnings,
            "failed": [s["step"] for s in steps if not s["ok"]],
            "recovery_dir": _rel_text(ws, mdir) if (mdir is not None and mdir.exists()) else None}


def _manifest_is_committed(mdir: Path, migration_id: str) -> bool:
    """完整 schema 2 manifest 的原子发布是提交点；存在即可识别，不依赖变量赋值。"""
    try:
        data = json.loads(osnorm.read_text(mdir / "manifest.json", bom=True))
    except (OSError, ValueError, UnicodeError):
        return False
    return (isinstance(data, dict)
            and data.get("schema_version") == 2
            and data.get("migration_id") == migration_id
            and isinstance(data.get("pre_sha256"), str)
            and isinstance(data.get("post_sha256"), str))


def migrate_init(ws: Path, apply: bool = False, rollback: str = "") -> int:
    """`--migrate-init`：旧 `bootstrap.python`/`gate` → 本机状态。

    默认 dry-run 零写盘。manifest 原子发布是提交点；提交前失败/取消进入补偿，
    提交后不再触碰活跃文件。`--rollback` 先校验共享与本机 post 条件再恢复。
    """
    ws = Path(ws).expanduser().resolve()
    boot_path = ws / ".workspace" / "bootstrap.json"
    if rollback:
        return _rollback_migration(ws, boot_path, rollback)

    boot, boot_err = _load_bootstrap_checked(ws)
    if boot_err is not None:
        return _json_fail(boot_err["code"], boot_err["detail"], field="bootstrap")
    if boot.get("workspace_status") == "template":
        return _json_fail("E_WORKSPACE_STATUS_TEMPLATE",
                          "workspace_status=template：模板正主不得执行迁移",
                          field="migrate")
    cert = check_initialized(ws)
    if cert["state"] == "error":
        return _json_fail("E_STATE_ERROR",
                          "认证状态为 error：先修复/恢复现场再迁移",
                          field="migrate")
    if _local_binding_present(ws) and "python_runtime" in cert["missing"]:
        actions = [a for a in cert["next_actions"] if a.get("for") == "python_runtime"]
        payload = {"schema_version": INIT_SCHEMA_VERSION, "workspace": str(ws),
                   "error": "E_MIGRATE_LOCAL_BINDING_REQUIRED",
                   "detail": "本机存在他机 .local/v1 实质绑定且本机 UNBOUND："
                             "先用本机身份配置运行时，禁止用共享旧 bootstrap.python 建绑定",
                   "state": cert["state"], "missing": cert["missing"],
                   "next_actions": actions, "exit_code": 1}
        osnorm.emit_stdout(json.dumps(payload, ensure_ascii=False) + "\n")
        return 1
    legacy_python = boot.get("python") if isinstance(boot.get("python"), dict) else None
    legacy_gate = "gate" in boot
    readme_note = ""
    if isinstance(boot.get("readme"), dict):
        readme_note = str(boot["readme"].get("note") or "")
    stale_readme_note = "§0.4" in readme_note
    pending = {
        "legacy_python": legacy_python is not None,
        "legacy_gate": legacy_gate,
        "stale_readme_note": stale_readme_note,
    }
    if not apply:
        osnorm.emit_stdout(json.dumps({
            "schema_version": INIT_SCHEMA_VERSION, "workspace": str(ws),
            "apply": False, "changed": False, "pending": pending,
            "next": ("python3 scripts/workspace_preflight.py --migrate-init --apply"
                     if any(pending.values()) else "nothing-to-migrate"),
        }, ensure_ascii=False) + "\n")
        return 0
    if not any(pending.values()):
        osnorm.emit_stdout(json.dumps({
            "schema_version": INIT_SCHEMA_VERSION, "workspace": str(ws),
            "apply": True, "changed": False, "pending": pending,
        }, ensure_ascii=False) + "\n")
        return 0

    raw = boot_path.read_bytes()
    pre_sha = _sha256_bytes(raw)
    migration_id = _migration_id()
    mdir = _migrate_manifest_dir(ws, migration_id)
    n = 1
    while mdir.exists():
        migration_id = f"{_migration_id()}-{n}"
        mdir = _migrate_manifest_dir(ws, migration_id)
        n += 1
    actions: list[str] = []
    warnings: list[str] = []
    kept_existing = False
    ctx_dir: Path | None = None
    ctx_existed = False
    runtime_existed = False
    runtime_written = False
    runtime_sha: str | None = None
    runtime_backup: bytes | None = None
    bind_started = False
    bind_pre_exists = False
    bind_pre_sha: str | None = None
    gate_pre_map: dict[Path, tuple[str, bytes]] = {}
    gate_created: dict[Path, bytes] = {}
    gate_rewritten: dict[Path, tuple[bytes, bytes]] = {}
    gate_created_dirs: set[Path] = set()
    committed = False
    manifest: dict = {}
    result: dict = {}
    try:
        mdir.mkdir(parents=True)
        osnorm.write_bytes(mdir / "bootstrap.json.pre", raw)
        recovery = {
            "schema_version": 1, "migration_id": migration_id,
            "created_at": _now_iso(), "tool": "workspace_preflight.py",
            "tool_version": TOOL_VERSION, "bootstrap_pre": "bootstrap.json.pre",
            "pre_sha256": pre_sha, "runtime_written": False,
        }
        osnorm.write_text(mdir / "recovery.json",
                          json.dumps(recovery, ensure_ascii=False, indent=2) + "\n",
                          newline="lf")

        _ls = _local_state_module(ws)
        wid = _ls.ensure_workspace_id(ws)
        if not wid:
            raise RuntimeError("workspace_id 生成失败")
        actions.append("workspace_id")
        ident = _ls.resolve_identity(os.environ, _ls.detect_platform_info())
        if ident is None:
            raise RuntimeError("identity-unavailable")
        cid = _ls.context_id(wid, ident)
        ctx_dir = _ls.state_root(ws) / cid
        ctx_existed = ctx_dir.is_dir()
        runtime_existed = ctx_existed and (ctx_dir / "runtime.json").is_file()
        if runtime_existed:
            runtime_backup = (ctx_dir / "runtime.json").read_bytes()
            osnorm.write_bytes(mdir / "runtime.json.pre", runtime_backup)
        recovery.update({"context_id": cid, "context_existed": ctx_existed,
                         "runtime_existed": runtime_existed,
                         "runtime_pre_sha256": (_sha256_bytes(runtime_backup)
                                                if runtime_backup is not None else None)})
        osnorm.write_text(mdir / "recovery.json",
                          json.dumps(recovery, ensure_ascii=False, indent=2) + "\n",
                          newline="lf")

        if legacy_python is not None:
            cur = _ls.read_state(ws, wid, ident, ephemeral=False)
            if cur.get("status") == "BOUND":
                # 用户裁决 4A：本机 BOUND 权威优先，不重绑、不改 mode，只清共享旧字段
                kept_existing = True
                actions.append("kept-existing-local-runtime")
                warnings.append("kept_existing_local_runtime_over_legacy_bootstrap")
            else:
                mode = legacy_python.get("mode")
                if mode == "venv":
                    mode = "local-venv"
                if mode not in ("uv", "local-venv", "mcp"):
                    raise RuntimeError(f"bootstrap.python.mode 非法：{mode!r}")
                runtime = _clean_runtime(legacy_python)
                ident_text = str(runtime.get("identifier") or "").strip()
                version = str(legacy_python.get("version") or "")
                if mode == "mcp":
                    if not str(runtime.get("mcp_server") or "").strip() or \
                            not str(runtime.get("mcp_tool") or "").strip():
                        raise RuntimeError("bootstrap.python.mode=mcp 缺 mcp_server/mcp_tool")
                    ident_text = None
                else:
                    if not ident_text:
                        raise RuntimeError("bootstrap.python.runtime.identifier 缺失")
                    ok, probe = _runnable_venv(ws, ident_text)
                    if not ok:
                        raise RuntimeError(f"venv 不可跑：{probe}")
                    version = version or str(probe.get("version") or "")
                source = str(legacy_python.get("decision_source") or "legacy-bootstrap")
                rt = ctx_dir / "runtime.json"
                bind_pre_exists = rt.is_file()
                bind_pre_sha = (_sha256_bytes(rt.read_bytes())
                                if bind_pre_exists else None)
                bind_started = True
                recovery.update({"bind_started": True,
                                 "bind_pre_exists": bind_pre_exists,
                                 "bind_pre_sha256": bind_pre_sha})
                osnorm.write_text(mdir / "recovery.json",
                                  json.dumps(recovery, ensure_ascii=False, indent=2) + "\n",
                                  newline="lf")
                res = _ls.bind(ws, wid, ident, mode, ident_text, version, ephemeral=False,
                               runtime=runtime or None,
                               capabilities=legacy_python.get("capabilities"),
                               decision_source=f"migrate-init:{source}")
                if res.get("status") != "BOUND":
                    raise RuntimeError(f"bind 未返回 BOUND：{res}")
                # bind 一旦落盘就是本事务写过的 runtime：先标记归属，再做后续探测；
                # 二次探测失败/取消时补偿必须能恢复或删除它。
                runtime_written = True
                rt = ctx_dir / "runtime.json"
                runtime_sha = _sha256_bytes(rt.read_bytes()) if rt.is_file() else None
                recovery["runtime_written"] = True
                recovery["runtime_post_sha256"] = runtime_sha
                osnorm.write_text(mdir / "recovery.json",
                                  json.dumps(recovery, ensure_ascii=False, indent=2) + "\n",
                                  newline="lf")
                if mode != "mcp":
                    ok, probe = _runnable_venv(ws, ident_text)
                    if not ok:
                        raise RuntimeError(f"BOUND 后解释器不可跑：{probe}")
                actions.append("bind-runtime")

        if legacy_gate:
            gate_py = ws / "scripts" / "gate_status.py"
            if not gate_py.is_file():
                raise RuntimeError("缺 scripts/gate_status.py，无法归档 bootstrap.gate")
            # 归属必须在调用真实子步骤之前建立：先把本 scope 既有前像落盘，
            # 再允许 gate 写 archive；失败/取消时恢复目录已有原始字节。
            gate_history = _gate_history_path(ws)
            gate_before_files, gate_before_dirs, gate_pre_map = _gate_pre_snapshot(
                ws, mdir, gate_history)
            recovery.update({
                "gate_pre_dir": "gate-pre",
                "gate_pre_files": len(gate_pre_map),
                "gate_pre_scope": _rel_text(ws, gate_history),
            })
            osnorm.write_text(mdir / "recovery.json",
                              json.dumps(recovery, ensure_ascii=False, indent=2) + "\n",
                              newline="lf")
            gate_rc = 0
            gate_detail = ""
            try:
                proc = osnorm.run_text(
                    [sys.executable, "-B", str(gate_py), "--workspace", str(ws),
                     "--migrate-legacy", "--json"], cwd=str(ws))
                gate_rc = proc.returncode
                gate_detail = (proc.stderr or proc.stdout or "")[:300]
            finally:
                gate_after_files, gate_after_dirs = _gate_state(ws, gate_history)
                gate_created = {p: data for p, data in gate_after_files.items()
                                if p not in gate_before_files}
                gate_rewritten = {p: (gate_before_files[p], data)
                                  for p, data in gate_after_files.items()
                                  if p in gate_before_files
                                  and gate_before_files[p] != data}
                gate_created_dirs = gate_after_dirs - gate_before_dirs
            if gate_rc != 0:
                raise RuntimeError(f"gate 迁移失败：{gate_detail}")
            actions.append("migrate-legacy-gate")

        boot = json.loads(osnorm.read_text(boot_path, bom=True))
        if legacy_python is not None:
            boot.pop("python", None)
            actions.append("remove-bootstrap-python")
        if stale_readme_note and isinstance(boot.get("readme"), dict):
            boot["readme"]["note"] = str(boot["readme"].get("note") or "").replace("§0.4", "§16")
            actions.append("readme-note")
        osnorm.write_text(boot_path, json.dumps(boot, ensure_ascii=False, indent=2) + "\n",
                          newline="lf")
        post_cert = check_initialized(ws)
        if post_cert["state"] == "error":
            codes = ",".join(str(e.get("code")) for e in post_cert.get("errors") or [])
            raise RuntimeError(f"post-certification-error: {codes}")
        post_sha = _sha256_bytes(boot_path.read_bytes())
        runtime_post_sha = None
        runtime_post_exists = False
        if runtime_written and ctx_dir is not None:
            rt = ctx_dir / "runtime.json"
            runtime_post_exists = rt.is_file()
            runtime_post_sha = _sha256_bytes(rt.read_bytes()) if runtime_post_exists else None
        manifest = {
            "schema_version": 2,
            "migration_id": migration_id,
            "created_at": _now_iso(),
            "tool": "scripts/workspace_preflight.py",
            "tool_version": TOOL_VERSION,
            "source": "legacy-bootstrap",
            "pre_sha256": pre_sha,
            "post_sha256": post_sha,
            "context_id": cid,
            "context_created": not ctx_existed,
            "runtime_existed": runtime_existed,
            "runtime_backup": bool(runtime_backup),
            "runtime_written": runtime_written,
            "runtime_pre_sha256": (_sha256_bytes(runtime_backup)
                                   if runtime_backup is not None else None),
            "runtime_post_exists": runtime_post_exists,
            "runtime_post_sha256": runtime_post_sha,
            "kept_existing_local_runtime": kept_existing,
            "warnings": warnings,
            "actions": actions,
            "gate_artifacts": _gate_artifacts(ws, mdir, gate_created, gate_rewritten,
                                              gate_created_dirs, gate_pre_map),
        }
        osnorm.write_text(mdir / "manifest.json",
                          json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                          newline="lf")
        committed = True
        result = {
            "schema_version": INIT_SCHEMA_VERSION, "workspace": str(ws),
            "apply": True, "changed": True, "migration": migration_id,
            "manifest": _rel_text(ws, mdir / "manifest.json"),
            "pre_sha256": pre_sha, "post_sha256": post_sha,
            "actions": actions, "warnings": warnings,
            "kept_existing_local_runtime": kept_existing,
            "runtime_written": runtime_written,
            "check_initialized": {"state": post_cert["state"]},
        }
    except BaseException as exc:          # noqa: BLE001 - 取消/异常都进入补偿
        cancelled = isinstance(exc, KeyboardInterrupt)
        # bind 已发布但内部调用尚未返回：按实际 runtime 字节识别归属并补偿。
        if bind_started and not runtime_written and ctx_dir is not None:
            try:
                rt = ctx_dir / "runtime.json"
                if rt.is_file():
                    sha = _sha256_bytes(rt.read_bytes())
                    if not bind_pre_exists or sha != bind_pre_sha:
                        runtime_written = True
                        runtime_sha = sha
                        warnings.append("bind_published_before_return_detected")
                        recovery["runtime_written"] = True
                        recovery["runtime_post_sha256"] = sha
                        osnorm.write_text(
                            mdir / "recovery.json",
                            json.dumps(recovery, ensure_ascii=False, indent=2) + "\n",
                            newline="lf")
            except (OSError, ValueError):
                pass
        # manifest 完整发布后即提交；信号落在写返回与 committed 赋值之间也不得撤销。
        if not committed and _manifest_is_committed(mdir, migration_id):
            committed = True
        if committed:
            payload = {
                "schema_version": INIT_SCHEMA_VERSION, "workspace": str(ws),
                "error": ("E_MIGRATE_CANCELLED" if cancelled
                          else "E_MIGRATE_APPLY_FAILED"),
                "detail": (f"{type(exc).__name__}: {exc}" if not cancelled else "cancelled"),
                "migration": migration_id,
                "committed": True,
                "manifest": _rel_text(ws, mdir / "manifest.json"),
                "recovery_dir": _rel_text(ws, mdir) if mdir.exists() else None,
                "exit_code": 130 if cancelled else 1,
            }
            if cancelled:
                payload["cancelled"] = True
            osnorm.emit_stdout(json.dumps(payload, ensure_ascii=False) + "\n")
            return 130 if cancelled else 1
        restore = _migrate_restore(ws, raw, ctx_dir, ctx_existed, runtime_written,
                                   runtime_existed, runtime_backup, runtime_sha, mdir,
                                   gate_created, gate_rewritten, gate_created_dirs)
        payload = {
            "schema_version": INIT_SCHEMA_VERSION, "workspace": str(ws),
            "error": ("E_MIGRATE_CANCELLED" if cancelled else "E_MIGRATE_APPLY_FAILED"),
            "detail": (f"{type(exc).__name__}: {exc}" if not cancelled else "cancelled"),
            "migration": migration_id, "recovery_dir": restore.get("recovery_dir"),
            "restore": restore, "exit_code": 130 if (cancelled and restore.get("ok")) else 1,
        }
        if cancelled:
            payload["cancelled"] = True
        osnorm.emit_stdout(json.dumps(payload, ensure_ascii=False) + "\n")
        if cancelled and restore.get("ok"):
            return 130
        return 1
    if not committed:                     # pragma: no cover - 防御
        return _json_fail("E_MIGRATE_APPLY_FAILED", "not committed", field="migrate")
    osnorm.emit_stdout(json.dumps(result, ensure_ascii=False) + "\n")
    return 0


def _rollback_migration(ws: Path, boot_path: Path, rollback: str) -> int:
    """显式回滚：先校验共享与本机 post 条件/前像，全部通过才写。"""
    try:
        mdir = _migrate_manifest_dir(ws, rollback)
        manifest = json.loads(osnorm.read_text(mdir / "manifest.json", bom=True))
        pre = mdir / "bootstrap.json.pre"
        if not pre.is_file():
            return _json_fail("E_MIGRATE_ROLLBACK_CONFLICT",
                              f"缺备份：{pre}", field="migrate")
        pre_bytes = pre.read_bytes()
        expected_pre = manifest.get("pre_sha256")
        if (not isinstance(expected_pre, str)
                or _sha256_bytes(pre_bytes) != expected_pre):
            return _json_fail(
                "E_MIGRATE_ROLLBACK_CONFLICT",
                "bootstrap.json.pre 前像 sha256 与 manifest.pre_sha256 不一致："
                "拒绝恢复（保留两侧现场）", field="migrate")
        current = boot_path.read_bytes()
        if _sha256_bytes(current) != manifest.get("post_sha256"):
            return _json_fail(
                "E_MIGRATE_ROLLBACK_CONFLICT",
                "当前 bootstrap.json sha256 与 manifest.post_sha256 不一致："
                "拒绝回滚（防止覆盖后续手工改动）", field="migrate")

        written = _runtime_written_from_manifest(manifest)
        if written is None:
            return _json_fail(
                "E_MIGRATE_ROLLBACK_CONFLICT",
                "旧 manifest 无 runtime_written 证据且记录了 bind-runtime："
                "无法安全确认本机 post 状态；保留备份，拒绝回滚", field="migrate")
        ctx_id = manifest.get("context_id")
        ctx_dir = (ws / ".workspace" / ".local" / "v1" / str(ctx_id)
                   if ctx_id else None)
        if written:
            if not ctx_id or ctx_dir is None:
                return _json_fail("E_MIGRATE_ROLLBACK_CONFLICT",
                                  "manifest 记录 runtime_written 但缺 context_id",
                                  field="migrate")
            rt = ctx_dir / "runtime.json"
            exists_now = rt.is_file()
            if exists_now != bool(manifest.get("runtime_post_exists")):
                return _json_fail(
                    "E_MIGRATE_ROLLBACK_CONFLICT",
                    "本机 runtime.json 存在性与 manifest.runtime_post_exists 不一致："
                    "拒绝回滚（可能已被重绑/移除）", field="migrate")
            if exists_now and _sha256_bytes(rt.read_bytes()) != manifest.get(
                    "runtime_post_sha256"):
                return _json_fail(
                    "E_MIGRATE_ROLLBACK_CONFLICT",
                    "本机 runtime.json sha256 与 manifest.runtime_post_sha256 不一致："
                    "拒绝回滚（可能已被重绑/替换）", field="migrate")
            if manifest.get("runtime_existed"):
                if not (mdir / "runtime.json.pre").is_file():
                    return _json_fail("E_MIGRATE_ROLLBACK_CONFLICT",
                                      "缺 runtime.json.pre 前像", field="migrate")
                if _sha256_bytes((mdir / "runtime.json.pre").read_bytes()) != manifest.get(
                        "runtime_pre_sha256"):
                    return _json_fail("E_MIGRATE_ROLLBACK_CONFLICT",
                                      "runtime 前像 sha256 失配", field="migrate")
        gate_problem = _rollback_validate_gate(ws, mdir, manifest)
        if gate_problem:
            return _json_fail("E_MIGRATE_ROLLBACK_CONFLICT", gate_problem,
                              field="migrate")
        # 全部条件（含前像哈希）通过后才写
        osnorm.write_bytes(boot_path, pre_bytes)
        ctx_result = None
        if written and ctx_dir is not None:
            if manifest.get("context_created"):
                ctx_result = _remove_created_ctx(
                    ctx_dir, manifest.get("runtime_post_sha256"))
            elif manifest.get("runtime_existed"):
                osnorm.write_bytes(ctx_dir / "runtime.json",
                                   (mdir / "runtime.json.pre").read_bytes())
            elif (ctx_dir / "runtime.json").is_file():
                (ctx_dir / "runtime.json").unlink()
        _rollback_apply_gate(ws, mdir, manifest)
        if ctx_result is not None and not ctx_result.get("ok"):
            osnorm.emit_stdout(json.dumps({
                "schema_version": INIT_SCHEMA_VERSION, "workspace": str(ws),
                "error": "E_MIGRATE_ROLLBACK_CLEANUP_INCOMPLETE",
                "detail": "shared/runtime/gate 已按 manifest 恢复，但新建 ctx 清理无法安全完成；"
                          "ctx 与用户文件保留",
                "migration": rollback, "rolled_back": True,
                "cleanup_incomplete": True, "cleanup": ctx_result,
                "recovery_dir": _rel_text(ws, mdir),
                "post_sha256": _sha256_bytes(boot_path.read_bytes()),
                "exit_code": 1}, ensure_ascii=False) + "\n")
            return 1
        payload = {
            "schema_version": INIT_SCHEMA_VERSION, "workspace": str(ws),
            "migration": rollback, "rolled_back": True,
            "runtime_written": written,
            "post_sha256": _sha256_bytes(boot_path.read_bytes()),
            "changed": True}
        if ctx_result is not None:
            payload["cleanup_incomplete"] = ctx_result.get("cleanup_incomplete", False)
            if ctx_result.get("warnings"):
                payload["warnings"] = ctx_result["warnings"]
        osnorm.emit_stdout(json.dumps(payload, ensure_ascii=False) + "\n")
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return _json_fail("E_MIGRATE_ROLLBACK_FAILED", str(exc), field="migrate")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", default=".")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--contract", type=int, choices=(1, 2), default=None)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check-initialized", action="store_true",
                      help="只读认证：五项判据；exit 0=已初始化 / 3=未初始化 / 1=认证失败 / 2=用法错误")
    mode.add_argument("--require-initialized", action="store_true",
                      help="CI 二值别名：仅 initialized=true 时 exit 0（其余非零）")
    mode.add_argument("--record-git", default=None, metavar="STATE",
                      help="机械写 bootstrap.git：initialized|declined（不手改 JSON）")
    mode.add_argument("--migrate-init", action="store_true",
                      help="旧 bootstrap.python/gate → 本机状态；默认 dry-run，--apply 才写盘")
    mode.add_argument("--record-readme", default="", metavar="MODE",
                      help="记录 README 决策：auto=按工作区内容自动生成 / provided=用户提供说明后结合生成 / declined=不重构")
    mode.add_argument("--layout-only", action="store_true",
                      help="只读诊断：打印本机 venv 布局 JSON（exit 0=找到解释器，1=本机 runtime 损坏/失配，3=没有/未配置）")
    ap.add_argument("--apply", action="store_true",
                    help="配合 --migrate-init：执行迁移（默认 dry-run 零写盘）")
    ap.add_argument("--rollback", default="", metavar="UTC",
                    help="配合 --migrate-init：按 manifest post_sha256 校验后回滚")
    ap.add_argument("--decision-source", default="", metavar="TEXT",
                    help="--record-git declined 的决策来源（测试副本用 test-copy:sandbox_provision）")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--harness", default="",
                    help="当前在用的 harness（cc,codex,hermes,dsh，逗号分隔）：给了就要求它已在 gate 结论里")
    a = ap.parse_args(argv)

    ws = Path(a.workspace).expanduser().resolve()
    if a.apply and not a.migrate_init:
        ap.error("--apply 只用于 --migrate-init")
    if a.rollback and not a.migrate_init:
        ap.error("--rollback 只用于 --migrate-init")

    if a.contract is not None and not (a.check_initialized or a.require_initialized):
        ap.error("--contract 只用于初始化认证")
    contract = a.contract or 1

    # D7.1 早退模式：在旧 preflight 的 workspace 检查之前分派，认证器自己产结构化错误。
    if a.check_initialized or a.require_initialized:
        try:
            result = check_initialized(ws, contract)
        except BaseException as exc:              # noqa: BLE001 - 最外层 fail-closed
            if isinstance(exc, SystemExit):
                raise
            result = {
                "schema_version": INIT_SCHEMA_VERSION, "workspace": str(ws),
                "state": "error", "initialized": False, "exit_code": 1,
                "checks": {k: _init_check(status="error", detail="internal error")
                           for k in INIT_CHECK_KEYS},
                "missing": [], "grandfathered": [],
                "errors": [{"code": "E_INTERNAL_ERROR", "field": "internal",
                            "detail": (f"{type(exc).__name__}: {exc}" if contract == 1
                                       else "认证内部错误")}],
                "warnings": [], "next_actions": [],
                "obligations_remaining": list(OBLIGATIONS_REMAINING),
            }
            result = _contract_output(result, contract)
        _print_certification(result, bool(a.json))
        if a.require_initialized:
            return 0 if result["initialized"] else 1
        return int(result["exit_code"])
    if a.record_git is not None:
        return record_git(ws, a.record_git, a.decision_source)
    if a.migrate_init:
        return migrate_init(ws, apply=bool(a.apply), rollback=a.rollback)
    boot_p = ws / ".workspace" / "bootstrap.json"
    boot, boot_err = _load_bootstrap_checked(ws, require_schema=False)
    if boot_err is not None:
        # B.2：损坏 JSON/不可读不再抛 traceback；输出稳定错误码（普通 preflight 同样适用）。
        osnorm.emit_stdout(json.dumps({
            "error": boot_err["code"], "field": boot_err["field"],
            "detail": boot_err["detail"], "not-a-workspace": not boot_p.is_file(),
            "workspace": str(ws)}, ensure_ascii=False) + "\n")
        return 1
    if a.record_readme:
        mode = a.record_readme.strip().lower()
        allowed = {"auto": "generated-auto", "provided": "generated-provided", "declined": "declined"}
        if mode not in allowed:
            osnorm.emit_stdout(json.dumps({"error": "bad-mode", "allowed": sorted(allowed)}, ensure_ascii=False) + "\n")
            return 2
        rd = boot.setdefault("readme", {})
        rd.update({"status": allowed[mode], "mode": mode,
                   "decided_at": dt.datetime.now().isoformat(timespec="seconds")})
        osnorm.write_text(boot_p, json.dumps(boot, ensure_ascii=False, indent=2) + "\n",
                          newline="lf")
        osnorm.emit_stdout(json.dumps({"readme": rd}, ensure_ascii=False) + "\n")
        return 0
    if a.layout_only:
        pysec = _python_state(ws, boot)
        bad_local = (pysec.get("local_status") in
                     ("CORRUPT", "ERROR", "INVALID_ROOT", "NO_WORKSPACE_ID",
                      "IDENTITY_UNAVAILABLE")
                     or pysec.get("reason") == "root-mismatch")
        if bad_local:
            # B.1/N1：损坏/载体非法不得折叠成 unconfigured/rc3；结构化错误 + rc1
            osnorm.emit_stdout(json.dumps({
                "mode": pysec.get("mode"),
                "venv": None, "layout": "n/a", "interpreter": None, "version": None,
                "candidates": [f"{a}/{b}" for a, b in VENV_INTERPRETERS],
                "source": "local-state", "applicable": False,
                "error": pysec.get("error_code", "E_LOCAL_RUNTIME_CORRUPT"),
                "local_status": pysec.get("local_status"),
                "reason": pysec.get("reason"),
                "note": "本机状态根载体非法/runtime 损坏/root_binding 失配；"
                        "先修复/恢复备份，禁止回退 bootstrap.python",
            }, ensure_ascii=False) + "\n")
            return 1
        mode = pysec.get("mode") or "unconfigured"
        ident = ((pysec.get("runtime") or {}).get("identifier") or "").strip()
        # 先按 mode 分流，再决定要不要探测：mcp/unconfigured 根本不碰文件系统。
        # （曾把 describe_layout 放在分流之前：mcp 模式下会去执行工作区根目录里恰好存在的 bin/python。）
        info = {"mode": mode, "venv": None, "layout": "n/a", "interpreter": None, "version": None,
                "candidates": [f"{a}/{b}" for a, b in VENV_INTERPRETERS], "source": "probed-on-host"}
        if mode == "mcp":
            info.update({"applicable": False,
                         "note": "MCP 模式没有本地 venv；要核验的是 MCP provider/tool 是否可用"})
            osnorm.emit_stdout(json.dumps(info, ensure_ascii=False) + "\n")
            return 0
        if mode == "unconfigured":
            info.update({"layout": "none", "applicable": False,
                         "note": "python.mode 未配置：先按 §0 选择运行时（uv / venv / mcp）"})
            osnorm.emit_stdout(json.dumps(info, ensure_ascii=False) + "\n")
            return 3
        if not ident:
            # 空 identifier 绝不能回退到工作区根：根目录里的 bin/python 与"这个工作区登记的 venv"无关，
            # 探测它会给出假阳性 exit 0。
            info.update({"layout": "none", "applicable": True,
                         "note": "本机状态未记录 runtime.identifier：用 scripts/pyenv_init.py --apply 回绑后再诊断"})
            osnorm.emit_stdout(json.dumps(info, ensure_ascii=False) + "\n")
            return 3
        info = describe_layout(resolve_venv_dir(ws, ident))
        info["mode"] = mode
        info["applicable"] = True          # uv 与 local-venv 都建本地 venv，布局规则相同
        if mode == "uv":
            uv = ((pysec.get("runtime") or {}).get("uv")) or shutil.which("uv") or ""
            info["uv"] = {"path": uv or None, "available": bool(uv and shutil.which(uv))}
        osnorm.emit_stdout(json.dumps(info, ensure_ascii=False) + "\n")
        return 0 if info["interpreter"] else 3
    tools_p = ws / "TOOLS.md"
    tools = osnorm.read_text(tools_p) if tools_p.is_file() else ""
    rows: list[dict] = []

    host = socket.gethostname() or platform.node()
    rows.append(item("host", "—", host, OK, "本机标识，仅用于对照 TOOLS §1"))

    # 1) 工作区根路径是否按主机登记
    host_lines = [ln for ln in tools.splitlines() if host in ln]
    ws_paths = {p.rstrip("/") for p in re.findall(r"/(?:home|Users)/[^\s`，。、）)]+",
                                                          "\n".join(host_lines))}
    if not host_lines:
        rows.append(item("workspace_root", "TOOLS §1 无本机条目", str(ws), WARN,
                         "在 TOOLS §1 增加本机行（主机名 + 实际根路径），不要改写他机行"))
    elif ws_paths and str(ws) not in ws_paths:
        rows.append(item("workspace_root", sorted(ws_paths), str(ws), BAD,
                         "本机路径与登记不符：确认后改本机行，保留他机行"))
    else:
        rows.append(item("workspace_root", sorted(ws_paths) or host, str(ws), OK))

    # 1b) bootstrap 结构版本：字段存在就必须是我们认识的版本（否则读法可能已变）
    sv = boot.get("schema_version")
    if sv is None:
        rows.append(item("bootstrap_schema", "未记录", "", WARN,
                         "bootstrap 缺 schema_version：补 1，或确认这是旧格式"))
    elif type(sv) is not int or sv != 1:
        # 注意 `True == 1`、`1.0 == 1`：只认精确整数 1，其余一律按未知版本处理
        rows.append(item("bootstrap_schema", sv, 1, BAD,
                         "未知 bootstrap schema_version（只接受整数 1）：按模板迁移步骤升级，勿手改"))
    else:
        rows.append(item("bootstrap_schema", 1, 1, OK))

    # 2) Python 运行时（本机状态优先）
    py = _python_state(ws, boot)
    mode = py.get("mode")
    bad_local = (py.get("local_status") in
                 ("CORRUPT", "ERROR", "INVALID_ROOT", "NO_WORKSPACE_ID",
                  "IDENTITY_UNAVAILABLE")
                 or py.get("reason") == "root-mismatch")
    if bad_local:
        error_code = py.get("error_code") or "E_LOCAL_RUNTIME_CORRUPT"
        if error_code == "E_IDENTITY_UNAVAILABLE":
            action = ("本机身份不可解析（machine-id/MachineGuid/本机种子）：先修复本机身份"
                      "后重试；不得按 §0 重新配置，也不得回退 bootstrap.python")
        else:
            action = ("先修复或恢复本机 runtime.json/状态根备份；不得回退 bootstrap.python"
                      " 洗白，也不得按 §0 重新询问用户")
        rows.append(item(
            "python",
            {"source": "local-state", "local_status": py.get("local_status"),
             "reason": py.get("reason"), "error_code": error_code},
            "本机状态根载体非法/runtime 损坏/root-mismatch/身份不可得", BAD,
            action))
    elif mode in ("local-venv", "uv"):
        ident = ((py.get("runtime") or {}).get("identifier") or "").strip()
        venv_dir = resolve_venv_dir(ws, ident)
        venv_py = venv_interpreter(venv_dir) if ident else None
        want = py.get("version") or (py.get("runtime") or {}).get("version")
        if not ident:
            rows.append(item("python", "未记录 identifier", "", BAD, "本机状态缺 runtime.identifier：用 scripts/pyenv_init.py --apply 回绑"))
        elif venv_py is None:
            rows.append(item("python", {"venv": str(venv_dir),
                                        "searched": [f"{a}/{b}" for a, b in VENV_INTERPRETERS]},
                             "missing", BAD,
                             "本机按 §0.1 重建 venv（venv 目录不跨设备共享）；"
                             "POSIX 是 bin/python，Windows 是 Scripts/python.exe"))
        else:
            # B.3：不能只查文件存在——必须实跑并校验 rc==0 与 >=3.10。
            probe = _probe_python(venv_py)
            out = probe["version"] or ""
            ok = bool(probe["ok"]) and ((not want) or out.startswith(str(want)))
            extra = {"rc": probe["rc"], "min_310": probe["min_310"]}
            if mode == "uv":
                uv = ((py.get("runtime") or {}).get("uv")) or shutil.which("uv") or ""
                _, uvv = sh(uv, "--version") if uv else (1, "")
                extra.update({"uv": uv, "uv_version": uvv.split()[1] if uvv else "missing"})
                if not uv or not uvv:
                    ok = False
            rows.append(item("python", {"path": str(venv_py), "version": want, "mode": mode},
                             {"version": out, **extra}, OK if ok else WARN,
                             "" if ok else ("uv 不可用：安装 uv 或改用 venv/mcp 模式" if mode == "uv"
                                            else "版本不同：确认后重跑 pyenv_init 或更新 TOOLS")))
    elif mode == "mcp":
        venvs = sorted(p.name for p in ws.glob(".venv-*") if p.is_dir())
        if venvs:                                  # R11：MCP 模式不得同时建本地 venv
            rows.append(item("python", "mcp（不得建本地 venv）", ", ".join(venvs), BAD,
                             "MCP 模式下不得创建本地 venv：删掉或改回 local-venv 模式"))
        else:
            rows.append(item("python", "mcp", "mcp", NA, "MCP 模式：核验 provider/tool 仍可用"))
    else:
        rows.append(item("python", "unconfigured", mode, BAD, "按 §0 询问用户后配置"))

    # 2a) 模板正主只承载分发内容，不应落本机运行时配置；副本不受此护栏约束。
    source = ((boot.get("template") or {}).get("source_repo") or "").strip()
    pushes = _origin_push_urls(ws)
    is_template_repo = any(classify_repo(url, source, base=ws) == "template" for url in pushes)
    try:
        runtime_files = sorted((ws / ".workspace" / ".local" / "v1").glob("*/runtime.json"))
    except OSError:
        runtime_files = []
    if is_template_repo and runtime_files:
        rows.append(item(
            "template_runtime", {"push": pushes, "template_source": source},
            [p.relative_to(ws).as_posix() for p in runtime_files], WARN,
            "正主仓不应运行 pyenv_init --apply；实验与配置请在 TemplateDev/sandbox-*/ 副本里做，只把 diff 回传",
        ))
    else:
        rows.append(item(
            "template_runtime", {"push": pushes, "template_source": source},
            "no runtime.json" if not runtime_files else "非模板正主", OK,
        ))

    # 2b) Gate 接线（§15）：登记状态 vs 运行期证据
    gate = _gate_record(ws)
    g_status = gate.get("status")
    g_harness = [h for h in (gate.get("harness") or []) if h]
    want = [h.strip() for h in (getattr(a, "harness", "") or "").split(",") if h.strip()]
    if not g_status:
        rows.append(item("gate", "未记录", "—", WARN,
                         "按 §15 核验后记录：python3 scripts/gate_status.py --require <harness> --record"))
    elif g_status not in ("configured", "unconfigured"):
        rows.append(item("gate", g_status, g_status, BAD,
                         "非法 status（只允许 configured / unconfigured）：按 §15 重新 --record"))
    elif g_status != "configured":
        rows.append(item("gate", g_status, g_status, WARN,
                         "已记录「无 gate」：接线后按 §15 重新核验并翻转状态"))
    elif want and (set(want) - set(g_harness)):
        rows.append(item("gate", {"harness": g_harness}, {"required": want}, BAD,
                         "当前 harness 不在已登记的接线结论里：先按 §15 核验该端并 --record"))
    elif not g_harness:
        rows.append(item("gate", "configured（缺 harness）", "", BAD,
                         "gate.json 的 harness 为空：重新用 --record 写入"))
    else:
        ttl = min(float(gate.get("ttl_minutes") or 30), 30.0)
        rc, out = sh(sys.executable, str(Path(__file__).resolve().parent / "gate_status.py"),
                     "--workspace", str(ws), "--require", ",".join(g_harness),
                     "--ttl-minutes", str(ttl), "--json")
        try:
            probe = json.loads(out)
            fresh = probe.get("missing") == []
        except ValueError:
            probe, fresh = {}, False
        # 区分「过期」与「没有证据」：证据过期常见于工作区闲置（插件只在其事件发生时写日志），
        # 判 BAD 会天天误报；完全没有证据才是「声明与事实矛盾」。
        ages = [((probe.get("clients") or {}).get(h) or {}).get("last_seen_minutes") for h in g_harness]
        ever = any(a is not None for a in ages)
        stale_but_known = (not fresh) and ever and all(a is not None for a in ages)
        rows.append(item("gate", {"harness": g_harness, "ttl": ttl,
                                  "last_seen_minutes": ages},
                         {"missing": (probe or {}).get("missing", ["?"])},
                         OK if fresh else (WARN if stale_but_known else BAD),
                         "" if fresh else ("证据已过期：写入前重跑 gate_status --require <harness>"
                                           if stale_but_known
                                           else "声明已接线但没有任何证据：确认 harness 启动方式（dsh 需 --patch）")))


    rows[-1]["source"] = gate["source"]
    if "gate" in boot:
        rows[-1]["legacy_source"] = "bootstrap.gate"
        rows[-1]["action"] = (rows[-1]["action"] +
            " 发现旧位置 bootstrap.gate，可用 gate_status.py --migrate-legacy 归档并清理。").strip()

    # 3) 模板克隆
    tpl = boot.get("template") or {}
    tc = tpl.get("local_clone")
    if tc:
        tcp = Path(tc).expanduser()
        if not (tcp / ".git").exists():
            rows.append(item("template_clone", tc, "missing", BAD,
                             "模板克隆不存在：用 template_sync.py --clone-url 重克隆，或改 local_clone"))
        else:
            _, url = sh("git", "-C", str(tcp), "remote", "get-url", "origin")
            _, br = sh("git", "-C", str(tcp), "rev-parse", "--abbrev-ref", "HEAD")
            _, dirty = sh("git", "-C", str(tcp), "status", "--porcelain")
            same = (not tpl.get("source_repo")) or norm_url(url) == norm_url(tpl["source_repo"])
            rows.append(item("template_clone", {"path": tc, "remote": tpl.get("source_repo")},
                             {"remote": url, "branch": br, "dirty_files": len(dirty.splitlines())},
                             OK if same else BAD,
                             "" if same else "remote 与登记不一致：确认后改 source_repo/local_clone"))
    else:
        rows.append(item("template_clone", "未登记", "", WARN, "如需模板同步，在 bootstrap.template 登记"))

    # 4) skills：优先用 skill_audit 做单一事实源（覆盖模板层 + 本地层，含状态与审批证据）；
    #    脚本缺失或老版本不认 --json 时，退回内联的模板层三方比对。
    audit = ws / "scripts" / "skill_audit.py"
    audited = False
    if audit.is_file():
        rc, out = sh(str(sys.executable), "-B", str(audit), "--strict", "--json")
        try:
            data = json.loads(out)
        except Exception:
            data = None
        if isinstance(data, dict) and "rows" in data:
            audited = True
            failing = [r for r in data["rows"] if not r.get("ok")]
            detail = {"skills": data.get("skills"), "failing": len(failing),
                      "first": [f"{r['skill']}: {r['findings'][0]}" for r in failing[:3]]}
            rows.append(item("skills", "skill_audit --strict", detail,
                             OK if rc == 0 else BAD,
                             "" if rc == 0 else "按上面首条 finding 修；登记用 --sync-registry"))
    if not audited:
        disk = {p.parent.name for p in (ws / ".workspace" / "skills").glob("*/SKILL.md")}
        reg_p = ws / "skills" / "REGISTRY.md"
        reg = osnorm.read_text(reg_p) if reg_p.is_file() else ""
        reg_entries = set(re.findall(r"\.workspace/skills/([A-Za-z0-9_-]+)/SKILL\.md", reg))
        if disk != reg_entries:
            rows.append(item("skills", sorted(reg_entries), sorted(disk), BAD,
                             "目录与 REGISTRY 不一致：以磁盘为准补登记，或恢复缺失 skill"))
        else:
            unlisted = sorted(s for s in disk if s not in tools)
            rows.append(item("skills", sorted(disk), {"count": len(disk), "not_in_TOOLS": unlisted},
                             OK if not unlisted else WARN,
                             "" if not unlisted else "在 TOOLS.md 补登记"))

    # 5) TEMPLATE_FILES 齐全
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("ws_verify_rules", ws / "scripts" / "verify_rules.py")
        mod = importlib.util.module_from_spec(spec)          # type: ignore[arg-type]
        spec.loader.exec_module(mod)                          # type: ignore[union-attr]
        files = list(mod.TEMPLATE_FILES)
        exempt = {"README.md", "README_EN.md"}      # 用户首页：可替换、可删除（R127）
        missing = [f for f in files if not (ws / f).is_file() and f not in exempt]
        rows.append(item("template_files", len(files),
                         {"present": len(files) - len(missing), "missing": missing[:6]},
                         OK if not missing else BAD,
                         "" if not missing else "缺模板层文件：template_sync.py --apply"))
    except Exception as e:                                    # noqa: BLE001
        rows.append(item("template_files", "verify_rules 不可导入", repr(e)[:120], BAD,
                         "先同步模板层（scripts/verify_rules.py 缺失或损坏）"))

    # 5b) 文本编码（BOM / 换行）：只 WARN，**绝不阻断**。
    #     理由（规格 §3.1）：BOM/CRLF 由外部编辑器产生，读侧已容忍（osnorm BOM_POLICY），
    #     写侧永不产生；剩下的清理是一个机械命令，不该把工作区判成「不可用」。
    guard = ws / "scripts" / "encoding_guard.py"
    if guard.is_file():
        rc, out = sh(str(sys.executable), "-B", str(guard), "--check",
                     "--root", str(ws), "--json", cwd=ws)
        try:
            enc = json.loads(out)
        except ValueError:
            enc = None
        hits = [f["path"] for f in (enc or {}).get("findings", [])] if isinstance(enc, dict) else []
        if rc == 0:
            rows.append(item("text_encoding", "UTF-8(no BOM) + LF",
                             {"scanned": (enc or {}).get("scanned")}, OK))
        elif isinstance(enc, dict):
            rows.append(item("text_encoding", "BOM/CRLF 会污染判据与 diff",
                             {"files": len(hits), "first": hits[:3]}, WARN,
                             "一条命令统一：python3 scripts/encoding_guard.py --fix"))
        else:
            rows.append(item("text_encoding", "encoding_guard 无法运行", out[:120], WARN,
                             "先同步模板层（scripts/encoding_guard.py 损坏），再重跑本预检"))
    else:
        rows.append(item("text_encoding", "—", "no scripts/encoding_guard.py", NA,
                         "旧工作区：template_sync.py --apply 取回该脚本后可自动扫描"))

    # 6) notes 索引
    idx = ws / "notes" / "INDEX.md"
    rows.append(item("notes_index", "notes/INDEX.md", "exists" if idx.is_file() else "missing",
                     OK if idx.is_file() else WARN,
                     "" if idx.is_file() else "跑 notes/rebuild_index.py"))

    # 7) docs 索引
    if (ws / "docs").is_dir() and (ws / "scripts" / "docs_index.py").is_file():
        rc, out = sh(sys.executable, "-B", str(ws / "scripts" / "docs_index.py"), "check", cwd=ws)
        rows.append(item("docs_index", "ok:true", out[:120], OK if rc == 0 else WARN,
                         "" if rc == 0 else "跑 scripts/docs_index.py build"))
    else:
        rows.append(item("docs_index", "—", "no docs/", NA))

    # 8) git（工作区自身仓库）
    if (ws / ".git").exists():
        _, url = sh("git", "-C", str(ws), "remote", "get-url", "origin")
        _, br = sh("git", "-C", str(ws), "rev-parse", "--abbrev-ref", "HEAD")
        rc, cnt = sh("git", "-C", str(ws), "rev-list", "--left-right", "--count", "@{u}...HEAD")
        ahead = behind = None
        if rc == 0 and len(cnt.split()) == 2:
            behind, ahead = (int(x) for x in cnt.split())
        _, dirty = sh("git", "-C", str(ws), "status", "--porcelain")
        gi_rc, _ = sh("git", "-C", str(ws), "check-ignore", "-q", ".workspace/.hook-state")
        # 用一个「目录下的文件」做探针：`.local/` 这种带尾斜杠的规则只匹配目录内容，
        # 而路径本身可能还不存在（新工作区），直接探测会误判未忽略。
        gl_rc, _ = sh("git", "-C", str(ws), "check-ignore", "-q", ".workspace/.local/v1/probe")
        want = norm_url((boot.get("git") or {}).get("remote") or "")
        same = (not want) or norm_url(url) == want
        rows.append(item("git", {"remote": want, "default_branch": (boot.get("git") or {}).get("default_branch")},
                         {"remote": url, "branch": br, "ahead": ahead, "behind": behind,
                          "dirty_files": len(dirty.splitlines()),
                          "hook_state_ignored": gi_rc == 0, "local_state_ignored": gl_rc == 0},
                         OK if same and gl_rc == 0 else BAD,
                         "" if same and gl_rc == 0 else
                         ("remote 与 bootstrap 不一致：确认后更新记录" if not same else
                          "`.workspace/.local/` 未被 gitignore：跑 template_sync --apply（会自动补）或手工加一行")))
    else:
        rows.append(item("git", "initialized?", "no .git", WARN, "本机无仓库：clone 或按 git-init 建仓"))

    # 10) README 决策（§16）：建仓后必须问过用户"要不要重构 README"，并记录用户选的方式
    README_STATES = {"undecided", "generated-auto", "generated-provided", "declined"}
    rd = boot.get("readme") or {}
    rd_status = (rd.get("status") or "undecided").strip()
    git_ready = ((boot.get("git") or {}).get("status") == "initialized")
    if rd_status not in README_STATES:
        rows.append(item("readme", rd_status, sorted(README_STATES), BAD,
                         "bootstrap.readme.status 非法：只允许 " + "/".join(sorted(README_STATES))))
    elif git_ready and rd_status == "undecided":
        rows.append(item("readme", "undecided", "git=initialized", WARN,
                         "建仓后未记录 README 决策：先问用户是否需要重构，再记 --record-readme auto|provided|declined"))
    elif rd_status != "undecided" and not rd.get("decided_at"):
        rows.append(item("readme", {"status": rd_status}, "缺 decided_at", BAD,
                         "记录决策时间（--record-readme 会写入）"))
    else:
        rows.append(item("readme", rd_status, rd.get("mode") or "—", OK))

    bad = [r for r in rows if r["status"] == BAD]
    warn = [r for r in rows if r["status"] == WARN]
    out = {"workspace": str(ws), "host": host, "ok": not bad,
           "mismatch": len(bad), "warn": len(warn), "items": rows}
    if a.json:
        osnorm.emit_stdout(json.dumps(out, ensure_ascii=False) + "\n")
    else:
        for r in rows:
            osnorm.emit_stdout(f'{r["status"].upper():8s} {r["id"]:15s} '
                               f'{json.dumps(r["recorded"], ensure_ascii=False)[:70]}\n')
            if "source" in r:
                print(f'         来源：{r["source"]}')
            if r["action"]:
                print(f'         → {r["action"]}')
        print(f'结论: {"OK" if out["ok"] else "需裁决"}（mismatch={len(bad)} warn={len(warn)}）')
    return 0 if (not bad and (not a.strict or not warn)) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
