"""Evaluate scene-5 methods only on rows confirmed by a human expert."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from run_utils import open_run  # noqa: E402

LABELS = ("support", "refute", "NIE")


def metrics(rows: list[dict[str, str]], field: str, *,
            exclude_codex_confirmed: bool = False) -> dict[str, Any]:
    eligible = [r for r in rows if r.get(field) in LABELS]
    if exclude_codex_confirmed:
        eligible = [r for r in eligible
                    if r.get("expert_source") != "user_confirmed_codex_preannotation"]
    correct = sum(r[field] == r["expert_verdict"] for r in eligible)
    confusion: dict[str, Counter[str]] = defaultdict(Counter)
    for row in eligible:
        confusion[row["expert_verdict"]][row[field]] += 1
    return {"field": field, "compared": len(eligible), "matches": correct,
            "descriptive_agreement": (correct / len(eligible) if eligible else None),
            "confusion": {k: dict(v) for k, v in confusion.items()}}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    with open(args.input, encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    labeled = [r for r in rows if r.get("expert_verdict") in LABELS
               and str(r.get("reviewer") or "").strip()]
    invalid = [r["qa_id"] for r in rows
               if r.get("expert_verdict") and r.get("expert_verdict") not in LABELS]
    config = {"input": str(args.input), "rows": len(rows),
              "expert_labeled": len(labeled), "labels": LABELS,
              "requires_reviewer_name": True}
    run = open_run("scene5_expert_eval", config,
                   root=ROOT / "scenario5" / "runs")
    result = {"notice": "Only human-confirmed rows with reviewer names are compared. These pilot rows were selected as representative cases and were reviewed after seeing Codex suggestions; agreement is descriptive only, not an independent accuracy estimate.",
              "rows": len(rows), "expert_labeled": len(labeled),
              "invalid_expert_labels": invalid,
              "label_distribution": dict(Counter(r["expert_verdict"] for r in labeled)),
              "methods": [metrics(labeled, "rule_verdict"),
                          metrics(labeled, "nli_candidate_verdict"),
                          metrics(labeled, "codex_verdict", exclude_codex_confirmed=True)],
              "codex_metric_note": "Rows whose labels were confirmed from Codex pre-annotations are excluded from Codex comparison to avoid circular evaluation.",
              "by_task": {task: len(items) for task, items in _group(labeled, "task").items()}}
    run.save_result(result)
    print(run.path)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not labeled:
        raise SystemExit("No human-confirmed rows; fill expert_verdict and reviewer first")


def _group(rows: list[dict[str, str]], field: str) -> dict[str, list[dict[str, str]]]:
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        groups[row.get(field) or "unknown"].append(row)
    return groups


if __name__ == "__main__":
    main()
