#!/usr/bin/env python3
"""One data-driven response normalizer for every workspace-gate client (R6a Track 2).

Why this module exists
----------------------
`hook.py` used to carry one read-path branch per client.  That made every new
transport shape a core-code change and, worse, let each branch invent its own
body/status/container rules (see the v6 review: CC root fallback, dsh bare
``result``/``data``, a global ``serialized`` switch swallowing literal JSON
lines, decoded envelopes skipping block/status validation).

Track 2 keeps the *shape* knowledge in data (``clients/<id>.json``) and puts
the fixed order in one function:

1. select the first present ``response.body`` dotted path **before** unwrap;
2. build the container set: raw + every dict ancestor of the chosen path +
   the chosen value itself (when a dict) + ancestors of the declared success
   paths + every block dict visited while unwrapping;
3. for ``content_blocks``, check explicit types along the chosen path and
   unwrap only its selected value. Objects and arrays share the same type
   whitelist, checked before recursion;
4. negative status scan over all containers/blocks; positive status only from
   the declared ``response.success`` paths (no synthesized ``ok``/exit code);
5. serialized envelopes are decoded only when the profile declares them and
   the decoded object matches the declared schema, then the decoded value is
   re-entered through the *same* select/containers/unwrap/status flow, with
   the outer carrier objects included in the negative status scan;
6. anything undeclared is ``unresolved``/``unknown`` and never grants evidence.

The function has no ``client`` parameter and no client branch: the adapter
(`hook.py`) is the single source of the standard event's ``transport``; the
profile is an allow table.

This module is stdlib-only and writes no files.
"""
from __future__ import annotations

import json
import re
from pathlib import Path


TRANSPORTS = ("plain_text", "structured", "serialized_envelope", "unknown")
TEXT_BLOCK_TYPES = ("text", "input_text", "output_text")
SUCCESS_FIELDS = (
    "exit_code", "exitCode", "is_error", "isError",
    "interrupted", "truncated", "success", "error",
)
EXIT_CODE_FIELDS = ("exit_code", "exitCode")
MAX_BLOCK_DEPTH = 8

PROFILE_DIR = Path(__file__).resolve().parent / "clients"

_PATH_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")

_TOOL_KEYS = {"transport", "response"}
_RESPONSE_KEYS = {"body", "success", "unwrap", "serialized"}
_SERIALIZED_KEYS = {"envelope"}
_ENVELOPE_KEYS = {"any", "required"}

_MISSING = object()


class ProfileError(ValueError):
    """The profile itself is unusable; callers must fail closed."""


class Unresolved(ValueError):
    """A declared unwrapper refused the payload shape; no evidence may be derived."""


# --------------------------------------------------------------- profile loading

def _fail(where: str, message: str) -> ProfileError:
    return ProfileError(f"{where}: {message}")


