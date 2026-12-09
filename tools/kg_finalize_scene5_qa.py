"""Finalise the user-verified scene-5 QA set and evaluate the task detectors.

The user confirmed all 112 GPT (Codex) annotations. This tool:
  1. writes qa_confirmed_v1.jsonl with expert provenance;
  2. compares each detector answer with the confirmed label;
  3. reports per-task coverage, agreement and binary violation P/R.

Usage:
    python tools/kg_finalize_scene5_qa.py \
        --input scenario5/data/scene5_qa_v3_codex/qa_codex_crosschecked.jsonl \
        --out-dir scenario5/data/scene5_qa_v4_confirmed
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _binary_metrics(pairs: list[tuple[int, int]]) -> dict:
    tp = sum(1 for c, d in pairs if c == 1 and d == 1)
    fp = sum(1 for c, d in pairs if c == 0 and d == 1)
    fn = sum(1 for c, d in pairs if c == 1 and d == 0)
    tn = sum(1 for c, d in pairs if c == 0 and d == 0)
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = (2 * precision * recall / (precision + recall)
          if precision and recall else None)
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": round(precision, 4) if precision is not None else None,
            "recall": round(recall, 4) if recall is not None else None,
            "f1": round(f1, 4) if f1 is not None else None}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="scenario5/data/scene5_qa_v3_codex/qa_codex_crosschecked.jsonl")
    ap.add_argument("--out-dir", default="scenario5/data/scene5_qa_v4_confirmed")
    args = ap.parse_args()

    records = [json.loads(line) for line in
               (ROOT / args.input).open(encoding="utf-8") if line.strip()]
    out_dir = ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    by_task: dict[str, dict] = defaultdict(lambda: {
        "n": 0, "answers": Counter(), "det": Counter(),
        "agree": 0, "decisive_pairs": [], "errors": [],
        "overclaim": 0, "missed": 0})

    with (out_dir / "qa_confirmed_v1.jsonl").open("w", encoding="utf-8") as fh:
        for rec in records:
            out = json.loads(rec["output"])
            meta = rec.setdefault("meta", {})
            meta["expert_source"] = "user_confirmed_gpt6"
            meta["review_status"] = "confirmed"
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

            task = rec["task"]
            slot = by_task[task]
            slot["n"] += 1
            slot["answers"][out.get("answer")] += 1
            det = meta.get("detector_answer")
            slot["det"][det] += 1
            if det == out.get("answer"):
                slot["agree"] += 1
            if det in (0, 1) and out.get("answer") in (0, 1):
                slot["decisive_pairs"].append((out["answer"], det))
                if det != out["answer"]:
                    slot["errors"].append({
                        "image": rec["image"], "task": task,
                        "confirmed": out["answer"], "detector": det,
                        "vision_evidence": out.get("evidence"),
                        "detector_evidence": meta.get("detector_evidence"),
                    })
            elif out.get("answer") == 2 and det in (0, 1):
                slot["overclaim"] += 1
            elif out.get("answer") in (0, 1) and det == 2:
                slot["missed"] += 1

    report = {}
    for task, slot in sorted(by_task.items()):
        metrics = _binary_metrics(slot["decisive_pairs"])
        self_generated = task == "定员检测"
        report[task] = {
            "n": slot["n"],
            "confirmed_answers": {str(k): v for k, v in sorted(slot["answers"].items())},
            "detector_answers": {str(k): v for k, v in sorted(slot["det"].items())},
            "detector_coverage": round(
                sum(v for k, v in slot["det"].items() if k in (0, 1)) / slot["n"], 4),
            "agreement": round(slot["agree"] / slot["n"], 4),
            "binary_violation": metrics,
            "overclaim_on_uncertain": slot["overclaim"],
            "missed_decisive": slot["missed"],
            "self_generated_label": self_generated,
            "errors": slot["errors"],
        }

    (out_dir / "detector_evaluation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = ["# 场景5 确认集与检测器评测", "",
             "基于用户核验的 112 条 GPT 标注。", "",
             "| 任务 | n | 确认答案 0/1/2 | 检测器覆盖 | 一致率 | 违规 P | 违规 R | F1 | 过度断言 | 漏判 |",
             "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|"]
    for task, r in report.items():
        a = r["confirmed_answers"]
        b = r["binary_violation"]
        if r["self_generated_label"]:
            p = rr = f1 = "自评不适用"
        else:
            p = b["precision"] if b["precision"] is not None else "-"
            rr = b["recall"] if b["recall"] is not None else "-"
            f1 = b["f1"] if b["f1"] is not None else "-"
        lines.append(
            f"| {task} | {r['n']} | {a.get('0', 0)}/{a.get('1', 0)}/{a.get('2', 0)} | "
            f"{r['detector_coverage']:.2f} | {r['agreement']:.2f} | {p} | {rr} | {f1} | "
            f"{r['overclaim_on_uncertain']} | {r['missed_decisive']} |")
    total_err = sum(len(r["errors"]) for r in report.values())
    lines += ["", f"检测器明确错误：**{total_err}** 条（均为双方结论明确且相反）。"]
    (out_dir / "detector_evaluation.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"[final] confirmed={len(records)} -> {out_dir}")
    for task, r in report.items():
        b = r["binary_violation"]
        print(f"  {task}: n={r['n']} cover={r['detector_coverage']:.2f} "
              f"agree={r['agreement']:.2f} P={b['precision']} R={b['recall']} "
              f"errors={len(r['errors'])} overclaim={r['overclaim_on_uncertain']} "
              f"missed={r['missed_decisive']}")
    print(f"[final] detector errors={total_err}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
