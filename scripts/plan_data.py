"""Strict workspace plan data and deterministic Markdown projections."""

import hashlib
import json
import re
from datetime import date
from pathlib import Path

import dev_version

SEQUENCE = ".workspace/SEQUENCE.json"
LEDGER = ".workspace/release_dev.json"
CHANGELOG = "CHANGELOG_DEV.md"
ITERATIONS = ".workspace/iterations"
SCHEMA = Path(__file__).resolve().parent.parent / ".workspace/plan.schema.json"
CUTOFF = "47e6791f2c7d1e0bac6f33c02b15af9d9c9505fb"
LEGACY_LEDGER_SHA = "babb954ca9b002f545232d8f87c2bc152c09f5178331d007a08bc70459ad8473"
SEATS = ["SOL", "GPT-SOL-6", "PRO"]
WORK_ID = re.compile(r"\b[PECD][0-9]{1,3}\b")

CRITERIA = (
    ("轮序", "全计划"), ("版本两制", "带版本轮次"), ("落地与账本双向对账", "落地轮次"),
    ("前置依赖", "全计划"), ("WORKLIST 引用", "显式引用"), ("历史数量下界", "落地轮次"),
    ("全父首次入账", "dev 账本"), ("全父账本前缀、轮序与版本唯一", "dev 账本"),
    ("三席确认", "落地轮次"), ("分支归属", "模板仓"), ("远端祖先锚", "当前分支"),
    ("整轮迭代冻结", "迭代日志"), ("全历史落地整值冻结", "落地轮次"),
)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复 JSON 键 {key!r}")
        result[key] = value
    return result


def _numeric_error(value):
    raise ValueError(f"非法 JSON 数值 {value!r}")


def parse(raw):
    text = raw.decode("utf-8", "strict")
    data = json.loads(text, object_pairs_hook=_object, parse_constant=_numeric_error,
                      parse_float=_numeric_error)
    encode_json(data)  # Reject escaped lone surrogates as well as invalid input UTF-8.
    return data


def encode_json(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            + "\n").encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def normalize(text):
    return text.replace("\r\n", "\n")


def work_key(token):
    return token[0], int(token[1:])


def _validate(value, schema, definitions, path):
    # Implements the keywords used by the bundled, fixed workspace schema.
    if "$ref" in schema:
        _validate(value, definitions[schema["$ref"].rsplit("/", 1)[-1]], definitions, path)
        return
    for keyword, exclusive in (("oneOf", True), ("anyOf", False)):
        if keyword in schema:
            matches, errors = 0, []
            for option in schema[keyword]:
                try:
                    _validate(value, option, definitions, path)
                    matches += 1
                except ValueError as exc:
                    errors.append(str(exc))
            if not matches or exclusive and matches != 1:
                raise ValueError(f"{path}: " + " / ".join(errors or ["ambiguous schema"]))
    types = {"object": dict, "array": list, "string": str, "integer": int, "null": type(None)}
    if "type" in schema and type(value) is not types[schema["type"]]:
        raise ValueError(f"{path}: expected {schema['type']}")
    if "const" in schema and (type(value) is not type(schema["const"]) or value != schema["const"]):
        raise ValueError(f"{path}: expected {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path}: unexpected {value!r}")
    if type(value) is dict:
        props = schema.get("properties", {})
        unknown = value.keys() - props.keys()
        if schema.get("additionalProperties") is False and unknown:
            raise ValueError(f"{path}: unknown fields {sorted(unknown)}")
        required = set(schema.get("required", []))
        for key, dependents in schema.get("dependentRequired", {}).items():
            if key in value:
                required.update(dependents)
        if required - value.keys():
            raise ValueError(f"{path}: missing fields {sorted(required - value.keys())}")
        for key in props.keys() & value.keys():
            _validate(value[key], props[key], definitions, f"{path}.{key}")
    if type(value) is list:
        if (len(value) < schema.get("minItems", 0)
                or len(value) > schema.get("maxItems", len(value))):
            raise ValueError(f"{path}: invalid length")
        if schema.get("uniqueItems") and len({encode_json(item) for item in value}) != len(value):
            raise ValueError(f"{path}: duplicate values")
        if "items" in schema:
            for index, item in enumerate(value):
                _validate(item, schema["items"], definitions, f"{path}[{index}]")
    if type(value) is int and value < schema.get("minimum", value):
        raise ValueError(f"{path}: below minimum")
    if type(value) is str:
        if len(value) < schema.get("minLength", 0):
            raise ValueError(f"{path}: empty text")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise ValueError(f"{path}: invalid format {value!r}")
        if schema.get("format") == "date":
            date.fromisoformat(value)
    for clause in schema.get("allOf", []):
        try:
            _validate(value, clause["if"], definitions, path)
        except ValueError:
            continue
        _validate(value, clause["then"], definitions, path)


