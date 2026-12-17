"""Read-only D9 declaration validation and offline toolchain certification.

The declaration can select trusted adapters. It cannot select executable paths,
supply probe arguments, or grant governance capabilities.
"""
from __future__ import annotations

import hashlib
import json
import operator
import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import osnorm
from repo_identity import may_activate_workspace as may_activate_workspace

MANIFEST = ".workspace/toolchains.json"
SEED = ".workspace/toolchains.defaults.json"
MANUAL_RECORD = ".workspace/manual-selections.json"
_MANUAL_RECORD_LIMIT = 64 * 1024
_SEED_DIGEST = "sha256:440b41f6e66ba249ffd8759b0a219140dffc83df4b6fbff7d62c9de6575cbe78"
CAPABILITIES = {
    "python-runtime": "D7 Python binding",
    "git-cli": "local Git command",
    "mcp-session": "MCP session tools",
    "host-runner": None,
    "mechanical-certification": None,
    "gate": None,
    "hooks": None,
}

# The registry alone defines which capabilities and probes an adapter can claim.
ADAPTERS = {
    "python": ("local", "python-version", "python-runtime"),
    "git": ("local", "git-version", "git-cli"),
    "mcp": ("mcp", "mcp-metadata", "mcp-session"),
}
_ID = re.compile(r"[a-z0-9_-]+")
_REF = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]*")
_VERSION = re.compile(r"\d+(?:\.\d+){0,3}")
_COMPARISON = re.compile(r"(>=|<=|==|>|<)\s*(\d+(?:\.\d+){0,3})")
_VERSION_COMPARE = {">=": operator.ge, ">": operator.gt, "<=": operator.le,
                    "<": operator.lt, "==": operator.eq}
_UNSAFE = re.compile(
    r"[\x00-\x1f`$;&|<>!\\]|(?:^|[\s(=])(?:/|[A-Za-z]:[/\\])|"
    r"\.\.|://|\b(?:password|passwd|secret|token|api[_-]?key)\s*[:=]|"
    r"(?<![A-Za-z0-9])(?:sk-[\w-]{8,}|gh[pousr]_[\w-]+|AKIA[A-Z0-9]{16})|"
    r"\b(?:curl|wget|sudo|bash|sh|rm|mv|cp|chmod|chown|eval|exec|powershell|cmd(?:\.exe)?|pip|uv|npm)\s+[-\w]",
    re.I,
)
_TEXT_FIELDS = {"name", "install", "configure", "notes", "fallback"}
_TOOL_FIELDS = _TEXT_FIELDS | {
    "id", "category", "level", "kind", "adapter", "provides",
    "version_constraint", "verify", "env_refs", "platforms",
}
_MCP_FIELDS = {"server", "transport", "host_config_ref", "tools"}


class DeclarationError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def _require(condition, detail: str, code: str = "E_TOOLCHAIN_SCHEMA") -> None:
    if not condition:
        raise DeclarationError(code, detail)


def _unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate JSON field")
        result[key] = value
    return result


