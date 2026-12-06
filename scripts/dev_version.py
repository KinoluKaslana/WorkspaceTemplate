"""Development ledger version rules shared by release and governance checks."""

import re

FIRST_PER_RELEASE_ROUND = 54
R54_POLICY = "3.8.2"
VERSION = re.compile(r"([1-9][0-9]*)(\.(?:0|[1-9][0-9]*)){3}")
POLICY = re.compile(r"(?:0|[1-9][0-9]*)(\.(?:0|[1-9][0-9]*)){2}")


def next_version(round_no, policy, ledger):
    if type(round_no) is not int or round_no < 1:
        raise ValueError("dev round 必须为正整数")
    if not POLICY.fullmatch(policy):
        raise ValueError(f"非法政策版本 {policy!r}")
    if round_no == FIRST_PER_RELEASE_ROUND and policy != R54_POLICY:
        raise ValueError(f"R54 policy_version 期望 {R54_POLICY}，实得 {policy}")
    if ledger and round_no <= ledger[-1]["round"]:
        raise ValueError(f"dev round 必须严格升级：R{round_no} ≤ R{ledger[-1]['round']}")
    previous = ledger[-1] if ledger else {}
    if round_no < FIRST_PER_RELEASE_ROUND:
        seq = round_no
    elif previous.get("policy_version") == policy:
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
        expected = next_version(number, policy, validated)
        if expected != version:
            raise ValueError(f"R{number} dev 版本应为 {expected}，实得 {version}")
        if number >= FIRST_PER_RELEASE_ROUND:
            expected_fields = {"version_rule": "per-release", "dev_seq": int(seq), "policy_version": policy}
            for field, want in expected_fields.items():
                actual = entry.get(field)
                if type(actual) is not type(want) or actual != want:
                    raise ValueError(f"R{number}.{field} 期望 {want!r}，实得 {actual!r}")
        elif {"version_rule", "dev_seq", "policy_version"} & entry.keys():
            raise ValueError(f"R{number} 旧条目不得回填版本制字段")
        validated.append(entry)


def check(root):
    """Cross-check the R54 version against its policy, plan, ledger and generated view."""
    import sys

    import osnorm
    import plan_data as data
    from plan_history import policy as read_policy

    policy_path = "AGENT_RULES.md"
    try:
        policy = read_policy((root / policy_path).read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError(f"{policy_path}: 政策头期望三段版本，实得 {exc}") from exc

    def authority(path, kind):
        try:
            return data.load(root / path, kind)
        except (OSError, ValueError) as exc:
            raise ValueError(f"{path}: {exc}") from exc

    if policy != R54_POLICY:
        raise ValueError(f"{policy_path}: R54 政策头期望 {R54_POLICY}，实得 {policy}")

    sequence = authority(data.SEQUENCE, "sequence")
    ledger = authority(data.LEDGER, "ledger")
    old = [row for row in ledger if row["round"] < FIRST_PER_RELEASE_ROUND]
    number = FIRST_PER_RELEASE_ROUND
    version = next_version(number, policy, old)
    matches = [row for row in sequence["rounds"] if row["round"] == number]
    if len(matches) != 1:
        raise ValueError(f"{data.SEQUENCE}: round={number} 期望一条，实得 {len(matches)} 条")
    planned = matches[0]
    expected = {"version": version, "dev_seq": 1, "policy_version": policy}
    for field, value in expected.items():
        if planned[field] != value:
            raise ValueError(f"{data.SEQUENCE}: R{number}.{field} 期望 {value!r}，实得 {planned[field]!r}")
    booked = next((row for row in ledger if row["round"] == number), None)
    if (planned["status"] == "landed") != (booked is not None):
        raise ValueError(f"{data.SEQUENCE}: R{number}.status={planned['status']}，"
                         f"{data.LEDGER} 期望与落地状态对应，实得 R{number} "
                         f"{'已入账' if booked else '未入账'}")
    if planned["status"] not in {"planned", "landed"}:
        raise ValueError(f"{data.SEQUENCE}: R{number}.status 期望 planned/landed，实得 {planned['status']}")
    if booked:
        for field, value in expected.items():
            if booked[field] != value:
                raise ValueError(f"{data.LEDGER}: R{number}.{field} 期望 {value!r}，实得 {booked[field]!r}")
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
    for extra, expected_rc, needle in (
        ([], 0, f"dev 版本 {version}"),
        (["--version", f"{number}.{policy}"], 1, f"版本应为 {version}"),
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
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    try:
        version = check(args.root.resolve())
    except (OSError, ValueError) as exc:
        print(f"FAIL dev_version: {exc}")
        return 1
    print(f"PASS dev_version: R54 = {version}，旧八条、计划、账本、视图和 dry-run 对应")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
