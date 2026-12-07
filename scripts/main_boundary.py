"""Check the dev-only filename boundary without importing dev-only tools."""

import argparse
import subprocess
import sys
from pathlib import Path

import osnorm

ROOT = Path(__file__).resolve().parent.parent
DEV_ONLY = (
    ".workspace/SEQUENCE.json", ".workspace/SEQUENCE.md", ".workspace/release_dev.json",
    ".workspace/r54-migration.json", ".workspace/plan.schema.json", ".workspace/iterations/",
    "CHANGELOG_DEV.md", "README_DEV.md", ".workspace/skills/release/SKILL.md",
    "WORKLIST.json", "WORKLIST.md", "scripts/epoch_start.py",
    "scripts/plan_*.py", "scripts/dev_version.py", "tests/test_r54_plan.py",
    ".github/workflows/r54-cutover.yml",
)


def violations(root):
    return sorted({str(path.relative_to(root).as_posix())
                   for pattern in DEV_ONLY for path in root.glob(pattern.rstrip("/"))})


def branch_at(root):
    result = osnorm.run_text(["git", "symbolic-ref", "--quiet", "--short", "HEAD"], cwd=root)
    return result.stdout.strip() if result.returncode == 0 else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--check-dev-version", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--branch", choices=("main", "dev"), help="branch identity supplied by CI")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        branch = args.branch or branch_at(root)
        if args.check_dev_version:
            script = root / "scripts/dev_version.py"
            if not script.is_file() and (branch != "dev" or not violations(root)):
                print("SKIP dev_version: 无结构化开发计划")
                return 0
            if branch == "main":
                print("SKIP dev_version: main 由边界检查处理")
                return 0
            if not script.is_file():
                print("FAIL dev_version: 缺少 scripts/dev_version.py")
                return 1
            return subprocess.run([sys.executable, "-B", str(script), "--check", "--root", str(root)],
                                  cwd=root).returncode
        if branch != "main":
            print(f"SKIP main_boundary: {branch or '无分支'}")
            return 0
        paths = violations(root)
        for path in paths:
            print(f"FAIL main_boundary: {path}")
        if not paths:
            print("PASS main_boundary: main 无 dev-only 路径")
        return bool(paths)
    except OSError as exc:
        print(f"FAIL main_boundary: {exc}")
        return 1


if __name__ == "__main__":
    osnorm.configure_stdio()
    raise SystemExit(main())
