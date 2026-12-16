#!/usr/bin/env python3
"""Audit and access the three workspace skill registries.

REGISTER provides routing metadata. Its sibling lock pins physical entries.
The default command audits all layers; register/get/validate/allow are the
mechanical commands used by the skill-registry workflow.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
import fnmatch
import hashlib
from datetime import datetime, timedelta, timezone
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from pathlib import Path


# 文本 I/O 单一实现：osnorm。脚本直跑（sys.path[0]=scripts/）与被 importlib
# 按文件加载两种入口都要能解析兄弟模块，所以先把脚本目录钉进 sys.path。
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import osnorm  # noqa: E402 - 依赖上面的 sys.path 注入

# stdio 编码契约的单一实现（TTY / 非 TTY 两个分支在 osnorm 内）
osnorm.configure_stdio()


ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / ".workspace" / "skills"
SKILLS_LOCAL = ROOT / ".workspace" / "skills-local"
BOOTSTRAP = ROOT / ".workspace" / "bootstrap.json"
TOOLS = ROOT / "TOOLS.md"
CLAUSES = ROOT / ".workspace" / "rule-clauses.json"
PATH_RE = re.compile(r"(?:\.workspace|scripts|notes|docs|tests|skills)/[A-Za-z0-9_./-]+")
# R46 S10：dev 专属账本在 main/实例侧必须不存在；skill 文档仍可描述该条件路径。
BRANCH_OPTIONAL_PATHS = {".workspace/release_dev.json"}

# 目录名允许的字符：与 `*/SKILL.md` 的发现能力一致（不窄于发现，否则「磁盘有、正则匹配不到」
# 会被报成集合不一致，且只能靠改名以外的手段缓解）。
NAME_RE = re.compile(r"[\w.-]+")
KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LOCAL_STATES = {"draft", "approved", "deprecated", "removed"}
ROUTABLE_STATES = {"approved"}


def frontmatter(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    out = {}
    for line in text[3:end].splitlines():
        m = re.match(r"^([a-zA-Z_]+):\s*(.*)$", line.strip())
        if m:
            out[m.group(1)] = m.group(2).strip().strip('"')
    return out


def clause_ids() -> set[str]:
    try:
        data = json.loads(osnorm.read_text(CLAUSES))
    except Exception:
        return set()
    ids: set[str] = set()
    for val in data.values():
        if isinstance(val, dict) and isinstance(val.get("clauses"), dict):
            ids |= set(val["clauses"])
    return ids


def _cells(line: str) -> list[str]:
    """按未转义的 `|` 切列（描述里的 `\\|` 不能撕开表格）。"""
    if not line.strip().startswith("|"):
        return []
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


TOOLS_BEGIN = "<!-- local-skills:begin -->"
TOOLS_END = "<!-- local-skills:end -->"


def _in_tools_block(tools: str, name: str, entry: str) -> bool:
    m = re.search(rf"{re.escape(TOOLS_BEGIN)}(?:.*?){re.escape(TOOLS_END)}", tools, re.S)
    if not m:
        return False
    return any(line.startswith("|") and f"**{name}**" in line and entry in line
               for line in m.group(0).splitlines())


def _artifact_ok(art: str) -> bool:
    """评审产物必须是工作区内相对路径：绝对路径会让 `ROOT / art` 直接丢弃 ROOT。"""
    if not isinstance(art, str) or not art or os.path.isabs(art):
        return False
    target = (ROOT / art).resolve()
    try:
        target.relative_to(ROOT.resolve())
    except ValueError:
        return False
    return target.is_file()


def contract_findings(name: str, text: str, fm: dict, ids: set[str], require_io: bool = False,
                     minimal: bool = False) -> list[str]:
    """两层共用的契约检查。"""
    f: list[str] = []
    for key in ("name", "description", "version"):
        if not fm.get(key):
            f.append(f"frontmatter 缺 {key}")
    if fm.get("name") and fm["name"] != name:
        f.append(f"name({fm['name']}) 与目录({name}) 不一致")
    if not minimal:
        desc = fm.get("description", "")
        if desc and not re.match(r"^(Use (when|before|after|if)|当|用于|在)", desc):
            f.append("description 未以触发语开头（Use when/当/用于/在）")
        if len(desc) > 300:
            f.append(f"description 过长（{len(desc)} 字符）")
    if fm.get("version") and not re.fullmatch(r"\d+\.\d+\.\d+", fm["version"]):
        f.append(f"version 非 semver：{fm['version']}")
    missing_ids = sorted(set(re.findall(r"\bR\d{1,3}\b", text)) - ids)
    if missing_ids:
        f.append(f"引用不存在的条款：{','.join(missing_ids)}")
    SKIP = re.compile(r"(backup-|\.bak|miss-log|template-base|\.index\.json|\.aliases\.json|x\.md$)")
    missing_paths = sorted({
        p for p in (x.rstrip("/.-") for x in PATH_RE.findall(text))
        # 只把 `name.ext` 当文件；`.local` 这类点目录的 basename 以点开头，不是扩展名
        if re.search(r"[^/\\.]\.[A-Za-z0-9]{1,8}$", p) and not SKIP.search(p)
        and p not in BRANCH_OPTIONAL_PATHS
        and not (ROOT / p).exists() and "$(" not in p and "<" not in p})
    if missing_paths:
        f.append(f"引用不存在的路径：{','.join(missing_paths[:4])}")
    if minimal:
        return f
    required = {"触发": r"触发|Use when", "前置": r"前置", "步骤": r"步骤|流程",
                "边界": r"边界|不负责|不归", "失败": r"失败|陷阱|已知坑",
                "验收": r"验收|验证", "维护": r"维护"}
    if require_io:
        required["输入输出"] = r"输入输出|读：|写："
    missing_secs = [k for k, pat in required.items() if not re.search(pat, text)]
    if missing_secs:
        f.append("缺契约节：" + ",".join(missing_secs))
    return f


def local_area(path: Path) -> str:
    return {"_drafts": "draft", "_retired": "retired"}.get(path.relative_to(SKILLS_LOCAL).parts[0], "active")


def records(root: Path, layer: str) -> list[dict]:
    """Collect physical entries, including nested and unapproved skills."""
    out = []
    if root.is_symlink():
        raise RegistryError("invalid-path", "skill root is a symbolic link")
    if not root.exists():
        return []
    for path in disk_entries(root):
        area = local_area(path) if layer == "local" else "active"
        state = frontmatter(osnorm.read_text(path)).get("status", "") if layer == "local" else "approved"
        out.append({"skill": path.parent.name, "path": path, "layer": layer,
                    "state": state, "area": area})
    return out


def audit_local_extra(rec: dict, fm: dict, text: str) -> list[str]:
    f: list[str] = []
    state, area = rec["state"], rec["area"]
    if state not in LOCAL_STATES:
        f.append(f"status 缺失或非法：{state!r}（允许 {sorted(LOCAL_STATES)}）")
    elif area == "draft" and state != "draft":
        f.append(f"`_drafts/` 里只能是 draft，实际 {state!r}")
    elif area == "active" and state == "draft":
        f.append("可路由目录里不能放 draft（未批准不得路由）")
    elif area == "active" and state != "approved":
        f.append(f"可路由目录里只能是 approved，实际 {state!r}")
    elif area == "retired" and state not in ("deprecated", "removed"):
        f.append(f"`_retired/` 里只能是 deprecated/removed，实际 {state!r}")
    if state == "approved":
        # 审批证据放同目录 APPROVAL.json：把 sha256 写进被哈希的文件本身是自引用，永远对不上
        ap = rec["path"].parent / "APPROVAL.json"
        if not ap.is_file():
            f.append("approved 缺 APPROVAL.json（审批证据）")
        else:
            try:
                ev = json.loads(osnorm.read_text(ap))
                if not isinstance(ev, dict):
                    raise ValueError("expected an approval object")
            except Exception:
                ev = {}
                f.append("APPROVAL.json 不是合法 JSON")
            for key in ("approved_by", "approved_at", "approved_skill_sha256"):
                if not ev.get(key):
                    f.append(f"APPROVAL.json 缺 {key}")
            want = ev.get("approved_skill_sha256")
            if want:
                actual = hashlib.sha256(rec["path"].read_bytes()).hexdigest()
                if want != actual:
                    f.append("approved_skill_sha256 与当前 SKILL.md 字节不符（内容已变，需重审）")
            art = ev.get("review_artifact")
            if not ev.get("approved_directive") and not (art and _artifact_ok(art)):
                f.append("APPROVAL.json 需 `approved_directive`（用户原话）或存在的 `review_artifact`")
    return f


def _template_file_list() -> set[str] | None:
    """读同目录 `verify_rules.py` 的 TEMPLATE_FILES；读不到返回 None（不误报）。"""
    try:
        import importlib.util
        vp = Path(__file__).resolve().parent / "verify_rules.py"
        if not vp.is_file():
            return None
        spec = importlib.util.spec_from_file_location("_vr_for_audit", vp)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return set(getattr(mod, "TEMPLATE_FILES", []) or [])
    except Exception:
        return None


def _dev_only_patterns() -> tuple[str, ...]:
    """读同目录 `main_boundary.py` 的 DEV_ONLY；读不到返回空元组。"""
    try:
        import importlib.util
        mp = Path(__file__).resolve().parent / "main_boundary.py"
        if not mp.is_file():
            return ()
        spec = importlib.util.spec_from_file_location("_mb_for_audit", mp)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return tuple(getattr(mod, "DEV_ONLY", ()) or ())
    except Exception:
        return ()


def template_attachment_findings(skill_dir: Path) -> list[str]:
    """模板层 skill 的附属文件必须在 TEMPLATE_FILES 里，否则同步不会分发（改了也不生效）。"""
    files = _template_file_list()
    if files is None:
        return []
    dev_only = set(_dev_only_patterns())
    root = Path(__file__).resolve().parent.parent
    out: list[str] = []
    for p in sorted(skill_dir.rglob("*")):
        if p.is_dir():
            continue
        if "__pycache__" in p.parts or p.suffix == ".pyc":
            continue
        try:
            rel = p.relative_to(root).as_posix()
        except ValueError:
            continue
        if rel not in files and rel not in dev_only:
            out.append(f"附属文件未进 TEMPLATE_FILES：{rel}（模板同步不会分发）")
    return out


KINDS = {
    "workspace-user": ("workspace-user", ROOT / "skills", "user"),
    "template-auxiliary": ("workspace-skills", SKILLS, "template"),
    "workspace-auxiliary": ("workspace-skills-local", SKILLS_LOCAL, "local"),
}
HEADER = "| 名称 | 描述 | 关键词 | 类型 | 状态 | 入口 |"
DIVIDER = "|---|---|---|---|---|---|"
LOCK_FIELDS = {"name", "type", "storage", "directory", "entry", "source", "revision",
               "checksum", "valid", "checked_at"}
STORAGES = {"git", "local", "external"}
CHECKSUM = re.compile(r"sha256:[a-f0-9]{64}")
REVISION = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
DRIFT = {"invalid-local", "invalid-git"}


class RegistryError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def timestamp(text: object) -> datetime:
    if not isinstance(text, str):
        raise ValueError("invalid timestamp")
    parsed = datetime.fromisoformat(text)
    if parsed.utcoffset() is None:
        raise ValueError("timestamp needs a timezone")
    return parsed


def safe_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not osnorm.has_control_chars(value)


def unique_members(pairs: list[tuple]) -> dict:
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate JSON member")
        out[key] = value
    return out


def read_json(path: Path) -> dict:
    value = json.loads(osnorm.read_text(path), object_pairs_hook=unique_members)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def write_json(path: Path, data: dict) -> None:
    osnorm.write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", newline="lf")


def files_under(directory: Path):
    """Yield regular files without following symbolic links or Git metadata."""
    def unreadable(exc):
        raise exc

    for parent, dirs, files in os.walk(directory, onerror=unreadable):
        dirs[:] = sorted(name for name in dirs if name not in {".git", "__pycache__"})
        for name in dirs + sorted(files):
            path = Path(parent) / name
            if name == ".git" or path.suffix == ".pyc":
                continue
            if path.is_symlink():
                raise RegistryError("invalid-path", "skill tree contains a symbolic link")
            if name not in dirs:
                if not path.is_file():
                    raise RegistryError("invalid-path", "skill tree contains a non-regular file")
                yield path


def disk_entries(directory: Path) -> list[Path]:
    return sorted(path for path in files_under(directory) if path.name == "SKILL.md")


def file_set_checksum(directory: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(files_under(directory), key=lambda item: item.relative_to(directory).as_posix()):
        relative = path.relative_to(directory).as_posix()
        digest.update(relative.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(osnorm.read_bytes(path)).hexdigest().encode("ascii") + b"\n")
    return "sha256:" + digest.hexdigest()


def table_paths(kind: str, *, workspace: Path | None = None) -> tuple[Path, Path]:
    root = KINDS[kind][1]
    if workspace is not None:
        root = workspace / root.relative_to(ROOT)
    if root.is_symlink() or not osnorm.is_within(str(root), str(workspace or ROOT)):
        raise RegistryError("layer-mismatch", f"unexpected {kind} registry directory")
    register, lock = root / "REGISTRY.md", root / "REGISTRY.lock.json"
    if register.is_symlink() or lock.is_symlink():
        raise RegistryError("invalid-path", f"{kind} registry is a symbolic link")
    return register, lock


def read_register(kind: str, *, create: bool = False, repair_count: bool = False) -> dict:
    path, _ = table_paths(kind)
    if create and not path.exists():
        return {}
    if not path.is_file():
        raise RegistryError("missing-register", f"{kind} REGISTER missing")
    text = osnorm.read_text(path)
    counts = re.findall(r"^## 登记（(\d+) 项）[^\n]*$", text, re.M)
    if len(counts) != 1 or text.splitlines().count(HEADER) != 1:
        raise RegistryError("invalid-register", f"{kind} REGISTER 缺计数或存在多个登记节")
    rows = {}
    for line in text.splitlines():
        if not line.startswith("|") or line in (HEADER, DIVIDER):
            continue
        columns = _cells(line)
        if len(columns) != 6:
            raise RegistryError("invalid-register", f"invalid row in {kind} REGISTER")
        name, desc, keywords, row_type, state, entry = (cell.replace(r"\|", "|") for cell in columns)
        if not NAME_RE.fullmatch(name) or name in rows:
            raise RegistryError("name-mismatch", f"invalid or duplicate name in {kind} REGISTER")
        if row_type != kind or entry != "SKILL.md":
            raise RegistryError("layer-mismatch", f"{name}: invalid type or logical entry in REGISTER")
        if state not in {"approved", "deprecated", "removed"}:
            raise RegistryError("invalid-register", f"{name}: non-routable REGISTER state")
        rows[name] = {"description": desc, "keywords": keywords, "state": state}
    if int(counts[0]) != len(rows) and not repair_count:
        raise RegistryError("invalid-register", f"{kind} REGISTER 声明 {counts[0]} 项，实际列出 {len(rows)} 行")
    return rows


def register_text(kind: str, rows: dict) -> str:
    def display(text):
        return " ".join(text.split()).replace("|", r"\|")

    lines = [f"# {KINDS[kind][0]} REGISTER", "",
             "> 路由登记。物理位置由同目录机械锁提供。", "", f"## 登记（{len(rows)} 项）",
             "", HEADER, DIVIDER]
    for name, row in sorted(rows.items()):
        lines.append(f"| {name} | {display(row['description'])} | {display(row['keywords'])} "
                     f"| {kind} | {row['state']} | SKILL.md |")
    return "\n".join(lines) + "\n"


def read_lock(kind: str, *, create: bool = False, workspace: Path | None = None) -> dict:
    _, path = table_paths(kind, workspace=workspace)
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        if create:
            return {}
        raise RegistryError("missing-lock", f"{kind} LOCK missing") from None
    if not stat.S_ISREG(mode):
        raise RegistryError("missing-lock", f"{kind} LOCK missing")
    try:
        data = read_json(path)
        if type(data.get("schema")) is not int or data["schema"] != 1 or not isinstance(data["skills"], list):
            raise ValueError("invalid schema")
        timestamp(data.get("updated_at"))
        pinned = {}
        for item in data["skills"]:
            if not isinstance(item, dict) or set(item) != LOCK_FIELDS:
                raise ValueError("invalid lock fields")
            name = item["name"]
            if not isinstance(name, str) or not NAME_RE.fullmatch(name) or name in pinned:
                raise RegistryError("name-mismatch", f"invalid or duplicate name in {kind} LOCK")
            if item["type"] != kind:
                raise RegistryError("layer-mismatch", f"{name}: LOCK type does not match {kind}")
            storage = item["storage"]
            if storage not in STORAGES or not all(safe_text(item[key]) for key in ("directory", "entry", "checksum")):
                raise ValueError("invalid storage or paths")
            if not CHECKSUM.fullmatch(item["checksum"]) or type(item["valid"]) is not bool:
                raise ValueError("invalid checksum or validity")
            if storage in {"git", "external"} and not safe_text(item["source"]):
                raise ValueError("missing source")
            if storage == "git" and (not safe_text(item["revision"]) or not REVISION.fullmatch(item["revision"])):
                raise ValueError("invalid revision")
            if (storage == "local" and item["source"] is not None
                    or storage != "git" and item["revision"] is not None):
                raise ValueError("unexpected source or revision")
            timestamp(item["checked_at"])
            pinned[name] = item
        return pinned
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        if isinstance(exc, RegistryError):
            raise
        raise RegistryError("invalid-lock", f"{kind} LOCK schema invalid") from exc


def git_value(directory: Path, *args: str) -> str:
    try:
        result = osnorm.run_text(["git", "-C", str(directory), *args],
                                 env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"}, timeout=8)
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def git_root(directory: Path) -> Path | None:
    top = git_value(directory, "rev-parse", "--show-toplevel")
    return Path(top).resolve() if top else None


def checkout_revision(directory: Path) -> str:
    top = git_root(directory)
    if top is None or ROOT.is_relative_to(top):
        return ""
    return git_value(directory, "rev-parse", "HEAD")


def path_key(path: Path) -> str:
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def checked_path(value: str, *, within: Path | None = None) -> Path:
    base = within or ROOT
    path = osnorm.resolve_path(str(base), value, require_within=within is not None,
                               reject_control_chars=True)
    if path is None:
        raise RegistryError("invalid-path", "invalid skill path")
    return Path(path)


def bootstrap_roots() -> list:
    if not BOOTSTRAP.is_file():
        return []
    data = read_json(BOOTSTRAP)
    skills = data.get("skills", {})
    if not isinstance(skills, dict) or not isinstance(skills.get("registered_roots", []), list):
        raise RegistryError("invalid-root", "bootstrap skills.registered_roots must be a list")
    return skills.get("registered_roots", [])


def external_roots() -> dict:
    """Parse authorized external roots, without obtaining files or updating manifests."""
    roots = {}
    owned = {namespace for namespace, _, _ in KINDS.values()}
    for declaration in bootstrap_roots():
        if isinstance(declaration, str) and declaration in owned:
            continue
        if isinstance(declaration, str):
            name = declaration
            manifest = f"skills/{name}.manifest.json"
            declaration = {"name": name, "manifest": manifest}
        if not isinstance(declaration, dict):
            raise RegistryError("invalid-root", "invalid bootstrap root declaration")
        name = declaration.get("name")
        if not isinstance(name, str) or not NAME_RE.fullmatch(name) or name in owned or name in roots:
            raise RegistryError("name-mismatch", "invalid or duplicate external namespace")
        manifest_arg = declaration.get("manifest", f"skills/{name}.manifest.json")
        if not safe_text(manifest_arg):
            raise RegistryError("invalid-root", f"{name}: invalid manifest location")
        manifest = checked_path(manifest_arg, within=ROOT)
        if not manifest.is_file():
            raise RegistryError("missing-manifest", f"{name}: manifest missing")
        data = read_json(manifest)
        location = declaration.get("directory", data.get("canonical_root"))
        manifest_git = data.get("git") or {}
        if not isinstance(manifest_git, dict):
            raise RegistryError("invalid-root", f"{name}: malformed Git manifest data")
        storage = declaration.get("storage", "git" if manifest_git.get("root") == location else "external")
        if not safe_text(location) or storage not in {"git", "external"}:
            raise RegistryError("invalid-root", f"{name}: invalid external root")
        directory = checked_path(location)
        if (directory == ROOT or osnorm.is_within(str(ROOT), str(directory))
                or any(osnorm.is_within(str(directory), str(root)) for root in (SKILLS, SKILLS_LOCAL))):
            raise RegistryError("layer-mismatch", f"{name}: external root overlaps internal workspace")
        if any(osnorm.is_within(str(directory), str(other["path"]))
               or osnorm.is_within(str(other["path"]), str(directory)) for other in roots.values()):
            raise RegistryError("layer-mismatch", f"{name}: overlapping external roots")
        roots[name] = {"path": directory, "data": data, "storage": storage}
    return roots


def check_external_provenance(name: str, root: dict, tools: str) -> None:
    data = root["data"]
    directory = root["path"]
    digest = data.get("manifest_sha256")
    revision = (data.get("git") or {}).get("revision")
    skills = data.get("skills")
    if (data.get("schema_version") != 1 or data.get("canonical_root") != str(directory)
            or not isinstance(digest, str) or not CHECKSUM.fullmatch("sha256:" + digest)
            or not isinstance(skills, list) or data.get("skill_count") != len(skills)
            or not all(isinstance(item, dict) for item in skills)
            or (revision is not None and (not isinstance(revision, str) or not REVISION.fullmatch(revision)))):
        raise RegistryError("invalid-manifest", f"{name}: malformed manifest or mismatched root")
    rows = [line for line in tools.splitlines() if line.startswith("|")
            and (cells := _cells(line)) and name in cells[0].strip(" *`").split()]
    if not any(str(directory) in line and digest in line and (not revision or revision in line)
               and ("只读" in line or "read-only" in line) for line in rows):
        raise RegistryError("tools-mismatch", f"{name}: TOOLS.md 缺根路径、revision、摘要或只读事实")


def external_manifest(name: str, root: dict, tools: str) -> list[Path]:
    directory, data = root["path"], root["data"]
    if not directory.is_dir():
        raise RegistryError("missing-remote", f"{name}: restore the registered root, then rerun validate")
    # Reuse the existing inspector's manifest fingerprint and git probes.
    from inspect_skills import inspect

    actual = inspect(str(directory), max_depth=sys.maxsize, include_nested=True)
    def signature(doc):
        return {key: doc.get(key) for key in ("schema_version", "canonical_root", "skill_count",
                                              "manifest_sha256", "skills")}

    revision = (actual.get("git") or {}).get("revision")
    expected_revision = (data.get("git") or {}).get("revision")
    if signature(data) != signature(actual) or expected_revision != revision:
        raise RegistryError("manifest-drift", f"{name}: manifest revision, entries, count or hash changed")
    check_external_provenance(name, root, tools)
    entries = disk_entries(directory)
    if {path.relative_to(directory).as_posix() for path in entries} != {
            item["entry"] for item in actual["skills"]}:
        raise RegistryError("manifest-drift", f"{name}: manifest omits a physical skill entry")
    return entries


def location(kind: str, item: dict, roots: dict) -> Path:
    name, storage = item["name"], item["storage"]
    directory, entry = checked_path(item["directory"]), checked_path(item["entry"])
    if entry != directory / "SKILL.md" or directory.name != name:
        raise RegistryError("name-mismatch", f"{name}: 名称与路径不一致")
    if path_key(directory) != item["directory"] or path_key(entry) != item["entry"]:
        raise RegistryError("invalid-path", f"{name}: lock location must be canonical")
    own_root = KINDS[kind][1]
    external = next((root for root in roots.values() if directory.is_relative_to(root["path"])), None)
    if kind == "workspace-user":
        own = directory.is_relative_to(own_root) and directory != own_root
        if (storage == "local" and (not own or external) or storage == "external" and not external
                or storage == "git" and not (own or external)):
            raise RegistryError("layer-mismatch", f"{name}: lock location outside declared user roots")
        if external and storage != external["storage"]:
            raise RegistryError("layer-mismatch", f"{name}: storage differs from its declared external root")
        if storage == "external" and checked_path(item["source"]) != external["path"]:
            raise RegistryError("layer-mismatch", f"{name}: external source does not match its root")
    elif storage != "local" or directory == own_root or not directory.is_relative_to(own_root):
        raise RegistryError("layer-mismatch", f"{name}: lock location outside its layer")
    return entry


def entry_health(kind: str, row: dict, item: dict, roots: dict) -> tuple[Path, str, str, str | None]:
    entry = location(kind, item, roots)
    storage, name = item["storage"], item["name"]
    if not entry.is_file():
        code = "missing-local" if storage == "local" else "missing-remote"
        message = "restore the skill directory" if storage == "local" else (
            "restore the declared root, then rerun validate; for a configured submodule use git submodule update --init")
        raise RegistryError(code, f"{name}: {message}")
    text = osnorm.read_text(entry)
    fm = frontmatter(text)
    if fm.get("name") != name:
        raise RegistryError("name-mismatch", f"{name}: SKILL.md name does not match its register")
    if row["state"] != "approved":
        raise RegistryError("not-routable", f"{name}: skill is retired")
    if kind == "workspace-auxiliary" or kind == "workspace-user" and fm.get("status"):
        area = local_area(entry) if kind == "workspace-auxiliary" else "active"
        problems = audit_local_extra({"state": fm.get("status"), "area": area, "path": entry}, fm, text)
        if area != "active":
            raise RegistryError("not-routable", f"{name}: skill is outside the active area")
        if problems:
            raise RegistryError("invalid-approval", f"{name}: " + "; ".join(problems))
    checksum = file_set_checksum(entry.parent)
    rev = checkout_revision(entry.parent) if storage == "git" else ""
    if storage == "git" and not rev:
        raise RegistryError("missing-remote", f"{name}: restore the Git checkout, then rerun validate")
    origin = git_value(entry.parent, "remote", "get-url", "origin") if rev else ""
    if origin and origin != item["source"]:
        raise RegistryError("invalid-source", f"{name}: Git origin differs from the lock")
    stale = checksum != item["checksum"] or not item["valid"] or bool(rev and rev != item["revision"])
    code = ("invalid-local" if storage == "local" else "invalid-git") if stale else None
    return entry, checksum, rev, code


def check_pair(kind: str, register: dict, locked: dict) -> None:
    if register.keys() - locked.keys():
        raise RegistryError("missing-lock", f"{kind}: absent lock entries {sorted(register.keys() - locked.keys())}")
    if locked.keys() - register.keys():
        raise RegistryError("orphan-lock", f"{kind}: unlocked register names {sorted(locked.keys() - register.keys())}")


def pair_write(kind: str, rows: dict, pinned: dict) -> None:
    check_pair(kind, rows, pinned)
    register, lock = table_paths(kind)
    register.parent.mkdir(parents=True, exist_ok=True)
    before = {path: path.read_bytes() if path.exists() else None for path in (lock, register)}
    try:
        write_json(lock, {"schema": 1, "updated_at": stamp(), "skills": [pinned[n] for n in sorted(pinned)]})
        osnorm.write_text(register, register_text(kind, rows), newline="lf")
        if read_register(kind) != rows or read_lock(kind) != pinned:
            raise RegistryError("write-mismatch", "written REGISTER and LOCK do not match the proposed entries")
    except (OSError, ValueError):
        for path, content in before.items():
            if content is None:
                path.unlink(missing_ok=True)
            elif not path.exists() or path.read_bytes() != content:
                osnorm.atomic_write_bytes(path, content)
        raise


def prepare_entry(kind: str, name: str, directory: Path, storage: str,
                  source: str | None, revision: str | None, description: str | None,
                  keywords: str, roots: dict) -> tuple[dict, dict]:
    entry = directory / "SKILL.md"
    # Check role and containment before opening a caller-supplied entry.
    item = {"name": name, "type": kind, "storage": storage, "directory": path_key(directory),
            "entry": path_key(entry), "source": source, "revision": revision}
    if storage == "external" and source is None:
        item["source"] = next((str(r["path"]) for r in roots.values()
                               if directory.is_relative_to(r["path"])), str(directory))
    location(kind, item, roots)
    if not entry.is_file() or entry.is_symlink():
        raise RegistryError("missing-entry", f"{name}: regular SKILL.md required")
    fm = frontmatter(osnorm.read_text(entry))
    if fm.get("name") != name:
        raise RegistryError("name-mismatch", f"{name}: SKILL.md name does not match")
    state = "approved"
    if kind == "workspace-auxiliary":
        state = fm.get("status")
        if state not in {"approved", "deprecated", "removed"}:
            raise RegistryError("not-routable", f"{name}: draft cannot be registered")
        actual_area = local_area(entry)
        problems = audit_local_extra({"state": state, "area": actual_area, "path": entry}, fm, "")
        if problems:
            raise RegistryError("invalid-approval", "; ".join(problems))
    elif kind == "workspace-user" and fm.get("status"):
        problems = audit_local_extra({"state": fm["status"], "area": "active", "path": entry}, fm, "")
        if problems:
            raise RegistryError("invalid-approval", "; ".join(problems))
    if storage == "git":
        actual_rev = checkout_revision(directory)
        origin = git_value(directory, "remote", "get-url", "origin")
        if (not REVISION.fullmatch(actual_rev) or revision and revision != actual_rev
                or source and origin and source != origin or not safe_text(source or origin)):
            raise RegistryError("invalid-git", f"{name}: Git source or revision cannot be verified")
        item.update(source=source or origin, revision=actual_rev)
    elif revision is not None or storage == "local" and source is not None:
        raise RegistryError("invalid-lock", f"{name}: unexpected revision or source")
    description = description if description is not None else fm.get("description")
    if not safe_text(description) or osnorm.has_control_chars(keywords):
        raise RegistryError("invalid-register", f"{name}: description required and keywords must be one line")
    item.update(checksum=file_set_checksum(directory), valid=True, checked_at=stamp())
    return {"description": " ".join(description.split()), "keywords": " ".join(keywords.split()),
            "state": state}, item


def sync_registry(force: bool) -> int:
    """Regenerate the two owned routing tables without repinning content."""
    updates = []
    for kind, (_, root, layer) in KINDS.items():
        if layer == "user":
            continue
        path, _ = table_paths(kind)
        physical = [r for r in records(root, layer) if r["area"] in {"active", "retired"}]
        previous = read_register(kind, create=True, repair_count=True) if path.exists() else {}
        if layer == "local" and previous and not physical and not force:
            osnorm.emit_stdout(json.dumps({"sync_registry": "failed", "reason": "refuse-prune"}) + "\n")
            return 4
        rows = {}
        for record in physical:
            name, state = record["skill"], record["state"]
            if name in rows or not NAME_RE.fullmatch(name):
                raise RegistryError("name-mismatch", f"{kind}: duplicate or invalid skill name")
            if state not in {"approved", "deprecated", "removed"}:
                raise RegistryError("invalid-register", f"{name}: invalid status, repair the entry before sync")
            fm = frontmatter(osnorm.read_text(record["path"]))
            rows[name] = {"description": previous.get(name, {}).get("description", fm.get("description", "")),
                          "keywords": previous.get(name, {}).get("keywords", ""), "state": state}
        updates.append((path, register_text(kind, rows)))
    for path, content in updates:
        path.parent.mkdir(parents=True, exist_ok=True)
        osnorm.write_text(path, content, newline="lf")
    osnorm.emit_stdout(json.dumps({"sync_registry": "ok", "registry_problems": []}) + "\n")
    return 0


def tools_text() -> str:
    return osnorm.read_text(TOOLS) if TOOLS.is_file() else ""


def namespaces(kind: str, item: dict, roots: dict) -> set[str]:
    entry = checked_path(item["entry"])
    return {KINDS[kind][0], kind} | {
        name for name, root in roots.items() if entry.is_relative_to(root["path"])
    }


def select(query: str, roots: dict) -> tuple[str, dict, dict]:
    prefix, sep, name = query.rpartition(":")
    options = []
    for kind in KINDS:
        if sep and prefix not in {KINDS[kind][0], kind} and not (
                kind == "workspace-user" and prefix in roots):
            continue
        rows = read_register(kind)
        if name not in rows:
            continue
        item = read_lock(kind).get(name)
        if item is None:
            raise RegistryError("missing-lock", f"{kind}:{name}: absent lock entry")
        if not sep or prefix in namespaces(kind, item, roots):
            options.append((kind, rows[name], item))
    if not sep and {kind for kind, _, _ in options} == {"workspace-auxiliary", "template-auxiliary"}:
        local = next(option for option in options if option[0] == "workspace-auxiliary")
        return local if local[1]["state"] == "approved" else next(
            option for option in options if option[0] == "template-auxiliary")
    if len(options) != 1:
        code = "name-mismatch" if options else "unregistered"
        raise RegistryError(code, "use a unique registered name or namespace:name")
    return options[0]


def override_path(kind: str) -> Path:
    path = table_paths(kind)[1].with_name("REGISTRY.overrides.json")
    if path.is_symlink():
        raise RegistryError("invalid-override", "override file must not be a symbolic link")
    return path


def read_overrides(kind: str) -> dict:
    path = override_path(kind)
    if not path.exists():
        return {}
    try:
        obj = read_json(path)
        if type(obj.get("schema")) is not int or obj["schema"] != 1 or not isinstance(obj["overrides"], list):
            raise ValueError("invalid schema")
        records = {}
        nonces = set()
        for row in obj["overrides"]:
            if not isinstance(row, dict) or not all(safe_text(row.get(k)) for k in (
                    "name", "nonce", "fingerprint", "reason")):
                raise ValueError("invalid override fields")
            if (row["name"] in records or row["nonce"] in nonces or row.get("allowed_by") != "user"
                    or not CHECKSUM.fullmatch(row["fingerprint"])
                    or timestamp(row.get("issued_at")) >= timestamp(row.get("expires_at"))):
                raise ValueError("invalid or duplicate override")
            records[row["name"]] = row
            nonces.add(row["nonce"])
        return records
    except (ValueError, KeyError, TypeError) as exc:
        raise RegistryError("invalid-override", "override file is invalid") from exc


def issue_is_current(row: dict) -> bool:
    now = datetime.now(timezone.utc)
    return timestamp(row["issued_at"]) <= now < timestamp(row["expires_at"])


def save_overrides(kind: str, rows: dict) -> None:
    write_json(override_path(kind), {"schema": 1, "overrides": list(rows.values())})


def drift_warning(code: str) -> str:
    if code == "invalid-local":
        return "文件集合校验码不符。Git 工作区可用 git status / git diff 核查变更。"
    return "远程 skill 的文件集合或 Git revision 不符。"


def get_entry(name: str, roots: dict, ttl: int | None = None, reason: str | None = None) -> tuple[dict, int]:
    kind, row, item = select(name, roots)
    entry, checksum, revision, problem = entry_health(kind, row, item, roots)
    manifest_digest = None
    for namespace, root in roots.items():
        if not entry.is_relative_to(root["path"]):
            continue
        check_external_provenance(namespace, root, tools_text())
        relative = entry.relative_to(root["path"]).as_posix()
        manifest = root["data"]
        matches = [record for record in manifest["skills"] if record.get("entry") == relative]
        if len(matches) != 1 or matches[0].get("name") != item["name"]:
            raise RegistryError("invalid-manifest", f"{namespace}: entry missing or ambiguous in the manifest")
        manifest_digest = manifest["manifest_sha256"]
        if hashlib.sha256(osnorm.read_bytes(entry)).hexdigest() != matches[0].get("sha256"):
            problem = "invalid-git"
    attestation = json.dumps([item, checksum, revision, manifest_digest], sort_keys=True)
    fingerprint = "sha256:" + hashlib.sha256(attestation.encode("utf-8")).hexdigest()
    overrides = read_overrides(kind)
    key = item["name"]
    if ttl is not None:
        if problem not in DRIFT:
            raise RegistryError("override-not-needed", "only an existing skill with drift can be allowed")
        if not safe_text(reason) or ttl <= 0:
            raise RegistryError("invalid-override", "reason and a positive TTL are required")
        now = datetime.now(timezone.utc).replace(microsecond=0)
        try:
            expires = now + timedelta(seconds=ttl)
        except OverflowError as exc:
            raise RegistryError("invalid-override", "TTL exceeds the timestamp range") from exc
        overrides[key] = {"name": key, "reason": reason, "allowed_by": "user",
                          "issued_at": now.isoformat(), "expires_at": expires.isoformat(),
                          "nonce": secrets.token_hex(16), "fingerprint": fingerprint}
        save_overrides(kind, overrides)
        return {"allowed": True, "name": key, "type": kind, "expires_at": overrides[key]["expires_at"]}, 0

    override = overrides.get(key)
    used = bool(problem and override and issue_is_current(override) and override["fingerprint"] == fingerprint)
    if used:
        del overrides[key]
        save_overrides(kind, overrides)
    usable = not problem or used or (problem == "invalid-local" and git_root(ROOT) == ROOT)
    return {"name": key, "type": kind, "path": str(entry) if usable else None,
            "valid": not problem, "warning": drift_warning(problem) if problem else None,
            "code": problem, "override_used": used}, 0 if usable else 1


def audit_registry(*, strict: bool, snippet: bool = False) -> tuple[dict, int]:
    tools = tools_text()
    ids = clause_ids()
    issues, warnings, rows = [], [], []
    discovered = {}
    matched = set()
    counts = {}
    try:
        roots = external_roots()
    except (RegistryError, OSError, ValueError) as exc:
        roots = {}
        issues.append((getattr(exc, "code", "invalid-root"), str(exc)))
    try:
        allowed = bootstrap_roots()
    except (OSError, ValueError) as exc:
        allowed = []
        issues.append(("invalid-root", str(exc)))

    for kind, (_, root, layer) in KINDS.items():
        try:
            physical = records(root, layer)
            if layer == "user":
                known = {r["path"] for r in physical}
                for name, detail in roots.items():
                    try:
                        entries = external_manifest(name, detail, tools)
                    except (RegistryError, OSError, ValueError, TypeError) as exc:
                        issues.append((getattr(exc, "code", "invalid-manifest"), str(exc)))
                        entries = disk_entries(detail["path"]) if detail["path"].is_dir() else ()
                    for md in entries:
                        if md not in known:
                            known.add(md)
                            physical.append({"skill": md.parent.name, "path": md, "layer": layer,
                                             "state": "approved", "area": "active"})
            discovered[kind] = {path_key(r["path"]): r for r in physical if r["area"] != "draft"}
            counts[kind] = len(physical)
        except (RegistryError, OSError, ValueError) as exc:
            issues.append((getattr(exc, "code", "inventory-error"), str(exc)))
            continue

        if layer in {"template", "local"} and (physical or layer == "template") and BOOTSTRAP.is_file():
            if (layer == "template" or any(r["area"] != "draft" for r in physical)) and KINDS[kind][0] not in allowed:
                issues.append(("invalid-root", f"{KINDS[kind][0]} missing from bootstrap.skills.registered_roots"))
        registered_paths = set()
        register, locked = {}, {}
        try:
            register = read_register(kind)
        except RegistryError as exc:
            issues.append((exc.code, str(exc)))
        try:
            locked = read_lock(kind)
            if layer == "template":
                distributed = _template_file_list()
                excluded = _dev_only_patterns()
                if distributed is not None and excluded:
                    for name, item in list(locked.items()):
                        path = item["entry"]
                        if (path not in distributed and any(fnmatch.fnmatchcase(path, p) for p in excluded)
                                and not location(kind, item, roots).exists()):
                            # Derived distributions can omit a dev-only skill from the shared lock.
                            del locked[name]
                            register.pop(name, None)
            check_pair(kind, register, locked)
        except RegistryError as exc:
            issues.append((exc.code, str(exc)))
        try:
            for name, override in read_overrides(kind).items():
                if name not in register:
                    issues.append(("invalid-override", f"{kind}:{name}: override lacks a registered entry"))
                elif not issue_is_current(override):
                    warnings.append(("expired-override", f"{kind}:{name}: expired or not yet active"))
        except RegistryError as exc:
            issues.append((exc.code, str(exc)))

        for name in sorted(register.keys() & locked.keys()):
            item, row = locked[name], register[name]
            try:
                entry = location(kind, item, roots)
                key = path_key(entry)
                if entry in matched:
                    raise RegistryError("layer-mismatch", f"{name}: SKILL.md registered more than once")
                matched.add(entry)
                registered_paths.add(key)
                if key not in discovered[kind] and entry.is_file():
                    raise RegistryError("layer-mismatch", f"{name}: entry outside layer inventory")
                rec = discovered[kind].get(key)
                if rec and row["state"] != rec["state"]:
                    raise RegistryError("invalid-state", f"{name}: REGISTER and SKILL.md status differ")
                if row["state"] == "approved":
                    _, _, _, drift = entry_health(kind, row, item, roots)
                else:
                    if not entry.is_file():
                        raise RegistryError("missing-local", f"{name}: retired entry missing")
                    drift = "invalid-local" if file_set_checksum(entry.parent) != item["checksum"] or not item["valid"] else None
                if drift:
                    where = warnings if drift == "invalid-local" and git_root(ROOT) == ROOT else issues
                    where.append((drift, f"{name}: {drift_warning(drift)}"))
            except (RegistryError, OSError, ValueError) as exc:
                issues.append((getattr(exc, "code", "invalid-path"), str(exc)))

        missing = discovered[kind].keys() - registered_paths
        if missing:
            issues.append(("unregistered", f"{kind} REGISTRY 名称集合与目录不一致：{sorted(missing)}"))
        for rec in physical:
            name, path = rec["skill"], rec["path"]
            try:
                text = osnorm.read_text(path)
                fm = frontmatter(text)
                attachment = template_attachment_findings(path.parent) if layer == "template" else []
                if layer == "user":
                    findings = [] if fm.get("name") == name and fm.get("description") else [
                        "user SKILL.md needs matching name and description"]
                else:
                    findings = contract_findings(name, text, fm, ids, require_io=(layer == "local"),
                                                 minimal=(rec["area"] == "retired")) + attachment
                if layer == "local":
                    findings += audit_local_extra(rec, fm, text)
                    if rec["area"] != "draft" and not _in_tools_block(tools, name, path_key(path)):
                        findings.append("未登记于 TOOLS.md 本地层块")
                if layer == "template" and not re.search(rf"^\|[^\n]*\*\*{re.escape(name)}(?=[\s*])", tools, re.M):
                    findings.append("未登记于 TOOLS.md")
                if strict and layer != "user" and not KEBAB_RE.fullmatch(name):
                    findings.append(f"目录名 {name!r} 不符 lowercase-kebab 约定")
                rows.append({"skill": name, "path": path_key(path), "version": fm.get("version"), "ok": not findings,
                             "findings": findings, "layer": layer, "state": rec["state"], "area": rec["area"]})
            except (OSError, ValueError) as exc:
                issues.append(("unreadable-entry", f"{name}: {type(exc).__name__}"))

    failing = len(issues) + sum(not row["ok"] for row in rows)
    out = {"skills": len(rows), "failing": failing, "rows": rows, "layers": counts,
           "issues": [{"code": code, "message": message} for code, message in issues],
           "warnings": [{"code": code, "message": message} for code, message in warnings]}
    if snippet:
        for row in rows:
            if any(f.startswith("未登记于 TOOLS.md") for f in row["findings"]):
                print(f"| **{row['skill']}** | 入口 `{row['path']}`（v{row['version']}） |")
        if issues or any(f for row in rows for f in row["findings"] if not f.startswith("未登记于 TOOLS.md")):
            print("# 另有非 TOOLS findings（跑 --strict 逐条查看）")
        return out, 0
    return out, int(bool(failing))


def explicit_register(args, roots: dict) -> dict:
    kind = args.type
    rows, pinned = read_register(kind, create=True), read_lock(kind, create=True)
    if args.remove:
        if args.name not in rows or args.name not in pinned:
            raise RegistryError("unregistered", "--remove requires an existing name")
        if checked_path(pinned[args.name]["entry"]).exists():
            raise RegistryError("entry-exists", "move or remove the skill entry before removing its registration")
        del rows[args.name]
        del pinned[args.name]
        pair_write(kind, rows, pinned)
        return {"removed": args.name, "type": kind}
    directory = checked_path(args.directory)
    name = args.name or directory.name
    if not NAME_RE.fullmatch(name):
        raise RegistryError("name-mismatch", "invalid skill name")
    if name in pinned and not args.replace:
        raise RegistryError("name-mismatch", f"{name}: already locked, use explicit --replace to repin")
    previous = rows.get(name, {})
    description = args.description if args.description is not None else previous.get("description")
    keywords = args.keywords if args.keywords is not None else previous.get("keywords", "")
    row, item = prepare_entry(kind, name, directory, args.storage, args.source, args.revision,
                              description, keywords, roots)
    for namespace, root in roots.items():
        if directory.is_relative_to(root["path"]):
            if directory / "SKILL.md" not in external_manifest(namespace, root, tools_text()):
                raise RegistryError("invalid-manifest", f"{namespace}: entry missing from the manifest")
    for other in KINDS:
        if other != kind and any(existing["entry"] == item["entry"]
                                 for existing in read_lock(other, create=True).values()):
            raise RegistryError("layer-mismatch", f"{name}: entry already registered in another layer")
    rows[name], pinned[name] = row, item
    pair_write(kind, rows, pinned)
    return {"registered": name, "type": kind, "entry": item["entry"], "checksum": item["checksum"]}


def sync_external(roots: dict) -> dict:
    kind = "workspace-user"
    rows, pinned = read_register(kind, create=True), read_lock(kind, create=True)
    check_pair(kind, rows, pinned)
    external_paths = [root["path"] for root in roots.values()]
    previous = set()
    for name, item in pinned.items():
        # Reject old pins that no longer belong to any authorized root before staging new entries.
        entry = location(kind, item, roots)
        if any(entry.parent.is_relative_to(root) for root in external_paths):
            previous.add(name)
    remaining_rows = {name: row for name, row in rows.items() if name not in previous}
    remaining_locks = {name: item for name, item in pinned.items() if name not in previous}
    updated = 0
    tools = tools_text()
    for root_name, root in roots.items():
        for entry in external_manifest(root_name, root, tools):
            name = entry.parent.name
            if name in remaining_rows:
                raise RegistryError("name-mismatch", f"{name}: duplicate user-facing name in external manifests")
            old = rows.get(name, {})
            row, item = prepare_entry(kind, name, entry.parent, root["storage"], None, None,
                                      old.get("description"), old.get("keywords", ""), roots)
            old_pin = pinned.get(name)
            if old_pin:
                # An unchanged manifest does not attest to the skill's attachments.
                if dict(item, checked_at=old_pin["checked_at"]) != old_pin:
                    raise RegistryError("invalid-git", f"{name}: external lock changed; review and use register --replace")
                item = old_pin
            remaining_rows[name], remaining_locks[name] = row, item
            updated += 1
    if missing := previous - remaining_locks.keys():
        raise RegistryError("missing-remote", f"external entries missing: {', '.join(sorted(missing))}; review before removal")
    if remaining_rows != rows or remaining_locks != pinned:
        pair_write(kind, remaining_rows, remaining_locks)
    return {"sync_external": "ok", "registered": updated}


class SkillRegistryLockError(OSError):
    code = "registry-lock-unavailable"


@contextmanager
def skill_registry_lock(workspace: Path):
    """Serialize registry operations and template transactions for one workspace.

    The fixed lock under the user's state directory does not depend on TMPDIR
    (and is available on Windows), so new CLI/sync processes for one workspace
    exclude each other even with different tempdirs. Older engines only know
    the per-tempdir workspace lock: acquire that legacy lock too, plus the
    POSIX /tmp legacy lock so an old CLI using the default tempdir still
    coordinates. Locks are acquired in a fixed order and deduplicated by
    resolved path.
    """
    from local_state import _lock_file_path, _locked, _locked_path

    scope = hashlib.sha256(str(workspace.resolve()).encode("utf-8")).hexdigest()[:24]
    cid = "skill-registry-" + scope
    with ExitStack() as stack:
        try:
            lock_dir = Path.home() / ".local" / "state" / "workspace-template" / "registry-locks"
            stack.enter_context(_locked("registry-" + scope, lock_dir=lock_dir))
            legacy_paths = []
            if os.name == "posix":
                legacy_paths.append(_lock_file_path(cid, base=Path("/tmp")))
            legacy_paths.append(_lock_file_path(cid))
            seen: set[str] = set()
            for path in legacy_paths:
                key = str(path.resolve())
                if key in seen:
                    continue
                seen.add(key)
                stack.enter_context(_locked_path(path))
        except (OSError, RuntimeError) as exc:
            raise SkillRegistryLockError(
                f"Could not acquire the workspace skill registry lock: {exc}"
            ) from exc
        yield


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--tools-snippet", action="store_true")
    operations = ap.add_mutually_exclusive_group()
    operations.add_argument("--sync-registry", action="store_true")
    operations.add_argument("--sync-external", action="store_true")
    ap.add_argument("--force-prune-local", action="store_true")

    commands = ap.add_subparsers(dest="command")
    register = commands.add_parser("register")
    register.add_argument("name", nargs="?")
    register.add_argument("--type", required=True, choices=KINDS)
    target = register.add_mutually_exclusive_group(required=True)
    target.add_argument("--directory")
    target.add_argument("--remove", action="store_true")
    register.add_argument("--description")
    register.add_argument("--keywords")
    register.add_argument("--storage", choices=sorted(STORAGES), default="local")
    register.add_argument("--source")
    register.add_argument("--revision")
    register.add_argument("--replace", action="store_true")
    get = commands.add_parser("get")
    get.add_argument("name")
    validate = commands.add_parser("validate")
    validate.add_argument("--strict", action="store_true", default=argparse.SUPPRESS)
    allow = commands.add_parser("allow")
    allow.add_argument("name")
    allow.add_argument("--reason", required=True)
    allow.add_argument("--ttl", type=int, default=300)
    for parser in (register, get, validate, allow):
        parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.command and (args.sync_registry or args.sync_external or args.tools_snippet):
        ap.error("commands cannot be combined with maintenance flags")

    try:
        with skill_registry_lock(ROOT):
            if args.sync_registry:
                return sync_registry(args.force_prune_local)
            if args.command in {"register", "get", "allow"} or args.sync_external:
                roots = external_roots()
                if args.command == "register":
                    payload, status = explicit_register(args, roots), 0
                elif args.sync_external:
                    payload, status = sync_external(roots), 0
                elif args.command == "allow":
                    payload, status = get_entry(args.name, roots, args.ttl, args.reason)
                else:
                    payload, status = get_entry(args.name, roots)
                osnorm.emit_stdout(json.dumps(payload, ensure_ascii=False) + "\n")
                return status
            payload, status = audit_registry(strict=args.strict or args.command == "validate",
                                             snippet=args.tools_snippet)
    except (RegistryError, OSError, ValueError, KeyError, TypeError) as exc:
        code = getattr(exc, "code", "registry-error")
        message = str(exc) if isinstance(exc, (RegistryError, SkillRegistryLockError)) else type(exc).__name__
        osnorm.emit_stdout(json.dumps({"valid": False, "path": None, "override_used": False,
                                       "code": code, "warning": message}, ensure_ascii=False) + "\n")
        return 1
    if args.tools_snippet:
        return status
    if args.json:
        # Preserve the legacy JSON consumer's view of registry findings in rows.
        payload["rows"].extend({"skill": "(registry)", "version": "—", "ok": False,
                                "findings": [f"{issue['code']}: {issue['message']}"]}
                               for issue in payload["issues"])
        osnorm.emit_stdout(json.dumps(payload, ensure_ascii=False) + "\n")
    else:
        for row in payload["rows"]:
            print(("OK   " if row["ok"] else "FAIL "), row["skill"], row["layer"])
            for finding in row["findings"]:
                print("     -", finding)
        for key, label in (("issues", "FAIL"), ("warnings", "WARN")):
            for item in payload[key]:
                print(label, item["code"], item["message"])
        print(f"共 {payload['skills']} 个 skill，{payload['failing']} 个有 findings")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
