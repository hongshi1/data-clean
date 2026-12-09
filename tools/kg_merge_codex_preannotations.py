"""Merge Codex pre-annotation runs into a separate human review CSV."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BASE_CSV = ROOT / "temp/scene5_expert_annotation.csv"


def load_runs(paths: list[Path], *, override_later: bool) -> dict[int, dict[str, Any]]:
    annotations: dict[int, dict[str, Any]] = {}
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data.get("annotations") or []:
            qa_id = int(item["qa_id"])
            if qa_id in annotations and not override_later:
                raise ValueError(f"duplicate qa_id across runs: {qa_id}")
            annotations[qa_id] = item
    return annotations


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("runs", nargs="+", type=Path,
                        help="result.json files from kg_codex_preannotate.py")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "temp/scene5_expert_annotation_with_codex.csv")
    parser.add_argument("--override-later", action="store_true",
                        help="For duplicate qa_id values, use the last run listed")
    args = parser.parse_args()
    pre = load_runs(args.runs, override_later=args.override_later)
    with open(BASE_CSV, encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
        fields = list(rows[0].keys()) if rows else []
    extra = ["codex_model", "codex_verdict", "codex_evidence_sufficient",
             "codex_object_identity_confirmed", "codex_visible_observations",
             "codex_uncertainty_reasons", "codex_reasoning_summary",
             "codex_review_priority", "codex_policy_override",
             "codex_preannotation_only", "codex_human_confirmed",
             "codex_image_sha256", "codex_prompt_sha256"]
    for field in extra:
        if field not in fields:
            fields.append(field)
    for row in rows:
        item = pre.get(int(row["qa_id"]))
        if item is None:
            continue
        row.update({
            "codex_model": item["model"], "codex_verdict": item["verdict"],
            "codex_evidence_sufficient": item["evidence_sufficient"],
            "codex_object_identity_confirmed": item["object_identity_confirmed"],
            "codex_visible_observations": " | ".join(item["visible_observations"]),
            "codex_uncertainty_reasons": " | ".join(item["uncertainty_reasons"]),
            "codex_reasoning_summary": item["reasoning_summary"],
            "codex_review_priority": item["review_priority"],
            "codex_policy_override": item.get("policy_override") or "",
            "codex_preannotation_only": item["preannotation_only"],
            "codex_human_confirmed": item["human_confirmed"],
            "codex_image_sha256": item["image_sha256"],
            "codex_prompt_sha256": item["prompt_sha256"],
        })
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(args.output)
    print(f"merged_preannotations={len(pre)} total_rows={len(rows)}")


if __name__ == "__main__":
    main()
