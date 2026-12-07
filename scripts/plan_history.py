"""Validate plan objects across every reachable parent edge after the migration anchor."""

import re

import dev_version
import plan_data as data
from plan_migrate import OLD_PATHS, blob, git, tree

PROOF_SHA = "d84cc95330012a7d422481b825ef24c1fa2a716add05e03288e7658b664bf1f6"
POLICY_FILE = "AGENT_RULES.md"
FORMAL_LEDGER = ".workspace/releases.json"
POLICY_HEADER = re.compile("模板政策版本：`([0-9]+\\.[0-9]+\\.[0-9]+)`".encode("utf-8"))


def policy(raw):
    match = POLICY_HEADER.search(raw)
    if not match:
        raise ValueError("缺少政策版本头")
    return match[1].decode("ascii")


def round_map(rows):
    return {data.round_key(row): row for row in rows}


def landed(rows):
    return {data.round_key(row): row for row in rows if row["status"] != "planned"}


def changed_keys(old, new):
    if new is None:
        return "对象缺失"
    return ", ".join(sorted(key for key in old.keys() | new.keys() if old.get(key) != new.get(key)))


class History:
    def __init__(self, root, proof):
        self.root = root
        self.proof = proof
        self.errors = {number: [] for number in (2, 3, 6, 7, 8, 12, 13)}
        self.first = {}
        self.births = {}
        self.snapshots = {}
        self.blobs = {}
        self.parsed = {}
        self.shallow = git(root, "rev-parse", "--is-shallow-repository").strip() == b"true"
        self.head = git(root, "rev-parse", "HEAD").decode().strip()
        self.old_ledger = None
        if not self.shallow:
            git(root, "merge-base", "--is-ancestor", data.CUTOFF, self.head)
            cutoff = tree(root, data.CUTOFF, OLD_PATHS)
            if cutoff != proof["source"]:
                raise ValueError("截点 Git 来源与迁移清单不同")
            self.old_ledger = self.read(cutoff, data.LEDGER, "ledger")

    def error(self, number, sha, parents, path, message, rnd=None):
        if isinstance(rnd, tuple):
            label = data.format_round(rnd[1], rnd[0])
        elif rnd is not None:
            label = f"R{rnd}"
        else:
            label = None
        self.errors[number].append({
            "message": f"{sha} parents=[{', '.join(parents)}] {path}: {message}",
            "round": label, "file": path, "line": None,
        })

    def raw(self, oid):
        if oid not in self.blobs:
            self.blobs[oid] = blob(self.root, oid)
        return self.blobs[oid]

    def read(self, paths, path, kind, *, protected_prefix=True):
        oid = paths.get(path)
        if oid is None:
            raise ValueError(f"缺失 {path}")
        key = oid, kind, protected_prefix
        if key not in self.parsed:
            self.parsed[key] = data.validate(data.parse(self.raw(oid)), kind,
                                             protected_prefix=protected_prefix)
        return self.parsed[key]

    def snapshot(self, sha):
        if sha not in self.snapshots:
            paths = tree(self.root, sha, (*OLD_PATHS, data.SEQUENCE, POLICY_FILE, FORMAL_LEDGER))
            if data.SEQUENCE in paths:
                rows = self.read(paths, data.SEQUENCE, "sequence")["rounds"]
                ledger = self.read(paths, data.LEDGER, "ledger")
                self.snapshots[sha] = (paths, rows, ledger)
            else:
                ledger = (self.read(paths, data.LEDGER, "ledger", protected_prefix=False)
                          if data.LEDGER in paths else [])
                self.snapshots[sha] = (paths, None, ledger)
        return self.snapshots[sha]

    def protected(self, rows, ledger, sha, parents):
        by_round = landed(rows)
        for expected in self.proof["landed_rows"]:
            key = data.round_key(expected)
            row = by_round.get(key)
            if row != expected:
                self.error(13, sha, parents, data.SEQUENCE,
                           "迁移基线整值不同: " + changed_keys(expected, row), key)
        legacy = [entry for entry in ledger if not dev_version.is_per_release(entry)]
        if data.digest(data.encode_json(legacy)) != self.proof["ledger_sha256"]:
            self.error(8, sha, parents, data.LEDGER, "受保护旧前缀不同")

    def reconcile(self, rows, ledger, sha, parents):
        by_round = round_map(ledger)
        by_plan = landed(rows)
        for row in rows:
            key = data.round_key(row)
            if (row["status"] == "landed") != (key in by_round):
                self.error(3, sha, parents, data.SEQUENCE, "落地与同轮账本不同步", key)
            if key in by_round and row["version"] != by_round[key]["version"]:
                self.error(8, sha, parents, data.SEQUENCE, "落地版本与账本不同", key)
            if key in by_plan and not row["commit"]:
                self.error(3, sha, parents, data.SEQUENCE, "缺少产品提交", key)
        for key in by_round.keys() - by_plan.keys():
            self.error(3, sha, parents, data.LEDGER, "无同轮落地计划", key)

    def compare(self, sha, parents, rows, ledger, prior):
        self.protected(rows, ledger, sha, parents)
        self.reconcile(rows, ledger, sha, parents)
        for parent, (_, old_rows, old_ledger) in zip(parents, prior):
            if ledger[:len(old_ledger)] != old_ledger:
                self.error(8, sha, [parent], data.LEDGER, "父账本并非整值前缀")
            if old_rows is None:
                continue
            by_round = landed(rows)
            for key, row in landed(old_rows).items():
                newer = by_round.get(key)
                if row != newer:
                    self.error(13, sha, [parent], data.SEQUENCE, changed_keys(row, newer), key)
            missing = (landed(old_rows).keys() - by_round.keys()) | (
                round_map(old_ledger).keys() - round_map(ledger).keys())
            for key in sorted(missing):
                self.error(3, sha, [parent], data.SEQUENCE, "历史落地或账本已删除", key)
            if len(landed(old_rows)) > len(by_round) or len(old_ledger) > len(ledger):
                self.error(6, sha, [parent], data.SEQUENCE, "落地数低于父节点")

    def iteration_logs(self, paths):
        logs = {}
        for path in paths:
            match = re.fullmatch(r"\.workspace/iterations/R([1-9][0-9]*)\.json", path)
            if match:
                logs[(data.LEGACY_EPOCH, int(match[1]))] = self.read(paths, path, "iteration")
                continue
            epoch_match = re.fullmatch(
                r"\.workspace/iterations/((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))/R([1-9][0-9]*)\.json",
                path,
            )
            if epoch_match:
                logs[(epoch_match[1], int(epoch_match[2]))] = self.read(paths, path, "iteration")
                continue
            if path.endswith(".json") and path.startswith(data.ITERATIONS + "/"):
                raise ValueError(f"非法迭代路径 {path}")
        return logs

    def compare_iterations(self, sha, parents, logs, ledger, old_logs, *, allowed_keys=None):
        for key, log in logs.items():
            if data.round_key(log) != key:
                self.error(12, sha, parents, data.ITERATIONS, "路径与 epoch/round 不符", key)
            if allowed_keys is not None and key not in allowed_keys:
                self.error(12, sha, parents, data.ITERATIONS, "孤儿迭代日志：无对应 SEQUENCE 轮次", key)
        for parent, prior in zip(parents, old_logs):
            for key, old in prior.items():
                new = logs.get(key)
                if new is None or new["attempts"][:len(old["attempts"])] != old["attempts"]:
                    self.error(12, sha, [parent], data.ITERATIONS, "父 it 并非整值前缀", key)
        for path, expected in self.proof["iterations"].items():
            key = (data.LEGACY_EPOCH, int(path.rsplit("/R", 1)[1][:-5]))
            if key not in logs or data.digest(data.encode_json(logs[key])) != expected:
                self.error(12, sha, parents, path, "迁移整轮值不符", key)
        for entry in ledger:
            key = data.round_key(entry)
            if not dev_version.is_per_release(entry):
                continue
            current = logs.get(key)
            if current is None or (len(current["attempts"]) != entry["iterations"]
                                   or data.digest(data.encode_json(current)) != entry["iterations_sha256"]):
                self.error(12, sha, parents, data.ITERATIONS, "整轮冻结摘要或节数不同", key)

    def visit(self, sha, parents):
        paths, rows, ledger = self.snapshot(sha)
        prior = [self.snapshot(parent) for parent in parents]
        if rows is None:
            if any(old_rows is not None for _, old_rows, _ in prior):
                self.error(13, sha, parents, data.SEQUENCE, "已切换后删除权威源")
            old_paths = {path: oid for path, oid in paths.items() if path not in (POLICY_FILE, FORMAL_LEDGER)}
            if old_paths != self.proof["source"]:
                self.error(13, sha, parents, data.SEQUENCE, "切换前出现未审核的历史源变动")
            return

        self.compare(sha, parents, rows, ledger, prior)
        for path, oid in self.proof["source"].items():
            if path.startswith(data.ITERATIONS + "/") and path.endswith(".md") and paths.get(path) != oid:
                self.error(12, sha, parents, path, "旧 MD 原件与截点不同")

        allowed = ({data.round_key(row) for row in rows}
                   | {(data.LEGACY_EPOCH, int(p.rsplit("/R", 1)[1][:-5]))
                      for p in self.proof["iterations"]})
        self.compare_iterations(sha, parents, self.iteration_logs(paths), ledger,
                                [self.iteration_logs(old_paths) for old_paths, _, _ in prior],
                                allowed_keys=allowed)
        if (data.CHANGELOG not in paths
                or self.raw(paths[data.CHANGELOG]) != data.render_ledger(ledger)):
            self.error(7, sha, parents, data.CHANGELOG, "Git 视图与账本渲染不同")

        previous_landed = [landed(old_rows or []) for _, old_rows, _ in prior]
        previous_ledger = [round_map(old_entries) for _, _, old_entries in prior]
        historical_rounds = {data.round_key(row) for row in self.proof["landed_rows"]}
        for key, row in landed(rows).items():
            if key in historical_rounds:
                continue
            inherited_landing = any(key in old for old in previous_landed)
            inherited_entry = any(key in old for old in previous_ledger)
            if row["status"] == "landed" and inherited_landing != inherited_entry:
                self.error(3, sha, parents, data.SEQUENCE, "首次落地与首次入账不同提交", key)
            if not inherited_landing:
                old = self.births.setdefault(key, row)
                if old != row:
                    self.error(13, sha, parents, data.SEQUENCE, "多源出生冲突: " + changed_keys(old, row), key)
                if row["commit"]:
                    try:
                        git(self.root, "merge-base", "--is-ancestor", row["commit"], sha)
                    except ValueError:
                        self.error(3, sha, parents, data.SEQUENCE, "产品提交不存在或不在落地祖先", key)

        for entry in ledger:
            key = data.round_key(entry)
            if not dev_version.is_per_release(entry) or any(key in old for old in previous_ledger):
                continue
            self.first.setdefault(key, []).append((sha, entry))
            # The CHANGElOG comparison above includes the exact corresponding summary.
            formal = data.parse(self.raw(paths[FORMAL_LEDGER]))
            expected = entry["policy_version"]
            if (policy(self.raw(paths[POLICY_FILE])) != expected
                    or type(formal) is not list or not formal
                    or type(formal[-1]) is not dict or formal[-1].get("version") != expected):
                self.error(2, sha, parents, POLICY_FILE, "首次入账政策版本不符", key)
                self.error(7, sha, parents, POLICY_FILE, "首次入账政策版本不符", key)
                self.error(8, sha, parents, POLICY_FILE, "首次入账政策版本缺正式证据", key)

    def scan(self):
        if self.shallow:
            return
        raw = git(self.root, "rev-list", "--topo-order", "--reverse", "--parents",
                  self.head, "^" + data.CUTOFF)
        for line in raw.decode("ascii").splitlines():
            sha, *parents = line.split()
            try:
                self.visit(sha, parents)
            except (ValueError, OSError, KeyError) as exc:
                for number in (7, 8, 12, 13):
                    self.error(number, sha, parents, data.SEQUENCE, str(exc))
