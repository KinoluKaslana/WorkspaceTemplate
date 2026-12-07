"""Development ledger version rules shared by release and governance checks."""

import re

PER_RELEASE = "per-release"
VERSION_FIELDS = {"version_rule", "dev_seq", "policy_version"}
VERSION = re.compile(r"([1-9][0-9]*)(\.(?:0|[1-9][0-9]*)){3}")
POLICY = re.compile(r"(?:0|[1-9][0-9]*)(\.(?:0|[1-9][0-9]*)){2}")
LEGACY_EPOCH = "legacy"


def is_per_release(entry):
    return entry.get("version_rule") == PER_RELEASE


def entry_epoch(entry):
    return entry.get("epoch") or LEGACY_EPOCH


def _label(round_no, epoch=None):
    return f"R{round_no}" if not epoch or epoch == LEGACY_EPOCH else f"R{round_no}@{epoch}"


def _semver_tuple(value):
    return tuple(int(part) for part in value.split("."))


def next_version(round_no, policy, ledger, *, per_release=True, epoch=None):
    if type(round_no) is not int or round_no < 1:
        raise ValueError("dev round 必须为正整数")
    if not POLICY.fullmatch(policy):
        raise ValueError(f"非法政策版本 {policy!r}")
    eff_epoch = epoch or LEGACY_EPOCH
    if eff_epoch != LEGACY_EPOCH:
        if not POLICY.fullmatch(eff_epoch):
            raise ValueError(f"非法 epoch {eff_epoch!r}")
        if eff_epoch != policy:
            raise ValueError(f"{_label(round_no, eff_epoch)}: epoch {eff_epoch} 与政策版本 {policy} 不符")
        if not per_release:
            raise ValueError(f"{_label(round_no, eff_epoch)}: epoch 条目必须使用新版本制")
    previous = ledger[-1] if ledger else {}
    prev_epoch = entry_epoch(previous) if ledger else None
    if ledger:
        closed = set()
        last_seen = None
        for row in ledger:
            row_ep = entry_epoch(row)
            if last_seen is not None and row_ep != last_seen:
                closed.add(last_seen)
            last_seen = row_ep
        if eff_epoch == LEGACY_EPOCH and prev_epoch != LEGACY_EPOCH:
            raise ValueError("进入新 epoch 后不得回退到 legacy")
        if eff_epoch != prev_epoch and eff_epoch in closed:
            raise ValueError(f"epoch {eff_epoch} 已关闭不得回开")
        if (eff_epoch != LEGACY_EPOCH and prev_epoch != LEGACY_EPOCH
                and eff_epoch != prev_epoch
                and _semver_tuple(eff_epoch) <= _semver_tuple(prev_epoch)):
            raise ValueError(f"epoch 未严格递增：{prev_epoch} -> {eff_epoch}")
        if eff_epoch == prev_epoch and round_no <= previous["round"]:
            raise ValueError(
                f"dev round 必须严格升级：{_label(round_no, eff_epoch)} ≤ {_label(previous['round'], prev_epoch)}"
            )
    if eff_epoch != LEGACY_EPOCH:
        expected_round = (previous["round"] + 1) if (ledger and prev_epoch == eff_epoch) else 1
        if round_no != expected_round:
            raise ValueError(
                f"epoch {eff_epoch} 轮次应为 R{expected_round}@{eff_epoch}，实得 {_label(round_no, eff_epoch)}"
            )
        seq = round_no
    elif not per_release:
        seq = round_no
    elif is_per_release(previous) and previous["policy_version"] == policy:
        seq = previous["dev_seq"] + 1
    else:
        seq = 1
    version = f"{seq}.{policy}"
    if any(row["version"] == version for row in ledger):
        raise ValueError(f"dev 版本 {version} 与已有版本重号，须显式裁决")
    return version


