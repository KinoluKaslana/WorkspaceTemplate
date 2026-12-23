"""Pure invariants for initialization receipts. No probes, I/O or authorization."""

CONTRACT_API = "certification/1"
EXIT_CODES = {"initialized": 0, "uninitialized": 3, "error": 1}
# Registered targets before Preflight projects the runtime namespace for v2.
ACTION_TARGETS = {
    "activate_workspace": "workspace_status",
    "configure_python": "python_runtime",
    "rebuild_venv": "python_runtime.venv",
    "runtime_migration_pending": "python_runtime.local_binding",
    "decide_git_repo": "git.decision",
    "decide_readme": "readme.decision",
    "verify_required_tool": "toolchain",
    "resolve_required_tool": "toolchain",
}


def state_for(errors, incomplete):
    return "error" if errors else ("uninitialized" if incomplete else "initialized")


def _text(value):
    return type(value) is str and bool(value.strip())


def strings(values):
    return type(values) is list and all(map(_text, values))


def valid_outcome(state, code, missing, errors):
    """Shared by wire receipts and typed summaries. Errors can coexist with gaps."""
    return (strings(missing) and len(set(missing)) == len(missing)
            and type(state) is str and state == state_for(errors, missing)
            and type(code) is int and code == EXIT_CODES[state])


def _matches_target(action_id, target, version):
    field = ACTION_TARGETS[action_id]
    if field == "toolchain":
        prefix = "python_runtime." if version == 1 else "toolchain."
        return target.startswith(prefix) and _text(target[len(prefix):])
    if field.startswith("python_runtime"):
        projected = field.replace("python_runtime", "toolchain", 1)
        if version is None:  # Older full Sync reports had no schema tag.
            return target in (field, projected)
        if version == 2:
            field = projected
    return target == field


def _valid_tool_actions(checks, gaps, actions):
    """Only the v2 tool report supplies both classifications. Never infer them from rows."""
    tools = checks.get("toolchain") if isinstance(checks, dict) else None
    if not isinstance(tools, dict) or not {"missing", "unknown"} <= tools.keys():
        return True

    remaining = {key for key in gaps if key.startswith("toolchain.")}
    for field, expected in (("missing", "resolve_required_tool"), ("unknown", "verify_required_tool")):
        if not strings(tools[field]):
            return False
        for key in tools[field]:
            # A literal ID may itself start with "toolchain.".
            target = "toolchain." + key
            if (any(c.isspace() for c in key)
                    or target not in remaining or actions.get(target) != expected):
                return False
            remaining.remove(target)  # Reject duplicates within or across classes.
    return not remaining


def valid_check(cert, rc, *, sync=False, allow_compact=False):
    """Validate --check-initialized. --require uses a different shell exit code."""
    if (type(rc) is not int or not isinstance(cert, dict) or "error" in cert
            or not isinstance(cert.get("next_actions"), list)):
        return False
    actions = cert["next_actions"]
    version = cert.get("schema_version")
    compact = (sync and allow_compact and rc == 0 and cert.get("state") == "initialized"
               and cert.keys() <= {"state", "grandfathered", "next_actions"})
    missing = cert.get("missing")
    if compact:
        if not strings(cert.get("grandfathered", [])) or len(actions) > 1:
            return False
    else:
        if "schema_version" in cert or not sync:
            if type(version) is not int or version not in ((1, 2) if sync else (2,)):
                return False
        errors = cert.get("errors")
        if (not isinstance(errors, list)
                or not all(isinstance(e, dict) and _text(e.get("code")) for e in errors)
                or not valid_outcome(cert.get("state"), cert.get("exit_code"), missing, errors)
                or rc != cert["exit_code"] or cert.get("initialized") is not (rc == 0)
                or (errors and actions)):
            return False

    gaps = set(missing) if not compact else set()
    by_target = {}
    for action in actions:
        if (not isinstance(action, dict) or not _text(action.get("id"))
                or action["id"] not in ACTION_TARGETS
                or not all(isinstance(action.get(k, ""), str)
                           for k in ("for", "command", "reason", "summary", "skill"))
                or (version == 2 and not _text(action.get("reason")))
                or type(action.get("status_only", False)) is not bool
                or type(action.get("ask_user", False)) is not bool):
            return False
        ident, target = action["id"], action.get("for")
        if ident == "runtime_migration_pending":
            if (action.get("status_only") is not True or action.get("command") != ""
                    or action.get("ask_user")):
                return False
        elif action.get("status_only"):
            # P1 can request a binding without an executable command.
            if ident != "resolve_required_tool" or action.get("command") != "" or action.get("skill"):
                return False
        if compact:
            # R5 can carry a single status hint without a missing list.
            if (ident != "runtime_migration_pending"
                    or (target is not None and not _matches_target(ident, target, None))):
                return False
        elif (target not in gaps or target in by_target
              or not _matches_target(ident, target, version)):
            return False
        by_target[target] = None if action.get("status_only") else ident
    if version == 2 and rc == 3:
        return _valid_tool_actions(cert.get("checks"), gaps, by_target)
    return True
