"""Development ledger version rules shared by release and governance checks."""

import re

PER_RELEASE = "per-release"
VERSION_FIELDS = {"version_rule", "dev_seq", "policy_version"}
VERSION = re.compile(r"([1-9][0-9]*)(\.(?:0|[1-9][0-9]*)){3}")
POLICY = re.compile(r"(?:0|[1-9][0-9]*)(\.(?:0|[1-9][0-9]*)){2}")


def is_per_release(entry):
    return entry.get("version_rule") == PER_RELEASE


def next_version(round_no, policy, ledger, *, per_release=True):
    if type(round_no) is not int or round_no < 1:
        raise ValueError("dev round 必须为正整数")
    if not POLICY.fullmatch(policy):
        raise ValueError(f"非法政策版本 {policy!r}")
    if ledger and round_no <= ledger[-1]["round"]:
        raise ValueError(f"dev round 必须严格升级：R{round_no} ≤ R{ledger[-1]['round']}")
    previous = ledger[-1] if ledger else {}
    if not per_release:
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
        if type(version) is not str or not VERSION.fullmatch(version):
            raise ValueError(f"非法 dev 版本 {version!r}")
        seq, policy = version.split(".", 1)
        per_release = is_per_release(entry)
        if not per_release and validated and is_per_release(validated[-1]):
            raise ValueError(f"R{number} 不能退回旧版本制")
        expected = next_version(number, policy, validated, per_release=per_release)
        if expected != version:
            raise ValueError(f"R{number} dev 版本应为 {expected}，实得 {version}")
        if per_release:
            expected_fields = {"version_rule": PER_RELEASE, "dev_seq": int(seq), "policy_version": policy}
            for field, want in expected_fields.items():
                actual = entry.get(field)
                if type(actual) is not type(want) or actual != want:
                    raise ValueError(f"R{number}.{field} 期望 {want!r}，实得 {actual!r}")
        elif VERSION_FIELDS & entry.keys():
            raise ValueError(f"R{number} 旧条目不得回填版本制字段")
        validated.append(entry)


def planned_version(round_no, policy, ledger, rows):
    """Account for earlier planned versions when previewing a later round."""
    reserved = list(ledger)
    for row in rows:
        if row["round"] >= round_no:
            break
        if row["status"] == "planned" and row["version"] is not None:
            expected = next_version(row["round"], policy, reserved)
            if row["version"] != expected:
                raise ValueError(f"SEQUENCE.json: R{row['round']}.version 期望 {expected!r}，实得 {row['version']!r}")
            reserved.append(dict(row, version_rule=PER_RELEASE))
    return next_version(round_no, policy, reserved)


def target_round(sequence, round_no=None):
    rows = sequence["rounds"]
    if round_no is None and rows:
        return rows[-1]
    matches = [row for row in rows if row["round"] == round_no]
    if len(matches) != 1:
        raise ValueError(f"SEQUENCE.json: round={round_no} 期望一条，实得 {len(matches)} 条")
    return matches[0]


def check(root, round_no=None):
    """Cross-check the selected plan, ledger, generated view and release preview."""
    import sys

    import osnorm
    import plan_data as data
    from plan_history import policy as read_policy

    sequence = data.load(root / data.SEQUENCE, "sequence")
    ledger = data.load(root / data.LEDGER, "ledger")
    planned = target_round(sequence, round_no)
    number = planned["round"]
    booked = next((row for row in ledger if row["round"] == number), None)
    if planned["status"] not in {"planned", "landed"}:
        raise ValueError(f"{data.SEQUENCE}: R{number}.status 期望 planned/landed，实得 {planned['status']}")
    if (planned["status"] == "landed") != (booked is not None):
        raise ValueError(f"{data.SEQUENCE}: R{number}.status={planned['status']}，"
                         f"{data.LEDGER} 期望与落地状态对应")
    if booked is None or planned is sequence["rounds"][-1]:
        policy = read_policy((root / "AGENT_RULES.md").read_bytes())
        if planned["policy_version"] != policy:
            raise ValueError(f"AGENT_RULES.md: R{number} 政策头期望 {planned['policy_version']}，实得 {policy}")
    if booked:
        version = booked["version"]
    else:
        version = planned_version(number, policy, ledger, sequence["rounds"])
    seq, policy = version.split(".", 1)
    expected = {"version": version, "dev_seq": int(seq), "policy_version": policy}
    for field, value in expected.items():
        if planned[field] != value:
            raise ValueError(f"{data.SEQUENCE}: R{number}.{field} 期望 {value!r}，实得 {planned[field]!r}")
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

    command = [sys.executable, "-B", "scripts/release.py", "--dev", "--round", str(number), "--dry-run"]
    wrong_version = f"{int(seq) + 1}.{policy}"
    for extra, expected_rc, needle in (
        ([], 0, f"dev 版本 {version}"),
        (["--version", wrong_version], 1, f"版本应为 {version}"),
    ):
        result = osnorm.run_text([*command, *extra], cwd=root, errors="replace")
        output = (result.stdout + result.stderr).strip()
        if result.returncode != expected_rc or needle not in output:
            raise ValueError(f"scripts/release.py R{number}{extra}: 期望 rc={expected_rc} 和 "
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
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    try:
        version = check(args.root.resolve(), args.round)
    except (OSError, ValueError) as exc:
        print(f"FAIL dev_version: {exc}")
        return 1
    print(f"PASS dev_version: {version}，计划、账本、视图和 dry-run 对应")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