def validate_versions(ledger):
    """Validate physical order and both version regimes without sorting."""
    if type(ledger) is not list:
        raise ValueError("release_dev.json 必须是 JSON 数组")
    validated = []
    for entry in ledger:
        if type(entry) is not dict:
            raise ValueError("dev 账本含非对象条目")
        version, number = entry.get("version"), entry.get("round")
        raw_epoch = entry.get("epoch")
        if raw_epoch is not None and (type(raw_epoch) is not str or not POLICY.fullmatch(raw_epoch)):
            raise ValueError(f"非法 epoch {raw_epoch!r}")
        if type(version) is not str or not VERSION.fullmatch(version):
            raise ValueError(f"非法 dev 版本 {version!r}")
        seq, policy = version.split(".", 1)
        per_release = is_per_release(entry)
        if not per_release and validated and is_per_release(validated[-1]):
            raise ValueError(f"R{number} 不能退回旧版本制")
        expected = next_version(number, policy, validated, per_release=per_release, epoch=raw_epoch)
        label = _label(number, raw_epoch)
        if expected != version:
            raise ValueError(f"{label} dev 版本应为 {expected}，实得 {version}")
        if per_release:
            expected_fields = {"version_rule": PER_RELEASE, "dev_seq": int(seq), "policy_version": policy}
            for field, want in expected_fields.items():
                actual = entry.get(field)
                if type(actual) is not type(want) or actual != want:
                    raise ValueError(f"{label}.{field} 期望 {want!r}，实得 {actual!r}")
            if raw_epoch is not None and (raw_epoch != policy or number != int(seq)):
                raise ValueError(f"{label}: epoch 须等于 policy_version 且 round==dev_seq")
        elif VERSION_FIELDS & entry.keys():
            raise ValueError(f"R{number} 旧条目不得回填版本制字段")
        validated.append(entry)


def planned_version(round_no, policy, ledger, rows, *, epoch=None):
    """Account for earlier planned versions when previewing a later round."""
    eff_epoch = epoch or LEGACY_EPOCH
    target = (eff_epoch, round_no)
    reserved = list(ledger)
    for row in rows:
        row_ep = entry_epoch(row)
        if (row_ep, row["round"]) == target:
            break
        if row_ep == eff_epoch and row["round"] >= round_no:
            break
        if row["status"] == "planned" and row["version"] is not None:
            row_policy = row["policy_version"] or policy
            expected = next_version(row["round"], row_policy, reserved, epoch=row.get("epoch"))
            if row["version"] != expected:
                label = _label(row["round"], row.get("epoch"))
                raise ValueError(f"SEQUENCE.json: {label}.version 期望 {expected!r}，实得 {row['version']!r}")
            reserved.append(dict(row, version_rule=PER_RELEASE))
    return next_version(round_no, policy, reserved, epoch=None if eff_epoch == LEGACY_EPOCH else eff_epoch)


def target_round(sequence, round_no=None, *, epoch=None):
    rows = sequence["rounds"]
    if round_no is None:
        if epoch is not None:
            matches = [row for row in rows if entry_epoch(row) == epoch]
            if matches:
                return matches[-1]
            raise ValueError(f"SEQUENCE.json: epoch={epoch} 没有轮次")
        if rows:
            return rows[-1]
    if epoch is not None:
        matches = [row for row in rows if entry_epoch(row) == epoch and row["round"] == round_no]
    else:
        act = sequence.get("active_epoch")
        act_matches = ([row for row in rows if entry_epoch(row) == act and row["round"] == round_no]
                       if act is not None else [])
        matches = act_matches if len(act_matches) == 1 else [row for row in rows if row["round"] == round_no]
    if len(matches) != 1:
        scope = f"epoch={epoch}, round={round_no}" if epoch is not None else f"round={round_no}"
        raise ValueError(f"SEQUENCE.json: {scope} 期望一条，实得 {len(matches)} 条")
    return matches[0]


