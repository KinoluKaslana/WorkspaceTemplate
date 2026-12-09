#!/usr/bin/env python3
"""委托记录（delegation）回归：R98 扩展（3.0.0）的正反用例。

D1 父已读 → mint → 子写命中委托 → allow
D2 未 mint → 子写 deny
D3 子自行读完政策 → 仍 deny（自读不构成授权）
D4 目标越界 → deny
D5 TTL 过期 → deny
D6 gate 修订变化 → 委托失效 → deny
D7 父证据失效（父状态删除）→ deny
D8 父无读证据时 mint → 拒绝
D9 通配目标 → 拒绝
D11（R4/D8）revoke 后同 id 的旧 active 不得复活；多委托撤销最新后，
    更早一条未撤销且仍满足条件的委托继续有效（“最新有效”语义）

运行：python3 -B hooks-tests/test_delegation.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HOOKS = ROOT / ".workspace" / "hooks"
sys.path.insert(0, str(HOOKS))
import hstate  # noqa: E402
import delegations as dg  # noqa: E402
import gate_core as core  # noqa: E402


class Delegation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="deleg-")
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name) / "ws"
        (self.ws / ".workspace").mkdir(parents=True)
        (self.ws / ".workspace" / "bootstrap.json").write_text("{}", encoding="utf-8")
        self.gate = self.ws / "AGENT_RULES.md"
        self.gate.write_text("\n".join(f"line {i}" for i in range(1, 41)) + "\n", encoding="utf-8")
        self.parent = "parent-1"
        self.child = "parent-1.child-1"
        self.target = str(self.ws / "out.txt")

    def mark_read(self, scope):
        body = self.gate.read_bytes()
        fp = f"c{len(body)}:{core.sha256_hex(body)}"
        st = core.load_state(str(self.ws), "cc", scope)
        st["reads"]["AGENT_RULES.md"] = {
            "anchor": "content", "fingerprint": fp, "fingerprint_source": "tool_response",
            "coverage": [[1, len(body.split(b"\n"))]], "complete": True,
        }
        core.save_state(str(self.ws), "cc", scope, st)

    def pre(self, target, scope=None):
        return core.evaluate_pre_write(str(self.ws), "cc", scope or self.child, [target])

    def mint(self, targets=None, ttl=1800):
        return dg.mint(str(self.ws), self.parent, self.child, targets or [self.target], "cc", ttl)

    def test_d1_delegation_allows(self):
        self.mark_read(self.parent)
        self.mint()
        self.assertEqual(self.pre(self.target)["action"], "allow")

    def test_d2_no_delegation_denies(self):
        self.mark_read(self.parent)
        self.assertEqual(self.pre(self.target)["action"], "deny")

    def test_d3_child_self_read_not_enough(self):
        self.mark_read(self.child)
        self.assertEqual(self.pre(self.target)["action"], "deny")

    def test_d4_out_of_scope_denies(self):
        self.mark_read(self.parent)
        self.mint([self.target])
        self.assertEqual(self.pre(str(self.ws / "other.txt"))["action"], "deny")

    def test_d5_expired(self):
        self.mark_read(self.parent)
        self.mint(ttl=1)
        time.sleep(2)
        self.assertEqual(self.pre(self.target)["action"], "deny")

    def test_d6_gate_revision_change(self):
        self.mark_read(self.parent)
        self.mint()
        self.gate.write_text(self.gate.read_text(encoding="utf-8") + "extra\n", encoding="utf-8")
        self.mark_read(self.parent)
        self.assertEqual(self.pre(self.target)["action"], "deny")

    def test_d7_parent_evidence_lost(self):
        self.mark_read(self.parent)
        self.mint()
        (hstate.state_dir(self.ws) / f"cc-{self.parent}.json").unlink()
        self.assertEqual(self.pre(self.target)["action"], "deny")

    def test_d8_mint_requires_parent_evidence(self):
        with self.assertRaises(SystemExit):
            self.mint()

    def test_d9_wildcard_rejected(self):
        self.mark_read(self.parent)
        with self.assertRaises(SystemExit):
            dg.mint(str(self.ws), self.parent, self.child, [str(self.ws / "*.txt")], "cc")

    def test_d10_check_falls_back_when_osnorm_missing(self):
        """D4/M2：最小 hook 副本无 osnorm、无委托账本时，check 仍输出否定 JSON。

        夹具必须按私有仓树布局放置：`<tmp>/min-hook-tree/.workspace/hooks/`，
        这样 `osnorm_loader.candidate_a()`（hooks 的 parents[2]/scripts）落在
        `<tmp>/min-hook-tree/scripts/osnorm.py`，不会探出临时目录；candidate_b
        也落在私有临时 ws 内。基线行为：rc=1、stdout={"valid": false}\n、
        stderr 为空；输出侧装载失败不得把已判定的否定结果变成 traceback。
        """
        tree = Path(self.tmp.name) / "min-hook-tree"
        hookdir = tree / ".workspace" / "hooks"
        shutil.copytree(HOOKS, hookdir, ignore=shutil.ignore_patterns("__pycache__"))
        self.assertEqual((hookdir / "delegations.py").resolve().parents[2] / "scripts" / "osnorm.py",
                         tree.resolve() / "scripts" / "osnorm.py")
        self.assertFalse((tree / "scripts" / "osnorm.py").exists())
        ws = Path(self.tmp.name) / "min-ws"
        (ws / ".workspace").mkdir(parents=True)
        (ws / ".workspace" / "bootstrap.json").write_text("{}", encoding="utf-8")
        self.assertFalse((ws / "scripts" / "osnorm.py").exists())
        env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONDONTWRITEBYTECODE": "1"}
        p = subprocess.run(
            [sys.executable, "-B", str(hookdir / "delegations.py"), "check",
             "--workspace", str(ws), "--child", "test", "--target", "demo"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=30)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(p.stderr, "")
        self.assertEqual(p.stdout, '{"valid": false}\n')

    def cli(self, cmd, *extra):
        """按真实命令边界跑 delegations.py（rc/stdout 是 D8 回归的判据）。"""
        return subprocess.run(
            [sys.executable, "-B", str(HOOKS / "delegations.py"), cmd,
             "--workspace", str(self.ws), *extra],
            capture_output=True, text=True, encoding="utf-8",
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=30)

    def check_cli(self):
        return self.cli("check", "--child", self.child, "--target", self.target, "--client", "cc")

    def test_d11_revoke_invalidates_old_active(self):
        """D8（R4）：`mint → check → revoke → check` 必须 invalid。

        revoke() 保持 append-only：只追加同 id 的 revoked 副本，原 active 行仍在账本里。
        因此 find_valid() 必须按 id 整组跳过已撤销记录，而不是只看当前行的 status；
        同时不得把“撤销最新一条”扩大成“全部失效”——更早一条未撤销且仍满足条件的
        委托按“最新有效”语义继续有效，且返回的必须是它而不是被撤销 id 的原 active 行。
        """
        self.mark_read(self.parent)
        first = self.mint()

        p = self.check_cli()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["id"], first["id"])

        pr = self.cli("revoke", "--id", first["id"])
        self.assertEqual(pr.returncode, 0, pr.stderr)
        self.assertEqual(json.loads(pr.stdout), {"revoked": True})

        p = self.check_cli()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(json.loads(p.stdout), {"valid": False})
        self.assertEqual(p.stdout, '{"valid": false}\n')
        self.assertIsNone(dg.find_valid(str(self.ws), self.child, self.target, "cc"))

        # 多委托：撤销最新一条后，更早一条未被 revoke 的委托仍满足全部条件 → 仍 valid。
        # 两次都走 CLI（不同进程 → 不同 mint id），避免同进程同秒 id 相撞干扰断言。
        pe = self.cli("mint", "--parent", self.parent, "--child", self.child,
                      "--target", self.target, "--client", "cc")
        self.assertEqual(pe.returncode, 0, pe.stderr)
        earlier = json.loads(pe.stdout)
        pm = self.cli("mint", "--parent", self.parent, "--child", self.child,
                      "--target", self.target, "--client", "cc")
        self.assertEqual(pm.returncode, 0, pm.stderr)
        latest = json.loads(pm.stdout)
        self.assertNotEqual(earlier["id"], latest["id"])

        self.assertTrue(dg.revoke(str(self.ws), latest["id"]))
        p = self.check_cli()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["id"], earlier["id"])

        self.assertTrue(dg.revoke(str(self.ws), earlier["id"]))
        p = self.check_cli()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(p.stdout, '{"valid": false}\n')


if __name__ == "__main__":
    unittest.main(verbosity=2)
