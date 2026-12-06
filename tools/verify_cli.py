"""CLI: 统一核验流水线单条/批量调用.

用法:
  # 单条(交互示例)
  python tools/verify_cli.py --question "..." --answer "..." \
      --evidence-file ev.json --doc 04
  # violations-17 批量
  python tools/verify_cli.py --benchmark
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from algorithms.consistency.verification_pipeline import (  # noqa: E402
    VerificationPipeline)

VIO = (Path(__file__).resolve().parents[1]
       / "data/gjb_438c/localization_gold/violation_evalset_v1.jsonl")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--question", type=str)
    parser.add_argument("--answer", type=str)
    parser.add_argument("--evidence-file", type=Path,
                        help="JSON文件: [ev1, ev2, ...]")
    parser.add_argument("--doc", type=str, default="04")
    parser.add_argument("--benchmark", action="store_true",
                        help="跑violations-17批量")
    args = parser.parse_args()

    vp = VerificationPipeline()
    if args.benchmark:
        import re
        from collections import Counter
        rows = [json.loads(ln) for ln in
                VIO.read_text(encoding="utf-8").splitlines() if ln.strip()]
        stats, tstats = Counter(), Counter()
        for v in rows:
            evs = [str(e["text"]) for e in v.get("evidence", [])]
            r = vp.verify(str(v["question"]), str(v["answer"]), evs,
                          doc_num="04")
            ok = r["verdict"] == "refute"
            stats[ok] += 1
            m = re.search(r"items\[([^\]]+)\]",
                          v.get("taxonomy_ref") or "")
            if ok and m and r["type_id"]:
                tstats[r["type_id"] == m.group(1)] += 1
            print(f"  {v['instance_id']} [{r['channel']:>6s}] "
                  f"{r['verdict']:>15s} {str(r['type_id']):>8s} "
                  f"{'OK' if ok else 'MISS'}")
        n = len(rows)
        print(f"\nrefute: {stats[True]}/{n} ({stats[True] / n:.1%})")
        if tstats:
            print(f"类别正确: {tstats[True]}/"
                  f"{tstats[True] + tstats[False]}")
        return
    if not (args.question and args.answer):
        parser.error("需 --question/--answer 或 --benchmark")
    evs = []
    if args.evidence_file and args.evidence_file.exists():
        evs = [str(e) for e in
               json.loads(args.evidence_file.read_text(encoding="utf-8"))]
    r = vp.verify(args.question, args.answer, evs, doc_num=args.doc)
    print(json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
