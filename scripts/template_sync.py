#!/usr/bin/env python3
"""模板分支同步：把工作区的模板层文件更新到模板仓库**指定分支**的最新提交。

与 `template-update` skill 的分工：
- 本脚本负责**机械部分**（取分支 → 比对 → 备份 → 替换 → 回写 bootstrap → 报告）；
- 语义部分（custom 引用迁移、MAJOR 逐项确认、README 处置）仍按 skill 正文执行。

默认 **dry-run**，只报告将要发生什么；`--apply` 才写盘。

用法：
  python3 scripts/template_sync.py --workspace . --ref alpha            # 分支
  python3 scripts/template_sync.py --workspace . --ref <tag>            # 标签
  python3 scripts/template_sync.py --workspace . --ref 13eeb83          # 提交
  python3 scripts/template_sync.py --workspace . --ref dev --apply --verify --json
  python3 scripts/template_sync.py --workspace . --list-refs            # 可选来源一览

退出码：0 成功 / 1 前置检查失败 / 2 写盘后校验失败
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys


import tempfile
from pathlib import Path

# 文本 I/O 与 stdio 契约的单一实现：osnorm。脚本直跑（sys.path[0]=scripts/）与被
# importlib 按文件加载两种入口都要能解析兄弟模块，所以先把脚本目录钉进 sys.path。
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import osnorm  # noqa: E402 - 依赖上面的 sys.path 注入

osnorm.configure_stdio()


def _append_text(path: Path, text: str) -> None:
    """真追加（O_APPEND）：只补行，绝不改写用户既有内容。

    `.gitignore` 规则与 MANIFEST 的 `[pruned]` 段均以 LF 追加。
    """
    osnorm.append_text(path, text)


GIT_BIN = os.environ.get("GIT_BIN") or "git"


def _run(args: list[str], **kw):
    """唯一 git 入口：GIT_BIN 解析 + 可执行缺失/受限会话的统一错误。"""
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("encoding", "utf-8")
    kw.setdefault("errors", "replace")
    try:
        return subprocess.run([GIT_BIN, *args], **kw)
    except OSError as exc:
        raise RuntimeError(f"git 无法执行（GIT_BIN={GIT_BIN}）：{exc}{_GIT_HINT}") from exc

_GIT_HINT = ("（提示：Python 子进程可能无法启动该 git —— Windows 上 msys git 在受限会话里会以 "
             "0xC0000022 失败。设置环境变量 GIT_BIN 指向可执行的 git 绝对路径，"
             "例如 GIT_BIN='C:\\Program Files\\Git\\cmd\\git.exe'。）")


def _git_failure(stderr: str) -> RuntimeError:
    low = (stderr or "").lower()
    if "c0000022" in low or "winerror" in low or "fatal error" in low or "no such file" in low:
        return RuntimeError(f"{stderr.strip()}{_GIT_HINT}")
    return RuntimeError(stderr.strip())


def git(repo: Path, *args: str, check: bool = True) -> str:
    p = _run(["-C", str(repo), *args])
    if check and p.returncode != 0:
        raise _git_failure(f"git {' '.join(args)} failed: {p.stderr}")
    return p.stdout.strip()


def _commit_exists(repo: Path, rev: str, *, runner=None) -> bool:
    """`rev` 在 repo 里能否解析到对象（不 peel、不抛异常）。

    为什么不用 `git cat-file -e <rev>^{commit}`：`^{...}` 是 peel 语法，Windows 上
    这一步失败时与「rev 不存在」完全同形（同样非零、无 stdout），上层据此判定
    「上次同步点不可得」→ 用户的 README_EN 删除被当成缺失又装回来。
    `rev-parse --verify --quiet` 只做解析（失败时 rc=1、静默），语义更窄也更好读。
    `runner` 只为单测注入，生产路径恒用 `_run`。
    """
    run = runner or _run
    try:
        proc = run(["-C", str(repo), "rev-parse", "--verify", "--quiet", str(rev)],
                   capture_output=True)
    except RuntimeError:                    # git 不可执行：当作「不可得」，由上层 fail-closed
        return False
    return getattr(proc, "returncode", 1) == 0


def template_files(worktree: Path) -> list[str]:
    """从模板分支的 verify_rules.py 读取 TEMPLATE_FILES（唯一事实源）。"""
    sys.path.insert(0, str(worktree / "scripts"))
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("tpl_verify_rules", worktree / "scripts" / "verify_rules.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)          # type: ignore[union-attr]
        return list(mod.TEMPLATE_FILES)
    finally:
        sys.path.pop(0)


def previous_template_files(tpl: Path, prev_commit: str | None) -> list[str]:
    """读取上次同步点记录的 TEMPLATE_FILES，用于识别上游已删除的文件。"""
    if not prev_commit:
        return []
    blob = _run(["-C", str(tpl), "show", f"{prev_commit}:scripts/verify_rules.py"],
                          capture_output=True, text=True)
    if blob.returncode != 0:
        return []
    m = re.search(r"TEMPLATE_FILES\s*=\s*\[(.*?)\n\]", blob.stdout, re.S)
    return re.findall(r'"([^"]+)"', m.group(1)) if m else []


def policy_version(path: Path) -> str:
    try:
        m = re.search(r"模板政策版本：`([0-9]+\.[0-9]+\.[0-9]+)`", osnorm.read_text(path))
        return m.group(1) if m else "unknown"
    except OSError:
        return "unknown"


def clause_ids(registry: Path) -> set[str]:
    try:
        data = json.loads(osnorm.read_text(registry))
    except Exception:
        return set()
    if isinstance(data, dict):
        for key in ("clauses", "ids", "clause_ids"):
            if isinstance(data.get(key), list):
                return {c if isinstance(c, str) else c.get("id") for c in data[key] if c}
    return set()


def dangling_custom(ws: Path, new_ids: set[str]) -> list[dict]:
    out = []
    for p in sorted(ws.glob("*.custom.md")):
        for i, line in enumerate(osnorm.read_text(p).splitlines(), 1):
            for m in re.finditer(r"(overrides|extends)\s*:\s*(R\d+)", line):
                if m.group(2) not in new_ids:
                    out.append({"file": p.name, "line": i, "ref": m.group(2), "kind": m.group(1)})
    return out


USER_SKILL_REGISTER = "skills/REGISTRY.md"
USER_SKILL_LOCK = "skills/REGISTRY.lock.json"
INSTANCE_SKILL_REGISTRIES = {
    "workspace-user": (USER_SKILL_REGISTER, USER_SKILL_LOCK),
    "workspace-auxiliary": (".workspace/skills-local/REGISTRY.md", ".workspace/skills-local/REGISTRY.lock.json"),
}
GENERATED = (USER_SKILL_REGISTER, "notes/INDEX.md", "notes/_INVERTED.md",
             "docs/.index.json", "docs/.aliases.json")
SKILL_REGISTRY_SKELETONS = tuple(rel for pair in INSTANCE_SKILL_REGISTRIES.values() for rel in pair)


def _has_instance_skill_data(ws: Path, kind: str, pair: tuple[str, str]) -> bool:
    """Preserve both instance files when either side contains records."""
    from skill_audit import read_lock

    register = ws / pair[0]
    try:
        if read_lock(kind, create=True, workspace=ws):
            return True
        if not register.is_file():
            return False
        text = osnorm.read_text(register)
        if re.search(rf"^\|[^\n]*\|\s*{re.escape(kind)}\s*\|", text, re.M):
            return True
        # A partially edited registry can still contain records worth recovering.
        if re.search(r"^## 登记（0*[1-9]\d* 项）", text, re.M):
            return True
        _, header, body = text.partition("| 名称 | 描述 | 关键词 | 类型 | 状态 | 入口 |\n")
        if header:
            for line in body.splitlines():
                line = line.strip()
                if line and not line.startswith("|"):
                    break
                if line.startswith("|") and not re.fullmatch(r"\|(?:-+\|){6}", line):
                    return True
        return False
    except (OSError, ValueError):
        # Unreadable or damaged instance data needs recovery, so retain the pair.
        return True


def _registry_has_foreign_namespaces(path: Path) -> bool:
    """检查旧混合 REGISTRY 中 workspace-skills 之外的用户数据。

    `skill_audit.py --sync-registry` 只会重建 workspace-skills 那一节与它的计数，
    所以只要表里还有 `| \\`other-ns\\` |` 这样的行，删掉这个文件就再也重建不出来。
    """
    try:
        text = osnorm.read_text(path)
    except OSError:
        return False
    for line in text.splitlines():
        m = re.match(r"^\|\s*`([^`]+)`\s*\|", line)
        # 精确比较：`workspace-skills-local` 等本地层命名空间**不是**模板原生命名空间，
        # 用 startswith 会把它们当成自己人 → purge 静默删掉用户登记（正是要防的事）。
        if m and m.group(1) != "workspace-skills":
            return True
    # 纵深：本地层节里只要有数据行，也算用户数据（根表行被手删时仍不会误删）
    sec = re.search(r"## 本地层入口[^\n]*\n(?:.*\n)*?(?=\n## |\Z)", text)
    if sec and re.search(r"^\|\s*[^|\s]", sec.group(0), re.M):
        rows = [ln for ln in sec.group(0).splitlines() if ln.startswith("|") and "---" not in ln]
        if len(rows) > 2:                     # 表头 + 分隔行之后还有内容
            return True
    return False


def _rollback(ws: Path, backup: Path, purge_generated: bool = False, *,
              preserve_instance_registries: bool = True, output=None) -> int:
    """按 MANIFEST 回滚：先放回 replaced，再删除 added，最后恢复 preserved。

    手动回滚默认按当前实例状态保护登记数据与无效锁原字节；同步失败的自动回滚
    传 preserve_instance_registries=False，仅按本次备份恢复同步前状态，避免把
    同一次事务刚写出的登记行或空锁误判为实例既有数据。
    """
    man = backup / "MANIFEST.txt"
    if not man.is_file():
        print(f"缺少 MANIFEST.txt：{man}", file=sys.stderr)
        return 2
    sec, buf = {}, []
    protected = set()
    if preserve_instance_registries:
        for kind, pair in INSTANCE_SKILL_REGISTRIES.items():
            if _has_instance_skill_data(ws, kind, pair):
                protected.update(pair)
    kept = set()
    for line in osnorm.read_text(man).splitlines():
        if line.startswith("[") and line.endswith("]"):
            if sec:
                pass
            cur = line[1:-1]
            sec.setdefault(cur, [])
            buf = sec[cur]
        elif line.strip() and not line.startswith("#") and buf is not None:
            rel = line.strip()
            if rel in protected:
                kept.add(rel)
            else:
                buf.append(rel)
    restored = 0
    for rel in sec.get("replaced", []):
        src = backup / rel
        if src.is_file():
            dst = ws / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored += 1
    removed = 0
    for rel in sec.get("added", []):
        tgt = ws / rel
        if tgt.is_file():
            tgt.unlink()
            removed += 1
            parent = tgt.parent
            while parent != ws and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
    for rel in sec.get("pruned", []):          # --prune 删掉的上游旧文件：放回
        src = backup / rel
        if src.is_file():
            dst = ws / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored += 1
    for rel in sec.get("preserved", []):
        src = backup / rel
        if src.is_file():
            dst = ws / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    purged, snapshotted = [], []
    if purge_generated:
        for rel in GENERATED:
            tgt = ws / rel
            if not tgt.is_file() or (backup / rel).is_file():
                continue
            # REGISTRY 里可能已有用户自己的命名空间（例如 skills/个人库、本地层）：
            # 那是任何脚本都重建不出来的内容，purge 不能静默删掉。
            if rel in protected or (rel == USER_SKILL_REGISTER
                                    and ((ws / USER_SKILL_LOCK).is_file()
                                         or _registry_has_foreign_namespaces(tgt))):
                kept.add(rel)
                continue
            dst = backup / "purged" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tgt, dst)
            snapshotted.append(rel)
            tgt.unlink()
            purged.append(rel)
            parent = tgt.parent
            while parent != ws and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
    print(f"回滚完成：放回 {restored}，删除本次新增 {removed}，源 {backup}", file=output)
    if purged:
        print("已清除引导期生成（升级前不存在）:", ", ".join(purged), file=output)
        if snapshotted:
            print("  清除前快照:", ", ".join(str(backup / "purged" / r) for r in snapshotted),
                  file=output)
            print("  需要找回: 从上面的快照目录复制回工作区，或按工作区自己的重建流程重生成",
                  file=output)
    elif not purge_generated:
        print("提示：清除 MANIFEST 未记录的引导期生成文件可加 --purge-generated", file=output)
    if kept:
        print("保留未清除（工作区自有登记）:", ", ".join(sorted(kept)),
              file=output)
    return 0


IGNORE_LINES = (".workspace/.hook-state/", ".workspace/.local/")


def ensure_ignore_lines(ws: Path) -> list[str]:
    """把本机状态目录写进 `.gitignore`（只追加缺失行，不改用户既有内容）。

    `.gitignore` 是用户所有的文件，**不**进 `TEMPLATE_FILES`（同步不能整文件覆盖）；
    所以由同步流程做「缺则追加」，并把结果回报给用户。
    """
    path = Path(ws) / ".gitignore"
    try:
        existing = osnorm.read_text(path, errors="replace") if path.is_file() else ""
    except OSError as exc:
        return [], f"读取失败：{exc}"
    lines = {ln.strip() for ln in existing.splitlines()}
    missing = [ln for ln in IGNORE_LINES if ln not in lines]
    if not missing:
        return [], None
    try:
        prefix = "" if (not existing or existing.endswith("\n")) else "\n"
        _append_text(path, prefix + "".join(ln + "\n" for ln in missing))
    except OSError as exc:
        return [], f"写入失败：{exc}"
    return missing, None


def encoding_report(ws: Path) -> dict | None:
    """同步收尾的编码自检：只**报告**，绝不改用户文件（一键命令交给用户）。

    `--check --json` 取机器可读结果；脚本不存在（旧工作区）或起不来就返回 None。
    子进程只给 `capture_output`、自己按 UTF-8 解码字节——被调的是**目标工作区**里那份
    `encoding_guard.py`（旧工作区可能是旧版本，不一定接受 text/encoding 关键字），所以这里
    刻意不借用本进程的 osnorm 子进程契约。
    """
    guard = ws / "scripts" / "encoding_guard.py"
    if not guard.is_file():
        return None
    try:
        p = subprocess.run([sys.executable, "-B", str(guard), "--check",
                            "--root", str(ws), "--json"],
                           cwd=str(ws), capture_output=True)
    except OSError:
        return None
    raw = (p.stdout or b"").decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    findings = data.get("findings") or []
    return {
        "scanned": data.get("scanned"),
        "files": len(findings),
        "first": [f.get("path") for f in findings[:5]],
        "fix": "python3 scripts/encoding_guard.py --fix" if findings else "",
    }


def _runtime_migration_report(ws: Path) -> dict:
    """同步后的运行时迁移待办：只读识别，绝不调用 `--migrate-init` 的写路径。

    `pending` 只表示共享旧字段或本机未绑定仍在，必须由用户确认后显式调用
    `--migrate-init` 的 `--apply`；template_sync 不迁移、不删除旧字段，也不把
    `python_mode_preserved=true` 解读成“已迁移”。
    """
    out = {
        "pending": False,
        "legacy_bootstrap_python": False,
        "legacy_bootstrap_gate": False,
        "certification_state": "unavailable",
        "runtime_migration_pending": False,
        "dry_run": "python3 scripts/workspace_preflight.py --migrate-init --json",
        "auto_migrate": False,
        "note": "status-only：同步不迁移；显式 --apply 须用户确认",
    }
    try:
        boot = json.loads(osnorm.read_text(ws / ".workspace" / "bootstrap.json", bom=True))
    except (OSError, ValueError):
        boot = {}
    out["legacy_bootstrap_python"] = isinstance(boot.get("python"), dict)
    out["legacy_bootstrap_gate"] = "gate" in boot

    preflight = ws / "scripts" / "workspace_preflight.py"
    if preflight.is_file():
        try:
            proc = osnorm.run_text([sys.executable, "-B", str(preflight),
                                    "--check-initialized", "--json"],
                                   cwd=str(ws), errors="replace")
        except OSError:
            proc = None
        if proc is not None:
            try:
                cert = json.loads(proc.stdout or "")
            except ValueError:
                cert = None
            if isinstance(cert, dict) and cert.get("state") in (
                    "initialized", "uninitialized", "error"):
                out["certification_state"] = cert["state"]
                out["runtime_migration_pending"] = any(
                    isinstance(action, dict)
                    and action.get("id") == "runtime_migration_pending"
                    for action in (cert.get("next_actions") or []))
    out["pending"] = bool(out["legacy_bootstrap_python"]
                          or out["legacy_bootstrap_gate"]
                          or out["runtime_migration_pending"])
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--ref", "--branch", dest="ref", default=None,
                    help="分支 / 标签 / 提交；缺省用工作区 bootstrap 记录的分支，再缺省 main")
    ap.add_argument("--remote", default="origin")
    ap.add_argument("--template", default=os.environ.get("TEMPLATE_DIR"))
    ap.add_argument("--clone-url", default=None, help="模板克隆不存在时按此 URL 浅克隆")
    ap.add_argument("--list-refs", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--keep-readme", action="store_true")
    ap.add_argument("--prune", action="store_true",
                    help="删除「上次同步有、本次模板已移除」的模板层文件（先备份）")
    ap.add_argument("--purge-generated", action="store_true",
                    help="回滚时一并删除升级前不存在的生成文件（REGISTRY/notes 索引/docs 索引）")
    ap.add_argument("--git", dest="git_bin", default=None,
                    help="git 可执行文件绝对路径（优先级：--git > GIT_BIN > PATH）")
    ap.add_argument("--rollback", default=None, metavar="BACKUP_DIR",
                    help="按备份目录的 MANIFEST.txt 回滚（放回 replaced、删除 added）")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--keep-on-fail", action="store_true",
                    help="verify 未通过时保留已写入的结果（默认自动回滚到同步前）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if getattr(a, "git_bin", None):
        global GIT_BIN
        GIT_BIN = a.git_bin

    ws = Path(a.workspace).expanduser().resolve()
    boot_path = ws / ".workspace" / "bootstrap.json"
    if not boot_path.is_file():
        osnorm.emit_stdout(json.dumps({"error": "not-a-workspace", "workspace": str(ws)}, ensure_ascii=False) + "\n")
        return 1
    if a.rollback or (a.apply and not a.list_refs):
        from skill_audit import SkillRegistryLockError, skill_registry_lock

        try:
            with skill_registry_lock(ws):
                return _sync(a, ws, boot_path)
        except SkillRegistryLockError as exc:
            if a.json:
                osnorm.emit_stdout(json.dumps({"error": exc.code, "detail": str(exc)},
                                              ensure_ascii=False) + "\n")
            else:
                print(exc, file=sys.stderr)
            return 1
    return _sync(a, ws, boot_path)


def _sync(a: argparse.Namespace, ws: Path, boot_path: Path) -> int:
    if a.rollback:
        return _rollback(ws, Path(a.rollback).expanduser().resolve(), a.purge_generated)

    boot = json.loads(osnorm.read_text(boot_path, bom=True))
    tpl_sec = boot.get("template") or {}

    # 模板克隆：显式参数 > TEMPLATE_DIR > bootstrap 记录的本地克隆 > 默认路径
    cand = a.template or tpl_sec.get("local_clone") or "~/Github/WorkspaceTemplate"
    tpl = Path(cand).expanduser().resolve()
    url = a.clone_url or tpl_sec.get("source_repo")
    if not (tpl / ".git").exists():
        if not url:
            osnorm.emit_stdout(json.dumps({"error": "template-clone-missing", "template": str(tpl),
                              "hint": "给 --template 或 --clone-url"}, ensure_ascii=False) + "\n")
            return 1
        tpl.parent.mkdir(parents=True, exist_ok=True)
        # 本地目录当 URL 时统一转 file:// URL：Git for Windows 会把 `D:\wt\ws` 这类裸盘符路径
        # 交给 MSYS 路径转换，结果 dest 变成 `/d/wt/ws` 而失败（CI Windows 上就是这么红的）。
        if os.path.isdir(os.path.expanduser(url)):
            url = Path(url).expanduser().resolve().as_uri()
        p = _run(["clone", "--quiet", url, str(tpl)], capture_output=True, text=True)
        if p.returncode != 0:
            osnorm.emit_stdout(json.dumps({"error": "clone-failed", "url": url, "stderr": p.stderr.strip()[:300]},
                             ensure_ascii=False) + "\n")
            return 1

    if a.fetch:
        git(tpl, "fetch", "--all", "--prune", "--tags")

    if a.list_refs:
        branches = git(tpl, "for-each-ref", "--format=%(refname:short)", "refs/remotes", "refs/heads", "refs/tags")
        refs = set()
        for b in branches.splitlines():
            b = b.strip()
            if not b or b.endswith("/HEAD") or b == a.remote:
                continue
            refs.add(b.split("/", 1)[1] if b.startswith(f"{a.remote}/") else b)
        refs = sorted(refs)
        osnorm.emit_stdout(json.dumps({"refs": refs}, ensure_ascii=False) + "\n")
        return 0

    wanted = a.ref or tpl_sec.get("last_synced_branch") or "main"
    candidates = [f"{a.remote}/{wanted}", wanted]
    resolved = None
    for c in candidates:
        if _run(["-C", str(tpl), "rev-parse", "--verify", "{}^0".format(c)],
                          capture_output=True).returncode == 0:
            resolved = c
            break
    if resolved is None:
        osnorm.emit_stdout(json.dumps({"error": "ref-not-found", "ref": wanted,
                          "hint": "用 --list-refs 看可选来源"}, ensure_ascii=False) + "\n")
        return 1
    kind = git(tpl, "cat-file", "-t", resolved)
    commit = git(tpl, "rev-parse", f"{resolved}^0")
    ref = resolved

    tmp = Path(tempfile.mkdtemp(prefix="tplsync-"))
    wt = tmp / "wt"
    try:
        git(tpl, "worktree", "add", "--detach", str(wt), commit)
    except RuntimeError as exc:
        # 受限沙箱可读模板对象库、但禁止写 `<tpl>/.git/worktrees`。这时在临时目录做
        # 本地 clone 快照；仍只解析同一 commit，不联网，也不触碰模板工作树。
        if "read-only file system" not in str(exc).lower():
            raise
        shutil.rmtree(wt, ignore_errors=True)
        p = _run(["clone", "--quiet", "--no-checkout", str(tpl), str(wt)])
        if p.returncode != 0:
            raise _git_failure(f"git clone snapshot failed: {p.stderr}") from exc
        git(wt, "checkout", "--quiet", "--detach", commit)
    try:
        files = template_files(wt)
        split_skills = ".workspace/skills/REGISTRY.lock.json" in files
        before = policy_version(ws / "AGENT_RULES.md")
        after = policy_version(wt / "AGENT_RULES.md")
        old_ids = clause_ids(ws / ".workspace" / "rule-clauses.json")
        new_ids = clause_ids(wt / ".workspace" / "rule-clauses.json")

        # README 处置：显式 --keep-readme 恒保留；否则「工作区 README 与上次同步点不同」视为用户首页，保留
        prev_commit = (boot.get("template") or {}).get("last_synced_commit")
        readme_is_local = False
        if prev_commit and _commit_exists(tpl, str(prev_commit)):
            for name in ("README.md", "README_EN.md"):
                cur = ws / name
                if not cur.is_file():
                    continue
                blob = _run(["-C", str(tpl), "show", f"{prev_commit}:{name}"],
                                      capture_output=True)
                if blob.returncode == 0 and blob.stdout and blob.stdout != cur.read_bytes():
                    readme_is_local = True

        prev_files = previous_template_files(tpl, (boot.get("template") or {}).get("last_synced_commit"))
        removed_upstream = sorted(set(prev_files) - set(files))
        if split_skills:
            # Seed newly introduced instance-owned files from the template once.
            files.extend(rel for rel in SKILL_REGISTRY_SKELETONS
                         if (wt / rel).is_file() and not (ws / rel).exists()
                         and not (ws / rel).is_symlink()
                         and osnorm.is_within(str((ws / rel).parent), str(ws)))
        changed, missing, skipped = [], [], []
        for rel in files:
            src, dst = wt / rel, ws / rel
            if not src.is_file():
                missing.append(rel)
                continue
            if rel in ("README.md", "README_EN.md") and (a.keep_readme or readme_is_local):
                # 只保用户已有的首页；README_EN 缺失时仍安装（否则 verify 报 MISSING）
                # README.md 恒保留；README_EN 缺失时：用户首页已本地化（readme_is_local）就视为用户主动删除，
                # 不装回来（verify_rules 对豁免文件缺失只报 info，不再报 MISSING）
                if rel == "README.md" or (ws / rel).is_file() or readme_is_local:
                    skipped.append(rel)
                    continue
            if not dst.is_file() or src.read_bytes() != dst.read_bytes():
                changed.append(rel)

        report = {"requested_ref": wanted, "resolved_ref": ref, "ref_kind": kind, "commit": commit,
                  "removed_upstream": removed_upstream, "pruned": [],
                  "readme_kept": readme_is_local or a.keep_readme,
                  "version_before": before, "version_after": after,
                  "template_files": len(files),
                  "changed": changed, "skipped": skipped,
                  "identical": len(files) - len(changed) - len(missing) - len(skipped),
                  "missing_in_template": missing,
                  "clauses_added": sorted(new_ids - old_ids),
                  "clauses_removed": sorted(old_ids - new_ids),
                  "custom_dangling": dangling_custom(ws, new_ids) if new_ids else [],
                  "apply": bool(a.apply)}
        report["runtime_migration"] = _runtime_migration_report(ws)

        if not a.apply:
            if a.json:
                osnorm.emit_stdout(json.dumps(report, ensure_ascii=False) + "\n")
            else:
                print(f"[dry-run] {ref}({kind})@{commit[:8]}  {before} → {after}")
                print(f"将替换 {len(changed)} 个文件（共 {len(files)}）")
                for c in changed:
                    print("  ~", c)
                if removed_upstream:
                    print("上游已移除（加 --prune 才会删除本地副本）:", ", ".join(removed_upstream))
                if report["clauses_removed"]:
                    print("条款删除:", ", ".join(report["clauses_removed"]))
                if report["custom_dangling"]:
                    osnorm.emit_stdout("custom 悬空引用: " + json.dumps(report["custom_dangling"], ensure_ascii=False) + "\n")
                if report["runtime_migration"]["pending"]:
                    print("运行时迁移待办（status-only，不自动迁移）:",
                          report["runtime_migration"]["dry_run"])
            return 0

        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = Path(tempfile.mkdtemp(prefix=f"backup-{stamp}-", suffix="-sync",
                                      dir=ws / ".workspace"))
        replaced, added = [], []
        refresh = []
        generated = []
        if "scripts/skill_audit.py" in files and (wt / "scripts/skill_audit.py").is_file():
            refresh.append(("scripts/skill_audit.py", "--sync-registry"))
            if split_skills:
                aux_register = ".workspace/skills-local/REGISTRY.md"
                if aux_register not in files:
                    generated.append(aux_register)
            else:
                generated.extend(("skills/REGISTRY.md", "TOOLS.md"))
        if ("scripts/docs_index.py" in files and (wt / "scripts/docs_index.py").is_file()
                and (wt / "docs").is_dir()):
            refresh.append(("scripts/docs_index.py", "build"))
            generated.append("docs/.index.json")
        for rel in dict.fromkeys([*files, *generated]):
            src_dst = ws / rel
            if src_dst.is_file():
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_dst, backup / rel)
                replaced.append(rel)
            else:
                added.append(rel)
        for extra in ("AGENT_RULES.custom.md", "HERMES.custom.md", ".workspace/bootstrap.json"):
            p = ws / extra
            if p.is_file():
                (backup / extra).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, backup / extra)

        preserved = [x for x in ("AGENT_RULES.custom.md", "HERMES.custom.md",
                                 ".workspace/bootstrap.json") if (backup / x).is_file()]
        osnorm.write_text(
            backup / "MANIFEST.txt",
            "# template_sync backup manifest\n"
            f"# ref={wanted} commit={commit} {before}->{after}\n"
            "[replaced]\n" + "\n".join(replaced) + "\n"
            "[added]\n" + "\n".join(added) + "\n"
            "[preserved]\n" + "\n".join(preserved) + "\n", newline="lf")

        boot_path = ws / ".workspace" / "bootstrap.json"
        boot_before = json.loads(osnorm.read_text(boot_path, bom=True))
        python_before = json.dumps(boot_before.get("python"), sort_keys=True)
        gate_before = json.dumps(boot_before.get("gate"), sort_keys=True)

        def _apply_changes() -> list[str]:
            """真正落盘的部分：任一异常都交给外层回滚，不留半套状态。"""
            done: list[str] = []
            for rel in files:
                src = wt / rel
                if not src.is_file() or rel in skipped:
                    continue
                dst = ws / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                done.append(rel)

            dropped: list[str] = []
            if a.prune and removed_upstream:
                for rel in removed_upstream:
                    tgt = ws / rel
                    if not tgt.exists():
                        continue
                    bak = backup / rel
                    bak.parent.mkdir(parents=True, exist_ok=True)
                    if tgt.is_dir():
                        shutil.copytree(tgt, bak, dirs_exist_ok=True)
                        shutil.rmtree(tgt)
                    else:
                        shutil.copy2(tgt, bak)
                        tgt.unlink()
                        parent = tgt.parent
                        while parent != ws and parent.is_dir() and not any(parent.iterdir()):
                            parent.rmdir()
                            parent = parent.parent
                    dropped.append(rel)
                report["pruned"] = dropped
                if dropped:
                    _append_text(backup / "MANIFEST.txt", "[pruned]\n" + "\n".join(dropped) + "\n")

            boot = json.loads(osnorm.read_text(boot_path, bom=True))
            tpl_sec = boot.setdefault("template", {})
            tpl_sec["current_policy_version"] = after
            tpl_sec["last_synced_at"] = dt.date.today().isoformat()
            tpl_sec["last_synced_ref"] = wanted
            if kind in ("commit", "tag"):             # 分支、标签或裸提交：记 requested ref
                tpl_sec["last_synced_branch"] = wanted
            tpl_sec["last_synced_commit"] = commit
            if split_skills:
                roots = boot.setdefault("skills", {}).setdefault("registered_roots", [])
                if "workspace-skills" not in roots:
                    roots.append("workspace-skills")
            osnorm.write_text(boot_path, json.dumps(boot, ensure_ascii=False, indent=2) + "\n",
                              newline="lf")
            for script, option in refresh:
                cmd = [sys.executable, "-B", str(ws / script), option]
                if split_skills and script == "scripts/skill_audit.py":
                    # Use the installed engine under the parent's lock. Its CLI
                    # would acquire the same lock again and block the refresh.
                    cmd = [sys.executable, "-B", "-c",
                           "import sys\n"
                           "sys.path.insert(0, 'scripts')\n"
                           "from skill_audit import sync_registry\n"
                           "sys.exit(sync_registry(False))\n"]
                result = osnorm.run_text(cmd, cwd=ws, errors="replace")
                if result.returncode != 0:
                    raise RuntimeError(f"{script} {option} (rc={result.returncode}): "
                                       f"{(result.stderr or result.stdout).strip()}")
            report["refreshed"] = [script for script, _ in refresh]
            return done

        try:
            copied = _apply_changes()
        except Exception as exc:  # noqa: BLE001 —— 写盘中途失败必须回到同步前
            print(f"同步失败：{exc}", file=sys.stderr)
            # This backup predates the refresh, including any rows generated by this apply.
            rb = _rollback(ws, backup, preserve_instance_registries=False, output=sys.stderr if a.json else None)
            report["auto_rollback"] = {"reason": f"exception: {exc}", "rollback_rc": rb}
            report["copied"] = []
            if a.json:
                osnorm.emit_stdout(json.dumps(report, ensure_ascii=False) + "\n")
            if rb != 0:
                print(f"回滚也失败（rc={rb}）：按 {backup}/MANIFEST.txt 手工恢复", file=sys.stderr)
                return 4
            print(f"已自动回滚（backup={backup}）", file=sys.stderr)
            return 3

        python_after = json.dumps(json.loads(osnorm.read_text(boot_path, bom=True)).get("python"),
                                  sort_keys=True)
        report["python_mode_preserved"] = (python_before == python_after)
        # §15：同步不得改写本机的 gate 接线结论（运行期事实不是模板事实）
        gate_after = json.dumps(json.loads(osnorm.read_text(boot_path, bom=True)).get("gate"),
                                sort_keys=True)
        report["gate_preserved"] = (gate_before == gate_after)
        report["runtime_migration"] = _runtime_migration_report(ws)
        report.update({"backup": str(backup), "copied": copied,
                       "bootstrap": {"current_policy_version": after,
                                     "last_synced_ref": wanted,
                                     "last_synced_commit": commit}})
        # `.gitignore` 不在 TEMPLATE_FILES（用户所有）：缺本机状态目录时只追加缺失行
        added_ignore, ignore_err = ensure_ignore_lines(ws)
        if added_ignore:
            report["gitignore_added"] = added_ignore
        if ignore_err:
            report["gitignore_error"] = ignore_err
            print(f"警告：.gitignore 未能写入（{ignore_err}）；请手工补 "
                  f"{' / '.join(IGNORE_LINES)}", file=sys.stderr)

        verify = None
        if a.verify:
            out_json = ws / ".workspace" / ".verify-tmp.json"
            try:
                p = osnorm.run_text([sys.executable, "-B", str(ws / "scripts" / "verify_rules.py"),
                                     "--workspace", str(ws), "--vs-template", str(wt),
                                     "--json", str(out_json)],
                                    cwd=ws, errors="replace")
            except Exception as exc:  # noqa: BLE001 —— 校验器本身起不来也算同步失败
                rb = _rollback(ws, backup, preserve_instance_registries=False, output=sys.stderr if a.json else None)
                report["auto_rollback"] = {"reason": f"verify-exception: {exc}", "rollback_rc": rb}
                print(f"verify 无法运行：{exc}", file=sys.stderr)
                if a.json:
                    osnorm.emit_stdout(json.dumps(report, ensure_ascii=False) + "\n")
                if rb != 0:
                    print(f"回滚也失败（rc={rb}）：按 {backup}/MANIFEST.txt 手工恢复", file=sys.stderr)
                    return 4
                print(f"已自动回滚（backup={backup}）", file=sys.stderr)
                return 3
            try:
                verify = json.loads(osnorm.read_text(out_json))
            except Exception:
                verify = {"raw": (p.stdout or p.stderr)[:400]}
            finally:
                out_json.unlink(missing_ok=True)
            report["verify"] = {"clean": verify.get("clean"), "findings": verify.get("findings", [])[:10]}
            if not verify.get("clean") and not a.keep_on_fail:
                # 校验不通过 = 这次同步没有产出可用的工作区：回到同步前，而不是留一套半对的状态
                rb = _rollback(ws, backup, preserve_instance_registries=False, output=sys.stderr if a.json else None)
                report["auto_rollback"] = {"reason": "verify-not-clean", "rollback_rc": rb}
                if rb != 0:
                    print(f"verify 未通过且回滚失败（rc={rb}）：按 {backup}/MANIFEST.txt 手工恢复",
                          file=sys.stderr)
                    if a.json:
                        osnorm.emit_stdout(json.dumps(report, ensure_ascii=False) + "\n")
                    return 4
                print(f"verify 未通过，已自动回滚（backup={backup}）；"
                      f"要用当前结果请加 --keep-on-fail", file=sys.stderr)
                if a.json:
                    osnorm.emit_stdout(json.dumps(report, ensure_ascii=False) + "\n")
                return 2

        # 编码收尾：只报告，不改用户文件（§3.1 机械统一：清理权留给用户一条命令）
        enc = encoding_report(ws)
        if enc is not None:
            report["text_encoding"] = enc

        if a.json:
            osnorm.emit_stdout(json.dumps(report, ensure_ascii=False) + "\n")
        else:
            print(f"{ref}({kind})@{commit[:8]}  {before} → {after}；替换 {len(copied)} 个文件")
            print("备份:", backup)
            if report["refreshed"]:
                print("已刷新:", ", ".join(report["refreshed"]))
            if report["pruned"]:
                print("已删除上游移除的文件:", ", ".join(report["pruned"]))
            if report["runtime_migration"]["pending"]:
                print("运行时迁移待办（status-only，不自动迁移）:",
                      report["runtime_migration"]["dry_run"])
            if a.verify:
                print("verify clean:", (verify or {}).get("clean"))
            if enc and enc["files"]:
                print(f"文本编码：{enc['files']} 个文件有 BOM/换行问题（未自动改）→ {enc['fix']}")
                print("  受影响（前 5）：", ", ".join(enc["first"]))
        return 0 if (not a.verify or (verify or {}).get("clean")) else 2
    finally:
        _run(["-C", str(tpl), "worktree", "remove", "--force", str(wt)],
                       capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
