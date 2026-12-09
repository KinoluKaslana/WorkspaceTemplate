#!/usr/bin/env python3
"""WorkspaceTemplate release transaction (stdlib only; dry-run by default)."""
from __future__ import annotations
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# 文本 I/O、子进程解码与 stdio 契约的单一实现：osnorm。脚本直跑（sys.path[0]=scripts/）
# 与被 importlib 按文件加载两种入口都要能解析兄弟模块，所以先把脚本目录钉进 sys.path。
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
if Path(__file__).with_name("dev_version.py").is_file():
    import dev_version
    import plan_data
else:
    dev_version = plan_data = None
import osnorm  # noqa: E402 - 依赖上面的 sys.path 注入

def _utf8_stdio() -> None:
    """stdio 契约的唯一实现在 osnorm（旧名保留：`tests/test_windows_compat` 直接调它）。"""
    osnorm.configure_stdio()


_utf8_stdio()


def _child_env() -> dict[str, str]:
    """子进程环境：强制 Python 子进程用 UTF-8 读写（否则 Windows 上按 locale 编码）。"""
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env

_CST = timezone(timedelta(hours=8))


def _today() -> date:
    """项目日期以 Asia/Shanghai（UTC+8，无夏令时）为准。

    CI runner 的本地日期是 UTC；在 CST 00:00–08:00 之间，`date.today()` 会比账本
    最后一条的 CST 日期早一天，触发「ledger dates must be chronological」误报。
    固定 UTC+8 后，本地与 CI 得到同一天，账本时序判断不再依赖 runner 时区。
    """
    return datetime.now(_CST).date()