def check(root, round_no=None, *, epoch=None):
    """Cross-check the selected plan, ledger, generated view and release preview."""
    import sys

    import osnorm
    import plan_data as data
    from plan_history import policy as read_policy

    sequence = data.load(root / data.SEQUENCE, "sequence")
    ledger = data.load(root / data.LEDGER, "ledger")
    act = data.active_epoch(sequence)
    act_rows = [row for row in sequence["rounds"] if entry_epoch(row) == act]
    if round_no is None and epoch is None and act != LEGACY_EPOCH and not act_rows:
        policy = read_policy((root / "AGENT_RULES.md").read_bytes())
        if policy != act:
            raise ValueError(f"AGENT_RULES.md: active_epoch 期望 {act}，实得 {policy}")
        version = next_version(1, act, ledger, epoch=act)
        rendered = data.render_ledger(ledger)
        try:
            actual = (root / data.CHANGELOG).read_bytes()
        except OSError as exc:
            raise ValueError(f"{data.CHANGELOG}: 期望生成视图，实得 {exc}") from exc
        if actual != rendered:
            got, want = actual.splitlines(keepends=True), rendered.splitlines(keepends=True)
            line = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
            raise ValueError(f"{data.CHANGELOG}:{line + 1}: 期望 {(want[line:line + 1])!r}，"
                             f"实得 {(got[line:line + 1])!r}")
        base_cmd = [sys.executable, "-B", "scripts/release.py", "--dev", "--dry-run"]
        wrong_version = f"2.{act}"
        for cmd, expected_rc, needle in (
            (base_cmd, 0, f"dev 版本 {version}"),
            ([*base_cmd, "--round", "1", "--epoch", act, "--version", wrong_version], 1, f"版本应为 {version}"),
        ):
            result = osnorm.run_text(cmd, cwd=root, errors="replace")
            output = (result.stdout + result.stderr).strip()
            if result.returncode != expected_rc or needle not in output:
                raise ValueError(f"scripts/release.py R1@{act}: 期望 rc={expected_rc} 和 "
                                 f"{needle!r}，实得 rc={result.returncode} {output!r}")
        return version

    planned = target_round(sequence, round_no, epoch=epoch)
    number = planned["round"]
    row_epoch = entry_epoch(planned)
    label = _label(number, planned.get("epoch"))
    booked = next((row for row in ledger if entry_epoch(row) == row_epoch and row["round"] == number), None)
    if planned["status"] not in {"planned", "landed"}:
        raise ValueError(f"{data.SEQUENCE}: {label}.status 期望 planned/landed，实得 {planned['status']}")
    if (planned["status"] == "landed") != (booked is not None):
        raise ValueError(f"{data.SEQUENCE}: {label}.status={planned['status']}，"
                         f"{data.LEDGER} 期望与落地状态对应")
    if booked is None or (planned is sequence["rounds"][-1] and row_epoch == act):
        policy = read_policy((root / "AGENT_RULES.md").read_bytes())
        if planned["policy_version"] != policy:
            raise ValueError(f"AGENT_RULES.md: {label} 政策头期望 {planned['policy_version']}，实得 {policy}")
    if booked:
        version = booked["version"]
    else:
        version = planned_version(number, policy, ledger, sequence["rounds"],
                                  epoch=planned.get("epoch"))
    seq, policy = version.split(".", 1)
    expected = {"version": version, "dev_seq": int(seq), "policy_version": policy}
    for field, value in expected.items():
        if planned[field] != value:
            raise ValueError(f"{data.SEQUENCE}: {label}.{field} 期望 {value!r}，实得 {planned[field]!r}")
    rendered = data.render_ledger(ledger)
    try:
        actual = (root / data.CHANGELOG).read_bytes()
    except OSError as exc:
        raise ValueError(f"{data.CHANGELOG}: 期望生成视图，实得 {exc}") from exc
    if actual != rendered:
        got, want = actual.splitlines(keepends=True), rendered.splitlines(keepends=True)
        line = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))
        raise ValueError(f"{data.CHANGELOG}:{line + 1}: 期望 {(want[line:line + 1])!r}，"
                         f"实得 {(got[line:line + 1])!r}")

    command = [sys.executable, "-B", "scripts/release.py", "--dev", "--round", str(number),
               "--epoch", row_epoch, "--dry-run"]
    wrong_version = f"{int(seq) + 1}.{policy}"
    for extra, expected_rc, needle in (
        ([], 0, f"dev 版本 {version}"),
        (["--version", wrong_version], 1, f"版本应为 {version}"),
    ):
        result = osnorm.run_text([*command, *extra], cwd=root, errors="replace")
        output = (result.stdout + result.stderr).strip()
        if result.returncode != expected_rc or needle not in output:
            raise ValueError(f"scripts/release.py {label}{extra}: 期望 rc={expected_rc} 和 "
                             f"{needle!r}，实得 rc={result.returncode} {output!r}")
    return version


def main():
    import argparse
    from pathlib import Path
    import osnorm

    osnorm.configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--round", type=int)
    parser.add_argument("--epoch")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    try:
        version = check(args.root.resolve(), args.round, epoch=args.epoch)
    except (OSError, ValueError) as exc:
        print(f"FAIL dev_version: {exc}")
        return 1
    print(f"PASS dev_version: {version}，计划、账本、视图和 dry-run 对应")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
