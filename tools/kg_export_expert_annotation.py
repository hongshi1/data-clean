"""Export scene-5 expert annotation template for visual/NLI calibration."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "deploy" / "nkuDataProject" / "backend"
sys.path.insert(0, str(BACKEND))

from scenarios.kg_supervision import claim_verify, nli_residual  # noqa: E402


FIELDS = (
    "qa_id", "image", "task", "question", "answer", "evidence",
    "observation_premise", "rule_verdict", "rule_nie_reason",
    "nli_label", "nli_candidate_verdict", "nli_top_probability",
    "nli_margin", "nli_gate_accepted", "expert_verdict",
    "nli_trigger_eligible", "nli_candidate_actionable",
    "expert_reason", "object_identity_confirmed", "evidence_sufficient",
    "reviewer", "reviewed_at", "expert_source", "notes",
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path,
                        default=ROOT / "temp" / "scene5_expert_annotation.csv")
    args = parser.parse_args()
    records = claim_verify._load_qa_records(claim_verify._QA_DATASET)
    rows = []
    for idx, record in enumerate(records):
        rule = claim_verify.verify_qa(record)
        premise = nli_residual.serialize_observations(record.get("image", ""))
        hypotheses = nli_residual._evidence_texts(record)
        nli = (nli_residual.nli_verify(premise, hypotheses[0])
               if hypotheses else {"label": "neutral", "verdict": "NIE",
                                    "proba": {"neutral": 1.0}})
        gate = nli_residual.candidate_gate(nli)
        eligible = (rule["verdict"] == "NIE" and
                    rule.get("nie_reason") not in nli_residual._NIE_SKIP_NLI)
        rows.append({
            "qa_id": idx, "image": record.get("image", ""),
            "task": record.get("task", ""), "question": record.get("question", ""),
            "answer": record.get("answer", ""),
            "evidence": " | ".join(hypotheses), "observation_premise": premise,
            "rule_verdict": rule["verdict"],
            "rule_nie_reason": rule.get("nie_reason") or "",
            "nli_label": nli["label"], "nli_candidate_verdict": nli["verdict"],
            "nli_top_probability": gate["top_probability"],
            "nli_margin": gate["margin"],
            "nli_gate_accepted": gate["accepted"],
            "nli_trigger_eligible": eligible,
            "nli_candidate_actionable": eligible and gate["accepted"],
            "expert_verdict": "", "expert_reason": "",
            "object_identity_confirmed": "", "evidence_sufficient": "",
            "reviewer": "", "reviewed_at": "", "notes": "",
            "expert_source": "",
        })
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    meta = {"output": str(args.output), "rows": len(rows),
            "expert_verdict_values": ["support", "refute", "NIE"],
            "model_outputs_are_gold": False,
            "instructions": [
                "expert_verdict must be based on original image/video and applicable rule",
                "model observation and QA evidence are not ground truth",
                "mark object identity and evidence sufficiency before final verdict",
            ]}
    args.output.with_suffix(".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(args.output)
    print(f"rows={len(rows)}")


if __name__ == "__main__":
    main()
