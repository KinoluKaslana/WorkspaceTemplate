"""Independently replay the R54 migration and prepare a whole-commit reversal."""

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import osnorm
import plan_data as data
from plan_history import PROOF_SHA
from plan_migrate import PROOF, WORKLIST_SHA, git, reconstruct, tree

OLD_CHECKER = "b5f0f9fb9b4f8a652f07df811d2f082772c61b33"


def _shadow_statuses(raw):
    report = data.parse(raw)
    if type(report) is not dict or report.get("skipped") is not False:
        raise ValueError("old shadow checker did not run")
    checks = report["checks"]
    result = {check["id"]: check["status"] for check in checks}
    if len(checks) != len(data.CRITERIA) or set(result) != {
            f"S{number}" for number in range(1, len(data.CRITERIA) + 1)}:
        raise ValueError("old shadow did not record every check")
    return result


def _canonical_old_report(raw, checkout, original):
    # Substitute only paths provided by this replay. Keep free text and every
    # field intact, including paths and backslashes unrelated to the replay.
    paths = {}
    for path, stable in (
        (checkout.resolve() / ".workspace/SEQUENCE.md", "template/.workspace/SEQUENCE.md"),
        (checkout.resolve() / data.LEDGER, f"template/{data.LEDGER}"),
        (original, "WORKLIST.before.md"),
    ):
        paths[str(path)] = stable
        paths[path.as_posix()] = stable

    def normalize(value):
        if isinstance(value, dict):
            return {key: normalize(item) for key, item in value.items()}
        if isinstance(value, list):
            return [normalize(item) for item in value]
        if isinstance(value, str):
            for old, new in paths.items():
                value = value.replace(old, new)
        return value

    return data.encode_json(normalize(data.parse(raw)))


def replay_old_shadow(template, spec, original_worklist):
    """Run the pinned Markdown checker on an isolated checkout of the old inputs."""
    before, anchor = spec["before"], spec["anchor"]
    if data.SEQUENCE in tree(template, before, [data.SEQUENCE]):
        raise ValueError("old shadow input already uses the structured plan")
    worklist = original_worklist.read_bytes()
    tools = ("sequence_check.py", "osnorm.py")
    tool_sources = {name: git(template, "show", f"{OLD_CHECKER}:scripts/{name}") for name in tools}
    with tempfile.TemporaryDirectory(prefix="r54-old-shadow-") as temporary:
        scratch = Path(temporary)
        checkout = scratch / "template"
        git(template, "clone", "-q", "--no-checkout", "--shared", str(template.resolve()), str(checkout))
        git(checkout, "-c", "core.autocrlf=false", "-c", f"core.hooksPath={scratch / 'hooks'}",
            "switch", "-q", "-C", "dev", before)
        if anchor is None:
            git(checkout, "update-ref", "-d", "refs/remotes/origin/dev")
        else:
            git(checkout, "update-ref", "refs/remotes/origin/dev", anchor)
        original = scratch / "WORKLIST.before.md"
        original.write_bytes(worklist)
        for name, raw in tool_sources.items():
            (scratch / name).write_bytes(raw)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", GIT_NO_REPLACE_OBJECTS="1")
        run = subprocess.run([sys.executable, "-I", "-B", "-c",
                              "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); "
                              "sys.argv=sys.argv[1:]; "
                              "runpy.run_path(sys.argv[0],run_name='__main__')",
                              str(scratch), str(scratch / "sequence_check.py"), "--root", str(checkout),
                              "--worklist", str(original), "--json"], env=env, capture_output=True)
        if run.returncode not in (0, 1) or not run.stdout:
            raise ValueError(f"could not run independent old checker: {run.stderr.decode('utf-8', 'replace')}")
        _shadow_statuses(run.stdout)
        identity = {"checker_commit": OLD_CHECKER, "input_commit": before, "anchor": anchor,
                    "worklist_sha256": data.digest(worklist),
                    "tools_sha256": data.digest(data.encode_json(
                        {name: data.digest(raw) for name, raw in tool_sources.items()}))}
        return identity, _canonical_old_report(run.stdout, checkout, original)


def verify_shadow(record, raw, identity, replay, current_statuses):
    if (record["input"] != identity or record["old_output_sha256"] != data.digest(raw)
            or record["new"] != current_statuses):
        raise ValueError("shadow inputs or checker outputs differ")
    archive, reference = data.parse(raw), data.parse(replay)
    if type(archive) is not dict or archive.keys() != reference.keys():
        raise ValueError("archived old checker output lacks the complete report")
    if data.encode_json(archive) != data.encode_json(reference):
        raise ValueError("archived old checker complete report differs from independent replay")
    old = _shadow_statuses(raw)
    differences = {(key, status, current_statuses[key]) for key, status in old.items()
                   if status != current_statuses[key]}
    if differences - {("S12", "PASS", "DEGRADED")}:
        raise ValueError(f"unapproved shadow status changes: {sorted(differences)}")