def _read_object(path: Path) -> dict | None:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    _require(stat.S_ISREG(mode), "toolchain carrier must be a regular file",
             "E_TOOLCHAIN_IO")
    try:
        value = json.loads(osnorm.read_text(path, bom=False),
                           object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise DeclarationError("E_TOOLCHAIN_JSON", "invalid UTF-8 JSON") from exc
    _require(isinstance(value, dict), "toolchain carrier must contain an object")
    _require(type(value.get("schema_version")) is int and value["schema_version"] == 1,
             "schema_version must be integer 1")
    return value


def _clean_text(value) -> bool:
    return (isinstance(value, str) and bool(value.strip()) and not _UNSAFE.search(value)
            and value == value.strip() and not value.startswith("-")
            and not any(0xD800 <= ord(char) <= 0xDFFF for char in value))


def _reference(value) -> bool:
    return _clean_text(value) and bool(_REF.fullmatch(value))


def _id(value) -> bool:
    return isinstance(value, str) and bool(_ID.fullmatch(value)) and not _UNSAFE.search(value)


def _list_of(values, predicate) -> bool:
    return (isinstance(values, list) and all(predicate(value) for value in values)
            and len(values) == len(set(values)))


def _version_tuple(version: str) -> tuple[int, ...]:
    parts = tuple(int(part) for part in version.split("."))
    return parts + (0,) * (4 - len(parts))


def _comparison(value: str) -> tuple[str, tuple[int, ...]]:
    match = _COMPARISON.fullmatch(value) if isinstance(value, str) and len(value) < 64 else None
    _require(match is not None, "unsupported version_constraint")
    return match[1], _version_tuple(match[2])


def _tool(entry) -> None:
    _require(isinstance(entry, dict), "tools entries must be objects")
    kind = entry.get("kind")
    allowed = _TOOL_FIELDS | (_MCP_FIELDS if kind == "mcp" else set())
    _require(entry.keys() <= allowed, "unsupported tool field")
    tool_id = entry.get("id")
    _require(_id(tool_id), "invalid tool id")
    _require("python_runtime" not in tool_id, "tool id contains a reserved protocol identifier",
             "E_TOOLCHAIN_RESERVED_IDENTIFIER")
    category, level = entry.get("category"), entry.get("level")
    _require(category in ("template", "workspace"), "invalid tool category")
    _require(level in ("required", "optional"), "invalid tool level")
    _require(category != "template" or level == "optional", "template tools must be optional")
    if level == "optional":
        _require("fallback" in entry, "optional tool requires fallback")
    for name in _TEXT_FIELDS & entry.keys():
        _require(_clean_text(entry[name]), f"invalid or unsafe {name}")
    adapter_id = entry.get("adapter")
    adapter = ADAPTERS.get(adapter_id) if _id(adapter_id) else None
    _require(adapter is not None, "unknown adapter", "E_TOOLCHAIN_ADAPTER")
    adapter_kind, probe, capability = adapter
    _require(kind == adapter_kind, "kind is inconsistent with the trusted adapter")
    _require(entry.get("verify", probe) == probe, "unknown or incompatible probe",
             "E_TOOLCHAIN_PROBE")
    provides = entry.get("provides")
    _require(_list_of(provides, _id) and all(item in CAPABILITIES for item in provides),
             "unknown or invalid capability", "E_TOOLCHAIN_CAPABILITY")
    _require(set(provides) <= {capability}, "adapter cannot provide the declared capability",
             "E_TOOLCHAIN_CAPABILITY")
    if "version_constraint" in entry:
        _comparison(entry["version_constraint"])
        _require(kind != "mcp", "offline MCP metadata cannot verify version constraints")
    if "env_refs" in entry:
        _require(_list_of(entry["env_refs"], _reference), "invalid environment references")
    if "platforms" in entry:
        _require(bool(entry["platforms"]) and _list_of(entry["platforms"], _id),
                 "invalid platform list")
    if kind == "mcp":
        _require(_reference(entry.get("server")) and _reference(entry.get("host_config_ref"))
                 and entry.get("transport") in ("stdio", "http"), "invalid MCP metadata")
        if "tools" in entry:
            _require(_list_of(entry["tools"], _reference), "invalid MCP tool hints")


def _digest(data: dict) -> str:
    # Canonical UTF-8 keeps the seed byte-independent and rejects lone surrogates.
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    try:
        return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    except UnicodeError as exc:
        raise DeclarationError("E_TOOLCHAIN_JSON", "invalid Unicode scalar value") from exc


def _seed(workspace: Path) -> dict:
    seed = _read_object(workspace / SEED)
    _require(seed is not None, "trusted template seed is missing", "E_TOOLCHAIN_SEED")
    _require(seed.keys() == {"schema_version", "seed_revision", "seed_digest", "tools"}
             and _id(seed["seed_revision"]), "invalid seed metadata", "E_TOOLCHAIN_SEED")
    digest = _digest({k: v for k, v in seed.items() if k != "seed_digest"})
    _require(seed["seed_digest"] == digest == _SEED_DIGEST, "template seed digest mismatch", "E_TOOLCHAIN_SEED")
    _require(isinstance(seed["tools"], list) and len(seed["tools"]) == 1,
             "template seed must contain exactly one Python tool", "E_TOOLCHAIN_SEED")
    entry = seed["tools"][0]
    _tool(entry)
    _require((entry["id"], entry["category"], entry["adapter"], entry["provides"]) ==
             ("python", "template", "python", ["python-runtime"]),
             "invalid template Python seed", "E_TOOLCHAIN_SEED")
    return seed


def _selection(manifest: dict, seed: dict) -> set[str]:
    profile, selection = manifest.get("profile"), manifest.get("selection")
    _require(profile in ("default", "degraded"), "invalid instance profile")
    _require(isinstance(selection, dict) and selection.keys() <= {
        "source", "decided_at", "decision_source", "excluded_template_tools",
        "seed_revision", "seed_digest",
    }, "invalid selection object")
    _require(selection.get("source") in ("template-default", "workspace")
             and _clean_text(selection.get("decision_source")), "invalid selection provenance")
    stamp = selection.get("decided_at")
    _require(isinstance(stamp, str) and "T" in stamp, "invalid selection timestamp")
    try:
        datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise DeclarationError("E_TOOLCHAIN_SCHEMA", "invalid selection timestamp") from exc
    for key in ("seed_revision", "seed_digest"):
        _require(key not in selection or selection[key] == seed[key],
                 f"selection {key} differs from template seed", "E_TOOLCHAIN_SEED")
    excluded = selection.get("excluded_template_tools", [])
    _require(_list_of(excluded, _id) and set(excluded) <= {entry["id"] for entry in seed["tools"]},
             "invalid template exclusion")
    if profile == "degraded":
        _require(selection["source"] == "workspace", "degraded requires an explicit workspace decision")
    else:
        _require(not excluded, "default cannot exclude template suggestions")
    return set(excluded)


def _version_is_subset(value: str, template_value: str) -> bool:
    op, bound = _comparison(value)
    template_op, template_bound = _comparison(template_value)
    if op == "==":
        return _VERSION_COMPARE[template_op](bound, template_bound)
    if op[0] != template_op[0]:
        return False
    if bound == template_bound:
        return len(op) == 1 or len(template_op) == 2
    return _VERSION_COMPARE[template_op](bound, template_bound)


def _check_override(override: dict, suggestion: dict) -> None:
    code = "E_TOOLCHAIN_OVERRIDE"
    _require(override["adapter"] == suggestion["adapter"],
             "override must preserve the trusted adapter", code)
    if "version_constraint" in suggestion:
        _require("version_constraint" in override
                 and _version_is_subset(override["version_constraint"], suggestion["version_constraint"]),
                 "override widens or omits the template version constraint", code)
    if "platforms" in suggestion:
        _require("platforms" in override and set(override["platforms"]) <= set(suggestion["platforms"]),
                 "override widens or omits the template platform constraint", code)
    _require(set(suggestion["provides"]) <= set(override["provides"]),
             "override drops a template capability", code)


def _effective(manifest: dict, seed: dict) -> list[dict]:
    _require(manifest.keys() == {"schema_version", "profile", "selection", "tools"},
             "unsupported instance manifest field")
    excluded = _selection(manifest, seed)
    entries = manifest["tools"]
    _require(isinstance(entries, list), "tools must be an array")
    # profile=default may have no workspace-added tools: the template seed is
    # still part of the effective chain.  An empty *effective* chain is only
    # reachable through an explicit degraded selection below.
    suggested = {entry["id"]: entry for entry in seed["tools"]}
    workspace = {}
    snapshots = set()
    providers = set()
    for entry in entries:
        _tool(entry)
        tool_id = entry["id"]
        if entry["category"] == "template":
            _require(tool_id not in snapshots and tool_id not in excluded
                     and entry == suggested.get(tool_id),
                     "invalid, duplicate or excluded template snapshot", "E_TOOLCHAIN_SEED")
            snapshots.add(tool_id)
        else:
            # The adapter identifies functionality even where provides is empty.
            keys = {ADAPTERS[entry["adapter"]][2], *entry["provides"]}
            _require(tool_id not in workspace and not keys & providers,
                     "duplicate tool or ambiguous provider", "E_TOOLCHAIN_OVERRIDE")
            providers.update(keys)
            workspace[tool_id] = entry
    retained = {}
    for tool_id, suggestion in suggested.items():
        matches = [entry for entry in workspace.values()
                   if entry["id"] == tool_id or entry["adapter"] == suggestion["adapter"]]
        _require(len(matches) <= 1, "id and capability select different overrides",
                 "E_TOOLCHAIN_OVERRIDE")
        if matches:
            _check_override(matches[0], suggestion)
        elif tool_id not in excluded and (manifest["profile"] == "default" or tool_id in snapshots):
            retained[tool_id] = suggestion
    _require(manifest["profile"] != "degraded" or retained.keys() != suggested.keys(),
             "degraded selection must reduce the template suggestions")
    return [*retained.values(), *workspace.values()]


def _capability_statuses() -> dict:
    statuses = {key: _capability("unknown", "not checked") for key in CAPABILITIES}
    statuses.update({
        "host-runner": _capability("available", "Python certification process is running"),
        "mechanical-certification": _capability("available", "local certifier executed"),
        "gate": _capability("unknown", "requires separate harness evidence"),
        "hooks": _capability("unknown", "requires separate harness hook evidence"),
    })
    return statuses


@dataclass
class Inspection:
    profile: str | None = None
    check: dict | None = None
    errors: list[dict] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    capabilities: dict = field(default_factory=_capability_statuses)
    scope: str = "host-runner-only"
    declared: bool = False
    v1_expressible: bool = False


def _capability(status: str, reason: str) -> dict:
    return {"status": status, "reason": reason}


def _read_manual_record(path: Path, carrier: os.stat_result) -> bytes:
    if not stat.S_ISREG(carrier.st_mode) or carrier.st_size > _MANUAL_RECORD_LIMIT:
        raise ValueError("invalid manual selection carrier")
    no_follow = getattr(os, "O_NOFOLLOW", 0)
    flags = os.O_RDONLY | no_follow | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    if os.open in os.supports_dir_fd:
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | no_follow)
        try:
            fd = os.open(path.name, flags, dir_fd=parent)
        finally:
            os.close(parent)
    else:
        fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        if (not stat.S_ISREG(opened.st_mode) or not os.path.samestat(carrier, opened)
                or opened.st_size > _MANUAL_RECORD_LIMIT):
            raise ValueError("manual selection carrier changed")
        raw = os.read(fd, _MANUAL_RECORD_LIMIT + 1)
        if len(raw) > _MANUAL_RECORD_LIMIT:
            raise ValueError("manual selection exceeds size limit")
        return raw
    finally:
        os.close(fd)


