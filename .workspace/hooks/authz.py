#!/usr/bin/env python3
"""authz.py — 治理文件写豁免令牌 CLI（W2/B，纯 stdlib）。

令牌文件：<ws>/.workspace/.hook-state/authz.json（schema 1）。
用法：
  python3 authz.py mint --workspace <ws> --target AGENT_RULES.md [--target …] [--ttl 300]
  python3 authz.py list --workspace <ws>
  python3 authz.py revoke --workspace <ws> --id <nonce>
目标相对路径按 <ws> 绝对化；拒绝通配（* ? [ {）。
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import time
from pathlib import Path


def _utf8_stdio() -> None:
    """stdout/stderr 输出编码钉成 UTF-8（管道与重定向场景）——单一实现是 osnorm。

    为什么必须改**编码**而不只是 `errors="replace"`：父进程（测试、CI、release.py）
    统一按 UTF-8 解码子进程输出；子进程若按 Windows locale（cp1252/cp936）写管道，
    中文要么被就地替换成 `?`，要么被父进程解成乱码，断言里的中文直接对不上。
    console 分支保持本机编码（只防崩）：真控制台上 reconfigure 成 UTF-8 会让
    Windows 控制台按本地代码页误渲染，那里不需要为了管道语义牺牲显示。
    """
    module = _osnorm_loader.bootstrap_module()
    if module is None:
        return  # 不可用时只走 ASCII 字节路径（本 CLI 的 JSON 输出），与 locale 无关
    try:
        module.configure_stdio()
    except Exception:                                                   # noqa: BLE001 - 输出层不许抛
        pass


sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate_core as core  # noqa: E402
import osnorm_loader as _osnorm_loader  # noqa: E402

_utf8_stdio()


def _osn(ws=None):
    """经装载器取 osnorm（**禁止裸 import**）。"""
    return _osnorm_loader.load(ws)


def _emit_json(payload: dict, *, pretty: bool = False, ws=None) -> None:
    """advisory JSON 的唯一出口：优先 osnorm.emit_stdout；装载器不可用时退回 ASCII 字节写。

    装载器不可用意味着没有可用的编码契约；用 ensure_ascii 的转义形态写字节，
    至少不会在 cp1252/cp936 管道上因中文抛 UnicodeEncodeError。
    """
    text = json.dumps(payload, ensure_ascii=False, indent=2 if pretty else None) + "\n"
    try:
        _osn(ws).emit_stdout(text)
        return
    except _osnorm_loader.OsnormUnavailable:
        pass
    ascii_text = json.dumps(payload, ensure_ascii=True, indent=2 if pretty else None) + "\n"
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(ascii_text.encode("ascii"))
        buffer.flush()
    else:
        sys.stdout.write(ascii_text)
        sys.stdout.flush()


WILDCARD_CHARS = set("*?[{")


def _absolutize(ws: str, target: str) -> str:
    if any(ch in WILDCARD_CHARS for ch in target):
        raise ValueError(f"目标含通配符，拒绝：{target}")
    p = os.path.expanduser(target)
    if not os.path.isabs(p):
        p = os.path.join(ws, p)
    return os.path.normpath(p)


def cmd_mint(args) -> int:
    ws = os.path.abspath(os.path.expanduser(args.workspace))
    if not args.target:
        _emit_json({"error": "至少需要一个 --target"}, ws=ws)
        return 2
    try:
        targets = [_absolutize(ws, t) for t in args.target]
    except ValueError as exc:
        _emit_json({"error": str(exc)}, ws=ws)
        return 2
    nonce = secrets.token_hex(16)
    expires_at = int(time.time()) + int(args.ttl)
    data = core.load_authz(ws)
    tokens = data.get("tokens")
    if not isinstance(tokens, list):
        tokens = []
        data["tokens"] = tokens
    tokens.append({
        "id": nonce,
        "targets": targets,
        "expires_at": expires_at,
        "consumed": False,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    core.save_authz(ws, data)
    _emit_json({"id": nonce, "expires_at": expires_at, "targets": targets}, ws=ws)
    return 0


def cmd_list(args) -> int:
    ws = os.path.abspath(os.path.expanduser(args.workspace))
    data = core.load_authz(ws)
    _emit_json(data, pretty=True, ws=ws)
    return 0


def cmd_revoke(args) -> int:
    ws = os.path.abspath(os.path.expanduser(args.workspace))
    data = core.load_authz(ws)
    tokens = data.get("tokens")
    if not isinstance(tokens, list):
        tokens = []
        data["tokens"] = tokens
    before = len(tokens)
    data["tokens"] = [t for t in tokens
                      if not (isinstance(t, dict) and t.get("id") == args.id)]
    removed = before - len(data["tokens"])
    core.save_authz(ws, data)
    _emit_json({"revoked": removed, "id": args.id}, ws=ws)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    m = sub.add_parser("mint")
    m.add_argument("--workspace", required=True)
    m.add_argument("--target", action="append", default=[])
    m.add_argument("--ttl", type=int, default=300)
    m.set_defaults(func=cmd_mint)
    l = sub.add_parser("list")
    l.add_argument("--workspace", required=True)
    l.set_defaults(func=cmd_list)
    r = sub.add_parser("revoke")
    r.add_argument("--workspace", required=True)
    r.add_argument("--id", required=True)
    r.set_defaults(func=cmd_revoke)
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        _emit_json({"error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