def check(root, worklist, *, before=OLD_CHECKER, anchor=None, archived=None):
    from plan_check import run

    if data.digest(worklist.read_bytes()) != WORKLIST_SHA:
        raise ValueError("旧 WORKLIST 原件摘要不符")
    proof, rows, iterations = reconstruct(root)
    raw = data.encode_json(proof)
    if data.digest(raw) != PROOF_SHA or (root / PROOF).read_bytes() != raw:
        raise ValueError(f"{PROOF}: 与固定转换器及截点 Git 对象独立重放不同")
    sequence = data.load(root / data.SEQUENCE, "sequence")
    if sequence["rounds"][:len(rows)] != rows:
        raise ValueError(f"{data.SEQUENCE}: 历史镜像与独立重放不同")
    for path, expected in iterations.items():
        if data.encode_json(data.load(root / path, "iteration")) != expected:
            raise ValueError(f"{path}: 历史镜像与独立重放不同")
    if not re.fullmatch(r"[a-f0-9]{40}", before):
        raise ValueError("旧输入须用完整提交 SHA")
    git(root, "merge-base", "--is-ancestor", data.CUTOFF, before)
    git(root, "merge-base", "--is-ancestor", before, "HEAD")
    if anchor is not None:
        if not re.fullmatch(r"[a-f0-9]{40}", anchor):
            raise ValueError("远端锚须用完整提交 SHA")
        git(root, "merge-base", "--is-ancestor", anchor, before)
    identity, replay = replay_old_shadow(root, {"before": before, "anchor": anchor}, worklist)
    result = run(root, str(worklist.resolve()))
    if not result["ok"]:
        raise ValueError("结构化检查失败：" + ", ".join(
            row["id"] for row in result["checks"] if row["status"] == "FAIL"))
    current = {row["id"]: row["status"] for row in result["checks"]}
    archive = replay if archived is None else archived.read_bytes()
    verify_shadow({"input": identity, "old_output_sha256": data.digest(archive), "new": current},
                  archive, identity, replay, current)
    return identity, replay


def rollback_patch(root, commit):
    """Prepare the inverse of the single cutover commit, including its tooling and registration."""
    if not re.fullmatch(r"[a-f0-9]{40}", commit) or git(root, "rev-parse", "HEAD").decode().strip() != commit:
        raise ValueError("整体回退须以当前 HEAD 的完整切换 SHA 为输入")
    if git(root, "--no-optional-locks", "status", "--porcelain=v1", "-z", "--untracked-files=all"):
        raise ValueError("整体回退需要干净检出")
    _, *parents = git(root, "rev-list", "--parents", "-n1", commit).decode().split()
    if len(parents) != 1:
        raise ValueError("切换须由单父提交一次集成")
    parent = parents[0]
    if data.SEQUENCE in tree(root, parent, [data.SEQUENCE]):
        raise ValueError("切换父提交已使用结构化计划")
    git(root, "merge-base", "--is-ancestor", OLD_CHECKER, parent)
    proof = git(root, "show", f"{commit}:{PROOF}")
    if data.digest(proof) != PROOF_SHA or data.SEQUENCE not in tree(root, commit, [data.SEQUENCE]):
        raise ValueError("缺少固定 R54 切换凭证或权威计划")
    return git(root, "-c", "core.quotePath=true", "diff", "--binary", "--full-index", "--no-renames",
               "--no-ext-diff", "--no-textconv", commit, parent, "--")


def main():
    osnorm.configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--rollback-patch", metavar="CUTOVER_SHA")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--worklist", type=Path)
    parser.add_argument("--before", default=OLD_CHECKER)
    parser.add_argument("--old-report", type=Path, help="compare an archived full normalized shadow report")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        if args.output and args.output.resolve().is_relative_to(root):
            raise ValueError("证据或回退补丁须输出到仓外")
        if args.rollback_patch:
            if args.output is None:
                raise ValueError("--rollback-patch 需要 --output")
            raw = rollback_patch(root, args.rollback_patch)
            osnorm.atomic_write_bytes(args.output, raw)
            print(f"rollback SHA-256={data.digest(raw)}")
        else:
            if args.worklist is None:
                raise ValueError("--check 需要旧 --worklist 附件")
            from sequence_check import git_branch
            branch = git_branch(root)
            anchor = None
            if branch:
                try:
                    anchor = git(root, "rev-parse", "--verify",
                                 f"refs/remotes/origin/{branch}^{{commit}}").decode().strip()
                except ValueError:
                    pass
            identity, raw = check(root, args.worklist, before=args.before, anchor=anchor, archived=args.old_report)
            if args.output:
                osnorm.atomic_write_bytes(args.output, raw)
            print(data.encode_json({"input": identity, "old_output_sha256": data.digest(raw)}).decode(), end="")
            print(f"PASS R54 migration {PROOF_SHA} and full shadow replay")
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print(f"FAIL {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
