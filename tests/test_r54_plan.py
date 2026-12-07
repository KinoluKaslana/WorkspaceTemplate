"""R54 acceptance cases using real all-parent Git history."""

import copy
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HISTORY_ROOT = Path(os.environ.get("R54_TEST_HISTORY", ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import dev_version
import osnorm
import plan_check
import plan_cutover
import plan_data as data
import plan_history
import plan_migrate
import release
import sequence_check


def review():
    return {"kind": "seats", "verified_by": data.SEATS, "verified_at": "2026-12-05",
            "verdict": "pass", "notes": ""}


def planned(number, version):
    seq, suffix = version.split(".", 1)
    return dict(round=number, status="planned", version=version, dev_seq=int(seq),
                policy_version=suffix, scope="中文 | 反斜线 \\", worklist_refs=[],
                depends_on=[53], criteria="围栏\n\n```md\n## 3.8.2\n```", risk="", commit=None,
                review=None, note="")


def iteration(number=54):
    return dict(round=number, schema_version=1, context="中文\n", attempts=[
        dict(it=1, date="2026-11-28", title="双端", trigger="", changes="", falsification="证伪",
             conclusion="通过", remaining="", evidence=["一", "二"], context=""),
    ])


def entry(number, version, log=None):
    seq, suffix = version.split(".", 1)
    log = log or iteration(number)
    return dict(round=number, version=version, dev_seq=int(seq), policy_version=suffix,
                version_rule="per-release", date="2026-12-05", tag=None, commit=None,
                summary="中文\n\n```md\n## 3.8.2\n```", iterations=len(log["attempts"]),
                iterations_sha256=data.digest(data.encode_json(log)))


class Versions(unittest.TestCase):
    def test_transition_and_same_policy_next_and_real_policy_rebase(self):
        old = [{"round": 53, "version": "53.3.8.2"}]
        first, second, future = entry(54, "1.3.8.2"), entry(55, "2.3.8.2"), entry(56, "1.3.9.0")
        dev_version.validate_versions([*old, first, second, future])
        for bad in (entry(53, "2.3.8.2"), entry(54, "2.3.8.2"), entry(55, "3.3.8.2"),
                    entry(55, "1.3.8.2"), entry(55, "2.3.9.0"),
                    dict(first, version_rule="legacy"), {"round": 54, "version": "1.3.8.2"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                dev_version.validate_versions([*old, first, bad])
        for bad in (entry(54, "54.3.8.2"), dict(first, dev_seq=True)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                dev_version.validate_versions([*old, bad])
        subsequent = [entry(number, f"{number - 53}.3.8.2") for number in range(54, 107)]
        with self.assertRaisesRegex(ValueError, "重号"):
            dev_version.validate_versions([*old, *subsequent])

    def test_release_boundary_comes_from_fields_and_preserves_eight_legacy_entries(self):
        old = data.parse(plan_migrate.object_at(HISTORY_ROOT, data.CUTOFF, data.LEDGER))
        self.assertEqual(len(old), 8)
        self.assertTrue(all(not dev_version.VERSION_FIELDS & row.keys() for row in old))
        data.validate([*old, entry(54, "1.3.8.2"), entry(55, "1.3.8.3")], "ledger")
        data.validate([*old, entry(60, "1.3.8.3"), entry(61, "2.3.8.3"),
                       entry(62, "1.3.9.0")], "ledger")
        with self.assertRaisesRegex(ValueError, "不能退回旧版本制"):
            dev_version.validate_versions([*old, entry(60, "1.3.8.3"),
                                           {"round": 61, "version": "61.3.8.3"}])

    def test_utf8_canonical_vector(self):
        original = b'{"z":"\\r\\n","\xe4\xb8\xad":"\\u56f4","a":["x",1,null]}\r\n'
        value = data.parse(original)
        value["z"] = data.normalize(value["z"])
        expected = '{\n  "a": [\n    "x",\n    1,\n    null\n  ],\n  "z": "\\n",\n  "中": "围"\n}\n'
        self.assertEqual(data.encode_json(value), expected.encode("utf-8"))
        for invalid in (b'\xef\xbb\xbf{}', b'{"a":1,"a":2}', b'[1.5]', b'[NaN]', b'"\\ud800"',
                        b'"\xff"'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                data.parse(invalid)

    def test_render_fields_and_unknown_fields(self):
        sequence = {"schema_version": 1, "rounds": [planned(54, "1.3.8.2")]}
        log = iteration()
        worklist = {"schema_version": 1, "context": "", "items": [
            dict(id="C8", body="", title="归档", status="archived", depends_on=[], round=None, note="")]}
        ledger = [entry(54, "1.3.8.2")]
        cutoff = plan_migrate.object_at(HISTORY_ROOT, data.CUTOFF, data.LEDGER)
        ledger = data.parse(cutoff) + ledger
        defs = data.schema_definitions()
        for value, renderer, names, nested, label in (
            (sequence, data.render_sequence, ("sequence", "round"), sequence["rounds"][0], "rounds"),
            (log, data.render_iteration, ("iteration", "attempt"), log["attempts"][0], "attempts"),
            (worklist, data.render_worklist, ("worklist", "workItem"), worklist["items"][0], "items"),
            (ledger, data.render_ledger, ("legacyLedgerEntry", "newLedgerEntry"), ledger[-1], "summary"),
        ):
            rendered = renderer(value).decode()
            for name in names:
                for field in defs[name]["properties"]:
                    if field != label:
                        self.assertIn(field, rendered)
            self.assertEqual(rendered.count("## 3.8.2"), 0 if label == "attempts" or label == "items" else 1)
            self.assertEqual(renderer(value), renderer(data.parse(data.encode_json(value))))
            nested["extra_note"] = "unknown"
            with self.assertRaisesRegex(ValueError, "extra_note"):
                renderer(value)
            del nested["extra_note"]

    def test_changelog_direct_summary_and_separate_metadata(self):
        old = data.parse(plan_migrate.object_at(HISTORY_ROOT, data.CUTOFF, data.LEDGER))
        current = entry(54, "1.3.8.2")
        current["summary"] = "中文 | \\ path\n\n```md\n## 22.3.9.0\n```  \n"
        rendered = data.render_ledger([*old, current])
        remaining = rendered.split(b"\n\n", 2)[2]
        for record in (current, *reversed(old)):
            with self.subTest(round=record["round"]):
                title = f"## {record['version']}（{record['date']}，R{record['round']}）"
                block = f"{title}\n\n{record['summary']}\n\n".encode("utf-8")
                self.assertTrue(remaining.startswith(block))
                remaining = remaining[len(block):]
        self.assertTrue(remaining.startswith("## 账本字段\n\n".encode("utf-8")))
        self.assertIn(b"- **commit** `null`", rendered)
        self.assertNotIn(b"\r", rendered)

    def test_new_multiline_authorities_reject_non_lf_fields(self):
        log = iteration()
        log["attempts"][0]["context"] = "中文 | 原行\r\n下一行"
        with self.assertRaisesRegex(ValueError, r"R54\.attempts\[0\]\.context"):
            data.render_iteration(log)
        old = data.parse(plan_migrate.object_at(HISTORY_ROOT, data.CUTOFF, data.LEDGER))
        current = dict(entry(54, "1.3.8.2"), summary=log["attempts"][0]["context"])
        with self.assertRaisesRegex(ValueError, r"R54\.summary"):
            data.render_ledger([*old, current])

    def test_nested_review_uses_unambiguous_code_delimiter(self):
        _, historical, _ = plan_migrate.reconstruct(HISTORY_ROOT)
        source = next(row for row in historical if row["round"] == 44)
        view = data.render_sequence({"schema_version": 1, "rounds": [source]}).decode()
        self.assertIn("legacy_cell", view)
        self.assertIn("reason", view)
        with self.assertRaisesRegex(ValueError, "unknown"):
            data.render_sequence({"schema_version": 1, "rounds": [
                dict(source, review=dict(source["review"], rogue="游离字段"))]})

    def test_frozen_dev_worklist_reconciles_landed_status_and_round(self):
        markdown = (
            "## 1. 排期\n| R45 | D1+D2 | 四段版本 |\n\n"
            + "".join(f"## {n + 2}. P{n} 计划项\n" for n in range(7))
            + "".join(f"| C{n} | 台账 open | 旧说明 |\n" for n in range(2, 12))
            + "| D3 | 已闭环 | 发布 |\n"
            + "".join(f"| D{n} | 大件 | 原备注 |\n" for n in range(4, 8))
        )
        raw = markdown.encode("utf-8")
        unbound, _ = plan_migrate.convert_worklist(raw)
        unbound_items = {row["id"]: row for row in unbound["items"]}
        self.assertEqual(unbound_items["C5"]["status"], "open")
        with patch.object(plan_migrate, "WORKLIST_SHA", data.digest(raw)):
            payload, _ = plan_migrate.convert_worklist(raw)
        items = {row["id"]: row for row in payload["items"]}
        expected = {
            "P0": 44, "P1": 45, "P2": 47, "P3": 49, "P4": 51,
            "D1": 45, "D2": 45, "D3": None, "D5": 44,
            "C2": 50, "C3": 50, "C4": 50, "C5": 48, "C6": 50, "C7": 50, "C8": 48,
            "C9": 50, "C10": 50,
        }
        decisions = {token: (row["status"], row["round"]) for token, row in items.items()}
        self.assertEqual(decisions, {
            **{token: ("landed", number) for token, number in expected.items()},
            **dict.fromkeys(("C11", "D4", "D6", "D7", "P5", "P6"), ("open", None)),
        })
        self.assertEqual(items["C5"]["body"], unbound_items["C5"]["body"])
        self.assertIn(b"- **round** `48`", data.render_worklist(payload))


class GitContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proof, cls.rows, cls.logs = plan_migrate.reconstruct(HISTORY_ROOT)
        cls.ledger = data.parse(plan_migrate.object_at(HISTORY_ROOT, data.CUTOFF, data.LEDGER))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)
        self.root = self.temp / "template"
        osnorm.run_text(["git", "clone", "-q", "--no-checkout", "--shared", str(HISTORY_ROOT), str(self.root)],
                        check=True)
        self.git("switch", "-q", "-C", "dev", data.CUTOFF)
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.hooksPath", str(self.temp / "disabled-hooks"))
        self.product = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/dev", self.product)
        self.seq = {"schema_version": 1, "rounds": copy.deepcopy(self.rows) + [planned(54, "1.3.8.2")]}
        self.entries = copy.deepcopy(self.ledger)
        self.logs_by_round = {data.parse(raw)["round"]: data.parse(raw) for raw in self.logs.values()}
        self.logs_by_round[54] = iteration()
        self.write("README_DEV.md", b"# Dev guide\n")
        self.write(plan_migrate.PROOF, data.encode_json(self.proof))
        self.sync()
        self.base = self.commit("structured baseline")
        self.worklist = self.temp / "WORKLIST.json"
        refs = sorted({token for row in self.rows for token in row["worklist_refs"]}, key=data.work_key)
        self.work_items = [dict(id=token, title=token, body="", status="archived", depends_on=[],
                               round=None, note="") for token in refs]
        osnorm.write_bytes(self.worklist, data.encode_json(
            {"schema_version": 1, "items": self.work_items, "context": ""}))
        osnorm.write_bytes(self.worklist.with_suffix(".md"), data.render_worklist(
            data.load(self.worklist, "worklist")))

    def git(self, *args):
        return plan_migrate.git(self.root, *args).decode().strip()

    def write(self, path, raw):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        osnorm.write_bytes(target, raw)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-qm", message, "--allow-empty")
        return self.git("rev-parse", "HEAD")

    def sync(self):
        self.write(data.SEQUENCE, data.encode_json(self.seq))
        self.write(data.LEDGER, data.encode_json(self.entries))
        for number, log in self.logs_by_round.items():
            self.write(f"{data.ITERATIONS}/R{number}.json", data.encode_json(log))
        for path, payload in plan_check.views(self.root, self.seq, self.entries, self.logs_by_round).items():
            self.write(path, payload)

    def read_checks(self, **kwargs):
        args = {"worklist_arg": str(self.worklist), **kwargs}
        output = sequence_check.run(self.root, **args)
        return output, {check["id"]: check for check in output["checks"]}

    def assert_status(self, check, expected, **kwargs):
        result, report = self.read_checks(**kwargs)
        self.assertEqual(report[check]["status"], expected, report[check])
        return result

    def land(self):
        self.seq["rounds"][-1].update(status="landed", commit=self.product, review=review())
        self.entries.append(entry(54, "1.3.8.2", self.logs_by_round[54]))
        self.sync()

    def test_s13_legacy_six_fields_and_unknown(self):
        source = copy.deepcopy(self.seq["rounds"][0])
        mutations = {"round": 43, "version": "44.3.9.0", "commit": self.product,
                     "scope": "改范围", "review": dict(source["review"], reason="改评审"), "note": ""}
        for key, value in mutations.items():
            with self.subTest(key=key):
                self.seq["rounds"][0] = dict(source, **{key: value})
                self.sync()
                self.assert_status("S13", "FAIL")
        self.seq["rounds"][0] = source
        self.sync()
        self.seq["rounds"][0]["extra_note"] = "未知"
        self.write(data.SEQUENCE, data.encode_json(self.seq))
        self.assert_status("S13", "FAIL")

    def test_s13_rewritten_restored_merge_same_tree(self):
        self.git("switch", "-qc", "side")
        replay = copy.deepcopy(self.seq)
        row = self.seq["rounds"][2]
        row["commit"], row["review"]["notes"] = self.product, ""
        self.sync()
        violation = self.commit("changed product commit and review")
        self.seq = replay
        self.sync()
        self.commit("restored data")
        self.git("switch", "-q", "dev")
        self.git("merge", "-q", "--no-ff", "-m", "merge restored side", "side")
        self.assertEqual(self.git("diff", self.base, "HEAD"), "")
        _, checks = self.read_checks()
        self.assertEqual(checks["S13"]["status"], "FAIL")
        self.assertIn(violation, str(checks["S13"]["findings"]))

    def test_s13_temporary_delete_and_restore(self):
        self.git("rm", "-q", data.SEQUENCE)
        self.commit("authority briefly deleted")
        self.sync()
        self.commit("authority restored")
        self.assert_status("S13", "FAIL")

    def test_s13_paired_deletion_and_append(self):
        self.land()
        self.assert_status("S13", "PASS")
        self.commit("first landing")
        self.entries.pop()
        self.seq["rounds"].pop()
        self.sync()
        for number in ("S3", "S6", "S8", "S13"):
            self.assert_status(number, "FAIL")

    def test_s7_all_parents_and_uncommitted_precheck(self):
        self.land()
        output = self.assert_status("S7", "DEGRADED")
        self.assertEqual(output["first_entries"], {})
        self.git("switch", "-qc", "side")
        origin = self.commit("first ledger entry on second parent")
        self.git("switch", "-q", "dev")
        self.commit("independent unchanged first parent")
        self.git("merge", "-q", "--no-ff", "-m", "merge", "side")
        output = self.assert_status("S7", "DEGRADED")
        self.assertEqual(output["first_entries"]["54"], [{"commit": origin, "path": data.LEDGER}])

    def test_s7_conflicting_first_sources(self):
        self.git("switch", "-qc", "side")
        self.land()
        side = self.commit("side birth")
        self.git("switch", "-q", "dev")
        self.entries[-1]["summary"] = "different original"
        self.sync()
        self.commit("independent different birth")
        self.git("merge", "-q", "-s", "ours", "--no-ff", "-m", "merge divergent birth", "side")
        _, checks = self.read_checks()
        self.assertEqual(checks["S7"]["status"], "FAIL")
        self.assertIn(side, str(checks["S7"]["findings"]))

    def test_s12_canonical_whole_round(self):
        self.land()
        self.commit("freeze landed iteration")
        path = f"{data.ITERATIONS}/R54.json"
        original = self.logs_by_round[54]
        import json
        self.write(path, json.dumps(original, ensure_ascii=False, indent=4).encode())
        self.assert_status("S12", "DEGRADED")  # Old seven still carry no-commit status.
        for kind in ("conclusion", "falsification", "append", "evidence", "context"):
            with self.subTest(kind=kind):
                changed = copy.deepcopy(original)
                if kind == "append":
                    changed["attempts"].append(dict(changed["attempts"][0], it=2))
                elif kind == "evidence":
                    changed["attempts"][0]["evidence"].reverse()
                elif kind == "context":
                    changed["context"] = "different introduction"
                else:
                    changed["attempts"][0][kind] = ""
                self.write(path, data.encode_json(changed))
                self.write(data.iteration_view(54), data.render_iteration(changed))
                self.assert_status("S12", "FAIL")

    def test_s5_bad_path_bad_json_and_dangling(self):
        self.assert_status("S5", "PASS")
        self.assert_status("S5", "FAIL", worklist_arg=str(self.temp / "missing.json"))
        osnorm.write_bytes(self.worklist, b'{"items": [], "items": []}')
        self.assert_status("S5", "FAIL")
        self.work_items.pop()
        osnorm.write_bytes(self.worklist, data.encode_json(
            {"schema_version": 1, "items": self.work_items, "context": ""}))
        self.assert_status("S5", "FAIL")

    def test_s8_protected_prefix_tampering(self):
        variants = (dict(self.entries[0], summary="变更"), dict(self.entries[0], commit=self.product))
        for value in variants:
            with self.subTest(value=value):
                self.write(data.LEDGER, data.encode_json([value, *self.entries[1:]]))
                self.assert_status("S8", "FAIL")
        self.write(data.LEDGER, data.encode_json([*self.entries[:1], entry(54, "1.3.8.2"), *self.entries[1:]]))
        self.assert_status("S8", "FAIL")

    def test_missing_migration_source(self):
        (self.root / plan_migrate.PROOF).unlink()
        self.assert_status("S13", "FAIL")

    def test_identical_first_sources_merge_and_prior_iteration_prefix(self):
        self.git("switch", "-qc", "side")
        self.land()
        first = self.commit("first identical source")
        self.git("switch", "-q", "dev")
        self.sync()
        second = self.commit("second identical source")
        self.git("merge", "-q", "--no-ff", "-m", "merge identical branches", "side")
        output = self.assert_status("S7", "DEGRADED")
        self.assertEqual({row["commit"] for row in output["first_entries"]["54"]}, {first, second})
        self.assert_status("S12", "DEGRADED")

    def test_pre_landing_iteration_parent_and_legacy_md_drift(self):
        self.logs_by_round[54]["attempts"][0]["conclusion"] = "mutated pre-landing attempt"
        self.sync()
        self.commit("change parent attempt before landing")
        self.assert_status("S12", "FAIL")
        path = self.root / data.ITERATIONS / "R47.md"
        original = path.read_bytes()
        osnorm.write_bytes(path, original + b"x")
        _, checks = self.read_checks()
        self.assertIn("旧 MD 原件 SHA/节数", str(checks["S12"]["findings"]))

    def test_worklist_zero_and_view_drift_affect_only_s5_and_fix_is_idempotent(self):
        osnorm.write_bytes(self.worklist, data.encode_json({"schema_version": 1, "items": [], "context": ""}))
        self.assert_status("S5", "FAIL")
        self.assert_status("S1", "PASS")
        osnorm.write_bytes(self.worklist, data.encode_json(
            {"schema_version": 1, "items": self.work_items, "context": "中文 | \\ \n"}))
        self.assert_status("S5", "FAIL")
        self.assert_status("S1", "PASS")
        self.assert_status("S5", "PASS", fix=True)
        first = self.worklist.with_suffix(".md").read_bytes()
        self.assert_status("S5", "PASS", fix=True)
        self.assertEqual(first, self.worklist.with_suffix(".md").read_bytes())

    def test_worklist_multiline_authorities_reject_crlf(self):
        original = data.load(self.worklist, "worklist")
        for field in ("context", "body", "note"):
            with self.subTest(field=field):
                value = copy.deepcopy(original)
                target = value if field == "context" else value["items"][0]
                target[field] = "中文 | 第一行\n第二行"
                osnorm.write_bytes(self.worklist, data.encode_json(value))
                self.assert_status("S5", "PASS", fix=True)
                target[field] = target[field].replace("\n", "\r\n")
                osnorm.write_bytes(self.worklist, data.encode_json(value))
                _, checks = self.read_checks(fix=True)
                self.assertEqual(checks["S5"]["status"], "FAIL")
                path = "worklist.context" if field == "context" else f"worklist.items[0].{field}"
                self.assertIn(path, checks["S5"]["detail"])

    def test_first_policy_mismatch_remains_red_after_restore(self):
        filename = self.root / "AGENT_RULES.md"
        original = filename.read_bytes()
        changed = original.replace("模板政策版本：`3.8.2`".encode(), "模板政策版本：`3.9.0`".encode())
        self.assertNotEqual(original, changed)
        self.write(filename, changed)
        self.land()
        self.commit("first entry under incorrect policy")
        self.write(filename, original)
        self.commit("restore policy head")
        _, checks = self.read_checks()
        self.assertEqual(checks["S7"]["status"], "FAIL")
        self.assertIn("首次入账政策版本不符", str(checks["S7"]["findings"]))

    def test_shallow_first_entry_cannot_release_or_hide_legacy_degrade(self):
        self.land()
        self.commit("first entry not fully present in the shallow clone")
        shallow = self.temp / "shallow"
        osnorm.run_text(["git", "clone", "--depth", "1", "--branch", "dev", self.root.as_uri(),
                         str(shallow)], check=True)
        result = sequence_check.run(shallow, str(self.worklist))
        checks = {check["id"]: check["status"] for check in result["checks"]}
        self.assertEqual(checks["S7"], "FAIL")
        self.assertEqual(checks["S12"], "FAIL")

    def test_independent_replay_detects_missing_historical_source(self):
        get_blob = plan_migrate.blob
        for path, oid in self.proof["source"].items():
            def read(root, requested):
                if requested == oid:
                    raise ValueError("injected missing object")
                return get_blob(root, requested)
            with self.subTest(path=path), patch.object(plan_migrate, "blob", side_effect=read):
                with self.assertRaisesRegex(ValueError, "missing object"):
                    plan_migrate.reconstruct(self.root)

    def test_release_rejects_crlf_in_persisted_iteration(self):
        path = f"{data.ITERATIONS}/R54.json"
        self.logs_by_round[54]["attempts"][0]["context"] = "中文 | 原行\r\n下一行"
        self.write(path, data.encode_json(self.logs_by_round[54]))
        _, report = self.read_checks()
        self.assertEqual(report["S12"]["status"], "FAIL")
        self.assertIn("R54.attempts[0].context", report["S12"]["findings"][0]["message"])

    def test_old_shadow_runs_pinned_checker_against_old_inputs(self):
        original = self.temp / "WORKLIST.before.md"
        osnorm.write_bytes(original, ("\n".join(item["id"] for item in self.work_items) + "\n").encode())
        spec = {"before": self.product, "anchor": self.product}
        identity, raw = plan_cutover.replay_old_shadow(self.root, spec, original)
        self.assertEqual(identity["checker_commit"], plan_cutover.OLD_CHECKER)
        self.assertEqual(identity["worklist_sha256"], data.digest(original.read_bytes()))
        self.assertEqual(plan_cutover._shadow_statuses(raw)["S12"], "PASS")
        output, _ = self.read_checks()
        current = {check["id"]: check["status"] for check in output["checks"]}
        record = {"input": identity, "old_output_sha256": data.digest(raw), "new": current}
        _, replay = plan_cutover.replay_old_shadow(self.root, spec, original)
        self.assertEqual(replay, raw)
        plan_cutover.verify_shadow(record, raw, identity, replay, current)

        skeleton = {"skipped": False, "checks": [{"id": name, "status": status}
                    for name, status in plan_cutover._shadow_statuses(raw).items()]}
        partial = data.encode_json(skeleton)
        with self.assertRaisesRegex(ValueError, "complete report"):
            plan_cutover.verify_shadow(dict(record, old_output_sha256=data.digest(partial)),
                                       partial, identity, replay, current)
        alterations = {"status": "FAIL", "detail": "fabricated old run evidence",
                       "findings": [{"message": "fabricated finding", "file": None, "line": None, "round": None}]}
        for field, value in alterations.items():
            archived = data.parse(raw)
            next(check for check in archived["checks"] if check["id"] == "S2")[field] = value
            changed = data.encode_json(archived)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "independent replay"):
                plan_cutover.verify_shadow(dict(record, old_output_sha256=data.digest(changed)),
                                           changed, identity, replay, current)
        current = dict(current, S3="FAIL")
        with self.assertRaisesRegex(ValueError, "unapproved shadow"):
            plan_cutover.verify_shadow(dict(record, new=current), raw, identity, replay, current)
        with self.assertRaisesRegex(ValueError, "already uses the structured plan"):
            plan_cutover.replay_old_shadow(self.root, dict(spec, before=self.base), original)

    def test_worklist_markdown_requires_matching_authority(self):
        rows = [dict(planned(55, "1.3.8.3"), worklist_refs=["P7"])]
        worklist = self.temp / "dev-WORKLIST.json"
        item = dict(id="P7", title="R55", body="", status="planned", depends_on=[], round=55, note="")
        value = {"schema_version": 1, "context": "", "items": [item]}
        view = self.temp / "WORKLIST.md"
        worklist.write_bytes(data.encode_json(value))
        view.write_bytes(data.render_worklist(value))
        for path in (worklist, view):
            self.assertEqual(plan_check._worklist(self.root, path, rows)[1][0], "PASS")
        view.write_bytes(view.read_bytes() + b"\n")
        self.assertEqual(plan_check._worklist(self.root, view, rows)[1][0], "FAIL")

    def test_r54_version_correspondence_reports_actual_sources(self):
        for name in ("release.py", "dev_version.py", "plan_data.py", "plan_history.py", "plan_migrate.py"):
            shutil.copy2(ROOT / "scripts" / name, self.root / "scripts" / name)
        self.write(".workspace/plan.schema.json", data.SCHEMA.read_bytes())
        self.assertEqual(dev_version.check(self.root), "1.3.8.2")
        policy = (self.root / "AGENT_RULES.md").read_bytes()
        self.write("AGENT_RULES.md", policy.replace("模板政策版本：`3.8.2`".encode(),
                                                   "模板政策版本：`3.9.0`".encode()))
        with self.assertRaisesRegex(ValueError, r"AGENT_RULES.md: R54 政策头.*3.8.2.*3.9.0"):
            dev_version.check(self.root)
        self.write("AGENT_RULES.md", policy)
        row = self.seq["rounds"][-1]
        row.update(version="54.3.8.2", dev_seq=54)
        self.sync()
        with self.assertRaisesRegex(ValueError, r"SEQUENCE.json: R54.version.*1.3.8.2.*54.3.8.2"):
            dev_version.check(self.root)
        row.update(version="1.3.8.2", dev_seq=1)
        self.land()
        self.assertEqual(dev_version.check(self.root), "1.3.8.2")
        self.write(data.CHANGELOG, b"fabricated")
        with self.assertRaisesRegex(ValueError, r"CHANGELOG_DEV.md:1: .*fabricated"):
            dev_version.check(self.root)
        corrupted = copy.deepcopy(self.entries)
        corrupted[0]["summary"] = "tampered"
        self.write(data.LEDGER, data.encode_json(corrupted))
        with self.assertRaisesRegex(ValueError, r"release_dev.json: .*八条"):
            dev_version.check(self.root)

    def test_check_r55_planned_after_policy_change(self):
        self.land()
        self.seq["rounds"].append(dict(planned(55, "1.3.8.3"), depends_on=[54]))
        self.sync()
        policy = (self.root / "AGENT_RULES.md").read_bytes()
        self.write("AGENT_RULES.md", policy.replace("模板政策版本：`3.8.2`".encode(),
                                                   "模板政策版本：`3.8.3`".encode()))
        for name in ("release.py", "dev_version.py", "plan_data.py", "plan_history.py", "plan_migrate.py"):
            shutil.copy2(ROOT / "scripts" / name, self.root / "scripts" / name)
        self.write(".workspace/plan.schema.json", data.SCHEMA.read_bytes())
        self.assertEqual(dev_version.check(self.root), "1.3.8.3")
        self.assertEqual(dev_version.check(self.root, 54), "1.3.8.2")

    def test_r54_s9_consumes_inline_review(self):
        self.land()
        self.assert_status("S9", "PASS")
        self.seq["rounds"][-1]["review"] = copy.deepcopy(review())
        self.seq["rounds"][-1]["review"].update(verdict="pass-with-notes", notes="")
        self.sync()
        self.assert_status("S9", "FAIL")

    def test_cutover_reverse_patch_restores_whole_parent_tree(self):
        before = plan_cutover.OLD_CHECKER
        self.git("switch", "-q", "-C", "dev", before)
        self.write("README_DEV.md", b"# Dev guide\n")
        self.write(plan_migrate.PROOF, data.encode_json(self.proof))
        self.write("scripts/plan_cutover.py", (ROOT / "scripts/plan_cutover.py").read_bytes())
        self.sync()
        cutover = self.commit("complete cutover fixture")
        patch_path = self.temp / "rollback.patch"
        patch_path.write_bytes(plan_cutover.rollback_patch(self.root, cutover))
        self.git("apply", "--index", "--check", str(patch_path))
        self.git("apply", "--index", str(patch_path))
        self.assertEqual(self.git("write-tree"), self.git("rev-parse", before + "^{tree}"))

    def test_release_recovery_and_concurrent_writer(self):
        path = str(release.DEV_LEDGER)
        original = (self.root / path).read_bytes()
        with release._dev_lock(self.root) as journal:
            child = osnorm.run_text([sys.executable, "-B", "-c",
                                     "import release; release.recover_dev(__import__('pathlib').Path.cwd())"],
                                    cwd=self.root, env=dict(os.environ, PYTHONPATH=str(ROOT / "scripts")))
            self.assertNotEqual(child.returncode, 0)
            self.assertIn("另一个 dev 发布事务", child.stderr)
            journal.mkdir()
            release.backup(self.root, journal, release.DEV_MUTABLE)
            fingerprints = release._fingerprints(self.root, release.DEV_MUTABLE)
            osnorm.write_bytes(journal / "pending.json", data.encode_json(fingerprints))
            self.write(path, b"interrupted write")
        release.recover_dev(self.root)
        self.assertEqual((self.root / path).read_bytes(), original)
        self.assertFalse(journal.exists())


if __name__ == "__main__":
    unittest.main()
