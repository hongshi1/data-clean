"""Attach detector provenance to vision QA and flag cross-check disagreements.

For each vision-generated QA, run the matching task detector, derive its
tri-state answer with the same conservative rules as the rule-based synth,
and mark the record for human review when the two answers differ.

Usage:
    python tools/kg_crosscheck_scene5_qa.py \
        --input scenario5/data/scene5_qa_v2_vision/qa_vision_v1.jsonl \
        --out scenario5/data/scene5_qa_v2_vision/qa_vision_crosschecked.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from PIL import Image  # noqa: E402

from kg_synthesize_scene5_qa import MODEL_KEY, judge  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="scenario5/data/scene5_qa_v2_vision/qa_vision_v1.jsonl")
    ap.add_argument("--out", default="scenario5/data/scene5_qa_v2_vision/qa_vision_crosschecked.jsonl")
    ap.add_argument("--review-csv", default="",
                    help="optional CSV path for the human review list")
    args = ap.parse_args()

    from scenario5.cv_stack.task_model_channel import count_people, detect

    src = ROOT / args.input
    records = [json.loads(line) for line in src.open(encoding="utf-8") if line.strip()]
    agree = 0
    review = []
    for rec in records:
        task = rec["task"]
        image = ROOT / rec["image"]
        key = MODEL_KEY[task]
        try:
            dets = (count_people(str(image))["detections"] if key == "count"
                    else detect(str(image), key))
        except Exception as exc:  # noqa: BLE001 - missing model becomes no evidence
            dets = []
            rec.setdefault("meta", {})["detector_error"] = str(exc)[:120]
        with Image.open(image) as im:
            size = im.size
        det_answer, det_evidence, coverage = judge(task, image, size, dets)
        vision_answer = json.loads(rec["output"]).get("answer")
        rec.setdefault("meta", {}).update({
            "detections": dets,
            "detector_answer": det_answer,
            "detector_evidence": det_evidence,
            "detector_coverage": coverage,
            "cross_check": "agree" if det_answer == vision_answer else "disagree",
        })
        if det_answer == vision_answer:
            agree += 1
        else:
            review.append(rec)

    out = ROOT / args.out
    with out.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(f"[xcheck] records={len(records)} agree={agree} "
          f"disagree={len(records) - agree} -> {out}")
    print("[xcheck] review list:")
    for rec in review:
        outj = json.loads(rec["output"])
        print(f"  {rec['task']} @ {Path(rec['image']).name}: "
              f"vision={outj.get('answer')} detector={rec['meta']['detector_answer']}")

    if args.review_csv:
        import csv
        csv_path = ROOT / args.review_csv
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["图片", "场景", "视觉结论", "检测器结论",
                             "视觉证据", "检测器证据", "优先复核"])
            for rec in review:
                outj = json.loads(rec["output"])
                det = rec["meta"]["detector_answer"]
                vision = outj.get("answer")
                priority = "高" if vision in (0, 1) and det in (0, 1) else "中"
                writer.writerow([
                    Path(rec["image"]).name, rec["task"], vision, det,
                    " | ".join(outj.get("evidence") or []),
                    " | ".join(rec["meta"].get("detector_evidence") or []),
                    priority,
                ])
        print(f"[xcheck] review csv -> {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