def _path_list(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _fail(where, "必须是字符串数组")
    for item in value:
        if not _PATH_RE.fullmatch(item):
            raise _fail(where, f"非法点路径 {item!r}")
    if len(set(value)) != len(value):
        raise _fail(where, "不得重复声明点路径")
    return tuple(value)


def _check_keys(obj: object, allowed: set[str], where: str) -> dict:
    if not isinstance(obj, dict):
        raise _fail(where, "必须是对象")
    extra = sorted(set(obj) - allowed)
    if extra:
        raise _fail(where, f"未知字段 {extra}")
    return obj


def validate_profile(profile: object) -> dict:
    """Validate one profile as pure data (no Python/regex/shell execution)."""
    profile = _check_keys(profile, {"schema", "id", "description", "tools"}, "profile")
    if type(profile.get("schema")) is not int or profile["schema"] != 1:
        raise _fail("profile.schema", "必须是 1")
    pid = profile.get("id")
    if not isinstance(pid, str) or not _ID_RE.fullmatch(pid):
        raise _fail("profile.id", "必须是稳定的小写 id")
    description = profile.get("description")
    if not isinstance(description, str) or not description.strip():
        raise _fail("profile.description", "不得为空")
    tools = profile.get("tools")
    if not isinstance(tools, dict) or not tools:
        raise _fail("profile.tools", "必须是非空对象")
    for tool, rule in tools.items():
        where = f"tools.{tool}"
        if not isinstance(tool, str) or not tool:
            raise _fail("profile.tools", "工具名必须是非空字符串")
        rule = _check_keys(rule, _TOOL_KEYS, where)
        transports = rule.get("transport")
        if (not isinstance(transports, list) or not transports
                or not all(isinstance(item, str) and item in TRANSPORTS
                           for item in transports)):
            raise _fail(where + ".transport", "必须是 TRANSPORTS 的非空子集")
        if len(set(transports)) != len(transports):
            raise _fail(where + ".transport", "不得重复声明 transport")
        response = _check_keys(rule.get("response"), _RESPONSE_KEYS, where + ".response")
        _path_list(response.get("body", []), where + ".response.body")
        _path_list(response.get("success", []), where + ".response.success")
        unwrap = response.get("unwrap")
        if unwrap not in (None, "content_blocks"):
            raise _fail(where + ".response.unwrap", "只支持 content_blocks")
        if ("serialized_envelope" in transports) != ("serialized" in response):
            raise _fail(where + ".response.serialized",
                        "声明 serialized_envelope transport 与包络规则须同时存在")
        if "serialized" in response:
            serialized = _check_keys(response["serialized"], _SERIALIZED_KEYS,
                                     where + ".response.serialized")
            envelope = _check_keys(serialized.get("envelope"), _ENVELOPE_KEYS,
                                   where + ".response.serialized.envelope")
            any_fields = _path_list(envelope.get("any", []),
                                    where + ".response.serialized.envelope.any")
            required = _path_list(envelope.get("required", []),
                                  where + ".response.serialized.envelope.required")
            if not any_fields and not required:
                raise _fail(where + ".response.serialized.envelope",
                            "any/required 至少声明一个字段")
    return profile


def load_profile(pid: str, directory: str | Path | None = None) -> dict:
    """Load and validate one profile by client id (fail-closed on any error)."""
    if not isinstance(pid, str) or not _ID_RE.fullmatch(pid):
        raise ProfileError(f"profile id {pid!r} 非法")
    base = Path(directory) if directory is not None else PROFILE_DIR
    path = base / (pid + ".json")
    try:
        data = json.loads(path.read_bytes().decode("utf-8"),
                          object_pairs_hook=_unique_members, parse_constant=_invalid_constant)
    except OSError as exc:
        raise ProfileError(f"{path}: 无法读取（{type(exc).__name__}）") from exc
    except (ValueError, RecursionError) as exc:
        raise ProfileError(f"{path}: 不是合法 JSON（{exc}）") from exc
    profile = validate_profile(data)
    if profile["id"] != pid:
        raise ProfileError(f"{path}: id {profile['id']!r} 与文件名不一致")
    return profile


def load_all(directory: str | Path | None = None) -> dict[str, dict]:
    """Load every ``clients/*.json`` (sorted by id)."""
    base = Path(directory) if directory is not None else PROFILE_DIR
    try:
        paths = sorted(base.glob("*.json"))
    except OSError as exc:
        raise ProfileError(f"{base}: 无法列目录（{type(exc).__name__}）") from exc
    profiles: dict[str, dict] = {}
    for path in paths:
        profile = load_profile(path.stem, base)
        profiles[profile["id"]] = profile
    return profiles


# ------------------------------------------------------------------ normalizer

def _result(*, transport: str = "unknown", body: str | None = None,
            chosen_path: str | None = None, containers: list | None = None,
            ok: bool | None = None, failed: bool = False,
            truncated: bool = False, exit_code: int | None = None,
            unresolved: str | None = None, raw: object = None,
            unwrapped: object = None) -> dict:
    return {
        "transport": transport,
        "body": body,
        "chosen_path": chosen_path,
        "containers": containers or [],
        "ok": ok,
        "failed": failed,
        "truncated": truncated,
        "exit_code": exit_code,
        "unresolved": unresolved,
        "raw": raw,
        "unwrapped": unwrapped,
    }


def _get_path(obj: object, dotted: str):
    cur = obj
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _ancestors(obj: object, dotted: str) -> list[dict]:
    out: list[dict] = []
    cur = obj
    for part in dotted.split(".")[:-1]:
        if not isinstance(cur, dict) or part not in cur:
            return out
        cur = cur[part]
        if isinstance(cur, dict):
            out.append(cur)
    return out


def _add_unique(items: list, seen: set[int], value: object) -> None:
    if isinstance(value, dict) and id(value) not in seen:
        seen.add(id(value))
        items.append(value)


def _scan_negative(obj: dict) -> bool:
    """One negative status scan; mirrors the pre-Track-2 ``_failed_response``."""
    for key in SUCCESS_FIELDS:
        if key not in obj:
            continue
        value = obj[key]
        if key in ("is_error", "isError", "interrupted", "truncated"):
            if value is not False:
                return True
        elif key == "success":
            if value is not True:
                return True
        elif key == "error":
            if value not in (None, "", False):
                return True
        elif type(value) is not int or value != 0:
            return True
    return False


def _positive(paths: tuple[str, ...], root: dict) -> bool | None:
    """Positive status only from declared success paths; ``None`` when unhit."""
    for dotted in paths:
        value = _get_path(root, dotted)
        if value is _MISSING:
            continue
        if value is True:
            return True
        if (type(value) is int and value == 0
                and dotted.rsplit(".", 1)[-1] in EXIT_CODE_FIELDS):
            return True
        return False
    return None


def _check_text_block_type(block_type: object) -> None:
    if block_type is None:
        raise Unresolved("content_blocks: 显式 type=null 拒绝")
    if block_type not in TEXT_BLOCK_TYPES:
        raise Unresolved(f"content_blocks: 非文本块（type={block_type!r}）")


def _text(value: object, depth: int, seen: set[int], blocks: list[dict]) -> str:
    """Fixed ``content_blocks`` reducer: explicit type first, then recursion."""
    if depth > MAX_BLOCK_DEPTH:
        raise Unresolved("content_blocks: 嵌套过深")
    if isinstance(value, str):
        if value == "":
            raise Unresolved("content_blocks: 空文本块")
        return value
    if isinstance(value, dict):
        if id(value) in seen:
            raise Unresolved("content_blocks: 循环引用")
        seen.add(id(value))
        blocks.append(value)
        if "type" in value:
            _check_text_block_type(value["type"])
            text = value.get("text")
            if isinstance(text, str):
                if text == "":
                    raise Unresolved("content_blocks: 空文本块")
                return text
            if "content" in value:
                return _text(value["content"], depth + 1, seen, blocks)
            raise Unresolved("content_blocks: 文本块缺 text")
        # Typeless object: content first, then text (declared preference).
        if "content" in value:
            return _text(value["content"], depth + 1, seen, blocks)
        if "text" in value:
            text = value["text"]
            if isinstance(text, str):
                if text == "":
                    raise Unresolved("content_blocks: 空文本块")
                return text
            raise Unresolved("content_blocks: 无类型 text 不是字符串")
        raise Unresolved("content_blocks: 无类型对象既无 content 也无 text")
    if isinstance(value, list):
        if id(value) in seen:
            raise Unresolved("content_blocks: 循环引用")
        seen.add(id(value))
        if not value:
            raise Unresolved("content_blocks: 空块数组")
        parts = [_text(item, depth + 1, seen, blocks) for item in value]
        return "".join(parts)
    raise Unresolved(f"content_blocks: 不支持的块类型 {type(value).__name__}")


def _normalize_structured(rules: dict, raw: dict, transport: str, *,
                          outer_containers: tuple[dict, ...] = ()) -> dict:
    response = rules["response"]
    body_paths = tuple(response.get("body") or ())
    success_paths = tuple(response.get("success") or ())
    unwrap = response.get("unwrap")

    # 1. select the first *present* path, before any unwrap.
    chosen_path = None
    chosen = _MISSING
    for dotted in body_paths:
        value = _get_path(raw, dotted)
        if value is not _MISSING:
            chosen_path = dotted
            chosen = value
            break
    if chosen_path is None:
        return _result(transport=transport, raw=raw,
                       unresolved="response.body 未命中任何声明候选")

    # 2. containers: raw + carrier objects + body and success containers.
    body_ancestors = _ancestors(raw, chosen_path)
    containers: list[dict] = []
    seen: set[int] = set()
    _add_unique(containers, seen, raw)
    for carrier in outer_containers:
        _add_unique(containers, seen, carrier)
    for ancestor in body_ancestors:
        _add_unique(containers, seen, ancestor)
    _add_unique(containers, seen, chosen)
    for dotted in success_paths:
        for ancestor in _ancestors(raw, dotted):
            _add_unique(containers, seen, ancestor)

    # 3. Check the selected path before reducing its value. Other containers
    # still participate in status checks without affecting body selection.
    blocks: list[dict] = []
    if unwrap == "content_blocks":
        try:
            for ancestor in (raw, *body_ancestors):
                if "type" not in ancestor:
                    continue
                block_type = ancestor["type"]
                # 三次缝合（自 fixer-1 移植消息口径）：祖先级拒绝与选中块级拒绝
                # 分开表述，便于诊断「选中路径跨过显式非文本祖先」。
                if block_type is None:
                    raise Unresolved("content_blocks: 选中路径经过显式 type=null 的祖先块")
                if block_type not in TEXT_BLOCK_TYPES:
                    raise Unresolved(
                        f"content_blocks: 选中路径经过非文本祖先块（type={block_type!r}）")
            body = _text(chosen, 0, set(), blocks)
        except Unresolved as exc:
            return _result(transport=transport, chosen_path=chosen_path,
                           containers=containers, raw=raw,
                           unresolved=str(exc))
    else:
        if not isinstance(chosen, str) or chosen == "":
            return _result(transport=transport, chosen_path=chosen_path,
                           containers=containers, raw=raw,
                           unresolved="未声明解包器且正文不是非空字符串")
        body = chosen
    for block in blocks:
        _add_unique(containers, seen, block)

    # 4. negative over every container/block; positive only from declarations.
    failed = any(_scan_negative(container) for container in containers)
    truncated = any("truncated" in container and container["truncated"] is not False
                    for container in containers)
    positive = _positive(success_paths, raw)
    if positive is False:
        failed = True          # declared positive path present but not successful
    ok = False if failed else positive
    exit_code = None
    for container in containers:
        for key in EXIT_CODE_FIELDS:
            value = container.get(key)
            if type(value) is int:
                exit_code = value
                break
        if exit_code is not None:
            break

    if failed:
        return _result(transport=transport, chosen_path=chosen_path,
                       containers=containers, ok=False, failed=True,
                       truncated=truncated, exit_code=exit_code, raw=raw,
                       unwrapped=body, unresolved="response 声明了失败状态")
    if truncated:
        return _result(transport=transport, chosen_path=chosen_path,
                       containers=containers, ok=ok, truncated=True,
                       exit_code=exit_code, raw=raw, unwrapped=body,
                       unresolved="response 声明了截断")
    return _result(transport=transport, body=body, chosen_path=chosen_path,
                   containers=containers, ok=ok, exit_code=exit_code, raw=raw,
                   unwrapped=body)


def _serialized_texts(raw: object, containers: list[dict], depth: int = 0) -> list[str]:
    """Extract texts and collect every traversed carrier object for status checks."""
    if depth > MAX_BLOCK_DEPTH:
        raise Unresolved("serialized_envelope: 嵌套过深")
    if isinstance(raw, str):
        return [raw] if raw else []
    if isinstance(raw, list):
        out: list[str] = []
        for item in raw:
            out.extend(_serialized_texts(item, containers, depth + 1))
        return out
    if isinstance(raw, dict):
        containers.append(raw)
        if "type" in raw:
            block_type = raw["type"]
            if block_type is None or block_type not in TEXT_BLOCK_TYPES:
                raise Unresolved("serialized_envelope: 载体含非文本块")
            text = raw.get("text")
            if isinstance(text, str) and text:
                return [text]
            raise Unresolved("serialized_envelope: 文本载体块为空")
        if "content" in raw:
            return _serialized_texts(raw["content"], containers, depth + 1)
        if "text" in raw:
            return _serialized_texts(raw["text"], containers, depth + 1)
        raise Unresolved("serialized_envelope: 载体不是文本块")
    raise Unresolved("serialized_envelope: 载体既不是整串也不是文本块")


def _matches_envelope(value: object, envelope: dict) -> bool:
    """Both required and any use the same exact dot lookup as response.body."""
    if not isinstance(value, dict):
        return False
    required = envelope.get("required") or ()
    any_fields = envelope.get("any") or ()
    if any(_get_path(value, path) is _MISSING for path in required):
        return False
    if any_fields and not any(_get_path(value, path) is not _MISSING for path in any_fields):
        return False
    return True


def _unique_members(pairs: list[tuple[str, object]]) -> dict:
    """Reject duplicate members in every decoded JSON object."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON member {key!r}")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    """Reject nonstandard JSON constants."""
    raise ValueError(f"invalid JSON constant: {value}")


def _normalize_serialized(rules: dict, raw: object) -> dict:
    declaration = rules["response"].get("serialized")
    if not isinstance(declaration, dict):
        return _result(transport="serialized_envelope", raw=raw,
                       unresolved="profile 未声明序列化包络")
    if isinstance(raw, dict):
        return _result(transport="serialized_envelope", raw=raw,
                       unresolved="serialized 载体不得是已结构化字典")
    containers: list[dict] = []
    try:
        texts = _serialized_texts(raw, containers)
    except Unresolved as exc:
        return _result(transport="serialized_envelope", raw=raw, containers=containers,
                       unresolved=str(exc))
    envelope = declaration["envelope"]
    matches: list[dict] = []
    for text in texts:
        # Track 2 缝合：序列化包络用严格 JSON 解码（重复成员、NaN/Infinity
        # 常量一律拒绝），与固定解包器的 fail-closed 方向一致。
        try:
            parsed = json.loads(text, object_pairs_hook=_unique_members,
                                parse_constant=_invalid_constant)
        except (ValueError, UnicodeDecodeError, RecursionError):
            continue
        if _matches_envelope(parsed, envelope):
            matches.append(parsed)
    if not matches:
        return _result(transport="serialized_envelope", raw=raw, containers=containers,
                       unresolved="serialized 解析结果不匹配包络 schema")
    if len(matches) > 1:
        return _result(transport="serialized_envelope", raw=raw, containers=containers,
                       unresolved="serialized 匹配到多个包络（歧义）")
    # 5. decoded value re-enters the SAME select/containers/unwrap/status flow.
    result = _normalize_structured(rules, matches[0], "serialized_envelope",
                                   outer_containers=tuple(containers))
    result["raw"] = raw
    return result


def normalize_response(profile: dict, data: dict) -> dict:
    """Normalize one standard read event through ``profile`` (no client branch).

    ``data`` is the adapter-built standard event::

        {"transport": ..., "tool": ..., "tool_input": {...}, "response": ...}

    The profile is only the allow table; undeclared/conflicting input yields
    ``unknown``/``unresolved`` and never evidence.
    """
    if not isinstance(data, dict):
        return _result(transport="unknown", unresolved="standard event 不是对象")
    transport = data.get("transport")
    tool = data.get("tool")
    response = data.get("response")
    tools = profile.get("tools") if isinstance(profile, dict) else None
    rules = tools.get(tool) if isinstance(tools, dict) and isinstance(tool, str) else None
    if not isinstance(rules, dict):
        return _result(transport="unknown", raw=response,
                       unresolved="工具未在 profile 中声明")
    allowed = rules.get("transport") or ()
    if transport not in allowed:
        return _result(transport="unknown", raw=response,
                       unresolved=f"transport {transport!r} 不在 profile 允许表")
    if transport == "unknown":
        return _result(transport="unknown", raw=response,
                       unresolved="transport=unknown")
    if transport == "plain_text":
        if not isinstance(response, str):
            return _result(transport="unknown", raw=response,
                           unresolved="plain_text 载体不是字符串")
        if response == "":
            return _result(transport="plain_text", raw=response,
                           unresolved="plain_text 正文为空")
        return _result(transport="plain_text", body=response, raw=response,
                       unwrapped=response)
    if transport == "structured":
        if not isinstance(response, dict):
            return _result(transport="unknown", raw=response,
                           unresolved="structured 载体不是字典")
        return _normalize_structured(rules, response, "structured")
    if transport == "serialized_envelope":
        return _normalize_serialized(rules, response)
    return _result(transport="unknown", raw=response,
                   unresolved=f"未知 transport {transport!r}")
