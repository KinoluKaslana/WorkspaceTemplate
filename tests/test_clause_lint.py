"""clause_lint：条款属性门（meta ↔ 正文用词一致性）。"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import osnorm  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LINT = ROOT / "scripts" / "clause_lint.py"
POLICY = ROOT / "AGENT_RULES.md"
META = ROOT / ".workspace" / "clauses.meta.json"

# 条款标记按格式拼出，避免本文件被条款注册表误认为又一份政策（CROSS-FILE-DUP）
def _mark(n: str) -> str:
    return "<!-- id:" + n + " -->"


N_BODY = (f"# 规则 {_mark('R1')}\n\n"
          f"## 0. 测试 {_mark('R2')}\n\n"
          f"1. 必须做甲。 {_mark('R3')}\n"
          f"2. 不得做乙。 {_mark('R4')}\n"
          f"3. 可以做丙。 {_mark('R5')}\n"
          f"4. 这是描述，不含义务。 {_mark('R6')}\n")

N_META = {
    "R1": {"severity": "INFO", "trigger": "policy-doc", "check": "", "reviewed": False},
    "R2": {"severity": "INFO", "trigger": "policy-doc", "check": "", "reviewed": False},
    "R3": {"severity": "MUST", "trigger": "rule-layering",
           "check": "python3 scripts/mark_rules.py check AGENT_RULES.md", "reviewed": True},
    "R4": {"severity": "MUST_NOT", "trigger": "rule-layering",
           "check": "python3 scripts/verify_rules.py --workspace .", "reviewed": True},
    "R5": {"severity": "MAY", "trigger": "rule-layering", "check": "", "reviewed": False},
    "R6": {"severity": "INFO", "trigger": "rule-layering", "check": "", "reviewed": False},
}


class ClauseLint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "scripts").mkdir()
        (self.root / ".workspace").mkdir()
        shutil.copy2(LINT, self.root / "scripts" / "clause_lint.py")
        # R38e：clause_lint 的文本 I/O 走兄弟模块 osnorm（随 TEMPLATE_FILES 分发）
        shutil.copy2(ROOT / "scripts" / "osnorm.py", self.root / "scripts" / "osnorm.py")
        shutil.copy2(ROOT / "scripts" / "workspace_preflight.py",
                     self.root / "scripts" / "workspace_preflight.py")
        shutil.copy2(ROOT / "scripts" / "workspace_runtime.py",
                     self.root / "scripts" / "workspace_runtime.py")
        shutil.copy2(ROOT / "scripts" / "repo_identity.py",
                     self.root / "scripts" / "repo_identity.py")
        shutil.copy2(ROOT / "scripts" / "verify_rules.py",
                     self.root / "scripts" / "verify_rules.py")
        self.write(N_BODY, N_META)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, body, meta):
        osnorm.write_text(self.root / "AGENT_RULES.md", body, newline="lf")
        osnorm.write_text(self.root / ".workspace" / "clauses.meta.json", json.dumps(meta, ensure_ascii=False, indent=1), newline="lf")

    def run_lint(self, *args):
        return osnorm.run_text([sys.executable, str(self.root / "scripts" / "clause_lint.py"), *args], errors="replace")

    def test_t1_clean_baseline(self):
        p = self.run_lint()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("0 errors", p.stdout)

    def test_e14_bad_certification_contract(self):
        meta = dict(N_META)
        meta["R3"] = {**meta["R3"], "certified_by": "git_repo",
                      "sunk_to": ".workspace/skills/missing/SKILL.md"}
        self.write(N_BODY, meta)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("E14", p.stdout)

    def test_e14_distinguishes_contracts(self):
        for v1, v2, expected in (
            ("python_runtime", "toolchain", 0),
            (None, "toolchain", 0),
            ("toolchain", "toolchain", 1),
            ("python_runtime", "python_runtime", 1),
            ("python_runtime", "git", 1),
            ("python_runtime", None, 1),
        ):
            with self.subTest(v1=v1, v2=v2):
                meta = json.loads(json.dumps(N_META))
                if v1 is not None:
                    meta["R3"]["certified_by"] = v1
                if v2 is not None:
                    meta["R3"]["certified_by_v2"] = v2
                self.write(N_BODY, meta)
                result = self.run_lint()
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                if expected:
                    self.assertIn("E14", result.stdout)

    def test_t2_missing_meta_is_error(self):
        meta = dict(N_META)
        del meta["R4"]
        self.write(N_BODY, meta)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1)
        self.assertIn("E2", p.stdout)

    def test_t3_stale_meta_is_error(self):
        meta = dict(N_META)
        meta["R99"] = {"severity": "INFO", "trigger": "x", "check": "", "reviewed": False}
        self.write(N_BODY, meta)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1)
        self.assertIn("E1", p.stdout)

    def test_t4_strong_without_check_is_error(self):
        meta = json.loads(json.dumps(N_META))
        meta["R3"]["check"] = ""
        self.write(N_BODY, meta)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1)
        self.assertIn("E5", p.stdout)

    def test_t5_manual_on_machine_trigger_is_error(self):
        meta = json.loads(json.dumps(N_META))
        meta["R3"]["trigger"] = "rule-layering"
        meta["R3"]["check"] = "manual:懒得写命令"
        self.write(N_BODY, meta)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1)
        self.assertIn("E8", p.stdout)

    def test_t6_unreviewed_strong_is_error(self):
        meta = json.loads(json.dumps(N_META))
        meta["R4"]["reviewed"] = False
        self.write(N_BODY, meta)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1)
        self.assertIn("E9", p.stdout)

    def test_t7_modal_mismatch_is_error(self):
        body = N_BODY.replace("1. 必须做甲。", "1. 做甲。")
        self.write(body, N_META)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1)
        self.assertIn("E7", p.stdout)

    def test_t8_vague_word_fails_by_default(self):
        body = N_BODY.replace("3. 可以做丙。", "3. 必要时可以做丙。")
        self.write(body, N_META)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1, p.stdout)      # findings>0 即失败
        self.assertIn("W2", p.stdout)
        self.assertEqual(self.run_lint("--lenient").returncode, 0)

    def test_t10_duplicate_id_is_error(self):
        body = N_BODY + "\n重复条款。 " + _mark("R3") + "\n"
        self.write(body, N_META)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1)
        self.assertIn("E10", p.stdout)

    def test_t11_unmarked_tail_is_error(self):
        body = N_BODY + "\n文末多出来的一段义务。\n"
        self.write(body, N_META)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1)
        self.assertIn("E11", p.stdout)

    def test_t12_vague_word_quoted_is_example(self):
        body = N_BODY.replace("4. 这是描述，不含义务。", "4. 可以用「必要时」当例子。")
        self.write(body, N_META)
        self.assertEqual(self.run_lint().returncode, 0)          # 引号内：不当义务
        body2 = body.replace("4. 可以用「必要时」当例子。", "4. 可以用「必要时」当例子，必要时照做。")
        self.write(body2, N_META)
        p = self.run_lint()
        self.assertEqual(p.returncode, 1)                        # 引号外：仍报 W2
        self.assertIn("W2", p.stdout)

    def test_t13_clause_ref_section_mismatch_is_error(self):
        """§<n> R<m> 的章节号必须与 AGENT_RULES.md 里该条款实际所在章节一致。"""
        osnorm.write_text(self.root / ".workspace" / "SEQUENCE.md",
                          "见 AGENT_RULES.md §12 R3 的规定。\n", newline="lf")
        p = self.run_lint()
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("E13", p.stdout)
        self.assertIn("R3 实际在 §0", p.stdout)

    def test_t14_unknown_clause_ref_is_error(self):
        """引用不存在的条款号（幻觉/漂移）必须红。"""
        osnorm.write_text(self.root / ".workspace" / "SEQUENCE.md",
                          "见 AGENT_RULES.md §0 R999 的规定。\n", newline="lf")
        p = self.run_lint()
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("E12", p.stdout)

    def test_t15_correct_clause_ref_passes(self):
        osnorm.write_text(self.root / ".workspace" / "SEQUENCE.md",
                          "见 AGENT_RULES.md §0 R3 的规定。\n", newline="lf")
        p = self.run_lint()
        self.assertEqual(p.returncode, 0, p.stdout)

    def test_t9_report_counts(self):
        p = self.run_lint("--report")
        data = json.loads(p.stdout)
        self.assertEqual(data["clauses"], 6)
        self.assertEqual(data["severity"]["MUST"], 1)
        self.assertEqual(data["check_kind"]["command"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