def _manual_record_warnings(workspace: Path) -> list[str]:
    """Read a bounded, non-authoritative diagnostic from a regular file."""
    path = workspace / MANUAL_RECORD
    invalid = ["manual_toolchain_record_invalid:pending_reverify"]
    try:
        if path.parent.is_symlink():
            return []
        carrier = path.lstat()
    except FileNotFoundError:
        return []
    except OSError:
        return invalid
    try:
        data = json.loads(_read_manual_record(path, carrier).decode("utf-8"),
                          object_pairs_hook=_unique_object)
    except (OSError, ValueError, RecursionError):
        return invalid
    if not isinstance(data, dict):
        return invalid
    if data.get("verification") != "manual":
        return ["manual_toolchain_record_non_manual_ignored:pending_reverify"]
    return ["manual_toolchain_record_present:pending_reverify"]


def inspect(workspace: Path, boot: dict, python_evidence) -> Inspection:
    """Inspect declarations with lazy D7 evidence supplied by the caller.

    The callback accepts whether to probe Python. It returns the D7 check,
    and structural diagnostics; invalid binding metadata remains blocking.
    """
    result = Inspection()
    try:
        _require(not (workspace / ".workspace").is_symlink(),
                 "workspace state carrier cannot be a symlink", "E_TOOLCHAIN_IO")
        manifest = _read_object(workspace / MANIFEST)
        marker = boot.get("toolchain_contract")
        if "toolchain_contract" in boot:
            _require(type(marker) is int and marker == 1, "invalid adoption marker",
                     "E_TOOLCHAIN_ADOPTION_CONFLICT")
            _require(manifest is not None, "adopted manifest is missing",
                     "E_TOOLCHAIN_MANIFEST_LOST")
        if manifest is None and "toolchain_manifest_sha256" not in boot:
            return result
        _require(manifest is not None and "toolchain_contract" in boot, "manifest exists without adoption marker",
                 "E_TOOLCHAIN_ADOPTION_CONFLICT")
        _require("python" not in boot, "legacy Python and D9 declarations conflict",
                 "E_TOOLCHAIN_ADOPTION_CONFLICT")
        if "toolchain_manifest_sha256" in boot:
            _require(boot["toolchain_manifest_sha256"] == _digest(manifest),
                     "adopted manifest digest mismatch", "E_TOOLCHAIN_ADOPTION_CONFLICT")
        entries = _effective(manifest, _seed(workspace))
        result.declared = True
        result.profile = manifest["profile"]
        return _evaluate(result, boot, entries, python_evidence)
    except (DeclarationError, OSError) as exc:
        code = getattr(exc, "code", "E_TOOLCHAIN_IO")
        detail = str(exc) if isinstance(exc, DeclarationError) else "toolchain carrier is unreadable"
        result.check = {"status": "error", "source": MANIFEST, "detail": detail}
        result.errors.append({"code": code, "field": "toolchain", "detail": detail})
        return result
    finally:
        result.warnings.extend(_manual_record_warnings(workspace))


