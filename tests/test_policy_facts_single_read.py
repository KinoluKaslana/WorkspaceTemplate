#!/usr/bin/env python3
"""`policy_facts.check()` 只解析一次 `.workspace/bootstrap.json` 的身份判据。

R29 的判据是**读盘次数**，不是产物文本：一次 `check()` 内三态只许解析一次（旧实现 5 次），
且这份解析结果**只在本调用内有效**——同进程连续多次 `check()` 必须每次重新读盘，
否则第一次的身份会残留（测试就反复调 `check()`，缓存会把后续调用钉在旧形态上）。
产物文本/顺序/数量不变由 `tests/test_docs_consistency.py` 的既有用例守。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import policy_facts as pf  # noqa: E402
import osnorm  # noqa: E402

BOOT = Path(".workspace") / "bootstrap.json"
_COPY_IGNORE = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "*.pyo", ".venv*",
                                     "venv", "node_modules", ".local", "*.log")


def _tmpdir() -> Path:
    """临时目录跟随 TMPDIR；显式给 `WS_DOCS_TMP` 时以它为准（与本仓既有约定一致）。"""
    base = os.environ.get("WS_DOCS_TMP")
    if base:
        Path(base).mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix="pf-single-read-", dir=base))
    return Path(tempfile.mkdtemp(prefix="pf-single-read-"))


class _ReadCounter:
    """只数 `bootstrap.json` 的 `osnorm.read_bytes`，其它读盘一概不记。

    R38e 起 policy_facts 的文本读取统一走 osnorm（`osnorm.read_text` 的底层就是
    `read_bytes`），判据仍是**读盘次数**，所以计数点跟着实现下沉一层，语义不变。
    """

    def __init__(self):
        self.paths: list[str] = []
        self._real = osnorm.read_bytes

    def __enter__(self):
        real = self._real

        def counting(path, *args, **kwargs):
            if Path(os.fspath(path)).name == "bootstrap.json":
                self.paths.append(str(path))
            return real(path, *args, **kwargs)

        self._patch = mock.patch.object(osnorm, "read_bytes", counting)
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()
        return False


class SingleBootstrapRead(unittest.TestCase):
    def test_one_check_reads_bootstrap_exactly_once(self):
        """一次 `check()` 只读一遍 `bootstrap.json`（旧实现 5 次）。"""
        with _ReadCounter() as counter:
            pf.check(ROOT)
        self.assertEqual(len(counter.paths), 1,
                         f"一次 check() 读了 {len(counter.paths)} 次 bootstrap.json："
                         f"{counter.paths}")

    def test_repeat_check_does_not_reuse_previous_status(self):
        """同进程第二次 `check()` 必须重新读盘；否则身份会被第一次的缓存钉住。"""
        copy = _tmpdir() / "repo"
        shutil.copytree(ROOT, copy, ignore=_COPY_IGNORE, symlinks=True)
        self.addCleanup(shutil.rmtree, copy, True)
        boot = copy / BOOT
        data = json.loads(osnorm.read_text(boot, bom=False, newline="preserve"))
        self.assertEqual(data.get("workspace_status"), "template",
                         "本用例假定副本以模板身份起跑")
        # 生成块之外写一份当前政策版本的散文副本：template 下必红，instance 下 README 豁免。
        readme = copy / "README.md"
        cur = pf.collect(copy)["policy"]
        osnorm.write_text(readme, osnorm.read_text(readme, bom=False, newline="preserve")
                          + f"\n本仓政策版本 {cur} 的散文副本。\n", newline="lf")

        with _ReadCounter() as counter:
            first = pf.check(copy)
            n_first = len(counter.paths)
            data["workspace_status"] = "active"
            osnorm.write_text(boot, json.dumps(data, ensure_ascii=False, indent=2) + "\n", newline="lf")
            second = pf.check(copy)
            n_second = len(counter.paths) - n_first

        self.assertEqual(n_first, 1, f"第一次 check() 读了 {n_first} 次")
        self.assertEqual(n_second, 1, f"第二次 check() 读了 {n_second} 次（应为重新读盘）")
        self.assertTrue(any("README.md" in x for x in first),
                        f"template 身份必须仍按模板契约查 README：{first}")
        self.assertFalse(any("README.md" in x for x in second),
                         f"翻成 active 后必须走 instance 豁免（身份来自本次读盘，不是缓存）：{second}")

    def test_standalone_checks_still_resolve_status_themselves(self):
        """`status=None` 后路：不传三态时各检查自己解析一次，语义不变（全绿）。"""
        self.assertEqual(pf.check_blocks(ROOT), [])
        self.assertEqual(pf.clause_range_offenders(ROOT), [])
        self.assertEqual(pf.literal_offenders(ROOT), [])


class ToolchainGuidanceDrift(unittest.TestCase):
    def test_live_guidance_reports_each_stale_field_with_its_location(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / ".workspace/skills/workspace-repo-sync").mkdir(parents=True)
            (root / "docs").mkdir()
            osnorm.write_text(root / ".workspace/toolchains.defaults.json", "{}")
            osnorm.write_text(root / "AGENT_RULES.md", "**0.4 迁移过渡（R4/R5 前）**")
            osnorm.write_text(root / "docs/tools.md", "配置见 §0.4 注记")
            osnorm.write_text(root / ".workspace/skills/workspace-repo-sync/SKILL.md",
                              "运行时位置见 bootstrap.python.runtime.identifier\n"
                              "版本见 bootstrap.python.version")
            self.assertEqual(set(pf.toolchain_drift_offenders(root)), {
                "AGENT_RULES.md:1: 旧工具链引导字段",
                "docs/tools.md:1: 旧工具链引导字段",
                ".workspace/skills/workspace-repo-sync/SKILL.md:1: 旧工具链引导字段",
                ".workspace/skills/workspace-repo-sync/SKILL.md:2: 旧工具链引导字段",
            })

    def test_historical_records_r6_and_pre_d9_guidance_keep_their_scope(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / ".workspace/iterations").mkdir(parents=True)
            for rel in ("CHANGELOG.md", ".workspace/SEQUENCE.md", ".workspace/iterations/old.md"):
                osnorm.write_text(root / rel, "历史记录使用 bootstrap.python.version 和 §0.4 注记")
            rules = root / "AGENT_RULES.md"
            osnorm.write_text(rules, "旧实例使用 bootstrap.python.version")
            self.assertEqual(pf.toolchain_drift_offenders(root), [])

            (root / "scripts").mkdir()
            osnorm.write_text(root / "scripts/toolchain.py", '"""D9 fixture."""')
            # Preserve the R6 installation policy and supported D7 compatibility.
            osnorm.write_text(rules, "Python 初始化只创建运行时，不得联网升级包管理器。\n"
                              "旧实例只读识别 bootstrap.python。")
            self.assertEqual(pf.toolchain_drift_offenders(root), [])


if __name__ == "__main__":
    unittest.main()
