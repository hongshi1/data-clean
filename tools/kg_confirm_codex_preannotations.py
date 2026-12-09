"""Record explicit user review of selected Codex pre-annotations.

This updates only a derived review CSV. It never edits the source QA dataset or
marks unreviewed model suggestions as expert labels.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--qa-id", type=int, action="append", required=True)
    parser.add_argument("--reviewer", default="用户复核确认")
    args = parser.parse_args()
    target = set(args.qa_id)
    with open(args.input, encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames or []
        rows = list(reader)
    required = {"qa_id", "codex_verdict", "codex_preannotation_only",
                "codex_human_confirmed", "expert_verdict", "reviewer",
                "reviewed_at", "expert_reason"}
    missing = required - set(fields)
    if missing:
        raise ValueError(f"missing columns: {sorted(missing)}")
    found: set[int] = set()
    reviewed_at = datetime.now().date().isoformat()
    for row in rows:
        qa_id = int(row["qa_id"])
        if qa_id not in target:
            continue
        if row["codex_verdict"] not in ("support", "refute", "NIE"):
            raise ValueError(f"QA {qa_id} has no valid Codex suggestion")
        if row["codex_human_confirmed"].lower() == "true":
            raise ValueError(f"QA {qa_id} is already confirmed")
        row["expert_verdict"] = row["codex_verdict"]
        row["reviewer"] = args.reviewer
        row["reviewed_at"] = reviewed_at
        if "expert_source" in row:
            row["expert_source"] = "user_confirmed_codex_preannotation"
        row["expert_reason"] = ("用户已检查并确认本条Codex预标注；"
                                "该确认仅适用于当前代表样本，不自动外推至其他样本。")
        row["codex_human_confirmed"] = "true"
        found.add(qa_id)
    if found != target:
        raise ValueError(f"requested QA IDs missing annotations: {sorted(target-found)}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"confirmed={sorted(found)} output={args.output}")


if __name__ == "__main__":
    main()