def _on_current_platform(entry: dict) -> bool:
    return "platforms" not in entry or sys.platform in entry["platforms"]


def _evaluate(result: Inspection, boot: dict, entries: list[dict], python_evidence) -> Inspection:
    _require(bool(boot.get("workspace_id")), "D9 requires a workspace identity", "E_WORKSPACE_ID_INVALID")
    python_entries = [entry for entry in entries if entry["adapter"] == "python"]
    evidence, errors = python_evidence(any(map(_on_current_platform, python_entries)))
    if errors:
        result.errors.extend(errors)
        result.check = {"status": "error", "source": MANIFEST, "detail": "invalid local binding"}
        return result
    for key, owner in CAPABILITIES.items():
        if owner is not None:
            result.capabilities[key] = _capability("unavailable", "no selected provider")
    rows = []
    for entry in entries:
        tool_id = entry["id"]
        status, reason, version = _probe(entry, evidence)
        row = {"id": tool_id, "category": entry["category"], "level": entry["level"],
               "source": SEED if entry["category"] == "template" else MANIFEST,
               "probe": ADAPTERS[entry["adapter"]][1], "status": status, "reason": reason,
               "version": version, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        rows.append(row)
        if status == "available":
            result.scope = "local"
        for capability in entry["provides"]:
            result.capabilities[capability] = _capability(
                status if status in ("available", "unknown") else "unavailable", reason)
        if status == "available":
            continue
        if entry["level"] == "optional":
            result.warnings.append(f"{tool_id}: {reason}. Fallback: {entry['fallback']}")
        elif status == "unknown":
            result.warnings.append(f"{tool_id}: {reason}")
        elif status == "missing":
            result.missing.append(f"toolchain.{tool_id}")
        else:
            result.errors.append({"code": "E_TOOLCHAIN_PROBE_FAILED", "field": f"toolchain.{tool_id}",
                                  "detail": reason})
    if not python_entries and result.profile == "degraded":
        result.capabilities["python-runtime"]["reason"] = "excluded by workspace selection"
    status = "error" if result.errors else "uninitialized" if result.missing else "ok"
    result.check = {"status": status, "source": MANIFEST, "recorded": {"profile": result.profile},
                    "actual": {"tools": rows}, "detail": ""}
    # v1 can losslessly project only the default template-Python case that is
    # actually available and has no workspace-added tools or degradation.
    result.v1_expressible = bool(
        result.profile == "default"
        and not result.errors
        and not result.missing
        and not any(entry["category"] == "workspace" for entry in entries)
        and len(rows) == 1
        and rows[0]["id"] == "python"
        and rows[0]["category"] == "template"
        and rows[0]["status"] == "available"
        and status == "ok"
    )
    return result


def _probe(entry: dict, evidence: dict) -> tuple[str, str, str | None]:
    adapter = entry["adapter"]
    if not _on_current_platform(entry):
        return "missing", "no provider for current platform", None
    if adapter == "mcp":
        return "unknown", "MCP metadata valid; current session must be checked separately", None
    if adapter == "python":
        mode = (evidence.get("recorded") or {}).get("mode")
        if mode == "mcp" and evidence["status"] == "ok":
            if entry["category"] == "template":
                return "unknown", "MCP Python session and version require separate verification", None
            return "failed", "local Python declaration conflicts with MCP binding", None
        if evidence["status"] != "ok":
            status = "missing" if evidence["status"] == "uninitialized" else "failed"
            return status, "Python binding missing" if status == "missing" else "Python probe failed", None
        version = evidence["actual"].get("version")
    else:
        try:
            probe = osnorm.run_text(["git", "--version"], timeout=5)
        except FileNotFoundError:
            return "missing", "Git executable missing", None
        except (OSError, subprocess.SubprocessError):
            return "failed", "Git probe could not run", None
        match = re.match(r"^git version (\d+\.\d+(?:\.\d+){0,2})(?:\s|[.-]|$)", probe.stdout)
        version = match[1] if probe.returncode == 0 and match else None
    if not version or not _VERSION.fullmatch(version):
        return "failed", "probe did not return a valid version", None
    if adapter == "python" and _version_tuple(version) < (3, 10, 0, 0):
        return "failed", "Python is older than the template minimum", version
    if "version_constraint" in entry:
        comparator, expected = _comparison(entry["version_constraint"])
        if not _VERSION_COMPARE[comparator](_version_tuple(version), expected):
            return "failed", "installed version does not meet the declared constraint", version
    return "available", "local version probe passed", version
