#!/usr/bin/env python3
"""检索命中报告（确定性，不调模型）。

判据：对 `tests/docs_probe.json` 的每道题，用 `docs_index.py query <title>` 取 top-N，
若其中任一节的**正文**同时包含该题全部 `expect` 关键词 → 判命中；否则 MISS。

用途：`docs-retrieval-maintenance` skill 的机械验收步骤。
退出码：命中数 < --min（默认 9）→ 1；索引陈旧/缺失 → 2。

用法：
  python3 scripts/docs_hit_report.py                 # 人读
  python3 scripts/docs_hit_report.py --json          # 机器读
  python3 scripts/docs_hit_report.py --min 10 --top 2
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


# 文本 I/O 单一实现：osnorm。脚本直跑（sys.path[0]=scripts/）与被 importlib
# 按文件加载两种入口都要能解析兄弟模块，所以先把脚本目录钉进 sys.path。
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import osnorm  # noqa: E402 - 依赖上面的 sys.path 注入

# stdio 编码契约的单一实现（TTY / 非 TTY 两个分支在 osnorm 内）
osnorm.configure_stdio()


ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "scripts" / "docs_index.py"
PROBE = ROOT / "tests" / "docs_probe.json"
DOCS = ROOT / "docs"


def load_cases() -> list[dict]:
    return json.loads(osnorm.read_text(PROBE))["cases"]


def query(title: str, top: int) -> tuple[list[dict], str | None]:
    p = osnorm.run_text([sys.executable, "-B", str(INDEX), "query", title, "--json", "--top", str(top)],
                        cwd=ROOT)
    if p.returncode == 3:
        return [], "stale"
    if p.returncode != 0:
        return [], (p.stdout or p.stderr).strip()[:200]
    return json.loads(p.stdout or "{}").get("results", []), None


def section_body(path: str, start: int, end: int) -> str:
    lines = osnorm.read_text(ROOT / path).split("\n")
    return "\n".join(lines[start - 1:end])


def evaluate(mode: str, top: int) -> tuple[list[dict], int]:
    """mode: title（短查询）/ question（长问句）。返回 (逐题结果, 命中数)。"""
    rows, hit = [], 0
    for c in load_cases():
        qtext = c["title"] if mode == "title" else c["question"]
        res, err = query(qtext, top)
        if err == "stale":
            raise SystemExit(_stale())
        ok, where = False, []
        for r in res:
            body = section_body(r["path"], r["lines"][0], r["lines"][1])
            where.append(f'{r["path"]}:{r["lines"][0]}')
            if all(k.lower() in body.lower() for k in c["expect"]):
                ok = True
                break
        hit += ok
        rows.append({"id": c["id"], "title": c["title"], "query": qtext, "hit": ok,
                     "top": where, "score": res[0]["score"] if res else None})
    return rows, hit


def _stale() -> int:
    osnorm.emit_stdout(json.dumps({"error": "stale", "hint": "先跑 scripts/docs_index.py build"}, ensure_ascii=False) + "\n")
    return 2


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min", type=int, default=9)
    ap.add_argument("--top", type=int, default=2)
    ap.add_argument("--mode", choices=("title", "question", "both"), default="title",
                    help="title=短查询（默认）；question=长问句；both=两种都报")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    modes = ("title", "question") if a.mode == "both" else (a.mode,)
    report, worst_pass = {}, True
    try:
        for mode in modes:
            rows, hit = evaluate(mode, a.top)
            total = len(rows)
            passed = hit >= a.min
            worst_pass = worst_pass and passed
            report[mode] = {"hit": hit, "total": total, "min": a.min, "pass": passed, "cases": rows}
    except SystemExit as exc:
        return int(exc.code or 2)

    if a.json:
        osnorm.emit_stdout(json.dumps(report if len(modes) > 1 else report[modes[0]], ensure_ascii=False) + "\n")
    else:
        for mode in modes:
            r = report[mode]
            for row in r["cases"]:
                print(("HIT " if row["hit"] else "MISS"), mode, row["id"], row["title"], row["top"])
            print(f"[{mode}] 命中 {r['hit']}/{r['total']}（阈值 {r['min']}）→ {'PASS' if r['pass'] else 'FAIL'}")
    return 0 if worst_pass else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
