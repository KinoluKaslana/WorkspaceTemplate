#!/usr/bin/env python3
"""gate 接线状态：克隆之后、把 harness 跑上去之前的一条只读自检。

**为什么需要它**：gate 不是克隆即生效的。三个 harness 的启用条件各不相同，而
dsh **没有项目级自动发现**——不带 `--patch .dsh/workspace-gate/cordis.yml`
启动，就等于完全没有 gate（连读证据和事后审计都不会有）。工作区里文件齐全
会给人「已经受管」的错觉，所以要有办法一条命令判「现在到底有没有接线」。

各 harness 的证据来源（只读取，不写任何东西）：

| harness | 启用条件 | 证据 |
|---|---|---|
| cc | `.claude/settings.json`（项目受信后自动加载） | `.workspace/.hook-state/<scope>/gate.log` 里 `client=cc` |
| codex | `.codex/hooks.json` | 同上，`client=codex` |
| hermes | `HERMES_ENABLE_PROJECT_PLUGINS=true` + config `plugins.enabled` | 同上，`client=hermes` |
| dsh | **每次启动**都要 `--patch`（无自动发现） | `.workspace/.dsh-gate.log` 的 `apply`（加载）+ `alive`（存活，旧插件回退 `apply`）+ `.hook-state/<scope>/dsh-*.json` 账本 |

退出码：0 = 满足要求（或没给 `--require`）；1 = `--require` 里的 harness 没证据。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path


# 文本 I/O 与 stdio 契约的单一实现：osnorm。脚本直跑（sys.path[0]=scripts/）与被
# importlib 按文件加载两种入口都要能解析兄弟模块，所以先把脚本目录钉进 sys.path。
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import osnorm  # noqa: E402 - 依赖上面的 sys.path 注入

osnorm.configure_stdio()


STATE_DIR = Path(".workspace") / ".hook-state"
GATE_STATE_FILE = "gate.json"


def _machine_scope(workspace: Path) -> str:
    """本机作用域键：**唯一来源**是 hooks 决策核心 `gate_core.machine_scope`。

    R48/P5-C8（原 O4）：这里曾复制一份「local_state 优先 + gate_core 兜底」的算法，
    两处对「两者都取不到」的收尾不同（gate_status 给 `unknown`，gate_core 给空串，状态
    目录就落回共享根）。现在先委托 gate_core，只在其不可导入（半同步/旧实例）时按同源
    顺序兜底；对同机 scope 必须逐字相同，差异由 `tests/test_gate_status.py` 钉住。
    """
    try:
        hooks = Path(workspace) / ".workspace" / "hooks"
        if str(hooks) not in sys.path:
            sys.path.insert(0, str(hooks))
        import gate_core
        scope = gate_core.machine_scope(str(Path(workspace)))
        if scope:
            return scope
    except Exception:
        pass
    try:
        scripts = Path(workspace) / "scripts"
        if (scripts / "local_state.py").is_file():
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            import local_state
            scope = local_state.machine_scope()
            if scope:
                return scope
    except Exception:
        pass
    return "unknown"


def _state_dirs(workspace: Path) -> list[Path]:
    """本机作用域目录（优先）+ 旧布局根（只读兼容）。"""
    roots = [workspace / STATE_DIR / _machine_scope(workspace), workspace / STATE_DIR]
    return [d for d in roots if d.is_dir()]


def gate_record_path(workspace: Path) -> Path:
    return workspace / STATE_DIR / _machine_scope(workspace) / GATE_STATE_FILE


CLIENTS = ("cc", "codex", "hermes", "dsh")
FUTURE_SKEW_MIN = 2.0     # 时间戳比现在超前超过这个分钟数 → 不算证据（时钟回拨 / 伪造）
GATE_LOG_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) .*client=(\w+)")
_STAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s")
_HERMES_EVENT_RE = re.compile(r"^(workspace-gate (active|disabled)|pre_tool_call|post_tool_call|pre_llm_call|on_session_(end|finalize))")


def _parse_stamp(s: str):
    try:
        return time.mktime(time.strptime(s, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return None


def _parse_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _age_minutes(ts: float) -> float:
    return round((time.time() - ts) / 60.0, 1)


def _same_workspace(path, workspace: Path) -> bool:
    if not isinstance(path, str) or not Path(path).is_absolute():
        return False
    try:
        return Path(path).resolve() == workspace
    except (OSError, ValueError, RuntimeError):
        return False


def collect(workspace: Path) -> dict:
    """返回 {client: {"last_seen_minutes": float, "sources": [...], "sessions": n}}。"""
    workspace = workspace.resolve()
    out: dict[str, dict] = {c: {"sources": [], "sessions": 0, "last_seen_minutes": None} for c in CLIENTS}

    for gate_log in [d / "gate.log" for d in _state_dirs(workspace)]:
      if gate_log.is_file():
        for line in osnorm.read_text(gate_log, errors="replace").splitlines()[-4000:]:
            m = GATE_LOG_RE.match(line)
            if not m:
                continue
            stamp, client = m.group(1), m.group(2)
            if client not in out or client == "dsh":
                continue
            ts = _parse_stamp(stamp)
            age = None if ts is None else _age_minutes(ts)
            if age is None or age < -FUTURE_SKEW_MIN:
                continue                      # 未来时间戳不算证据（时钟回拨/伪造）
            cur = out[client]["last_seen_minutes"]
            if cur is None or age < cur:
                out[client]["last_seen_minutes"] = age
            if "gate.log" not in out[client]["sources"]:
                out[client]["sources"].append("gate.log")

    # dsh 三证：apply（插件确实被加载进 dsh）+ alive（同一加载实例仍在跑；旧插件回退 apply）
    # + 账本（hook 确实处理过本工作区的事件）。同一工作区可有多个 dsh 进程：
    # 必须按 PID 分别判定加载实例，再取「任一实例仍可用」；不能只看最新 apply。
    dsh_instances = []          # [(liveness_age_minutes, used_alive)]
    dsh_log = workspace / ".workspace" / ".dsh-gate.log"
    if dsh_log.is_file():
        apply_by_pid = {}
        alive_by_pid = {}
        # 不能只读末尾 2000 行：apply 只在启动时写一次，长会话的普通事件会把它挤出尾窗。
        # 先按子串预筛再 JSON 解析，避免对整份日志逐行 json.loads。
        for line in osnorm.read_text(dsh_log, errors="replace").splitlines():
            if '"apply"' not in line and '"alive"' not in line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            event = rec.get("event")
            if event not in ("apply", "alive"):
                continue
            if not _same_workspace(rec.get("cwd"), workspace):
                continue
            ts = _parse_iso(rec.get("at"))
            if ts is None or _age_minutes(ts) < -FUTURE_SKEW_MIN:
                continue
            pid = rec.get("pid")
            pid_key = str(pid) if pid is not None else None
            if event == "apply":
                prev = apply_by_pid.get(pid_key)
                if prev is None or ts > prev:
                    apply_by_pid[pid_key] = ts
            elif pid_key is not None:
                prev = alive_by_pid.get(pid_key)
                if prev is None or ts > prev:
                    alive_by_pid[pid_key] = ts
        for pid_key, apply_ts in apply_by_pid.items():
            alive_ts = alive_by_pid.get(pid_key)
            if alive_ts is not None and alive_ts >= apply_ts:
                dsh_instances.append((_age_minutes(alive_ts), True))
            else:
                # 旧插件没有 alive，或同 PID 的心跳早于本次加载：退回 apply 的 TTL。
                dsh_instances.append((_age_minutes(apply_ts), False))

    ledgers = sorted(p for d in _state_dirs(workspace) for p in d.glob("dsh-*.json"))
    ledger_age = None
    for p in ledgers:
        # 账本里的 events[].ts / anchors.().ts 是 hook 自己写的事件时间——只有它算证据；
        # 文件 mtime 一律不算（touch 一下就把「很久以前」变成「刚刚」）。
        ts = None
        try:
            rec = json.loads(osnorm.read_text(p))
        except (ValueError, OSError):
            continue
        if not isinstance(rec, dict):
            continue
        if "workspace_root" in rec and not _same_workspace(rec["workspace_root"], workspace):
            continue
        events = rec.get("events")
        anchors = rec.get("anchors")
        entries = events.copy() if isinstance(events, list) else []
        if isinstance(anchors, dict):
            entries.extend(anchors.values())
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            cand = _parse_stamp(str(entry.get("ts") or ""))
            if (cand is not None and _age_minutes(cand) >= -FUTURE_SKEW_MIN
                    and (ts is None or cand > ts)):
                ts = cand
        if ts is None:
            # 账本里没有任何 hook 写的事件/锚时间 → 这份账本不构成证据。
            # 不要回退文件 mtime：`touch` 一下就能把「很久以前」变成「刚刚」（SOL/PRO 一致）。
            continue
        age = _age_minutes(ts)
        if ledger_age is None or age < ledger_age:
            ledger_age = age
    out["dsh"]["sessions"] = len(ledgers)
    if dsh_instances and ledger_age is not None:
        # 每个加载实例各自算「心跳（或旧插件 apply）+ 账本」的年龄；
        # 工作区只要有一个实例仍新鲜就算接线，取最年轻的那个作为 last_seen。
        best_age, best_alive = min(
            ((max(age, ledger_age), used_alive) for age, used_alive in dsh_instances),
            key=lambda item: item[0])
        out["dsh"]["last_seen_minutes"] = best_age
        sources = [".dsh-gate.log:apply", "dsh-session"]
        if best_alive:
            sources.insert(1, ".dsh-gate.log:alive")
        out["dsh"]["sources"] = sources

    # hermes：项目级 plugin 的在场信号是它自己的日志（不经 hook.py，所以 gate.log 里没有 client=hermes）
    hermes_log = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes")) / "logs" / "workspace-gate-plugin.log"
    if hermes_log.is_file():
        try:
            # 「active」只在插件加载时写一次，后面全是逐次记账；所以取"最后一条带时间戳的行"求活跃度，
            # 而不是文件 mtime——mtime 会被后续无关写入（甚至 touch）刷新，那就不叫证据了。
            text = osnorm.read_text(hermes_log, errors="replace")[-2_000_000:]
        except OSError:
            text = ""
        last_ts = None
        for line in text.splitlines():
            m = _STAMP_RE.match(line)
            if not m:
                continue
            rest = line[m.end():].strip()
            # 只认插件自己会写的事件行——无关日志行（或手写一行）不得把活跃度刷新
            if not _HERMES_EVENT_RE.match(rest):
                continue
            last_ts = _parse_stamp(m.group(1))
        if "workspace-gate active" in text and last_ts is not None:
            age = _age_minutes(last_ts)
            if age >= -FUTURE_SKEW_MIN:
                out["hermes"]["last_seen_minutes"] = age
                out["hermes"]["sources"].append("hermes-plugin.log:active")

    for c in CLIENTS:
        if out[c]["last_seen_minutes"] is None:
            out[c]["last_seen_minutes"] = None
    return out


def _migrate_legacy(ws: Path) -> dict:
    """先原子归档共享旧值，再原子清理；重试复用同一份历史。"""
    boot_path = ws / ".workspace" / "bootstrap.json"
    original = osnorm.read_text(boot_path, bom=True)
    boot = json.loads(original)
    if not isinstance(boot, dict):
        raise ValueError("bootstrap.json 顶层必须为对象")
    migrated = "gate" in boot
    record = gate_record_path(ws)
    snapshot = None
    if migrated:
        history = json.dumps(boot["gate"], ensure_ascii=False, indent=2) + "\n"
        digest = hashlib.sha256(history.encode("utf-8")).hexdigest()
        snapshot = record.parent / "gate-history" / f"bootstrap-gate-{digest}.json"
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        if not snapshot.is_file() or snapshot.read_bytes() != history.encode("utf-8"):
            osnorm.write_text(snapshot, history, newline="lf")
        # 归档期间若共享文件已变，保留新内容，由下一次调用重新读取。
        if osnorm.read_text(boot_path, bom=True) != original:
            raise ValueError("归档期间 bootstrap.json 已改变，请重试")
        del boot["gate"]
        osnorm.write_text(boot_path, json.dumps(boot, ensure_ascii=False, indent=2) + "\n",
                          newline="lf")
    return {"migrated": migrated, "removed_source": "bootstrap.gate" if migrated else None,
            "snapshot": str(snapshot) if snapshot else None,
            "source": "gate.json" if record.is_file() else "none"}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="gate 接线状态（默认只读）")
    ap.add_argument("--workspace", default=".", help="工作区根目录")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--require", default="", help="要求已接线的 harness，逗号分隔（cc,codex,hermes,dsh）")
    ap.add_argument("--ttl-minutes", type=float, default=30.0,
                    help="只把最近 N 分钟内出现的证据算作「当前活动」（政策 §15 用 30；必须为正）")
    write = ap.add_mutually_exclusive_group()
    write.add_argument("--record", action="store_true",
                    help="把结论写入本机状态 .workspace/.hook-state/<scope>/gate.json（对应 AGENT_RULES §15）")
    write.add_argument("--migrate-legacy", action="store_true",
                       help="归档共享 bootstrap.gate 旧字段后删除，保留本机 gate.json")
    ap.add_argument("--user-decision", default="",
                    help="记录用户决定来源（--record 用）；无证据时必填")
    ap.add_argument("--force", action="store_true",
                    help="允许在没有证据时记录 unconfigured（必须同时给 --user-decision）")
    args = ap.parse_args(argv)

    ws = Path(args.workspace).resolve()
    if not ws.is_dir():
        print(f"不是目录：{ws}", file=sys.stderr)
        return 2
    if args.migrate_legacy:
        if args.require or args.force or args.user_decision:
            ap.error("--migrate-legacy 不接受 --require、--force 或 --user-decision")
        try:
            result = _migrate_legacy(ws)
        except (OSError, ValueError) as exc:
            print(f"迁移失败：{exc}", file=sys.stderr)
            return 2
        if args.json:
            osnorm.emit_stdout(json.dumps(result, ensure_ascii=False) + "\n")
        else:
            print("已删除 bootstrap.gate" if result["migrated"] else "没有 bootstrap.gate")
            if result["snapshot"]:
                print(f"本机历史快照：{result['snapshot']}")
            print(f"本机结论来源：{result['source']}")
        return 0
    if args.ttl_minutes <= 0:
        # TTL=0 会让「很久以前的证据」永远算活跃（SOL R1-4）；证据必须有时效。
        print("--ttl-minutes 必须为正（0 不表示「不看时间」，表示非法）", file=sys.stderr)
        return 2
    data = collect(ws)

    required = [c.strip() for c in args.require.split(",") if c.strip()]
    bad_req = [c for c in required if c not in CLIENTS]
    if bad_req:
        print(f"未知 harness：{bad_req}（可选 {list(CLIENTS)}）", file=sys.stderr)
        return 2

    def active(client: str) -> bool:
        age = data[client]["last_seen_minutes"]
        if age is None:
            return False
        return args.ttl_minutes <= 0 or age <= args.ttl_minutes

    missing = [c for c in required if not active(c)]
    result = {
        "workspace": str(ws),
        "ttl_minutes": args.ttl_minutes,
        "clients": {c: {**data[c], "active": active(c)} for c in CLIENTS},
        "required": required,
        "missing": missing,
        "ok": not missing,
    }

    if args.json:
        osnorm.emit_stdout(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    else:
        print(f"工作区：{ws}")
        for c in CLIENTS:
            st = "有证据" if active(c) else ("缺证据" if data[c]["last_seen_minutes"] is None else "过期")
            age = data[c]["last_seen_minutes"]
            age_s = "—" if age is None else f"{age} 分钟前"
            print(f"  {c:<7} {st:<6} {age_s:<12} {','.join(data[c]['sources']) or '—'}")
        if missing:
            print(f"\n未接线：{', '.join(missing)}")
            if "dsh" in missing:
                print("dsh 没有自动发现，必须带 patch 启动："
                      "dsh --profile web --patch .dsh/workspace-gate/cordis.yml")
            if "hermes" in missing:
                print("hermes 需要 HERMES_ENABLE_PROJECT_PLUGINS=true 且 config 里 plugins.enabled 含 workspace-gate")
        else:
            print("\nOK：要求的 harness 都有证据")

    if args.record:
        return _record(ws, data, required, missing, args, active)

    return 0 if not missing else 1


def _record(ws: Path, data: dict, required: list[str], missing: list[str],
            args, active) -> int:
    """把结论写进本机状态（`<ws>/.workspace/.hook-state/<scope>/gate.json`，AGENT_RULES §15 R116）。

    - 无 `--require` 不记录：不知道在判哪个 harness，写进去就是假事实。
    - 有证据 → `configured`；缺证据 → 拒绝，除非 `--force` **且**给了用户决定来源。
    - 结论按机器分片：别的机器同步过来的 gate.json 不会被当成本机结论。
    """
    if not required:
        print("--record 必须同时给 --require <harness>（记录的是「哪一端接线了」）", file=sys.stderr)
        return 2
    boot_path = ws / ".workspace" / "bootstrap.json"
    try:
        boot = json.loads(osnorm.read_text(boot_path, bom=True))
        if not isinstance(boot, dict):
            raise ValueError("bootstrap.json 顶层必须为对象")
    except (OSError, ValueError) as exc:
        print(f"无法读取 {boot_path}，不记录：{exc}", file=sys.stderr)
        return 2
    if missing:
        if not args.force:
            print(f"缺证据（{', '.join(missing)}），拒绝记录 configured；"
                  f"若用户明确接受无 gate，用 --force --user-decision '<原话>' 记录 unconfigured",
                  file=sys.stderr)
            return 1
        if not args.user_decision.strip():
            print("--force 记录 unconfigured 必须给 --user-decision（用户决定来源）", file=sys.stderr)
            return 2
    status = "unconfigured" if missing else "configured"
    old = {}
    sp = gate_record_path(ws)
    if sp.is_file():
        try:
            old = json.loads(osnorm.read_text(sp)) or {}
        except ValueError:
            old = {}
    old_h = set(old.get("harness") or [])
    changed = bool(old.get("status")) and (status != old.get("status") or old_h != set(required))
    if changed and not args.user_decision.strip():
        # R117：状态或 harness 集合的任何变化都属翻转，必须有人类决定（含 unconfigured → configured）
        print("该记录会翻转 gate 结论（status 或 harness 集合变化），必须给 --user-decision（用户原话）",
              file=sys.stderr)
        return 2

    record = {
        "schema": 1,
        "status": status,
        "harness": required,
        "evidence": {c: {"active": active(c),
                         "last_seen_minutes": data[c]["last_seen_minutes"],
                         "sources": data[c]["sources"]} for c in required},
        "ttl_minutes": args.ttl_minutes,
        "decision_source": args.user_decision.strip() or "runtime-evidence",
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "machine_scope": sp.parent.name,
    }
    sp.parent.mkdir(parents=True, exist_ok=True)
    # 原子发布：避免写一半的结论被别的工具读到（临时文件同目录、写完 fsync 再 replace）
    osnorm.write_text(sp, json.dumps(record, ensure_ascii=False, indent=2) + "\n", newline="lf")
    print(f"已记录 gate.status={status}（harness={','.join(required)}）→ {sp}")
    return 0 if status == "configured" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
