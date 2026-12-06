"""Replay the R54 migration from immutable Git objects and bound WORKLIST bytes."""

import argparse
import re
import subprocess
from pathlib import Path

import osnorm
import plan_data as data
import sequence_check as legacy

DEV_CUTOFF = "f59180d1b3439069ca1ed88f18fbe36647b50c80"
WORKLIST_SHA = "1ceaab54db575f46964965d4715f315e4e666a9a2858b3209963cda7eb93e024"
PROOF = ".workspace/r54-migration.json"
SEQUENCE_MD = ".workspace/SEQUENCE.md"
OLD_PATHS = (SEQUENCE_MD, data.LEDGER, data.CHANGELOG, data.ITERATIONS)


def git(root, *args, env=None):
    result = subprocess.run(["git", "--no-replace-objects", "-C", str(root), *args],
                            capture_output=True, env=env)
    if result.returncode:
        raise ValueError(f"git {' '.join(args)}: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout


def tree(root, ref, paths):
    result = {}
    selector = ["--", *paths] if paths else []
    for entry in git(root, "ls-tree", "-rz", ref, *selector).split(b"\0"):
        if entry:
            meta, path = entry.split(b"\t", 1)
            mode, kind, oid = meta.decode("ascii").split()
            if paths and (kind != "blob" or mode not in {"100644", "100755"}):
                raise ValueError(f"{ref}:{path!r} expected ordinary blob")
            result[path.decode("utf-8")] = oid if paths else f"{mode} {kind} {oid}"
    return result


def blob(root, oid):
    return git(root, "cat-file", "blob", oid)


def object_at(root, ref, path):
    return git(root, "show", f"{ref}:{path}")


def work_refs(text):
    return sorted(set(data.WORK_ID.findall(text)), key=data.work_key)


def legacy_rows(root, raw):
    rows = []
    original = legacy.section1_rows(raw.decode("utf-8"))
    parsed = legacy.parse_sequence(raw.decode("utf-8"))
    if len(original) != len(parsed):
        raise ValueError("cutoff SEQUENCE rows do not map one-to-one")
    for line, row in zip(original, parsed):
        if row.legacy:
            review = {"kind": "historical-s9-legacy", "reason": row.legacy_note,
                      "legacy_cell": row.confirm_raw}
        else:
            review = {"kind": "historical-s9-seats", "legacy_cell": row.confirm_raw,
                      "verified_by": row.verified_by, "verdict": row.verdict, "notes": row.notes,
                      "verified_at": row.verified_at}
        commit = git(root, "rev-parse", "--verify", f"{row.commit}^{{commit}}").decode().strip()
        rows.append({
            "round": row.round, "status": row.status, "version": row.version,
            "dev_seq": row.round if row.version else None,
            "policy_version": row.version.split(".", 1)[1] if row.version else None,
            "scope": row.scope, "worklist_refs": work_refs(row.scope + "\n" + row.criteria),
            "depends_on": row.deps, "criteria": row.criteria, "risk": "", "commit": commit,
            "review": review, "note": row.note_cell,
        })
        if not line.startswith(f"| {row.round} |"):
            raise ValueError(f"unmapped legacy row R{row.round}")
    return rows


def convert_iteration(raw, number, *, coverage=None):
    text = data.normalize(raw.decode("utf-8"))
    headings = list(re.finditer(r"(?m)^## it([0-9]+) · (\d{4}-\d{2}-\d{2})([^\n]*)\n", text))
    attempts = []
    intro = text[:headings[0].start()] if headings else text
    replay = [intro]
    sections = []
    names = {"触发": "trigger", "改动": "changes", "证伪": "falsification", "结论": "conclusion",
             "遗留": "remaining"}
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        body = text[heading.end():end]
        fields = list(re.finditer(r"(?m)^- (触发|改动|证伪|结论|遗留)：", body))
        attempt = dict.fromkeys(names.values(), "")
        attempt.update(it=int(heading[1]), date=heading[2], title=heading[3], evidence=[],
                       context=body[:fields[0].start()] if fields else body)
        restored = [f"## it{attempt['it']} · {attempt['date']}{attempt['title']}\n",
                    attempt["context"]]
        present = set()
        for offset, field in enumerate(fields):
            field_end = fields[offset + 1].start() if offset + 1 < len(fields) else len(body)
            key = names[field[1]]
            if key in present:
                raise ValueError(f"R{number}/it{heading[1]}: repeated field {field[1]}")
            present.add(key)
            attempt[key] = body[field.end():field_end]
            restored.extend((f"- {field[1]}：", attempt[key]))
        segment = "".join(restored)
        if segment != text[heading.start():end]:
            raise ValueError(f"R{number}/it{attempt['it']}: original characters lost")
        replay.append(segment)
        sections.append({"it": attempt["it"], "characters": len(segment),
                         "context_characters": len(attempt["context"]),
                         "sha256": data.digest(segment.encode("utf-8"))})
        attempts.append(attempt)
    if re.findall(r"(?m)^## it([0-9]+)\b", text) != [str(it["it"]) for it in attempts]:
        raise ValueError(f"R{number}: unparsed attempt heading")
    if "".join(replay) != text:
        raise ValueError(f"R{number}: original characters lost")
    if coverage is not None:
        coverage.update(characters=len(text), context_characters=len(intro), sections=sections)
    return data.validate({"schema_version": 1, "round": number, "attempts": attempts,
                          "context": intro}, "iteration")


def convert_worklist(raw):
    """Preserve all source text, assigning fixed historical IDs and source intervals."""
    text = data.normalize(raw.decode("utf-8"))
    lines = text.splitlines(keepends=True)
    items, intervals = {}, {}
    context = []
    owner = None
    schedule = False
    for number, line in enumerate(lines, 1):
        if line.startswith("## "):
            owner = None
            schedule = line.startswith("## 1. ")
        match = re.match(r"^#{2,6} (?:[0-9.]+[. ]+)?([PECD][0-9]{1,3})\s+(.+)", line)
        detail = re.match(r"^\| \*{0,2}([ECD][0-9]{1,3})\*{0,2} \| (.+?) \|", line)
        if match:
            owner = match[1]
            items[owner] = {"id": owner, "title": match[2].strip(), "body": "",
                            "status": "open", "depends_on": [], "round": None, "note": ""}
        if detail:
            token = detail[1]
            fields = line.split("|", 4)
            if re.search(r"已归档|\barchived\b", line):
                status = "archived"
            elif re.search(r"已闭环|已落地|\blanded\b", fields[2]):
                status = "landed"
            elif re.search(r"已排期|\bplanned\b", fields[2]):
                status = "planned"
            else:
                status = "open"
            previous = items.get(token)
            items[token] = {"id": token, "title": detail[2], "body": line, "status": status,
                            "depends_on": [], "round": (previous or {}).get("round"),
                            "note": (previous or {}).get("note", "")}
            intervals.setdefault(token, []).append(number)
        if line.startswith("|") and schedule:
            table = line.split("|")
            if len(table) >= 4:
                for token in work_refs(table[2]):
                    if token.startswith("D"):
                        items.setdefault(token, {"id": token, "title": table[3].strip() or token,
                                                 "body": "", "status": "open",
                                                 "depends_on": [], "round": None, "note": ""})
                        items[token]["note"] += line
                        round_match = re.search(r"\bR(\d+)\b", table[1])
                        if round_match:
                            items[token]["round"] = int(round_match[1])
                            items[token]["status"] = "planned"
                            intervals.setdefault(token, []).append(number)
        if owner:
            items[owner]["body"] += line
            intervals.setdefault(owner, []).append(number)
        else:
            context.append(line)
            intervals.setdefault("context", []).append(number)
    if data.digest(raw) == WORKLIST_SHA:
        # The fixed edition distinguishes P headings from the numbered rows within §5.2.
        # Reconcile the initial WORKLIST snapshot with the R48 and R50
        # landed rows in SEQUENCE and their CHANGELOG_DEV entries.
        landed_by_round = {
            44: ("P0", "D5"),
            45: ("P1", "D1", "D2"),
            47: ("P2",),
            48: ("C5", "C8"),
            49: ("P3",),
            50: ("C2", "C3", "C4", "C6", "C7", "C9", "C10"),
            51: ("P4",),
        }
        for number, tokens in landed_by_round.items():
            for token in tokens:
                items[token].update(status="landed", round=number)
        items["P3"]["note"] = "R48 前置、R49 验收。round 记录最终验收轮次。"
        items["P4"]["note"] = "前置为 R50 真机闭环，源文以轮次表示。"
    # Older S5 matched IDs anywhere in text. Refuse to invent records for mere mentions.
    references = sorted(set(work_refs(text)) - items.keys(), key=data.work_key)
    result = {"schema_version": 1, "items": sorted(items.values(), key=lambda it: data.work_key(it["id"])),
              "context": "".join(context)}
    return data.validate(result, "worklist"), {"source_lines": intervals, "mentions_only": references}



def historical_milestones(cache, first):
    records = {}
    for (path, oid), sha in first.items():
        if path != SEQUENCE_MD:
            continue
        text = cache[oid].decode("utf-8")
        for match in re.finditer(r"(?ms)^### R52\b.*?(?=^#{1,3} |\Z)", text):
            block = match[0]
            records.setdefault(block, {"first_commit": sha, "blob": oid, "block": block,
                                       "sha256": data.digest(block.encode("utf-8"))})
    return list(records.values())


def r45_sources(root):
    result = []
    for prefix in ("e895711", "464e0c9"):
        sha = git(root, "rev-parse", "--verify", f"{prefix}^{{commit}}").decode().strip()
        raw = object_at(root, sha, SEQUENCE_MD).decode("utf-8")
        line = next(line for line in legacy.section1_rows(raw) if line.startswith("| 45 |"))
        result.append({"commit": sha, "blob": tree(root, sha, [SEQUENCE_MD])[SEQUENCE_MD],
                       "row": line, "sha256": data.digest(line.encode("utf-8"))})
    return result

def reconstruct(root):
    refs = git(root, "rev-list", "--topo-order", "--reverse", "--parents", data.CUTOFF)
    commits = []
    first = {}
    cache = {}
    ledger_by_commit = {}
    ledger_origins = {}
    for line in refs.decode("ascii").splitlines():
        sha, *parents = line.split()
        paths = tree(root, sha, OLD_PATHS)
        for path, oid in paths.items():
            if oid not in cache:
                cache[oid] = blob(root, oid)
            first.setdefault((path, oid), sha)
        commits.append({"commit": sha, "parents": parents, "blobs": paths})
        entries = data.parse(cache[paths[data.LEDGER]]) if data.LEDGER in paths else []
        nums = {entry["round"] for entry in entries}
        for entry in entries:
            number = entry["round"]
            if any(number in ledger_by_commit[parent] for parent in parents):
                continue
            policy_raw = object_at(root, sha, "AGENT_RULES.md")
            policy = re.search("模板政策版本：`([0-9.]+)`".encode(), policy_raw)
            if not policy or entry["version"].split(".", 1)[1] != policy[1].decode():
                raise ValueError(f"{sha}: R{number} legacy policy suffix differs")
            ledger_origins.setdefault(str(number), []).append(
                {"commit": sha, "policy_sha256": data.digest(policy_raw)})
        ledger_by_commit[sha] = nums
    source = commits[-1]["blobs"]
    original = {path: cache[oid] for path, oid in source.items()}
    ledger = data.validate(data.parse(original[data.LEDGER]), "ledger")
    rows = legacy_rows(root, original[SEQUENCE_MD])
    changelog_text = original[data.CHANGELOG].decode("utf-8")
    for entry in ledger:
        _, body = legacy.section_body(changelog_text, entry["version"])
        if body is None or body.strip() != entry["summary"].strip():
            raise ValueError(f"R{entry['round']}: legacy changelog coverage")
    outputs, coverage = {}, {}
    for entry in ledger:
        if "iterations" not in entry:
            continue
        path = f"{data.ITERATIONS}/R{entry['round']}"
        raw = original[path + ".md"]
        if data.digest(raw) != entry["iterations_sha256"]:
            raise ValueError(f"{path}: legacy iteration fingerprint")
        coverage[path + ".md"] = {}
        parsed = convert_iteration(raw, entry["round"], coverage=coverage[path + ".md"])
        if len(parsed["attempts"]) != entry["iterations"]:
            raise ValueError(f"{path}: legacy iteration coverage")
        outputs[path + ".json"] = data.encode_json(parsed)
    proof = {
        "schema_version": 1, "cutoff": data.CUTOFF, "dev_cutoff": DEV_CUTOFF,
        "worklist_sha256": WORKLIST_SHA,
        "dag_sha256": data.digest(data.encode_json(commits)),
        "blobs": [{"path": path, "oid": oid, "first_commit": sha, "sha256": data.digest(cache[oid])}
                  for (path, oid), sha in sorted(first.items())],
        "source": source, "landed": {str(row["round"]): data.digest(data.encode_json(row)) for row in rows},
        "landed_rows": rows, "legacy_ledger_origins": ledger_origins,
        "ledger_sha256": data.digest(data.encode_json(ledger)),
        "iteration_coverage": coverage,
        "iterations": {path: data.digest(raw) for path, raw in outputs.items()},
        "changelog_titles": [line for line in changelog_text.splitlines() if line.startswith("## ")],
        "r45": r45_sources(root), "r52_history": historical_milestones(cache, first),
    }
    return proof, rows, outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--worklist", type=Path)
    parser.add_argument("--worklist-output", type=Path)
    args = parser.parse_args()
    try:
        if args.worklist:
            raw = args.worklist.read_bytes()
            if data.digest(raw) != WORKLIST_SHA:
                raise ValueError("WORKLIST fingerprint mismatch")
            value, mapping = convert_worklist(raw)
        if args.worklist_output and not args.worklist:
            raise ValueError("--worklist-output requires --worklist")
        proof, rows, _ = reconstruct(args.root)
        raw = data.encode_json(proof)
        if args.check and (args.root / PROOF).read_bytes() != raw:
            raise ValueError("migration proof differs from Git replay")
        if args.worklist:
            if args.worklist_output:
                osnorm.atomic_write_bytes(args.worklist_output, data.encode_json(value))
            print(data.encode_json(mapping).decode(), end="")
        print(f"migration {data.digest(raw)} · {len(rows)} landed · {len(proof['blobs'])} blobs")
        return 0
    except (ValueError, OSError) as exc:
        print(f"FAIL {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
