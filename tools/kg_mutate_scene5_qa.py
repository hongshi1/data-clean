"""Inject hard negative samples and measure whether the checker catches them.

Implements the partner specification's "构造困难负样本" requirement:
terminology conflicts, evidence/answer contradictions, temporal wording,
self-invented fields, illegal task names, missing count format, bad timestamp,
cross-scenario leakage, quantity mismatch, and cross-sample contradiction.

Usage:
    python tools/kg_mutate_scene5_qa.py --input temp/scene5_qa_synth.jsonl \
        --out temp/scene5_qa_negatives.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def mutate(records: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """Return (mutated records, mutation name -> qa_id)."""
    by_task: dict[str, dict] = {}
    for rec in records:
        by_task.setdefault(rec["task"], rec)

    mutated: list[dict] = []
    index: dict[str, str] = {}

    def clone(rec: dict, name: str) -> dict:
        new = json.loads(json.dumps(rec, ensure_ascii=False))
        new["id"] = f"NEG-{name}-{rec['id']}"
        index[name] = new["id"]
        return new

    # 1 terminology conflict
    rec = clone(by_task["安全帽佩戴"], "term")
    out = json.loads(rec["output"])
    out["evidence"] = ["人员头部可见，未佩戴施工帽"]
    rec["output"] = json.dumps(out, ensure_ascii=False)
    mutated.append(rec)

    # 2 answer/evidence contradiction
    rec = clone(by_task["口罩佩戴"], "polarity")
    out = json.loads(rec["output"])
    out["answer"] = 0 if out["answer"] == 1 else 1
    rec["output"] = json.dumps(out, ensure_ascii=False)
    mutated.append(rec)

    # 3 temporal wording
    rec = clone(by_task["人员睡岗"], "duration")
    out = json.loads(rec["output"])
    out["answer"] = 1
    out["evidence"] = ["人员长时间持续趴伏在桌面"]
    rec["output"] = json.dumps(out, ensure_ascii=False)
    mutated.append(rec)

    # 4 self-invented field
    rec = clone(by_task["抽烟检测"], "extra_field")
    out = json.loads(rec["output"])
    out["result"] = "违规"
    rec["output"] = json.dumps(out, ensure_ascii=False)
    mutated.append(rec)

    # 5 illegal task name
    rec = clone(by_task["安全帽佩戴"], "task_name")
    out = json.loads(rec["output"])
    out["task"] = "未戴安全帽检测"
    rec["output"] = json.dumps(out, ensure_ascii=False)
    mutated.append(rec)

    # 6 count format missing
    rec = clone(by_task["定员检测"], "count_format")
    out = json.loads(rec["output"])
    out["answer"] = 1
    out["evidence"] = ["现场有人"]
    rec["output"] = json.dumps(out, ensure_ascii=False)
    mutated.append(rec)

    # 7 bad timestamp
    rec = clone(by_task["人员倾倒"], "timestamp")
    out = json.loads(rec["output"])
    out["timestamp"] = "无时间"
    rec["output"] = json.dumps(out, ensure_ascii=False)
    mutated.append(rec)

    # 8 cross-scenario leakage
    rec = clone(by_task["通道占用"], "boundary")
    out = json.loads(rec["output"])
    out["answer"] = 1
    out["evidence"] = ["右侧地面堆放杂物，占用通道净宽，同时人员未佩戴安全帽"]
    rec["output"] = json.dumps(out, ensure_ascii=False)
    mutated.append(rec)

    # 9 quantity mismatch (claims 3, detections 1)
    rec = clone(by_task["通道占用"], "quantity")
    out = json.loads(rec["output"])
    out["answer"] = 1
    out["evidence"] = ["地面共有3处堆放杂物，占用通道净宽"]
    rec["output"] = json.dumps(out, ensure_ascii=False)
    if rec.get("meta", {}).get("detections"):
        rec["meta"]["detections"] = rec["meta"]["detections"][:1]
    mutated.append(rec)

    # 10 cross-sample contradiction
    rec = clone(by_task["安全帽佩戴"], "cross_sample")
    out = json.loads(rec["output"])
    out["answer"] = 0 if out["answer"] == 1 else 1
    rec["output"] = json.dumps(out, ensure_ascii=False)
    mutated.append(rec)

    return mutated, index


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="temp/scene5_qa_synth.jsonl")
    ap.add_argument("--out", default="temp/scene5_qa_negatives.jsonl")
    args = ap.parse_args()

    from algorithms.consistency.scene5_qa_checks import (
        check_cross_sample, check_record)

    spec = json.loads((ROOT / "knowledge/scene5_qa_spec.json").read_text(encoding="utf-8"))
    records = [json.loads(line) for line in
               (ROOT / args.input).open(encoding="utf-8") if line.strip()]
    mutated, index = mutate(records)

    out = ROOT / args.out
    with out.open("w", encoding="utf-8") as fh:
        for rec in mutated:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # cross-sample check: pair with original image
    checks = []
    for rec in mutated:
        checks.extend(check_record(rec, spec))
    checks.extend(check_cross_sample(mutated + records))

    caught = {}
    for name, qa_id in index.items():
        fails = {f["check"] for f in checks if f["qa_id"] == qa_id and f["status"] == "fail"}
        caught[name] = sorted(fails)
    print("[neg] mutation detection:")
    for name, fails in caught.items():
        print(f"  {'CAUGHT' if fails else 'MISSED':6} {name}: {fails}")
    missed = [n for n, f in caught.items() if not f]
    print(f"[neg] {len(caught) - len(missed)}/{len(caught)} caught -> {out}")
    return 0 if not missed else 1


if __name__ == "__main__":
    raise SystemExit(main())
