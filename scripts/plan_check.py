"""Structured implementation of the S1–S13 checks."""

import re
from pathlib import Path

import dev_version
import osnorm
import plan_data as data
import sequence_check as sc
from plan_history import History, PROOF_SHA, policy
from plan_migrate import PROOF, SEQUENCE_MD, WORKLIST_SHA, convert_worklist, git


def _check(status, detail, findings=None):
    return status, detail, findings or []


def _finding(message, path, rnd=None, epoch=None):
    if isinstance(rnd, tuple):
        label = data.format_round(rnd[1], rnd[0])
    elif rnd is not None:
        label = data.format_round(rnd, epoch)
    else:
        label = None
    return {"message": str(message), "file": path, "line": None,
            "round": label}


def views(root, seq, ledger, logs, worklist=None):
    result = {
        root / SEQUENCE_MD: data.render_sequence(seq),
        root / data.CHANGELOG: data.render_ledger(ledger),
    }
    for key, log in logs.items():
        ep, number = key if isinstance(key, tuple) else (data.round_epoch(log), key)
        result[root / data.iteration_view(number, ep)] = data.render_iteration(log)
    if worklist is not None and worklist.suffix == ".json":
        result[worklist.with_suffix(".md")] = data.render_worklist(data.load(worklist, "worklist"))
    return result


def _worklist(root, explicit, rows):
    candidates = [root / explicit] if explicit is not None else [
        root / rel / "WORKLIST.json" for rel in (".", "..", "../..")]
    path = None
    for option in candidates:
        try:
            option.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            return None, _check(sc.FAIL, f"WORKLIST 不可读: {exc}")
        path = option
        break
    if path is None:
        if explicit is None:
            return None, _check(sc.SKIP, "默认 WORKLIST.json 候选全缺")
        return None, _check(sc.FAIL, f"显式 WORKLIST 不存在: {candidates[0]}")
    try:
        if path.suffix == ".md" and explicit is not None:
            raw = path.read_bytes()
            if data.digest(raw) == WORKLIST_SHA:
                value, _ = convert_worklist(raw)
            else:
                # A generated view can stand in for JSON only when its bytes
                # match the projection of a local authoritative source.
                for source in (path.with_suffix(".json"), path.with_name("dev-WORKLIST.json")):
                    if source.is_file():
                        value = data.load(source, "worklist")
                        if raw == data.render_worklist(value):
                            break
                else:
                    raise ValueError("旧 WORKLIST 字节与迁移附件锚不符，且无匹配的 JSON 权威源")
        else:
            value = data.load(path, "worklist")
        if not value["items"]:
            raise ValueError("WORKLIST 有 0 项")
        ids = {item["id"] for item in value["items"]}
        missing = [_finding(f"悬空引用 {ref}", str(path), data.round_key(row))
                   for row in rows for ref in row["worklist_refs"] if ref not in ids]
        if missing:
            return path, _check(sc.FAIL, "WORKLIST 引用缺失", missing)
        return path, _check(sc.PASS, f"{sum(len(row['worklist_refs']) for row in rows)} 个显式引用存在于 {path}")
    except (OSError, ValueError) as exc:
        return None, _check(sc.FAIL, str(exc))

def _adapt(row, index):
    result = sc.Round(row["round"], index + 1, data.SEQUENCE, epoch=data.round_epoch(row))
    for key in ("status", "version", "commit", "dev_seq", "policy_version"):
        setattr(result, key, row[key])
    result.deps = row["depends_on"]
    review = row["review"] or {}
    result.confirm_raw = review.get("legacy_cell", "")
    result.notes = review.get("reason", review.get("notes", "")).strip()
    result.note_cell = row["note"]
    result.verified_by = review.get("verified_by", [])
    result.verdict = review.get("verdict")
    result.verified_at = review.get("verified_at")
    return result