def schema_definitions():
    return json.loads(SCHEMA.read_bytes())["$defs"]

def _text_lf(value, path):
    if isinstance(value, str) and "\r" in value:
        raise ValueError(f"{path}: 文本字段必须使用 LF")
    if isinstance(value, dict):
        for key, item in value.items():
            _text_lf(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _text_lf(item, f"{path}[{index}]")


def validate(data, kind, *, definitions=None, protected_prefix=True):
    defs = schema_definitions() if definitions is None else definitions
    _validate(data, defs[kind], defs, kind)
    if kind == "iteration" and data["round"] >= dev_version.FIRST_PER_RELEASE_ROUND:
        _text_lf(data, f"R{data['round']}")
    if kind == "ledger":
        for entry in data:
            if entry["round"] >= dev_version.FIRST_PER_RELEASE_ROUND:
                _text_lf(entry, f"R{entry['round']}")
        dev_version.validate_versions(data)
        old = [entry for entry in data if entry["round"] < dev_version.FIRST_PER_RELEASE_ROUND]
        if protected_prefix and digest(encode_json(old)) != LEGACY_LEDGER_SHA:
            raise ValueError("受保护旧账本八条前缀不同")
        if [item["date"] for item in data] != sorted(item["date"] for item in data):
            raise ValueError("ledger dates must be chronological")
    elif kind == "sequence":
        for row in data["rounds"]:
            if row["round"] >= dev_version.FIRST_PER_RELEASE_ROUND:
                _text_lf(row, f"R{row['round']}")
            if len({row[key] is None for key in ("version", "dev_seq", "policy_version")}) != 1:
                raise ValueError(f"R{row['round']}: incomplete version assignment")
            if row["worklist_refs"] != sorted(row["worklist_refs"], key=work_key):
                raise ValueError(f"R{row['round']}: worklist_refs order")
            if len({work_key(ref) for ref in row["worklist_refs"]}) != len(row["worklist_refs"]):
                raise ValueError(f"R{row['round']}: conflicting worklist ID spellings")
            if row["depends_on"] != sorted(row["depends_on"]):
                raise ValueError(f"R{row['round']}: depends_on order")
            if (row["review"] or {}).get("kind") in ("historical-s9-seats", "seats"):
                if row["review"]["verified_by"] != SEATS:
                    raise ValueError(f"R{row['round']}: review seat order")
    elif kind == "iteration":
        attempts = data["attempts"]
        if [it["it"] for it in attempts] != list(range(1, len(attempts) + 1)):
            raise ValueError(f"R{data['round']}: it must be consecutive from 1")
        if [it["date"] for it in attempts] != sorted(it["date"] for it in attempts):
            raise ValueError(f"R{data['round']}: iteration dates must be chronological")
    elif kind == "worklist":
        _text_lf(data, "worklist")
        items = data["items"]
        keys = [work_key(item["id"]) for item in items]
        if keys != sorted(set(keys)):
            raise ValueError("WORKLIST IDs must be ordered and unique")
        by_id = {item["id"]: item for item in items}
        visited, active = set(), set()

        def visit(token):
            if token in active or token not in by_id:
                raise ValueError(f"WORKLIST cyclic or dangling dependency {token}")
            if token not in visited:
                active.add(token)
                deps = by_id[token]["depends_on"]
                if [work_key(dep) for dep in deps] != sorted({work_key(dep) for dep in deps}):
                    raise ValueError(f"WORKLIST {token}: dependency order or collision")
                for dep in deps:
                    visit(dep)
                active.remove(token)
                visited.add(token)

        for token in by_id:
            visit(token)
    return data


def load(path, kind):
    try:
        return validate(parse(path.read_bytes()), kind)
    except (ValueError, OSError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def iteration_view(number):
    return f"{ITERATIONS}/views/R{number}.md"


def _value(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _cell(value):
    return normalize(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>")


def _fields(row, markdown=()):
    parts = []
    for key, value in row.items():
        if key in markdown and value:
            parts.append(f"**{key}**\n\n{normalize(value)}")
        else:
            literal = _value(value)
            ticks = "`" * (max((len(run) for run in re.findall(r"`+", literal)), default=0) + 1)
            parts.append(f"- **{key}** {ticks}{literal}{ticks}")
    return "\n\n".join(parts)


def render_sequence(data):
    validate(data, "sequence")
    lines = ["# SEQUENCE — 交付顺序与版本号", "", "生成视图，权威源为 `.workspace/SEQUENCE.json`。迁移前原件位于截点 Git blob。",
             "", f"schema_version: {data['schema_version']}", "", "## 0. 文件归属", "",
             "**边界**：`CHANGELOG_DEV.md` 与 `.workspace/release_dev.json` 不在 `TEMPLATE_FILES` 清单内，两份文件只存在于 dev 分支。",
             "", "`SEQUENCE.md`、`.workspace/SEQUENCE.json` 与 `.workspace/iterations/` 不在 `TEMPLATE_FILES`。",
             "", "## 1. 已落地（landed）", ""]
    rows = data["rounds"]
    lines += [f"rounds: {len(rows)}" if rows else "rounds: `[]`", ""]
    keys = list(schema_definitions()["round"]["required"])
    lines += ["| " + " | ".join(keys) + " |", "|" + "---|" * len(keys)]
    for row in rows:
        if row["status"] != "planned":
            fields = [_cell(row[key] if type(row[key]) is str and row[key] else _value(row[key]))
                      for key in keys]
            lines.append("| " + " | ".join(fields) + " |")
    lines += ["", "## 2. 计划（planned）"]
    for row in rows:
        if row["status"] == "planned":
            title = " · 计划侧结构化迁移" if row["round"] == 54 else ""
            lines += ["", f"### R{row['round']} · `{row['version'] or '未设置'}`{title}", "",
                      _fields({key: row[key] for key in keys}, ("scope", "criteria", "risk", "note"))]
    lines += ["", "## 4. 机械校验判据", "", "| 判据 | 摘要 | 适用域 |", "|---|---|---|"]
    lines += [f"| S{index} | {name} | {domain} |"
              for index, (name, domain) in enumerate(CRITERIA, 1)]
    lines += ["", "### 4.1 历史锚", "",
              "本地 Git 全父历史校验落地与入账。S13 对整个 landed 对象作整值冻结。",
              "S3 和 S6 核验计划与账本成对删除，S4 核验依赖倒置，S1 报告计划文件缺失。",
              "完整重写本地可达历史会改变 Git 锚。远端锚可用时校验祖先关系。",
              "守门钩子的信任边界见 `AGENT_RULES.md §12 R100`。",
              "从截点 Git 对象独立重建迁移凭证。S9 读取计划内评审记录。"]
    return ("\n".join(lines) + "\n").encode("utf-8")


def render_ledger(data):
    validate(data, "ledger")
    lines = ["# CHANGELOG_DEV — dev 迭代记录", "",
             "由 `.workspace/release_dev.json` 生成。"]
    keys = sorted(set(schema_definitions()["legacyLedgerEntry"]["properties"]) |
                  set(schema_definitions()["newLedgerEntry"]["properties"]))
    for entry in reversed(data):
        lines += ["", f"## {entry['version']}（{entry['date']}，R{entry['round']}）", "",
                  normalize(entry["summary"])]
    lines += ["", "## 账本字段", ""]
    for entry in reversed(data):
        lines += [f"### R{entry['round']}", "", "- **summary** 同上对应版本正文", "",
                  _fields({key: entry.get(key) for key in keys if key != "summary"}), ""]
    lines.pop()
    return ("\n".join(lines) + "\n").encode("utf-8")


def render_iteration(data):
    validate(data, "iteration")
    lines = [f"# R{data['round']} 迭代日志", "",
             _fields({key: data[key] for key in ("schema_version", "round", "context")}, ("context",))]
    lines += ["", f"attempts: {len(data['attempts'])}" if data["attempts"] else "attempts: `[]`"]
    keys = schema_definitions()["attempt"]["required"]
    for attempt in data["attempts"]:
        lines += ["", f"## it{attempt['it']} · {attempt['date']}", "",
                  _fields({key: attempt[key] for key in keys},
                          ("title", "trigger", "changes", "falsification", "conclusion",
                           "remaining", "context"))]
    lines += ["", "<!-- end iteration -->"]
    return ("\n".join(lines) + "\n").encode("utf-8")


def render_worklist(data):
    validate(data, "worklist")
    lines = ["# WORKLIST", "", _fields({key: data[key] for key in ("schema_version", "context")},
                                       ("context",))]
    lines += ["", f"items: {len(data['items'])}" if data["items"] else "items: `[]`"]
    keys = schema_definitions()["workItem"]["required"]
    for item in data["items"]:
        lines += ["", f'<a id="{item["id"]}"></a>', "", f"## {item['id']} · {item['title']}", "",
                  _fields({key: item[key] for key in keys}, ("body", "note"))]
    return ("\n".join(lines) + "\n").encode("utf-8")
