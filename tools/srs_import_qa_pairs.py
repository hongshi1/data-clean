"""Import the frozen scene-1 QA pairs into the prototype SQLite DB.

The prototype serves scene-1 QA from ``qa_pairs``. This tool appends the
official 91 frozen QA pairs (doc04) so the consistency page has a larger,
real set instead of the 12 demo rows.

Usage:
    python tools/srs_import_qa_pairs.py --limit 91
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "deploy/nkuDataProject/backend/srs_dev.db"
DEFAULT_QA = ROOT / "data/gjb_438c/qa_frozen/scene1_qa_frozen_v1.jsonl"


def _plain(text: str, limit: int = 400) -> str:
    text = re.sub(r"<[^>]+>", " ", str(text or ""))
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def evidence_text(ev: object) -> str:
    if not isinstance(ev, list):
        return _plain(ev)
    parts = []
    for item in ev[:3]:
        if isinstance(item, dict):
            parts.append(_plain(item.get("text") or item.get("snippet") or ""))
        else:
            parts.append(_plain(item))
    return "；".join(p for p in parts if p)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--qa", default=str(DEFAULT_QA))
    ap.add_argument("--limit", type=int, default=91)
    ap.add_argument("--doc", default="04")
    ap.add_argument("--crossdoc", action="store_true",
                    help="import crossdoc05/06/07/08/10 under their own docs")
    args = ap.parse_args()

    jobs: list[tuple[str, Path, str]] = []
    if args.crossdoc:
        base = ROOT / "data/gjb_438c/qa_frozen"
        for name, doc in (("crossdoc05_evalset_v1.jsonl", "05"),
                          ("crossdoc06_evalset_v1.jsonl", "06"),
                          ("crossdoc07_evalset_v1.jsonl", "07"),
                          ("crossdoc08_evalset_v1.jsonl", "08"),
                          ("crossdoc10_evalset_v1.jsonl", "10")):
            path = base / name
            if path.exists():
                jobs.append((doc, path, "cross"))
    else:
        jobs.append((args.doc, Path(args.qa), "frozen"))

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    existing = {r["question"] for r in conn.execute("select question from qa_pairs")}
    added = skipped = 0
    for doc, path, prefix in jobs:
        src = conn.execute("select id from qa_sources where source_id=?", (doc,)).fetchone()
        if src is None:
            print(f"[import] 跳过 {doc}: qa_sources 无该文档")
            continue
        source_id = int(src["id"])
        rows = [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]
        for row in rows[:args.limit]:
            question = str(row.get("question") or "").strip()
            if not question or question in existing:
                skipped += 1
                continue
            qa_id = f"{prefix}_{doc}_{row.get('instance_id') or added}"
            attrs = json.dumps({"typ": "T7_consistency", "cat": "semantic",
                                "sc": "qa_frozen", "freeze_id": row.get("context_freeze_id", "")},
                               ensure_ascii=False)
            conn.execute(
                "insert into qa_pairs (source_id, qa_id, question, answer, evidence, scene,"
                " attrs, injected, check_status, check_n, check_id)"
                " values (?,?,?,?,?,?,?,?,?,?,?)",
                (source_id, qa_id, question, str(row.get("answer") or ""),
                 evidence_text(row.get("evidence")), "srs", attrs, 0, "unchecked", 0, ""))
            existing.add(question)
            added += 1
    conn.commit()
    total = conn.execute("select count(*) from qa_pairs").fetchone()[0]
    print(f"[import] added={added} skipped={skipped} total={total} jobs={len(jobs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