def check_reviews(rows, ledger, *, historical_rounds=()):
    """S9 for structured data, including the review kind of new landings."""
    status, detail, findings = sc.check_s9(
        [_adapt(row, index) for index, row in enumerate(rows)], ledger)
    hist_keys = {item if isinstance(item, tuple) else (data.LEGACY_EPOCH, item)
                 for item in historical_rounds}
    for row in rows:
        key = data.round_key(row)
        if key not in hist_keys and row["status"] != "planned":
            kind = (row["review"] or {}).get("kind")
            if kind != "seats":
                label = data.format_round(row["round"], row.get("epoch"))
                findings.append(_finding(
                    f"{label}.review.kind 期望 seats，实得 {kind!r}",
                    data.SEQUENCE, key))
    return _check(sc.FAIL, "见下", findings) if findings else _check(status, detail)


def run(root, worklist_arg, *, fix=False):
    failures = {}
    statuses = {}
    seq = {"schema_version": 1, "rounds": []}
    ledger, logs = [], {}
    branch = sc.git_branch(root)
    statuses[10] = sc.check_s10(root, sc.template_repo(root))
    statuses[11] = sc.check_s11(root, branch)
    try:
        seq = data.load(root / data.SEQUENCE, "sequence")
    except ValueError as exc:
        failures.setdefault(1, []).append(_finding(exc, data.SEQUENCE))
        failures.setdefault(13, []).append(_finding(exc, data.SEQUENCE))
    try:
        ledger = data.load(root / data.LEDGER, "ledger")
    except ValueError as exc:
        for n in (3, 7, 8):
            failures.setdefault(n, []).append(_finding(exc, data.LEDGER))
    paths = root / data.ITERATIONS
    for path in sorted(paths.glob("*.json")):
        match = re.fullmatch(r"R([1-9][0-9]*)\.json", path.name)
        try:
            if not match:
                raise ValueError(f"非法迭代日志路径 {path}")
            logs[(data.LEGACY_EPOCH, int(match[1]))] = data.load(path, "iteration")
        except ValueError as exc:
            failures.setdefault(12, []).append(_finding(exc, str(path)))
    if paths.is_dir():
        for sub in sorted(paths.iterdir()):
            if not sub.is_dir() or sub.name == "views":
                continue
            if not dev_version.POLICY.fullmatch(sub.name):
                for path in sorted(sub.rglob("*.json")):
                    failures.setdefault(12, []).append(_finding(f"非法迭代 epoch 目录 {sub.name}", str(path)))
                continue
            for path in sorted(sub.glob("*.json")):
                match = re.fullmatch(r"R([1-9][0-9]*)\.json", path.name)
                try:
                    if not match:
                        raise ValueError(f"非法迭代日志路径 {path}")
                    logs[(sub.name, int(match[1]))] = data.load(path, "iteration")
                except ValueError as exc:
                    failures.setdefault(12, []).append(_finding(exc, str(path)))
    rows = seq["rounds"]
    rounds = [_adapt(row, index) for index, row in enumerate(rows)]
    statuses[1] = sc.check_s1(rounds)
    statuses[2] = sc.check_s2(rounds)
    statuses[4] = sc.check_s4(rounds)
    worklist, statuses[5] = _worklist(root, worklist_arg, rows)

    reserved = list(ledger)
    current_policy = None
    try:
        current_policy = policy((root / "AGENT_RULES.md").read_bytes())
        for row in rows:
            if row["status"] != "planned" or row["version"] is None:
                continue
            row_policy = row["policy_version"] or current_policy
            expected = dev_version.next_version(row["round"], row_policy, reserved,
                                                epoch=row.get("epoch"))
            if row["version"] != expected:
                label = data.format_round(row["round"], row.get("epoch"))
                raise ValueError(f"{label} 计划版本应为 {expected}")
            reserved.append(dict(row, version_rule=dev_version.PER_RELEASE))
    except (OSError, ValueError) as exc:
        failures.setdefault(2, []).append(_finding(exc, data.SEQUENCE))

    history = None
    try:
        raw = (root / PROOF).read_bytes()
        if data.digest(raw) != PROOF_SHA:
            raise ValueError("受保护迁移清单摘要不符")
        history = History(root, data.parse(raw))
        history.scan()
        head = history.snapshot(history.head)
        history.compare("worktree", [history.head], rows, ledger, [head])
        allowed_iter_keys = ({data.round_key(row) for row in rows}
                             | {(data.LEGACY_EPOCH, int(p.rsplit("/R", 1)[1][:-5]))
                                for p in history.proof["iterations"]})
        history.compare_iterations("worktree", [history.head], logs, ledger,
                                   [history.iteration_logs(head[0])],
                                   allowed_keys=allowed_iter_keys)
    except (OSError, ValueError, KeyError) as exc:
        for number in (3, 6, 7, 8, 12, 13):
            failures.setdefault(number, []).append(_finding(exc, PROOF))

    historical_rounds = {data.round_key(row) for row in history.proof["landed_rows"]} if history else set()
    statuses[9] = check_reviews(rows, ledger, historical_rounds=historical_rounds)
    shallow = history is not None and history.shallow
    if history is not None:
        for number, findings in history.errors.items():
            failures.setdefault(number, []).extend(findings)
    if shallow:
        statuses[3] = _check(sc.DEGRADED, "浅克隆：产品提交与历史锚未校验")
        statuses[8] = _check(sc.DEGRADED, "浅克隆：无法核验全父账本前缀")
        statuses[13] = _check(sc.DEGRADED, "浅克隆：无法核验全历史落地对象")
    else:
        for row in rows:
            if row["status"] != "planned" and row["commit"]:
                try:
                    git(root, "cat-file", "-e", row["commit"] + "^{commit}")
                    if data.round_key(row) not in historical_rounds:
                        git(root, "merge-base", "--is-ancestor", row["commit"], "HEAD")
                except ValueError:
                    failures.setdefault(3, []).append(_finding("产品提交不可核验", data.SEQUENCE, data.round_key(row)))
        statuses[3] = _check(sc.PASS, "同轮落地与账本双向一致，产品提交存在")
        statuses[8] = _check(sc.PASS, "物理轮序、版本唯一、全父账本前缀")
        statuses[13] = _check(sc.PASS, "迁移 landed 基线及全父历史整值一致")
    count = sum(row["status"] == "landed" for row in rows)
    lower = len(history.proof["landed_rows"]) if history else 0
    enough = sum(row["status"] != "planned" for row in rows) >= lower
    statuses[6] = _check(sc.PASS if count == len(ledger) and enough else sc.FAIL,
                         f"landed {count} / ledger {len(ledger)}")

    s7, s12, origins_out = [], [], {}
    legacy_verified = {7: [], 12: []}
    for entry in ledger:
        number = entry["round"]
        key = data.round_key(entry)
        label = data.format_round(number, entry.get("epoch"))
        if not dev_version.is_per_release(entry):
            s7.append(f"R{number} DEGRADED_NO_COMMIT")
            bound = history and not shallow and entry in history.old_ledger
            if bound and str(number) in history.proof["legacy_ledger_origins"]:
                legacy_verified[7].append(number)
            if "iterations" in entry:
                path = f"{data.ITERATIONS}/R{number}.md"
                detail = f"R{number} DEGRADED_NO_COMMIT"
                try:
                    working = (root / path).read_bytes()
                    count, numbers = sc.count_iterations(working.decode("utf-8"))
                    sha = data.digest(working)
                    if (sha != entry["iterations_sha256"] or count != entry["iterations"]
                            or numbers != list(range(1, count + 1))):
                        raise ValueError("旧 MD 原件 SHA/节数不符")
                    detail = f"R{number} SHA-256={sha} / {count} 节连续 / DEGRADED_NO_COMMIT"
                    if bound:
                        raw = history.raw(history.proof["source"][path])
                        if working != raw:
                            raise ValueError("工作树旧 MD 与截点 Git 原件不同")
                        legacy_verified[12].append(number)
                    else:
                        detail += "（仅工作树）"
                except (OSError, ValueError, KeyError) as exc:
                    failures.setdefault(12, []).append(_finding(exc, path, number))
                s12.append(detail)
            continue
        origins = history.first.get(key, []) if history else []
        if not origins:
            if current_policy is not None and entry["policy_version"] != current_policy:
                for check in (2, 8):
                    failures.setdefault(check, []).append(
                        _finding("工作树入账政策与当前政策头不符", data.LEDGER, key))
            if shallow:
                failures.setdefault(7, []).append(_finding("无可信首次入账提交", data.LEDGER, key))
                failures.setdefault(12, []).append(_finding(
                    "浅克隆无法核验新轮整轮冻结的首次入账锚", data.LEDGER, key))
            else:
                s7.append(f"{label} DEGRADED_PRECHECK（工作树）")
        else:
            origin_key = str(number) if key[0] == data.LEGACY_EPOCH else label
            origins_out[origin_key] = [{"commit": sha, "path": data.LEDGER} for sha, _ in origins]
            for sha, original in origins:
                if original != entry:
                    failures.setdefault(7, []).append(_finding(f"{sha} 首次入账整值不同", data.LEDGER, key))
    statuses[7] = _check(sc.DEGRADED if s7 else sc.PASS, "；".join(s7) or "全部首次入账锚一致")
    statuses[12] = _check(sc.DEGRADED if s12 else sc.PASS,
                          f"{len(legacy_verified[12])}/{len(s12)} 条旧 SHA/节数验证；" + "；".join(s12)
                          if s12 else "整轮冻结一致")

    def compare_view(path, expected, number):
        try:
            if not path.is_file() or path.read_bytes() != expected:
                if fix:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    osnorm.atomic_write_bytes(path, expected)
                else:
                    failures.setdefault(number, []).append(_finding("生成视图字节不同", str(path)))
        except OSError as exc:
            failures.setdefault(number, []).append(_finding(exc, str(path)))

    if not any(failures.get(n) for n in (1, 3, 12)):
        views_dir = paths / "views"
        for path, expected in views(root, seq, ledger, logs).items():
            number = 7 if path.name == data.CHANGELOG else 12 if views_dir in path.parents else 1
            compare_view(path, expected, number)
    if statuses[5][0] == sc.PASS and worklist.suffix == ".json":
        try:
            expected = data.render_worklist(data.load(worklist, "worklist"))
            compare_view(worklist.with_suffix(".md"), expected, 5)
        except ValueError as exc:
            failures.setdefault(5, []).append(_finding(exc, str(worklist)))
    checks = []
    for number, (status, detail, findings) in sorted(statuses.items()):
        if failures.get(number):
            status = sc.FAIL
            findings += failures[number]
        checks.append({"id": f"S{number}", "status": status, "detail": detail, "findings": findings})
    counts = {status: sum(check["status"] == status for check in checks)
              for status in (sc.PASS, sc.FAIL, sc.SKIP, sc.DEGRADED, sc.WARN)}
    return {
        "ok": counts[sc.FAIL] == 0, "skipped": False, "reason": "", "sequence": str(root / data.SEQUENCE),
        "ledger": str(root / data.LEDGER), "worklist": str(worklist) if worklist else None,
        "worklist_candidates": [], "branch": branch,
        "history_versions": {"ledger": len(history.snapshots) if history else 0,
                             "sequence": len(history.snapshots) if history else 0},
        "counts": counts, "checks": checks, "ledger_entries": len(ledger),
        "degraded": [c["id"] for c in checks if c["status"] == sc.DEGRADED],
        "warned": [c["id"] for c in checks if c["status"] == sc.WARN],
        "skipped_checks": [c["id"] for c in checks if c["status"] == sc.SKIP],
        "anchor": {"local": history is not None, "remote_ref": f"origin/{branch}" if branch else None,
                   "only_local": statuses[11][0] != sc.PASS},
        "rounds": [{"epoch": data.round_epoch(row), "round": row["round"],
                    "version": row["version"], "status": row["status"],
                    "source": data.SEQUENCE} for row in rows],
        "first_entries": origins_out,
    }
