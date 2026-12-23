"""Explicit D9 v2 writes. Preview by default, re-certify after confirmed writes."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
import uuid
from pathlib import Path

if __name__ == "__main__":
    sys.dont_write_bytecode = True

import local_state as ls
import osnorm
import toolchain as tc
from workspace_runtime import _classify_local_carrier, _load_bootstrap_checked

BOOT = ".workspace/bootstrap.json"
PLACEHOLDER = {
    "mode": "unconfigured", "version": None, "decision_source": None, "configured_at": None,
    "runtime": dict.fromkeys(("identifier", "base_interpreter", "mcp_server", "mcp_tool")),
    "capabilities": dict.fromkeys(("workspace_file_access", "network_access", "dependency_persistence")),
}
CONFLICT = ("E_TOOLCHAIN_CONFLICT: preserve .workspace/bootstrap.json and .workspace/toolchains.json; "
            "compare with the confirmed input and restore a consistent pair before retrying")


def binding_conflict(location, reason="local binding state changed"):
    message = (f"E_BINDING_CONFLICT: {reason}. Preserve {location}. Do not repeat the write. "
               "Inspect local ownership and bindings.json with the user before resolving, then run "
               "scripts/workspace_preflight.py --check-initialized --contract=2 --json")
    return tc.DeclarationError("E_BINDING_CONFLICT", message)


def require(ok, message):
    if not ok:
        raise tc.DeclarationError("E_WRITE", message)


def safe_stat(ws, path):
    require(ls._chain_is_safe(ws, path), "unsafe state path")
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def snapshot(ws, path, *, observed=None):
    carrier = safe_stat(ws, path)
    value = None
    if carrier is not None:
        require(stat.S_ISREG(carrier.st_mode), "expected regular file")
        value = tc.read_carrier(path, carrier)
    if observed is not None:
        # Keep the bytes in the lock holder's evidence even at the return boundary.
        observed[path] = value
    return value


def same_context(created, current):
    return (created is not None and current is not None and bool(created.st_ino)
            and os.path.samestat(created, current))


def undo_empty_context(ws, folder, created):
    """An interrupted mkdir may have taken effect without proving ownership."""
    current = safe_stat(ws, folder)
    if current is None:
        return
    require(same_context(created, current), "unconfirmed context ownership")
    folder.rmdir()  # Atomic emptiness check. Never remove later contents.
    require(safe_stat(ws, folder) is None, "context still present after removal")


def encode(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def preflight(ws, args, new_id):
    """Return before images and ordered changes. No mkdir/lock for preview."""
    bp, mp = ws / BOOT, ws / tc.MANIFEST
    before = {p: snapshot(ws, p) for p in (bp, mp)}
    boot, error = _load_bootstrap_checked(ws)
    require(not error, "invalid bootstrap")
    require(boot.get("workspace_status") in ("active", "template")
            and isinstance(boot.get("template"), dict)
            and isinstance(boot["template"].get("source_repo"), str)
            and isinstance(boot.get("git"), dict)
            and boot["git"].get("status") in ("initialized", "declined")
            and tc.may_activate_workspace(ws, boot)[0] is True, "workspace identity not proven")
    require(("toolchain_contract" in boot) == (before[mp] is not None), CONFLICT)
    changes = {}
    if args.action == "enable":
        source = args.input.absolute()
        require(not any(p.is_symlink() for p in source.parents), "unsafe input path")
        requested = tc._read_object(source, (2,))
        require(requested is not None, "input missing")
        if "toolchain_contract" not in boot:
            require("toolchain_manifest_sha256" not in boot, CONFLICT)
            require("python" not in boot or boot["python"] == PLACEHOLDER, "legacy Python conflict")
            boot.pop("python", None)
            if "workspace_id" not in boot:
                root = ws / ".workspace/.local/toolchains"
                require(_classify_local_carrier(ws)["status"] in ("MISSING", "EMPTY")
                        and ls._chain_is_safe(ws, root) and (not root.exists() or not any(root.iterdir())),
                        "existing local state without identity")
                boot["workspace_id"] = new_id
            boot["toolchain_contract"] = 2
            changes[mp] = encode(requested)
            changes[bp] = encode(boot)
    require(boot.get("toolchain_contract") == 2, "enable v2 before activation or binding")
    manifest = requested if mp in changes else tc._read_object(mp, (2,))
    require(manifest is not None, CONFLICT)
    entries = tc.effective_v2(ws, boot, manifest)
    try:
        path, records = tc.bindings(ws, boot["workspace_id"])
    except (tc.DeclarationError, OSError) as exc:
        reason = str(exc) if isinstance(exc, tc.DeclarationError) else "cannot read local bindings"
        raise binding_conflict(".workspace/.local/toolchains", reason) from exc
    if args.action == "enable":
        require(manifest == requested, "already enabled with different manifest")
    elif args.action == "activate":
        if boot["workspace_status"] != "active":
            boot["workspace_status"] = "active"
            changes[bp] = encode(boot)
    else:
        require(path is not None and args.id in entries, "unknown identity or undeclared id")
        kind = entries[args.id]["kind"]
        tc.validate_target(kind, args.target)
        record = {"kind": kind, "target": args.target}
        before[path] = snapshot(ws, path)
        if records.get(args.id) != record:
            require(args.id not in records or args.replace, "existing binding requires --replace")
            records[args.id] = record
            changes[path] = encode(dict(schema_version=1, context_id=path.parent.name, bindings=records))

    for path in changes:
        parent = path.parent
        while not parent.exists():
            parent = parent.parent
        require(parent.is_dir() and os.access(parent, os.W_OK | os.X_OK)
                and (before[path] is None or os.access(path, os.W_OK)), "target not writable")
    return before, changes


def publish(ws, before, changes, out):
    """Two single-file publishes for enable. Never restore over a newer writer."""
    current = before.copy()
    mp = ws / tc.MANIFEST

    def unchanged(images):
        return all(snapshot(ws, p) == content for p, content in images.items())

    attempted = None
    new_context = None
    created = None
    expected = before | changes
    observed = None
    observed_context = None

    def proven():
        return observed == expected and (new_context is None or same_context(created, observed_context))

    def matches():
        # Retain each value before comparing it. An interrupted comparison can
        # be resolved from the same observations, never a second disk sample.
        nonlocal observed_context
        for path, data in expected.items():
            value = snapshot(ws, path, observed=observed)
            if value != data:
                return False
        if new_context is not None:
            observed_context = safe_stat(ws, new_context)
        return proven()

    def record_verified(verified=None):
        if verified is None:
            verified = proven()
        if verified:
            out.update(committed=True, changed=bool(changes))
        return verified

    def confirm():
        nonlocal observed
        observed = {}  # Only an ambiguous replacement may start this once.
        return record_verified(matches())

    try:
        for path, data in changes.items():
            if path.name == "bindings.json" and before[path] is None:
                new_context = path.parent
            require(unchanged(current), CONFLICT)
            if new_context is not None:
                # Remember the location before mkdir, but claim it only after exclusive success.
                new_context.mkdir(mode=0o700, parents=True)
                created = safe_stat(ws, new_context)
                require(created is not None and stat.S_ISDIR(created.st_mode), "binding context changed")
                require(snapshot(ws, path) is None, "binding appeared during creation")
            attempted = path
            osnorm.atomic_write_bytes(path, data)
            current[path] = data
        require(confirm(), CONFLICT)
    except (Exception, KeyboardInterrupt, SystemExit):
        if record_verified():
            raise
        try:
            if (observed is None and changes and attempted == next(reversed(changes))
                    and confirm()):
                out["warnings"].append("publish raised after replacement; postimage verified")
                return
            if (attempted is not None and mp in changes
                    and snapshot(ws, ws / BOOT) == before[ws / BOOT]
                    and snapshot(ws, mp) == changes[mp]):
                mp.unlink()
            require(unchanged(before), CONFLICT)
            if new_context is not None:
                undo_empty_context(ws, new_context, created)
        except (Exception, KeyboardInterrupt, SystemExit) as exc:
            if record_verified():
                raise
            if new_context is not None:
                raise binding_conflict(new_context.relative_to(ws).as_posix()) from exc
            # A conflict in an existing binding also needs local recovery guidance.
            for path in observed or ():
                if path.name == "bindings.json" and observed[path] != expected[path]:
                    raise binding_conflict(path.parent.relative_to(ws).as_posix()) from exc
            raise tc.DeclarationError("E_CONFLICT", CONFLICT) from exc
        raise


def execute(args):
    out = dict(action=args.action, changed=False, committed=False, errors=[], warnings=[],
               certification_summary=None)
    try:
        ws = args.workspace.expanduser().resolve()
        new_id = str(uuid.uuid4())
        plan = preflight(ws, args, new_id)
        # Same fixed lock as skill_registry_lock and template_sync, independent of TMPDIR.
        scope = hashlib.sha256(str(ws).encode("utf-8")).hexdigest()[:24]
        folder = Path.home() / ".local/state/workspace-template/registry-locks"
        key = "registry-" + scope
        require(ls._chain_is_safe(Path.home(), folder / (key + ".lock")), "unsafe lock path")
        if not args.apply:
            out["would_change"] = bool(plan[1])
            return 0, out
        with ls._locked(key, lock_dir=folder):
            before, changes = preflight(ws, args, new_id)
            if plan != (before, changes):
                for path, content in before.items():
                    if path.name == "bindings.json" and plan[0].get(path) != content:
                        raise binding_conflict(path.parent.relative_to(ws).as_posix())
                raise tc.DeclarationError("E_CONFLICT", CONFLICT)
            publish(ws, before, changes, out)
        import workspace_preflight as wp
        report = wp.check_initialized(ws, contract=2, summary_only=True)
        require(wp.valid_certification_summary(report), "invalid certification receipt")
        out["certification_summary"] = dict(state=report.state, exit_code=report.exit_code,
                                            missing=report.missing)
        out["warnings"].extend(report.warnings)
        out["errors"].extend(report.errors)
        if report.state != "initialized":
            out["warnings"].append("check only: scripts/workspace_preflight.py --check-initialized --contract=2 --json")
            return 4, out
        return 0, out
    except (Exception, KeyboardInterrupt, SystemExit) as exc:
        if out["committed"]:
            out["certification_summary"] = None
            out["errors"].append("write committed; do not repeat the write. Restore certification and run "
                                 "scripts/workspace_preflight.py --check-initialized --contract=2 --json")
            return 4, out
        out["errors"].append(str(exc) if isinstance(exc, tc.DeclarationError) else "write failed; inspect state")
        return 1, out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    actions = parser.add_subparsers(dest="action", required=True)
    enable = actions.add_parser("enable")
    enable.add_argument("--input", type=Path, required=True)
    bind = actions.add_parser("bind")
    bind.add_argument("--id", required=True)
    bind.add_argument("--target", required=True)
    bind.add_argument("--replace", action="store_true")
    for action in (enable, bind, actions.add_parser("activate")):
        action.add_argument("--apply", action="store_true")
        action.add_argument("--json", action="store_true")
    rc, out = execute(parser.parse_args(argv))
    osnorm.emit_stdout(json.dumps(out) + "\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