ROOT = Path(__file__).resolve().parent.parent
LEDGER = Path(".workspace/releases.json")
# dev 账本与主账本**物理分离**：dev 版本是四段 `NN.X.Y.Z`（NN=迭代轮次，X.Y.Z=预计发布的
# 正式版本），不是政策版本。写 dev 绝不碰 releases.json / AGENT_RULES.md / bootstrap.json，
# 因此 version_check 的三方对账（政策头 / CHANGELOG / bootstrap）在 dev 发版后依旧只认三段。
DEV_LEDGER = Path(".workspace/release_dev.json")
DEV_CHANGELOG = Path("CHANGELOG_DEV.md")
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
# 四段版本：四段都禁前导零，NN 从 1 起（`0.x.y.z` 不是合法轮次）。
SEMVER_DEV = re.compile(r"^([1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
# 首个 dev 账本条目收录 R35–R44（用户裁决），故空账本时的基线轮次为 44：
# `--dev` 不带参数时派生 `44.<当前政策版本>`，即 44.3.8.0。
DEV_ROUND_BASE = 44
DEV_DEFAULT_SUMMARY = "（未提供 --summary：本轮 dev 条目正文待人工补充）"
POLICY_RE = re.compile(r"模板政策版本：`\d+\.\d+\.\d+`")
POLICY_VAL_RE = re.compile(r"模板政策版本：`(\d+\.\d+\.\d+)`")
MUTABLE = ("AGENT_RULES.md", "CHANGELOG.md", ".workspace/bootstrap.json",
           ".workspace/releases.json", ".workspace/rule-clauses.json", "README.md",
           "README_EN.md", "docs/architecture.md", "docs/skills.md", "docs/tools.md",
           "docs/.index.json")
# dev 事务的写盘面：**只有** dev 变更日志与 dev 账本属于本事务自己的事实；
# 其余条目是「必须跟着刷新」的派生/登记文件（生成块、docs 索引、注册表），
# 它们被写只是因为计数或哈希变了，不是 dev 版本的信息落点。
DEV_MUTABLE = ("CHANGELOG_DEV.md", ".workspace/release_dev.json",
               ".workspace/SEQUENCE.json", ".workspace/SEQUENCE.md",
               ".workspace/rule-clauses.json", "README.md", "README_EN.md",
               "docs/architecture.md", "docs/skills.md", "docs/tools.md",
               "docs/.index.json")

class ReleaseError(RuntimeError): pass

def run(cmd, root=ROOT):
    p = osnorm.run_text(cmd, cwd=root, errors="replace", env=_child_env())
    if p.returncode:
        raise ReleaseError(f"命令失败 ({p.returncode}): {' '.join(cmd)}\n{(p.stdout+p.stderr).strip()}")
    if p.stdout.strip(): print(p.stdout.rstrip())
    return p.stdout

def version_tuple(value):
    m = SEMVER.fullmatch(value or "")
    if not m: raise ReleaseError(f"非法 semver: {value!r}（须为 X.Y.Z）")
    return tuple(map(int, m.groups()))

def load_ledger(root=ROOT):
    try: data = json.loads(osnorm.read_text(root / LEDGER))
    except (OSError, json.JSONDecodeError) as exc: raise ReleaseError(f"发版账本不可读: {exc}") from exc
    if not isinstance(data, list) or not data: raise ReleaseError("releases.json 必须是非空 JSON 数组")
    if any(not isinstance(x, dict) or not SEMVER.fullmatch(str(x.get("version", ""))) for x in data):
        raise ReleaseError("releases.json 含非法条目")
    return data

def require_upgrade(version, ledger):
    current = str(ledger[-1]["version"])
    if version_tuple(version) <= version_tuple(current):
        raise ReleaseError(f"版本必须严格升级: 请求 {version}，账本末条 {current}")

def require_clean(root=ROOT):
    p = osnorm.run_text(["git", "status", "--porcelain"], cwd=root, errors="replace",
                        env=_child_env())
    if p.returncode: raise ReleaseError("工作目录不是可用的 git 仓库")
    if p.stdout.strip(): raise ReleaseError("工作树不干净，拒绝发版:\n" + p.stdout.rstrip())

def sha16(path): return hashlib.sha256(path.read_bytes()).hexdigest()[:16]

def plan(version, summary):
    return [f"AGENT_RULES.md:4 -> 模板政策版本：`{version}`",
            f"CHANGELOG.md: 首个版本条目前插入 ## {version}（{_today().isoformat()}） + {summary}",
            f".workspace/bootstrap.json: template.current_policy_version -> {version}",
            "policy_facts.py --write: README.md / README_EN.md / docs/{architecture,skills,tools}.md",
            "mark_rules.py registry: .workspace/rule-clauses.json",
            "docs_index.py build: docs/.index.json", f".workspace/releases.json: 追加 {version}"]

def update_changelog(path, version, summary):
    text = osnorm.read_text(path); m = re.search(r"(?m)^##\s+\d+\.\d+\.\d+", text)
    if not m: raise ReleaseError("CHANGELOG.md 没有可定位的版本条目")
    entry = f"## {version}（{_today().isoformat()}）\n\n{summary}\n\n"
    osnorm.write_text(path, text[:m.start()] + entry + text[m.start():], newline="lf")

def backup(root, temp, files=MUTABLE):
    existed = {}
    for rel in files:
        src = root / rel; existed[rel] = src.exists()
        if src.is_file():
            dst = temp / rel; dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(src, dst)
    return existed

def restore(root, temp, existed):
    """Best-effort rollback: one failing file must never abort the others.

    Returns a list of (rel, existed, exc) for the restores that failed, so
    the caller can report a complete "what is still not restored" list and
    still exit non-zero. A formerly-absent file is removed (never created);
    an unlink failure is recorded exactly like a copy failure.
    """
    failures = []
    for rel, old in existed.items():
        dst, src = root / rel, temp / rel
        try:
            if old:
                dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(src, dst)
            elif dst.exists(): dst.unlink()
        except Exception as exc:  # noqa: BLE001 — rollback must keep going
            failures.append((rel, old, exc))
    return failures

def rollback_report(root, temp, failures, original):
    """Print the unrestored list (per-file reason) plus the original exception."""
    if not failures: return
    print(f"回滚未恢复清单：{len(failures)} 项 restore 失败（其余文件已按备份恢复）", file=sys.stderr)
    for rel, old, exc in failures:
        try:
            same = old and (root/rel).is_file() and (root/rel).read_bytes() == (temp/rel).read_bytes()
        except OSError:
            same = False
        verdict = "磁盘内容与备份一致，无需人工处理" if same else "磁盘内容与备份不一致，需人工恢复"
        print(f"- {rel}: {type(exc).__name__}: {exc} → {verdict}", file=sys.stderr)
    print(f"原始异常: {type(original).__name__}: {original}", file=sys.stderr)

def append_ledger(root, version, summary):
    data = load_ledger(root)
    data.append({"version": version, "date": _today().isoformat(), "summary": summary,
                 "commit": None, "tag": None, "files_sha256": {
                     "AGENT_RULES.md": sha16(root/"AGENT_RULES.md"),
                     "CHANGELOG.md": sha16(root/"CHANGELOG.md")}})
    osnorm.write_text(root/LEDGER, json.dumps(data, ensure_ascii=False, indent=2)+"\n", newline="lf")

def checklist(version):
    rows = ["参数与版本升级校验", "工作树干净", "政策/CHANGELOG/bootstrap 同步", "policy facts 生成",
            "条款注册表重建", "docs 索引重建", "发版账本追加", "version_check + policy_facts --check",
            "tag", "push", "实例同步"]
    print("发版清单")
    for i, label in enumerate(rows, 1):
        print(f"{i:02d}. {'PASS' if i <= 8 else 'SKIP(需人工执行：release.py --tag)'} {label}")
    print(f"下一步: {sys.executable} -B scripts/release.py --tag {version} --apply")
    print(f"人工 push: git push origin HEAD && git push origin v{version}")
    print(f"实例同步: 按 .workspace/skills/template-update/SKILL.md 从 v{version} 同步")
    print(f"dev 同步与新 epoch: 切回 dev 选择性同步（禁止 git merge main）后运行 "
          f"{sys.executable} -B scripts/epoch_start.py --epoch {version} --apply")

# ── dev 四段版本（NN.X.Y.Z）：独立账本，绝不进入政策版本链 ─────────────────────

def dev_version_tuple(value):
    m = SEMVER_DEV.fullmatch(value or "")
    if not m:
        raise ReleaseError(f"非法 dev 版本: {value!r}（须为 NN.X.Y.Z：四段、无前导零、NN≥1）")
    return tuple(map(int, m.groups()))

def policy_version(root=ROOT):
    """`AGENT_RULES.md:4` 的政策版本：dev 版本只在它前面加轮次，绝不改写它。"""
    try:
        lines = osnorm.read_text(root / "AGENT_RULES.md").split("\n")
    except OSError as exc:
        raise ReleaseError(f"AGENT_RULES.md 不可读: {exc}") from exc
    m = POLICY_VAL_RE.search(lines[3]) if len(lines) >= 4 else None
    if not m:
        raise ReleaseError("AGENT_RULES.md:4 没有「模板政策版本：`x.y.z`」")
    return m.group(1)

def load_dev_ledger(root=ROOT):
    """dev 账本（append-only）。缺文件 = 空账本；条目非法一律 fail-closed。"""
    path = root / DEV_LEDGER
    if not path.exists():
        return []
    try:
        if (root / plan_data.SEQUENCE).exists():
            return plan_data.load(path, "ledger")
        data = plan_data.parse(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ReleaseError(f"发版账本不可读: {exc}") from exc
    try:
        dev_version.validate_versions(data)
    except ValueError as exc:
        raise ReleaseError(str(exc)) from exc
    return data

def _norm_epoch(epoch, *, sequence=None):
    if epoch is not None:
        if epoch != "legacy" and not SEMVER.fullmatch(epoch):
            raise ReleaseError(f"非法 epoch: {epoch!r}（须为 legacy 或 X.Y.Z）")
        return epoch
    if sequence is not None:
        return plan_data.active_epoch(sequence)
    return "legacy"


def resolve_dev_round(explicit, round_no, ledger, *, sequence=None, epoch=None):
    if round_no is not None:
        return round_no
    if sequence is not None:
        if explicit:
            raise ReleaseError("新制 dev 版本需要显式 --round")
        eff_epoch = _norm_epoch(epoch, sequence=sequence)
        for row in sequence["rounds"]:
            if row["status"] == "planned" and plan_data.round_epoch(row) == eff_epoch:
                return row["round"]
        if eff_epoch != "legacy":
            ep_entries = [row for row in ledger if plan_data.round_epoch(row) == eff_epoch]
            return ep_entries[-1]["round"] + 1 if ep_entries else 1
        if epoch is None:
            for row in sequence["rounds"]:
                if row["status"] == "planned":
                    return row["round"]
    elif explicit:
        return dev_version_tuple(explicit)[0]
    return ledger[-1]["round"] + 1 if ledger else DEV_ROUND_BASE


def load_dev_sequence(root):
    path = root / plan_data.SEQUENCE
    return plan_data.load(path, "sequence") if path.exists() else None


def resolve_dev_version(explicit=None, round_no=None, root=ROOT, *, epoch=None):
    policy = policy_version(root)
    ledger = load_dev_ledger(root)
    sequence = load_dev_sequence(root)
    eff_epoch = _norm_epoch(epoch, sequence=sequence) if sequence is not None else "legacy"
    number = resolve_dev_round(explicit, round_no, ledger, sequence=sequence, epoch=epoch)
    if explicit and explicit.split(".", 1)[1] != policy:
        raise ReleaseError(f"dev 版本 {explicit} 的 X.Y.Z 必须等于当前政策版本 {policy}")
    if sequence is None:
        expected = dev_version.next_version(number, policy, ledger, per_release=False)
    else:
        expected = dev_version.planned_version(
            number, policy, ledger, sequence["rounds"],
            epoch=None if eff_epoch == "legacy" else eff_epoch,
        )
    if explicit and explicit != expected:
        label = plan_data.format_round(number, None if eff_epoch == "legacy" else eff_epoch)
        raise ReleaseError(f"{label} dev 版本应为 {expected}，实得 {explicit}")
    return expected

DEV_ENTRY_RE = re.compile(r"(?m)^##[ \t]+(\d+\.\d+\.\d+\.\d+)(?![\dA-Za-z.\-])")

# ── 迭代日志冻结锚（S12）──────────────────────────────────────────────────────
# `.workspace/iterations/R<round>.md` 是 dev 专属的尝试日志（append-only，一次尝试一节）。
# 账本落条时把「节数 + 文件 sha256」一起冻结，`sequence_check.py` 的 S12 逐条对账：
# 日志在落地后被改一个字节、或节数/编号对不上，都要红。
ITER_DIR = Path(".workspace/iterations")
# 节标题 `## it<N> · YYYY-MM-DD`。本正则与 sequence_check.ITER_HEAD_RE **必须同形**：
# 两处各数一遍会分叉，分叉时合法记录被 S12 判红或漂移被放过——一致性由 tests/test_release.py 交叉断言。
ITER_HEAD_RE = re.compile(r"^##\s+it(\d+)\b")


def dev_iterations(root, round_no, *, structured=False, epoch=None):
    """迭代日志的冻结锚：(节数, sha256 十六进制) ；文件不存在返回 None（旧轮次无日志）。

    只读：本函数不写日志、不创建目录。日志由人/Agent 追加，脚本只在入账时快照。
    """
    eff_epoch = epoch or "legacy"
    rel = (plan_data.iteration_relpath(round_no, eff_epoch)
           if plan_data is not None else f"{ITER_DIR.as_posix()}/R{round_no}.json")
    path = Path(root) / rel
    if path.is_file():
        log = plan_data.load(path, "iteration")
        if log["round"] != round_no or plan_data.round_epoch(log) != eff_epoch:
            raise ReleaseError(f"{path}: epoch/round 与路径不同")
        return len(log["attempts"]), plan_data.digest(plan_data.encode_json(log))
    if structured or eff_epoch != "legacy":
        return None
    path = path.with_suffix(".md")
    if not path.is_file():
        return None
    text = osnorm.read_text(path)
    count = sum(1 for line in text.split("\n") if ITER_HEAD_RE.match(line))
    return count, hashlib.sha256(path.read_bytes()).hexdigest()


def dev_heading_versions(path):
    """`CHANGELOG_DEV.md` 里的四段条目标题（按文件顺序）。"""
    try:
        text = osnorm.read_text(path)
    except OSError:
        return []
    return [m.group(1) for m in DEV_ENTRY_RE.finditer(text)]

def dev_plan(version, ledger, summary, root=ROOT, *, round_no=None, epoch=None):
    sequence = load_dev_sequence(root)
    eff_epoch = _norm_epoch(epoch, sequence=sequence) if sequence is not None else "legacy"
    round_no = resolve_dev_round(version, round_no, ledger, sequence=sequence, epoch=epoch)
    label = plan_data.format_round(round_no, eff_epoch) if plan_data is not None else f"R{round_no}"
    rows = [f".workspace/release_dev.json: 追加 {version}（round {round_no}）",
            f"CHANGELOG_DEV.md: 生成 ## {version}（{_today().isoformat()}，{label}）",
            "刷新生成块、索引及注册表"]
    anchor = dev_iterations(root, round_no, structured=sequence is not None, epoch=eff_epoch)
    path = (plan_data.iteration_relpath(round_no, eff_epoch)
            if plan_data is not None else f".workspace/iterations/R{round_no}.json")
    if anchor is None and sequence is not None:
        rows.append(f"迭代日志：{path} 缺失，--apply 需整轮冻结锚")
    elif anchor is not None:
        rows.append(f"迭代日志：{label} iterations={anchor[0]} / iterations_sha256={anchor[1]}")
    print(f"DRY-RUN（不写盘）：dev 版本 {version}\n" + "\n".join("- " + x for x in rows))
    if not summary:
        print("- 摘要：" + DEV_DEFAULT_SUMMARY)

def insert_dev_entry(path, version, summary):
    text = osnorm.read_text(path)
    if version in dev_heading_versions(path):
        raise ReleaseError(f"CHANGELOG_DEV.md 已有 {version} 条目（拒绝重复入账）")
    entry = f"## {version}（{_today().isoformat()}）\n\n{summary}\n\n"
    m = DEV_ENTRY_RE.search(text)
    new = (text[:m.start()] + entry + text[m.start():]) if m else (text.rstrip("\n") + "\n\n" + entry)
    osnorm.write_text(path, new, newline="lf")

def append_dev_ledger(root, version, summary, *, round_no=None, entry_date=None, epoch=None):
    ledger = load_dev_ledger(root)
    sequence = load_dev_sequence(root)
    eff_epoch = _norm_epoch(epoch, sequence=sequence) if sequence is not None else "legacy"
    round_no = resolve_dev_round(version, round_no, ledger, sequence=sequence, epoch=epoch)
    resolve_dev_version(version, round_no, root, epoch=epoch)
    entry = {"version": version, "round": round_no,
             "date": entry_date or _today().isoformat(), "summary": plan_data.normalize(summary),
             "commit": None, "tag": None}
    anchor = dev_iterations(root, round_no, structured=sequence is not None, epoch=eff_epoch)
    if sequence is not None:
        if not anchor or not anchor[0]:
            label = plan_data.format_round(round_no, eff_epoch)
            raise ReleaseError(f"{label} 缺少迭代锚")
        entry.update(version_rule=dev_version.PER_RELEASE, dev_seq=dev_version_tuple(version)[0],
                     policy_version=version.split(".", 1)[1])
        if eff_epoch != "legacy":
            entry["epoch"] = eff_epoch
    else:
        entry["files_sha256"] = {"CHANGELOG_DEV.md": sha16(root / DEV_CHANGELOG),
                                 "AGENT_RULES.md": sha16(root / "AGENT_RULES.md")}
    if anchor is not None:
        entry["iterations"], entry["iterations_sha256"] = anchor
    ledger.append(entry)
    dev_version.validate_versions(ledger)
    if sequence is not None:
        rendered = plan_data.render_ledger(ledger)
        osnorm.atomic_write_bytes(root / DEV_LEDGER, plan_data.encode_json(ledger))
        osnorm.atomic_write_bytes(root / DEV_CHANGELOG, rendered)
    else:
        osnorm.write_text(root / DEV_LEDGER, json.dumps(ledger, ensure_ascii=False, indent=2) + "\n",
                          newline="lf")


def _fingerprints(root, paths):
    return {rel: plan_data.digest((root / rel).read_bytes()) if (root / rel).exists() else None
            for rel in paths}


@contextmanager
def _dev_lock(root):
    result = osnorm.run_text(["git", "rev-parse", "--git-path", "release-dev.lock"], cwd=root)
    if result.returncode:
        raise ReleaseError("dev 发布事务需要 Git 工作区")
    git_path = result.stdout.strip()
    lock_path = root / git_path
    # The OS lock is released on process termination. Leave the inode in place so waiters
    # always contend on the same lock even when the transaction journal is cleaned up.
    with lock_path.open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise ReleaseError("另一个 dev 发布事务正在写入") from exc
        else:
            import fcntl
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ReleaseError("另一个 dev 发布事务正在写入") from exc
        yield lock_path.with_name("release-dev-journal")


ITER_VIEW_RE = re.compile(
    r"\.workspace/iterations/views/(?:(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)/)?R[1-9][0-9]*\.md"
)


def _recover_dev(root, journal):
    marker = journal / "pending.json"
    if marker.is_file():
        recorded = plan_data.parse(marker.read_bytes())
        extra = set(recorded) - set(DEV_MUTABLE)
        if (not set(DEV_MUTABLE) <= recorded.keys() or len(extra) > 1
                or any(not ITER_VIEW_RE.fullmatch(rel) for rel in extra)
                or _fingerprints(journal, recorded) != recorded):
            raise ReleaseError(f"dev 备份摘要不符，保留事务 {journal}")
        failures = restore(root, journal, {path: sha is not None for path, sha in recorded.items()})
        if failures or _fingerprints(root, recorded) != recorded:
            rollback_report(root, journal, failures, ReleaseError("dev 事务恢复未全部验证"))
            raise ReleaseError(f"dev 恢复失败，保留事务 {journal}")
        marker.unlink()
    if journal.exists():
        shutil.rmtree(journal)


def recover_dev(root=ROOT):
    with _dev_lock(root) as journal:
        _recover_dev(root, journal)


def dev_checklist(version):
    rows = [("四段版本格式 + 严格升级", "PASS"), ("CHANGELOG_DEV.md 首条入账", "PASS"),
            (".workspace/release_dev.json 追加", "PASS"),
            ("生成块 / docs 索引 / 注册表刷新", "PASS"),
            ("政策版本未变（version_check 仍三段）", "PASS"),
            ("releases.json / AGENT_RULES.md 未写", "SKIP(设计如此)"),
            ("不打 tag、不 push", "SKIP(需人工)")]
    print("dev 发版清单")
    for i, (label, verdict) in enumerate(rows, 1):
        print(f"{i:02d}. {verdict} {label}")
    print(f"下一步: {sys.executable} -B scripts/release.py --dev --verify")
    print("提测/合流由人工提交（本脚本不 commit、不 push）")

def _require_dev_review(plan, entry_date):
    from plan_check import check_reviews

    landing = dict(plan, status="landed")
    ledger_stub = {"round": plan["round"], "date": entry_date}
    if plan.get("epoch"):
        ledger_stub["epoch"] = plan["epoch"]
    status, _, findings = check_reviews([landing], [ledger_stub])
    if status != "PASS":
        raise ReleaseError("S9 " + plan_data.SEQUENCE + ": " +
                           "；".join(finding["message"] for finding in findings))


def apply_release_dev(version, summary, root=ROOT, *, round_no=None, product_commit=None, epoch=None):
    """Write the dev ledger, its view and registration as a recoverable transaction."""
    with _dev_lock(root) as journal:
        _recover_dev(root, journal)
        ledger = load_dev_ledger(root)
        sequence = load_dev_sequence(root)
        eff_epoch = _norm_epoch(epoch, sequence=sequence) if sequence is not None else "legacy"
        round_no = resolve_dev_round(version, round_no, ledger, sequence=sequence, epoch=epoch)
        resolve_dev_version(version, round_no, root, epoch=epoch)
        structured = sequence is not None
        changelog = root / DEV_CHANGELOG
        mutable = DEV_MUTABLE
        read_only = ("AGENT_RULES.md",)
        if structured:
            iter_json = plan_data.iteration_relpath(round_no, eff_epoch)
            iter_view = plan_data.iteration_view(round_no, eff_epoch)
            mutable = (*mutable, iter_view)
            read_only += (iter_json,)
        snapshots = (*mutable, *read_only)
        original = _fingerprints(root, snapshots)
        entry_date = _today().isoformat()
        if structured:
            plan = dev_version.target_round(sequence, round_no, epoch=eff_epoch)
            dev_seq, policy = version.split(".", 1)
            label = plan_data.format_round(round_no, eff_epoch)
            if (plan["version"], plan["dev_seq"], plan["policy_version"]) != (
                    version, int(dev_seq), policy):
                raise ReleaseError(f"{label} 缺少版本匹配的计划")
            if plan["status"] != "planned":
                raise ReleaseError(f"{label} 必须从 planned 入账")
            product = product_commit or plan["commit"]
            if not product or not re.fullmatch(r"[0-9a-f]{40}", product):
                raise ReleaseError("需要 --product-commit 完整 Git SHA")
            run(["git", "merge-base", "--is-ancestor", product, "HEAD"], root)
            _require_dev_review(plan, entry_date)
            plan["status"], plan["commit"] = "landed", product
            iteration = plan_data.load(root / iter_json, "iteration")
            if not iteration["attempts"]:
                raise ReleaseError(f"{label} 缺少迭代锚")
            if changelog.read_bytes() != plan_data.render_ledger(ledger):
                raise ReleaseError("当前 CHANGELOG_DEV 视图有漂移")
        journal.mkdir()
        backup(root, journal, mutable)
        if _fingerprints(root, snapshots) != original:
            raise ReleaseError("发布准备期间输入或输出已被修改")
        osnorm.atomic_write_bytes(journal / "pending.json",
                                  plan_data.encode_json({rel: original[rel] for rel in mutable}))
        try:
            if not structured:
                insert_dev_entry(changelog, version, summary)
            append_dev_ledger(root, version, summary, round_no=round_no,
                              entry_date=entry_date, epoch=epoch)
            if structured:
                osnorm.atomic_write_bytes(root / plan_data.SEQUENCE, plan_data.encode_json(sequence))
                osnorm.atomic_write_bytes(root / ".workspace/SEQUENCE.md", plan_data.render_sequence(sequence))
                (root / iter_view).parent.mkdir(parents=True, exist_ok=True)
                osnorm.atomic_write_bytes(root / iter_view, plan_data.render_iteration(iteration))
            py = sys.executable
            run([py, "-B", "scripts/policy_facts.py", "--write"], root)
            run([py, "-B", "scripts/docs_index.py", "build"], root)
            run([py, "-B", "scripts/mark_rules.py", "registry", "AGENT_RULES.md"], root)
            run([py, "-B", "scripts/version_check.py"], root)
            run([py, "-B", "scripts/policy_facts.py", "--check"], root)
            run([py, "-B", "scripts/verify_rules.py", "--workspace", "."], root)
            if _fingerprints(root, read_only) != {rel: original[rel] for rel in read_only}:
                raise ReleaseError("发布期间权威输入已变化")
        except BaseException:
            _recover_dev(root, journal)
            raise
        (journal / "pending.json").unlink()
        shutil.rmtree(journal)
    dev_checklist(version)

def verify_dev(root=ROOT, *, round_no=None, epoch=None):
    """Check a selected structured round or the legacy ledger and changelog."""
    ledger = load_dev_ledger(root)
    sequence = load_dev_sequence(root)
    if sequence is not None:
        act = plan_data.active_epoch(sequence)
        act_rows = [row for row in sequence["rounds"] if plan_data.round_epoch(row) == act]
        if round_no is None and epoch is None and act != "legacy" and not act_rows:
            version = dev_version.check(root)
            print(f"epoch {act} 就绪（待排期 R1@{act} / {version}，{len(ledger)} 条账本）")
            run([sys.executable, "-B", "scripts/version_check.py"], root)
            run([sys.executable, "-B", "scripts/policy_facts.py", "--check"], root)
            return
        plan = dev_version.target_round(sequence, round_no, epoch=epoch)
        target = plan["round"]
        row_epoch = plan_data.round_epoch(plan)
        version = dev_version.check(root, target, epoch=row_epoch)
        booked = next((row for row in ledger
                       if plan_data.round_epoch(row) == row_epoch and row["round"] == target), None)
        if (booked is not None and dev_version.is_per_release(booked)) or (
                booked is None and plan["review"] is not None):
            _require_dev_review(plan, booked["date"] if booked is not None else _today().isoformat())
        label = plan_data.format_round(target, plan.get("epoch"))
        print(f"{label} 版本对应：{version}（{len(ledger)} 条账本）")
    else:
        if not ledger:
            raise ReleaseError("release_dev.json 为空或不存在：还没有 dev 发版可对账")
        heads = dev_heading_versions(root / DEV_CHANGELOG)
        if not heads:
            raise ReleaseError("CHANGELOG_DEV.md 没有 `## NN.X.Y.Z` 条目")
        problems = []
        if ledger[-1]["version"] != heads[0]:
            problems.append(f"账本末条 {ledger[-1]['version']} ≠ CHANGELOG_DEV 首个标题 {heads[0]}")
        dup = sorted({v for v in heads if heads.count(v) > 1})
        if dup:
            problems.append("CHANGELOG_DEV.md 重复标题：" + ", ".join(dup))
        if problems:
            raise ReleaseError("；".join(problems))
        print(f"dev 账本一致：末条 {ledger[-1]['version']}"
              f"（round {ledger[-1]['round']}，共 {len(ledger)} 条）= CHANGELOG_DEV 首条 {heads[0]}")
    run([sys.executable, "-B", "scripts/version_check.py"], root)
    run([sys.executable, "-B", "scripts/policy_facts.py", "--check"], root)

def apply_release(version, summary, root=ROOT):
    require_upgrade(version, load_ledger(root)); require_clean(root)
    with tempfile.TemporaryDirectory(prefix="release-backup-") as raw:
        temp = Path(raw); existed = backup(root, temp)
        try:
            p = root/"AGENT_RULES.md"; text, n = POLICY_RE.subn(f"模板政策版本：`{version}`", osnorm.read_text(p), count=1)
            if n != 1: raise ReleaseError("AGENT_RULES.md:4 政策版本定位失败")
            osnorm.write_text(p, text, newline="lf"); update_changelog(root/"CHANGELOG.md", version, summary)
            bp = root/".workspace/bootstrap.json"; b = json.loads(osnorm.read_text(bp)); b["template"]["current_policy_version"] = version
            osnorm.write_text(bp, json.dumps(b, ensure_ascii=False, indent=2)+"\n", newline="lf")
            py = sys.executable
            run([py,"-B","scripts/policy_facts.py","--write"],root); run([py,"-B","scripts/mark_rules.py","registry","AGENT_RULES.md"],root)
            run([py,"-B","scripts/docs_index.py","build"],root); append_ledger(root, version, summary)
            # 账本追加也是一次写盘，注册表必须排在它之后重建：否则 registry 里
            # .workspace/releases.json 的 file_sha256 是追加前的旧值，一次成功的
            # 发版会立刻被 verify_rules 判成 HASH-DIFF（仓库留在脏状态）。
            run([py,"-B","scripts/mark_rules.py","registry","AGENT_RULES.md"],root)
            run([py,"-B","scripts/version_check.py"],root); run([py,"-B","scripts/policy_facts.py","--check"],root)
            # 事务最末自检：发版成功必须等于 verify_rules clean，否则整体回滚。
            run([py,"-B","scripts/verify_rules.py","--workspace","."],root)
        except Exception as exc:  # noqa: BLE001 — 统一走 best-effort 回滚
            failures = restore(root, temp, existed)
            rollback_report(root, temp, failures, exc)
            raise
    checklist(version)

def verify_commands(py=None):
    """Commands covered by --verify (data, so coverage is testable without running)."""
    py = py or sys.executable
    return [[py,"-B","scripts/version_check.py"],[py,"-B","scripts/policy_facts.py","--check"],
            [py,"-B","scripts/verify_rules.py","--workspace","."],[py,"-B","scripts/skill_audit.py","--strict"],
            [py,"-B","-m","unittest","discover","-s","tests","-p","test_*.py"]]

def verify(root=ROOT):
    for cmd in verify_commands(): run(cmd,root)

def tag_release(version, root=ROOT):
    version_tuple(version); ledger=load_ledger(root)
    if ledger[-1]["version"] != version: raise ReleaseError(f"只能给账本末条打 tag: {ledger[-1]['version']}")
    require_clean(root); run(["git","tag",f"v{version}"],root)
    try: run([sys.executable,"-B","scripts/release_anchor.py","--assert-tag-identity"],root)
    except Exception: subprocess.run(["git","tag","-d",f"v{version}"],cwd=root,capture_output=True); raise
    print(f"PASS tag v{version}；未 push\n人工执行: git push origin v{version}")
    print(f"dev 同步与新 epoch: 切回 dev 选择性同步（禁止 git merge main）后运行 "
          f"{sys.executable} -B scripts/epoch_start.py --epoch {version} --apply")

def args_for(argv):
    p=argparse.ArgumentParser()
    # dev 通道：四段版本 NN.X.Y.Z 的独立账本；它的默认动作是 dry-run，所以
    # `--version/--verify/--list/--tag` 这一组在三段路径里仍是必选，在 --dev 下可省略。
    p.add_argument("--dev",action="store_true",
                   help="dev 四段版本：只写 CHANGELOG_DEV.md + .workspace/release_dev.json（不 push / 不打 tag）")
    p.add_argument("--round",type=int,help="全局 dev 轮次（试算默认账本下一轮）")
    p.add_argument("--epoch", help="epoch 标识（legacy 或 X.Y.Z，默认取 SEQUENCE.active_epoch）")
    p.add_argument("--product-commit", help="新制落地所绑定的完整产品提交 SHA")

    a=p.add_mutually_exclusive_group()
    a.add_argument("--recover", action="store_true")
    a.add_argument("--version"); a.add_argument("--verify",action="store_true"); a.add_argument("--list",action="store_true"); a.add_argument("--tag")
    m=p.add_mutually_exclusive_group(); m.add_argument("--dry-run",action="store_true"); m.add_argument("--apply",action="store_true"); p.add_argument("--summary")
    x=p.parse_args(argv)
    if not x.dev:
        if not (x.version or x.verify or x.list or x.tag):
            p.error("需要 --version / --verify / --list / --tag 之一（或加 --dev 走四段账本）")
        if x.round is not None or x.epoch is not None or x.recover or x.product_commit:
            p.error("--round / --epoch / --recover 只用于 --dev")
        if x.version and not x.summary: p.error("--version 需要 --summary")
        if x.tag and not x.apply: p.error("--tag 必须显式搭配 --apply")
        if (x.verify or x.list) and (x.apply or x.dry_run or x.summary): p.error("--verify/--list 不接受写入参数")
        return x
    if x.tag: p.error("--dev 不打 tag：dev 账本只追加版本与摘要（tag 属于正式发布）")
    if x.version is not None: dev_version_tuple(x.version)
    if x.list and (x.apply or x.dry_run or x.summary): p.error("--dev --list 不接受写入参数")
    if x.verify and (x.apply or x.dry_run or x.summary): p.error("--dev --verify 不接受写入参数")
    return x

def main(argv=None):
    try:
        a=args_for(sys.argv[1:] if argv is None else argv)
        if a.dev:
            if dev_version is None:
                raise ReleaseError("缺少 dev 专用发布工具")
            if a.recover:
                recover_dev(); return 0
            if a.list:
                osnorm.emit_stdout(json.dumps(load_dev_ledger(),ensure_ascii=False,indent=2) + "\n"); return 0
            if a.verify:
                verify_dev(round_no=a.round, epoch=a.epoch); return 0
            ledger = load_dev_ledger()
            if a.apply and a.round is None:
                raise ReleaseError("dev --apply 需要显式 --round")
            sequence = load_dev_sequence(ROOT)
            eff_epoch = _norm_epoch(a.epoch, sequence=sequence) if sequence is not None else "legacy"
            round_no = resolve_dev_round(a.version, a.round, ledger, sequence=sequence, epoch=a.epoch)
            if not a.apply and sequence is not None:
                recorded = next((row for row in ledger
                                 if plan_data.round_epoch(row) == eff_epoch and row["round"] == round_no), None)
                if recorded is not None:
                    version = recorded["version"]
                    label = plan_data.format_round(round_no, None if eff_epoch == "legacy" else eff_epoch)
                    if a.version is not None and a.version != version:
                        raise ReleaseError(f"{label} dev 版本应为 {version}，实得 {a.version}")
                    print(f"DRY-RUN（不写盘）：dev 版本 {version}（{label} 已入账）")
                    return 0
            version = resolve_dev_version(a.version, round_no, epoch=a.epoch)
            if a.apply:
                apply_release_dev(version, a.summary or DEV_DEFAULT_SUMMARY, round_no=round_no,
                                  product_commit=a.product_commit, epoch=a.epoch)
            else: dev_plan(version, ledger, a.summary, round_no=round_no, epoch=a.epoch)
            return 0
        if a.list: osnorm.emit_stdout(json.dumps(load_ledger(),ensure_ascii=False,indent=2) + "\n")
        elif a.verify: verify()
        elif a.tag: tag_release(a.tag)
        else:
            version_tuple(a.version); require_upgrade(a.version,load_ledger())
            if a.apply: apply_release(a.version,a.summary)
            else: print("DRY-RUN（不写盘）\n"+"\n".join("- "+x for x in plan(a.version,a.summary)))
        return 0
    except (ReleaseError,OSError,KeyError,ValueError) as exc: print(f"FAIL {exc}",file=sys.stderr); return 1

if __name__ == "__main__": raise SystemExit(main())
