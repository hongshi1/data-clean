"""Run scene-5 QA consistency checks over a synthesised JSONL dataset.

Usage:
    python tools/kg_check_scene5_qa.py --input temp/scene5_qa_synth.jsonl \
        --out-dir temp/scene5_qa_check
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SPEC_PATH = ROOT / "knowledge" / "scene5_qa_spec.json"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="temp/scene5_qa_synth.jsonl")
    ap.add_argument("--out-dir", default="temp/scene5_qa_check")
    args = ap.parse_args()

    from algorithms.consistency.scene5_qa_checks import (
        check_cross_sample, check_record, summarise)

    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    records = [json.loads(line) for line in
               (ROOT / args.input).open(encoding="utf-8") if line.strip()]

    findings: list[dict] = []
    for rec in records:
        findings.extend(check_record(rec, spec))
    findings.extend(check_cross_sample(records))

    out_dir = ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "findings.jsonl").open("w", encoding="utf-8") as fh:
        for f in findings:
            fh.write(json.dumps(f, ensure_ascii=False) + "\n")

    summary = summarise(findings)
    summary["n_records"] = len(records)
    summary["tasks"] = dict(Counter(r.get("task", "") for r in records))
    summary["answers"] = dict(Counter(
        json.loads(r["output"])["answer"] for r in records
        if r.get("output")))
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[check] records={len(records)} findings={summary['checks']} "
          f"failed={summary['failed']} pass_rate={summary['pass_rate']}")
    print("[check] answers:", summary["answers"])
    for name, slot in summary["by_check"].items():
        flag = "FAIL" if slot["failed"] else "ok  "
        print(f"  {flag} {name}: {slot['failed']}/{slot['total']}")

    fails = [f for f in findings if f["status"] == "fail"]
    if fails:
        print("\n[check] sample failures:")
        for f in fails[:8]:
            print(f"  {f['qa_id']} {f['check']}: {f['message']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
