#!/usr/bin/env python3
"""Two-level verification of governance rules against the clause registry.

Level 1 (file): sha256 of each template-layer rules file vs registry —
any direct edit is drift. NOTE: the registry is LOCAL state — an editor
who re-runs mark_rules.py can regenerate it. For authoritative checks
use --vs-template (byte-compare against the template clone).
Level 2 (clause): per-clause ID comparison vs registry — detects added,
deleted, edited, or reordered clauses even when the file hash was going
to be updated anyway. Also validates custom-file override references
(overrides: R<id>) against the current registry, and enforces that clause
IDs stay globally unique across files.

README exemption: README.md / README_EN.md may be replaced with a user
homepage. A differing README is reported in the ``info`` list (REPLACED /
HASH-DIFF) and does NOT affect ``clean`` — the exemption enters the pass
verdict, not just the finding wording.

Trust chain with --vs-template: GitHub repo (git object hashes) ->
template clone (git status clean + HEAD) -> workspace file (byte equal).
This closes the self-attestation hole: a tampered file whose registry
was regenerated will still differ from the template original.

Stdlib only. Exit 0 = clean; 1 = findings; 2 = usage/IO error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path


# 文本 I/O 单一实现：osnorm。脚本直跑（sys.path[0]=scripts/）与被 importlib
# 按文件加载两种入口都要能解析兄弟模块，所以先把脚本目录钉进 sys.path。
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import osnorm  # noqa: E402 - 依赖上面的 sys.path 注入

# stdio 编码契约的单一实现（TTY / 非 TTY 两个分支在 osnorm 内）
osnorm.configure_stdio()


MARKER_RE = re.compile(r"\s*<!--\s*id:(R\d+)\s*-->\s*$")
OVERRIDE_RE = re.compile(r"overrides:\s*(R\d+)")
EXTENDS_RE = re.compile(r"extends:\s*(R\d+)")

# All template-layer files subject to authoritative --vs-template comparison.
# READMEs carry an explicit exemption: workspaces may replace them with a
# user homepage (reported as REPLACED, not TAMPERED).
TEMPLATE_FILES = [
    "AGENT_RULES.md",
    "LICENSE",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "AGENTS.md",
    "CLAUDE.md",
    "HERMES.md",
    "README.md",
    "README_EN.md",
    "notes/rebuild_index.py",
    "notes/_TEMPLATE.md",
    "scripts/inspect_skills.py",
    "scripts/mark_rules.py",
    "scripts/verify_rules.py",
    "scripts/release_anchor.py",
    ".workspace/skills/template-update/SKILL.md",
    ".workspace/skills/template-update/check_template.py",
    ".workspace/skills/workspace-init/SKILL.md",
    ".workspace/skills/git-init/SKILL.md",
    ".workspace/skills/delivery-closure/SKILL.md",
    ".workspace/skills/docs-retrieval-maintenance/SKILL.md",
    "scripts/docs_index.py",
    "scripts/docs_hit_report.py",
    "scripts/docs_alias_audit.py",
    # R41：osnorm 必须排在所有 hooks **之前**下发。同步是逐文件 copy2，先落 hooks
    # 会造成「新 hooks + 旧/无 osnorm」的可见窗口（装载器会 fail-closed，但窗口不该存在）。
    "scripts/osnorm.py",
    "scripts/certification_contract.py",
    "tests/test_certification_contract.py",
    "scripts/template_sync.py",
    "scripts/skill_audit.py",
    ".workspace/skills/REGISTRY.md",
    ".workspace/skills/REGISTRY.lock.json",
    ".workspace/skills/skill-registry/SKILL.md",
    "tests/test_skill_registry.py",
    "scripts/workspace_preflight.py",
    "scripts/toolchain.py",
    "scripts/toolchain_write.py",
    "scripts/workspace_runtime.py",
    ".workspace/toolchains.defaults.json",
    "scripts/pyenv_init.py",
    "scripts/repo_identity.py",
    "tests/test_pyenv_init.py",
    "tests/test_repo_identity.py",
    "tests/test_template_status_authority.py",
    "tests/test_workspace_preflight.py",
    "tests/test_init_certification.py",
    "tests/test_toolchain.py",
    "tests/test_toolchain_v2.py",
    "tests/test_migration_r4.py",
    "tests/test_migration_r5.py",
    "tests/test_skill_audit.py",
    ".workspace/skills/_TEMPLATE.md",
    ".workspace/skills/workspace-skill-authoring/SKILL.md",
    "docs/README.md",
    "docs/architecture.md",
    "docs/skills.md",
    "docs/tools.md",
    "docs/next-actions.md",
    "docs/hooks-guide.md",
    "docs/hooks-catalog.md",
    "docs/docs-retrieval.md",
    "UPGRADE.md",
    ".workspace/skills/legacy-workspace-upgrade/SKILL.md",
    "tests/test_docs_consistency.py",
    "tests/test_template_sync_rollback.py",
    "tests/test_clause_lint.py",
    "tests/test_check_scripts.py",
    "scripts/local_state.py",
    "scripts/version_check.py",
    "scripts/policy_facts.py",
    "scripts/release.py",
    ".workspace/releases.json",
    "tests/test_release.py",
    "scripts/notes_index_check.py",
    "scripts/secret_scan.py",
    "docs/dsh.md",
    ".dsh/workspace-gate/plugin.js",
    ".dsh/workspace-gate/cordis.yml",
    ".dsh/workspace-gate/package.json",
    "tests/dsh_harness.mjs",
    "tests/test_dsh_wiring.py",
    "tests/test_pwsh_writes.py",
    "scripts/clause_lint.py",
    ".workspace/clauses.meta.json",
    "docs/harness-onboarding.md",
    "docs/policy-language.md",
    ".workspace/skills/workspace-repo-sync/SKILL.md",
    "tests/test_alias_audit.py",
    "tests/test_docs_index.py",
    "tests/docs_probe.json",
    ".hermes/plugins/workspace-gate/plugin.yaml",
    ".hermes/plugins/workspace-gate/__init__.py",
    ".hermes/plugins/workspace-gate/selfcheck.py",
    ".workspace/hooks/osnorm_loader.py",
    ".workspace/hooks/hook.py",
    ".workspace/hooks/init_coach.py",
    ".workspace/hooks/gate_core.py",
    ".workspace/hooks/wtarget.py",
    ".workspace/hooks/authz.py",
    ".workspace/hooks/cc_transcript.py",
    ".workspace/hooks/template_anchor.py",
    ".workspace/hooks/delegations.py",
    # Track 2：通用响应归一化（单层 clients.py + 数据驱动 profiles）。
    ".workspace/hooks/clients.py",
    ".workspace/hooks/clients/codex.json",
    ".workspace/hooks/clients/cc.json",
    ".workspace/hooks/clients/dsh.json",
    ".workspace/hooks/clients/hermes.json",
    ".codex/hooks.json",
    ".claude/settings.json",
    ".workspace/rule-clauses.json",
    "scripts/gate_status.py",
    # R6b：gate-profile 自更新 skill 的离线 helper（诊断/生成/验证）。
    "scripts/gate_profile.py",
    "tests/test_gate_status.py",
    "tests/no_git_runner.py",
    "tests/test_readme_exemption.py",
    "tests/test_git_bin.py",
    "tests/test_local_state.py",
    "tests/test_registry_freshness.py",
    "tests/test_gitignore_ensure.py",
    "tests/test_regression_ledger.py",
    # Track 1：Codex 0.177 Bash 字符串读（cat/sed -n 原文锚定）的进程级回归。
    "tests/test_hook_codex_bash.py",
    # Track 2：通用归一化契约（函数级 + 进程级）。
    "tests/test_normalize_response.py",
    "tests/test_hook_clients.py",
    # R6b：本地 profile/extends + Codex 0.177 exec/exec_command + helper 安全。
    "tests/test_gate_profile.py",
    "tests/fixtures/codex-0177-exec.json",
    "tests/fixtures/codex-0177-exec-command.json",
    # R38a：osnorm 归一化层（R38e 起 10 个脚本已迁入为唯一实现；
    # R41 起 `scripts/osnorm.py` 本体上移到 hooks 之前，理由见该处注释）
    "tests/test_osnorm_cases.json",
    "tests/test_osnorm_properties.py",
    "tests/test_osnorm_single_source.py",
    # 方案 C（三席 V7）：账本进哈希锁定 —— 抬高 count/baseline 必留 HASH-DIFF
    "tests/osnorm_allowlist.json",
    # R38f：BOM / 换行的机械统一（§3.1 的清理入口 + 它自己的契约测试）
    "scripts/encoding_guard.py",
    "tests/test_encoding_guard.py",
    # 提交前统一门禁：单一入口（阶段顺序固定），CI 治理 job 跑同一条命令
    "scripts/check_all.py",
    "scripts/main_boundary.py",
    ".workspace/skills/commit-gate/SKILL.md",
    ".workspace/skills/gate-profile/SKILL.md",
    # R46：计划侧 ↔ 事实侧互校（S1–S8）。依赖 osnorm（本表中已在其前）；`.workspace/SEQUENCE.md`
    # **刻意不进**本表 —— 研发路线图是 dev 专用，实例不该继承。
    "scripts/sequence_check.py",
    "tests/test_sequence_check.py",
]
README_EXEMPT = {"README.md", "README_EN.md"}
# The registry cannot meaningfully hash itself; build_registry skips it.
REGISTRY_SELF = ".workspace/rule-clauses.json"


def strip_marker(line: str) -> str:
    return MARKER_RE.sub("", line).rstrip()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scan_clauses(path: Path) -> dict[str, str]:
    reg: dict[str, str] = {}
    for ln in osnorm.read_text(path).splitlines():
        m = MARKER_RE.search(ln)
        if m:
            reg[m.group(1)] = strip_marker(ln)
    return reg


def verify_file_level(ws: Path, registry: dict) -> tuple[list[str], list[str]]:
    """File-hash comparison plus EXTRA detection.

    Returns (findings, info). README diffs land in info (exempt — they do
    not affect clean). EXTRA flags template-layer files that exist on disk
    but are missing from the registry (registry not regenerated after
    TEMPLATE_FILES gained an entry).
    """
    findings: list[str] = []
    info: list[str] = []
    for rel, entry in registry.items():
        p = ws / rel
        if not p.is_file():
            if rel in README_EXEMPT:
                info.append(f"[file] ABSENT {rel} (README exemption: user homepage may be removed)")
            else:
                findings.append(f"[file] MISSING {rel}")
            continue
        actual = sha256(p)
        if actual != entry.get("file_sha256"):
            if rel in README_EXEMPT:
                info.append(f"[file] HASH-DIFF {rel} (README exemption: user homepage allowed)")
            else:
                findings.append(f"[file] HASH-DIFF {rel} (direct edit or newer template version)")
    for rel in TEMPLATE_FILES:
        if rel == REGISTRY_SELF:
            continue  # never registered
        if rel not in registry and (ws / rel).exists():
            findings.append(f"[file] EXTRA {rel} (present on disk but not in registry)")
    return findings, info


def verify_clause_level(ws: Path, registry: dict) -> list[str]:
    findings: list[str] = []
    for rel, entry in registry.items():
        reg_clauses: dict[str, str] = entry.get("clauses", {})
        p = ws / rel
        if not p.is_file():
            continue  # already reported at file level
        cur = scan_clauses(p)
        for cid, text in reg_clauses.items():
            if cid not in cur:
                findings.append(f"[clause] DELETED {rel}#{cid}: {text[:60]}")
            elif cur[cid] != text:
                findings.append(f"[clause] EDITED {rel}#{cid}: registry={text[:50]} current={cur[cid][:50]}")
        for cid in cur:
            if cid not in reg_clauses:
                findings.append(f"[clause] ADDED {rel}#{cid}: {cur[cid][:60]}")
        # duplicate + reorder detection over the file's marker sequence
        ids = [m.group(1) for ln in osnorm.read_text(p).splitlines() if (m := MARKER_RE.search(ln))]
        if len(ids) != len(set(ids)):
            dupes = sorted({i for i in ids if ids.count(i) > 1})
            findings.append(f"[clause] DUPLICATE {rel}: {dupes}")
        elif [int(i[1:]) for i in ids] != sorted(int(i[1:]) for i in ids):
            findings.append(f"[clause] REORDERED {rel}: file order {ids[:12]}...")
    return findings


def verify_cross_file_ids(ws: Path, registry: dict) -> list[str]:
    """Enforce globally-unique clause IDs across all marked files.

    Clause IDs are a single global namespace (mark_rules.py assigns them
    from one global high-water mark), so the same ID must never appear in
    two different files. The per-file DUPLICATE check cannot see a
    collision that spans files; this closes that gap.
    """
    findings: list[str] = []
    owner: dict[str, str] = {}
    for rel, entry in registry.items():
        p = ws / rel
        if not p.is_file():
            continue
        for cid in entry.get("clauses", {}):
            if cid in owner:
                findings.append(f"[clause] CROSS-FILE-DUP {cid}: {owner[cid]} vs {rel}")
            else:
                owner[cid] = rel
    return findings


def verify_custom_refs(ws_root: Path, registry: dict, custom_glob: str) -> list[str]:
    findings: list[str] = []
    all_ids: set[str] = set()
    for entry in registry.values():
        all_ids.update(entry.get("clauses", {}).keys())
    for p in sorted(ws_root.glob(custom_glob)):
        rel = p.relative_to(ws_root).as_posix()
        text = osnorm.read_text(p)
        for m in OVERRIDE_RE.finditer(text):
            if m.group(1) not in all_ids:
                findings.append(f"[custom] {rel}: overrides 指向不存在的条款 {m.group(1)}（模板条款已删除或改写）")
        for m in EXTENDS_RE.finditer(text):
            if m.group(1) not in all_ids:
                findings.append(f"[custom] {rel}: extends 指向不存在的条款 {m.group(1)}")
    return findings


def verify_vs_template(ws: Path, tpl: Path, trust: bool = True) -> tuple[list[str], list[str], dict]:
    """Authoritative comparison: workspace template-layer files must be
    byte-identical to the template clone. Trust anchors the clone itself
    via git (status clean + HEAD sha) before trusting the comparison.

    Returns (findings, info, meta). A differing README lands in info
    (exemption) and does not affect clean.
    """
    findings: list[str] = []
    info: list[str] = []
    meta: dict = {}
    # anchor 0：显式降级 —— 仍做逐文件字节比对，但结果**恒不 clean**（不可声明可信）
    if not trust:
        info.append("[trust] UNANCHORED (--trust=none)：跳过 git 锚，下面只是字节比对结果，不可作为同步验收")
    # anchor 1: clone must be a git repo
    if trust and not (tpl / ".git").exists():
        findings.append("[trust] template clone has no .git — cannot anchor trust")
        return findings, info, meta
    # anchor 2: clone must be clean (no local edits to the reference itself)
    import subprocess

    if not trust:
        return _byte_compare(ws, tpl, findings, info, meta, unanchored=True)

    git_bin = os.environ.get("GIT_BIN") or "git"
    try:
        st = osnorm.run_text([git_bin, "-C", str(tpl), "status", "--porcelain"], timeout=30)
        head = osnorm.run_text([git_bin, "-C", str(tpl), "rev-parse", "HEAD"], timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        findings.append(f"[trust] git check failed on template clone: {exc}（可设置 GIT_BIN 指向 git 绝对路径）")
        return findings, info, meta
    if st.returncode != 0 or head.returncode != 0:
        detail = (st.stderr or head.stderr or "").strip()
        findings.append(f"[trust] git command failed on template clone: {detail[:200]}"
                        "（可设置 GIT_BIN 指向 git 绝对路径；信任锚不可用时不可声明 clean）")
        return findings, info, meta
    meta["template_head"] = head.stdout.strip()
    meta["template_clean"] = not st.stdout.strip()
    if st.stdout.strip():
        dirty = st.stdout.strip().splitlines()
        # only files that matter for the comparison taint the anchor
        relevant = [d for d in dirty if any(f in d for f in TEMPLATE_FILES)]
        if relevant:
            findings.append(f"[trust] template clone dirty on compared files: {relevant[:3]}")
    return _byte_compare(ws, tpl, findings, info, meta)


def _byte_compare(ws: Path, tpl: Path, findings: list[str], info: list[str],
                  meta: dict, unanchored: bool = False) -> tuple[list[str], list[str], dict]:
    """逐文件字节比对（不含 git 锚）。unanchored=True 时结论恒为不 clean。"""
    if unanchored:
        findings.append("[trust] UNANCHORED：git 锚不可用/已跳过，字节一致也不构成 clean")
    for rel in TEMPLATE_FILES:
        t, w = tpl / rel, ws / rel
        if not t.is_file():
            continue  # older template versions may lack some files
        if not w.exists():
            if rel in README_EXEMPT:
                info.append(f"[vs-template] ABSENT {rel} (README exemption: user homepage may be removed)")
            else:
                findings.append(f"[vs-template] MISSING {rel}")
        elif t.read_bytes() != w.read_bytes():
            if rel in README_EXEMPT:
                info.append(f"[vs-template] REPLACED {rel} (README exemption: user homepage allowed)")
            else:
                findings.append(f"[vs-template] TAMPERED {rel} (differs from template original)")
    return findings, info, meta


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workspace", required=True, help="workspace root to verify")
    ap.add_argument("--registry", default=None, help="rule-clauses.json path (default <workspace>/.workspace/rule-clauses.json)")
    ap.add_argument("--custom-glob", default="*.custom.md", help="glob for custom rule files")
    ap.add_argument("--vs-template", dest="vs_template", default=None, help="template clone dir: authoritative byte-compare + git trust anchor")
    ap.add_argument("--json", help="optional findings JSON output path")
    ap.add_argument("--trust", dest="trust", default="git", choices=["git", "none"],
                    help="git：用克隆的 git 锚（默认，fail-closed）；none：跳过锚但仍做逐文件字节比对，结果恒不 clean")
    args = ap.parse_args()

    ws = Path(args.workspace).resolve()
    reg_path = Path(args.registry).resolve() if args.registry else ws / ".workspace" / "rule-clauses.json"
    if not reg_path.is_file():
        print(json.dumps({"error": f"registry not found: {reg_path}"}))
        return 2
    registry = json.loads(osnorm.read_text(reg_path))

    findings: list[str] = []
    info: list[str] = []
    template_meta = {}
    if args.vs_template:
        # `~` 必须展开：不展开会被解析成 <cwd>/~/... 而报 dir not found（实测踩过）
        tpl = Path(os.path.expanduser(args.vs_template)).resolve()
        if not tpl.is_dir():
            print(json.dumps({"error": f"--vs-template dir not found: {tpl}"}))
            return 2
        vs_findings, vs_info, template_meta = verify_vs_template(ws, tpl, trust=(args.trust == "git"))
        findings += vs_findings
        info += vs_info
    ff, fi = verify_file_level(ws, registry)
    findings += ff
    info += fi
    findings += verify_clause_level(ws, registry)
    findings += verify_cross_file_ids(ws, registry)
    findings += verify_custom_refs(ws, registry, args.custom_glob)

    report = {"clean": not findings, "findings": findings, "info": info, "checked_files": list(registry), "workspace": str(ws)}
    if template_meta:
        report["template_anchor"] = template_meta
    osnorm.emit_stdout(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    if args.json:
        osnorm.write_text(Path(args.json), json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                          newline="preserve")
    return 0 if not findings else 1


if __name__ == "__main__":
    raise SystemExit(main())
