r"""E3-B: 文档结构完整性通道在violations-17上的单独评测.

评测对象: data/gjb_438c/localization_gold/violation_evalset_v1.jsonl
(17条真实违例QA, 期望verdict全部refute). 双头NLI流水线(v5)检出10/17,
剩余失败中5条为文档级结构类(VIO-09/13/14/16/17)——本脚本单独评测
structure_channel(Track 2, 确定性规则零LLM)对这批结构类失败的检出.

流程:
  1. sqlite开发库读取文档04的elements → build_doc_index → 五项检查
     (打印文档级findings审计)
  2. 逐实例路由(verify_structure_claim) + 判定(judge_structure)
  3. 指标:
       结构路由数    question/answer命中结构模式的比例
       refute检出    routed实例中判refute的比例(本集全部期望refute,
                     假阳性结构性为0)
       目标检出      VIO-16(GJB-04)/VIO-17(GJB-01)/VIO-13(GJB-06)——
                     评测目标为至少检出2条; VIO-08/09/14为额外命中
       类型匹配      type_id == 该实例gold item_id(次要指标)
  4. runs协议落盘(config+git_sha+result).

用法:
  python tools/eval_structure_channel.py [--db PATH] [--doc 04] [--limit N]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from algorithms.consistency.structure_channel import (  # noqa: E402
    StructureResult, build_doc_index, judge_structure, load_doc_elements,
    run_structure_checks, verify_structure_claim)
from tools.run_utils import open_run  # noqa: E402

EVALSET = BASE / "data/gjb_438c/localization_gold/violation_evalset_v1.jsonl"
DEFAULT_DB = BASE / "deploy/nkuDataProject/backend/srs_dev.db"
#: 评测目标(任务书): VIO-16(GJB-04)/VIO-17(GJB-01)/VIO-13(GJB-06)至少2条
TARGETS = ("DOC04-VIO-16", "DOC04-VIO-17", "DOC04-VIO-13")
#: 结构类失败全集(NLI流水线漏检的5条)
STRUCTURE_CLASS = ("DOC04-VIO-08", "DOC04-VIO-09", "DOC04-VIO-13",
                   "DOC04-VIO-14", "DOC04-VIO-16", "DOC04-VIO-17")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def gold_item_id(row: dict[str, Any]) -> str:
    m = re.search(r"items\[([^\]]+)\]", str(row.get("taxonomy_ref") or ""))
    return m.group(1) if m else "?"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=str(DEFAULT_DB),
                    help="sqlite开发库路径(default: %(default)s)")
    ap.add_argument("--doc", default="04",
                    help="SRS文档编号(qa_sources.source_id, default: %(default)s)")
    ap.add_argument("--limit", type=int, default=0, help="限制评测实例数")
    args = ap.parse_args()

    # ── 1. 文档结构索引 + 五项检查 ──
    doc_name, elements = load_doc_elements(args.db, args.doc)
    index = build_doc_index(elements, doc_name)
    findings = run_structure_checks(index)
    print(f"文档: {doc_name}")
    print(f"结构索引: 章节{len(index.headings)} | 能力表{len(index.capability_tables)}"
          f" | 用例表{len(index.use_cases)} | 声明枚举{len(index.declaration_claims)}"
          f" | 合格性行{len(index.qualification_rows)}"
          f"({index.qualification_table_no or '无'})"
          f" | 终端形态值域{index.form_domain}")
    by_check = Counter(f.check_id for f in findings)
    print(f"文档级结构违例: {len(findings)}项 {dict(by_check)}")
    for f in findings:
        print(f"  [{f.check_id:>8s}] {f.subject}")

    # ── 2. 逐实例路由 + 判定 ──
    rows = read_jsonl(EVALSET)
    if args.limit:
        rows = rows[:args.limit]
    results: list[dict[str, Any]] = []
    stats = Counter()
    print(f"\n{'instance':>14s} {'route':>13s} {'verdict':>8s} "
          f"{'type_id':>8s} {'gold':>8s} 命中")
    for row in rows:
        q, a = str(row["question"]), str(row["answer"])
        res: StructureResult | None = verify_structure_claim(q, a, findings,
                                                             index)
        if res is None:
            results.append({"instance_id": row["instance_id"], "routed": False,
                            "verdict": None, "type_id": None,
                            "gold": gold_item_id(row)})
            stats["unrouted"] += 1
            print(f"{row['instance_id']:>14s} {'(走NLI)':>13s} "
                  f"{'-':>8s} {'-':>8s} {gold_item_id(row):>8s} -")
            continue
        judged = judge_structure(res)
        routed_verdict = judged["relation"]
        hit = routed_verdict == "refute"
        stats["routed"] += 1
        stats["refute"] += hit
        gold = gold_item_id(row)
        if hit:
            stats["type_match"] += (judged["type_id"] == gold)
        results.append({
            "instance_id": row["instance_id"], "routed": True,
            "route": res.route, "verdict": routed_verdict,
            "type_id": judged["type_id"], "gold": gold,
            "explanation": judged["explanation"],
            "structure_detail": judged["structure_detail"]})
        print(f"{row['instance_id']:>14s} {res.route:>13s} "
              f"{routed_verdict:>8s} {str(judged['type_id']):>8s} "
              f"{gold:>8s} {'✓' if hit else '✗'}")

    # ── 3. 指标汇总 ──
    detected = {r["instance_id"] for r in results if r["verdict"] == "refute"}
    n = len(rows)
    print(f"\n路由: {stats['routed']}/{n} | "
          f"refute: {stats['refute']}/{stats['routed']} (结构路由实例)"
          f" | 总检出: {stats['refute']}/{n}")
    if stats["refute"]:
        print(f"类型匹配: {stats['type_match']}/{stats['refute']}")
    targets_hit = [t for t in TARGETS if t in detected]
    print(f"目标检出(任务书要求≥2): {len(targets_hit)}/3 "
          f"{['✓' + t[-5:] for t in targets_hit]}")
    struct_hit = [t for t in STRUCTURE_CLASS if t in detected]
    print(f"结构类失败命中: {len(struct_hit)}/{len(STRUCTURE_CLASS)} "
          f"{[t[-5:] for t in struct_hit]}")
    missed_targets = [t for t in TARGETS if t not in detected]
    if missed_targets:
        print(f"未检出目标: {missed_targets}")

    # ── 4. runs协议落盘 ──
    run = open_run("eval_structure_channel", {
        "db": str(args.db), "doc": args.doc, "evalset": str(EVALSET),
        "n_instances": n, "doc_level_findings": len(findings),
        "findings_by_check": dict(by_check)})
    run.save_result({
        "doc_name": doc_name,
        "doc_level_findings": [f.to_dict() for f in findings],
        "instances": results,
        "summary": {
            "routed": stats["routed"], "refute": stats["refute"],
            "total": n, "type_match": stats["type_match"],
            "targets_hit": targets_hit,
            "structure_class_hit": struct_hit}})
    print(f"落盘: {run.path}")


if __name__ == "__main__":
    main()
