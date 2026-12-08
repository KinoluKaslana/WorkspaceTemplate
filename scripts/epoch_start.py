#!/usr/bin/env python3
"""Start a new SEQUENCE epoch on dev after a formal main release (dry-run by default)."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import dev_version  # noqa: E402
import osnorm  # noqa: E402
import plan_data as data  # noqa: E402
from plan_history import FORMAL_LEDGER, POLICY_FILE, policy as read_policy  # noqa: E402

osnorm.configure_stdio()

ROOT = Path(__file__).resolve().parent.parent
SEQUENCE_MD = ".workspace/SEQUENCE.md"


def prepare_epoch(
    root: Path,
    epoch: str,
    *,
    from_release: str | None = None,
    note: str = "",
    started_at: str | None = None,
) -> tuple[dict, bytes, dict]:
    """Validate preconditions and build the updated SEQUENCE payload without writing."""
    root = Path(root).resolve()
    if not dev_version.POLICY.fullmatch(epoch or ""):
        raise ValueError(f"非法 epoch 版本 {epoch!r}（须为 X.Y.Z）")
    if from_release is not None and not dev_version.POLICY.fullmatch(from_release):
        raise ValueError(f"非法 from_release 版本 {from_release!r}（须为 X.Y.Z）")
    source_release = epoch if from_release is None else from_release

    policy_path = root / POLICY_FILE
    if not policy_path.is_file():
        raise ValueError(f"缺少 {POLICY_FILE}")
    current_policy = read_policy(policy_path.read_bytes())
    if current_policy != epoch:
        raise ValueError(f"{POLICY_FILE} 政策头为 {current_policy}，与目标 epoch {epoch} 不符")

    releases_path = root / FORMAL_LEDGER
    if not releases_path.is_file():
        raise ValueError(f"缺少 {FORMAL_LEDGER}")
    releases = data.parse(releases_path.read_bytes())
    if not isinstance(releases, list) or not releases or not isinstance(releases[-1], dict):
        raise ValueError(f"{FORMAL_LEDGER} 格式非法或为空")
    if releases[-1].get("version") != epoch:
        raise ValueError(
            f"{FORMAL_LEDGER} 末条版本为 {releases[-1].get('version')!r}，期望 {epoch!r}"
        )
    release_versions = {item.get("version") for item in releases if isinstance(item, dict)}
    if source_release not in release_versions:
        raise ValueError(f"from_release {source_release!r} 不在 {FORMAL_LEDGER} 已发布版本中")

    seq_path = root / data.SEQUENCE
    if not seq_path.is_file():
        raise ValueError(f"缺少 {data.SEQUENCE}")
    sequence = data.load(seq_path, "sequence")

    unlanded = [
        data.format_round(row["round"], row.get("epoch"))
        for row in sequence["rounds"]
        if row["status"] == "planned"
    ]
    if unlanded:
        raise ValueError(f"存在未落地 planned 轮次（{', '.join(unlanded)}），不得开启新 epoch")

    epochs = list(sequence.get("epochs", []))
    existing = [header["epoch"] for header in epochs]
    if epoch in existing or data.active_epoch(sequence) == epoch:
        raise ValueError(f"epoch {epoch} 已存在，拒绝重复启动")
    if existing and data.semver_tuple(epoch) <= data.semver_tuple(existing[-1]):
        raise ValueError(f"新 epoch {epoch} 必须严格高于已有末项 {existing[-1]}")
    used_policies = [
        row["policy_version"]
        for row in sequence["rounds"]
        if row.get("policy_version")
    ]
    if used_policies:
        highest_used = max(used_policies, key=data.semver_tuple)
        if data.semver_tuple(epoch) <= data.semver_tuple(highest_used):
            raise ValueError(
                f"新 epoch {epoch} 必须严格高于既有轮次已占用的政策版本 {highest_used}（避免 R1@{epoch} 重号）"
            )
    ledger_path = root / data.LEDGER
    ledger = data.load(ledger_path, "ledger") if ledger_path.is_file() else []
    first_version = dev_version.next_version(1, epoch, ledger, epoch=epoch)

    header = {
        "epoch": epoch,
        "started_at": started_at or date.today().isoformat(),
        "from_release": source_release,
        "note": data.normalize(note),
    }
    updated = dict(sequence)
    updated["active_epoch"] = epoch
    updated["epochs"] = [*epochs, header]
    data.validate(updated, "sequence")
    rendered_md = data.render_sequence(updated)
    _ = first_version
    return updated, rendered_md, header


def start_epoch(
    root: Path,
    epoch: str,
    *,
    from_release: str | None = None,
    note: str = "",
    started_at: str | None = None,
    apply: bool = False,
) -> dict:
    root = Path(root).resolve()
    updated, rendered_md, header = prepare_epoch(
        root,
        epoch,
        from_release=from_release,
        note=note,
        started_at=started_at,
    )
    if apply:
        osnorm.atomic_write_bytes(root / data.SEQUENCE, data.encode_json(updated))
        osnorm.atomic_write_bytes(root / SEQUENCE_MD, rendered_md)
    return header


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--epoch", required=True, help="新 epoch 政策版本（X.Y.Z）")
    parser.add_argument("--from-release", help="来源正式发布版本（默认同 --epoch）")
    parser.add_argument("--note", default="", help="epoch 启动说明")
    parser.add_argument("--root", type=Path, default=ROOT, help="模板仓根目录")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="仅预检并打印计划（默认）")
    mode.add_argument("--apply", action="store_true", help="写入 SEQUENCE.json 与 SEQUENCE.md")
    args = parser.parse_args(argv)
    try:
        header = start_epoch(
            args.root,
            args.epoch,
            from_release=args.from_release,
            note=args.note,
            apply=args.apply,
        )
    except (OSError, ValueError) as exc:
        print(f"FAIL epoch_start: {exc}", file=sys.stderr)
        return 1
    if args.apply:
        print(
            f"PASS epoch_start: 已激活 epoch {header['epoch']}（仅写 epoch 头，未创建 R1 planned）；"
            f"下一步从 WORKLIST 排期新建 R1@{header['epoch']}（1.{header['epoch']}）"
        )
    else:
        print("DRY-RUN（不写盘）：准备启动新 epoch")
        osnorm.emit_stdout(json.dumps(header, ensure_ascii=False, indent=2) + "\n")
        print(f"- 将更新 {data.SEQUENCE}（active_epoch={header['epoch']}）并重建 {SEQUENCE_MD}")
        print("- 不创建空 R1 planned 占位")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
