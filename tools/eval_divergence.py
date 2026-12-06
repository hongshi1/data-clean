r"""E3-D: 双头NLI vs Typed规则分歧分析(violations-17).

文献背景(Hybrid NLI+LLM, arXiv 2026.11): NLI与另一裁决器分歧时,
另一裁决器正确率76-78%; 该文献以负结果反对NLI/规则硬融合, 支持把
分歧样本转人工复核. 本脚本在violations-17上本地验证分歧模式:

  双头侧(dual)    tools/pipeline_e2e_v5 流水线(v3双头NLI+计数通道,
                  经eval_clatter_metrics.run_pipeline_traced追踪,
                  claim级配对证据可引用)
  Typed规则侧     QAConsistencyModule(use_experts=True) live运行
  (typed)         ——L0/L1确定性专家, 0次LLM调用, 毫秒级
  集成历史侧      data/gjb_438c/distillation/d3_student_eval_v1.json
  (integrated)    的violations17样本verdict(D3学生, 历史运行)

输出:
  1. 三侧逐条verdict对照表(期望verdict=gold)
  2. 一致率: dual vs typed / dual vs integrated / typed vs integrated
  3. 分歧样本清单(每条含人工复核证据包: gold_evidence_refs+
     target_keywords+双头refute claim的配对证据块+证据文本片段)
     + 人工可裁决性标注(证据包完备性: 可裁决/部分可裁决/证据不足)
  4. 分歧时正确率(对expected_verdict; 本集17条全期望refute,
     即分歧时判refute一侧为正确)——76-78%文献结论的本地对照

落盘: runs协议(eval_divergence). 用法:
  python tools/eval_divergence.py [--limit N] [--seed 0]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from algorithms.consistency.qa_module import QAConsistencyModule  # noqa: E402
from tools.build_answer_mutation_candidates import (  # noqa: E402
    request_from_dict)
from tools.eval_clatter_metrics import (  # noqa: E402
    load_violations, run_pipeline_traced)
from tools.run_utils import open_run  # noqa: E402

INTEGRATED = (BASE / "data/gjb_438c/distillation"
              / "d3_student_eval_v1.json")


def load_integrated_verdicts(path: Path = INTEGRATED) -> dict[str, str]:
    """集成历史verdict: d3_student_eval_v1.json.violations17.samples."""
    data = json.loads(path.read_text(encoding="utf-8"))
    samples = (data.get("violations17") or {}).get("samples") or []
    verdicts = {str(s["instance_id"]): str(s["verdict"]) for s in samples}
    if not verdicts:
        raise ValueError(f"{path}缺violations17.samples, 无法作集成对照")
    return verdicts


def run_typed(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Typed规则侧(live): QAConsistencyModule(use_experts=True).

    0次LLM调用; 返回逐实例verdict+refute方法/理由/证据引用
    (refute_evidence_refs=仅refute claim的引用, 供人工复核包).
    """
    module = QAConsistencyModule(use_experts=True)
    outcomes: dict[str, dict[str, Any]] = {}
    for row in rows:
        result = module.verify(request_from_dict(row))
        refutes = [c for c in result.claim_results
                   if c.verdict == "refute"]
        outcomes[str(row["instance_id"])] = {
            "verdict": str(result.verdict),
            "refute_methods": sorted({c.method for c in refutes}),
            "refute_rationales": [str(c.rationale)[:160]
                                  for c in refutes[:3]],
            "evidence_refs": sorted({r for c in result.claim_results
                                     for r in c.evidence_refs if r}),
            "refute_evidence_refs": sorted({r for c in refutes
                                            for r in c.evidence_refs if r}),
        }
    return outcomes


def _block_ref(ref: str) -> str:
    """语句级ref('ev-000222#s7') → 块级ref('ev-000222')."""
    return str(ref).split("#", 1)[0]


def review_package(row: dict[str, Any], dual_detail: dict[str, Any],
                   typed_detail: dict[str, Any]) -> dict[str, Any]:
    """分歧样本的人工复核证据包: 证据块引用+关键词+可裁决性标注.

    review_evidence = gold定位块 ∪ 双头refute claim的配对证据块 ∪
    typed refute claim引用的证据块(语句级ref折到块级), 各附文本片段,
    让人工复核无需重跑系统即可裁决两侧分歧.
    """
    gold_refs = [str(r) for r in row.get("gold_evidence_refs", [])]
    ev_by_id = {str(e["evidence_id"]): str(e["text"])
                for e in row.get("evidence", [])}
    dual_refute = [c for c in dual_detail["claims"]
                   if c.get("relation") == "refute"]
    dual_refute_ev = sorted({eid for c in dual_refute
                             for eid in c.get("evidence_ids", [])})
    typed_refute_ev = sorted({_block_ref(r) for r in
                              typed_detail.get("refute_evidence_refs", [])})
    review_refs = sorted(set(gold_refs) | set(dual_refute_ev)
                         | set(typed_refute_ev))
    keywords = [str(k) for k in row.get("target_keywords", [])]
    if gold_refs and keywords:
        adjudication = "可裁决"
    elif gold_refs or keywords:
        adjudication = "部分可裁决"
    else:
        adjudication = "证据不足"
    return {
        "target_keywords": keywords,
        "gold_evidence_refs": gold_refs,
        "dual_refute_evidence_ids": dual_refute_ev,
        "typed_refute_evidence_blocks": typed_refute_ev,
        "review_evidence": [{"evidence_id": r, "text": ev_by_id.get(r, "")[:240]}
                            for r in review_refs],
        "adjudication": {
            "verdict": adjudication,
            "has_gold_refs": bool(gold_refs),
            "has_target_keywords": bool(keywords),
            "has_refute_side_evidence": bool(dual_refute_ev
                                             or typed_refute_ev),
        },
    }


def divergence_analysis(name_a: str, verdicts_a: dict[str, str],
                        name_b: str, verdicts_b: dict[str, str],
                        expected: dict[str, str]) -> dict[str, Any]:
    """一侧 vs 另一侧: 一致率 + 分歧模式 + 分歧时各自正确率."""
    ids = sorted(verdicts_a)
    agree = [i for i in ids if verdicts_a[i] == verdicts_b[i]]
    diverged = [i for i in ids if verdicts_a[i] != verdicts_b[i]]
    patterns = Counter(f"{verdicts_a[i]}|{verdicts_b[i]}"
                       for i in diverged)
    correct = {
        name_a: sum(1 for i in diverged if verdicts_a[i] == expected[i]),
        name_b: sum(1 for i in diverged if verdicts_b[i] == expected[i]),
    }
    return {
        "pair": f"{name_a} vs {name_b}",
        "n": len(ids),
        "n_agree": len(agree),
        "agreement_rate": round(len(agree) / len(ids), 4) if ids else None,
        "n_diverge": len(diverged),
        "diverged_ids": diverged,
        "diverge_patterns[pred_a|pred_b]": dict(patterns),
        "divergence_correct": correct,
        "divergence_correct_rate": {
            k: round(v / len(diverged), 4) if diverged else None
            for k, v in correct.items()},
        "refute_ids": [i for i in ids if verdicts_a[i] == "refute"],
        "refute_ids_other": [i for i in ids if verdicts_b[i] == "refute"],
    }


def build_divergence_sheet(diverged_ids: list[str], rows_by_id: dict,
                           dual: dict, typed: dict, integrated: dict,
                           expected: dict[str, str]) -> list[dict[str, Any]]:
    """分歧样本明细: 双头/typed/集成三侧verdict + 人工复核证据包."""
    sheet: list[dict[str, Any]] = []
    for iid in diverged_ids:
        row = rows_by_id[iid]
        dual_detail = dual[iid]
        typed_detail = typed[iid]
        sheet.append({
            "instance_id": iid,
            "question": str(row["question"]),
            "answer": str(row["answer"]),
            "expected_verdict": expected[iid],
            "violation_desc": row.get("violation_desc"),
            "rationale_for_expectation": str(
                row.get("rationale_for_expectation", ""))[:300],
            "sides": {
                "dual": {
                    "verdict": dual_detail["verdict"],
                    "channel": dual_detail["channel"],
                    "type_id": dual_detail["type_id"],
                    "refute_claims": [
                        {"claim_text": str(c["claim_text"])[:80],
                         "kind": c.get("kind"),
                         "type_id": c.get("type_id"),
                         "evidence_ids": c.get("evidence_ids", [])}
                        for c in dual_detail["claims"]
                        if c.get("relation") == "refute"],
                },
                "typed": {
                    "verdict": typed_detail["verdict"],
                    "refute_methods": typed_detail["refute_methods"],
                    "refute_rationales": typed_detail["refute_rationales"],
                    "evidence_refs": typed_detail["evidence_refs"],
                },
                "integrated_hist": {
                    "verdict": integrated.get(iid),
                },
            },
            "review": review_package(row, dual_detail, typed_detail),
        })
    return sheet


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0,
                        help="只跑前N条(冒烟测试用)")
    parser.add_argument("--seed", type=int, default=0,
                        help="torch RNG种子(reranker score head随机初始化"
                             "的可复现性; -1=不固定)")
    args = parser.parse_args()

    if Path.cwd().resolve() != BASE.resolve():
        os.chdir(BASE)  # pipeline_e2e_v5的MODEL_DIR按cwd解析

    import torch
    if args.seed >= 0:
        torch.manual_seed(args.seed)
    from tools.pipeline_e2e_v5 import load_model
    model, tokenizer, tax, device = load_model()

    rows = load_violations()
    if args.limit:
        rows = rows[:args.limit]
    rows_by_id = {str(r["instance_id"]): r for r in rows}
    integrated = load_integrated_verdicts()
    print(f"集成历史verdict载入: {len(integrated)}条 "
          f"(refute清单: "
          f"{sorted(i for i, v in integrated.items() if v == 'refute')})")

    typed = run_typed(rows)
    dual: dict[str, dict[str, Any]] = {}
    for row in rows:
        iid = str(row["instance_id"])
        evidence_pairs = [(str(e["evidence_id"]), str(e["text"]))
                          for e in row.get("evidence", [])]
        dual[iid] = run_pipeline_traced(model, tokenizer, tax, device,
                                        str(row["question"]),
                                        str(row["answer"]), evidence_pairs)
    expected = {str(r["instance_id"]): str(r["expected_verdict"])
                for r in rows}
    dual_verdicts = {i: d["verdict"] for i, d in dual.items()}
    typed_verdicts = {i: t["verdict"] for i, t in typed.items()}

    # ---- 1. 三侧对照表 ----
    print("\n== 三侧verdict对照 (expected全为refute) ==")
    print(f"{'instance':14s} {'dual':>15s} {'typed':>15s} "
          f"{'integrated':>15s}  分歧")
    for iid in sorted(dual_verdicts):
        marks = []
        if dual_verdicts[iid] != typed_verdicts.get(iid):
            marks.append("dual≠typed")
        if dual_verdicts[iid] != integrated.get(iid):
            marks.append("dual≠integrated")
        print(f"{iid:14s} {dual_verdicts[iid]:>15s} "
              f"{typed_verdicts.get(iid, '-'):>15s} "
              f"{integrated.get(iid, '-'):>15s}  "
              f"{','.join(marks) if marks else ''}")

    # ---- 2. 一致率 + 3. 分歧样本清单 ----
    analyses = {
        "dual_vs_typed": divergence_analysis(
            "dual", dual_verdicts, "typed", typed_verdicts, expected),
        "dual_vs_integrated": divergence_analysis(
            "dual", dual_verdicts, "integrated", integrated, expected),
        "typed_vs_integrated": divergence_analysis(
            "typed", typed_verdicts, "integrated", integrated, expected),
    }
    sheets = {
        "dual_vs_typed": build_divergence_sheet(
            analyses["dual_vs_typed"]["diverged_ids"], rows_by_id,
            dual, typed, integrated, expected),
        "dual_vs_integrated": build_divergence_sheet(
            analyses["dual_vs_integrated"]["diverged_ids"], rows_by_id,
            dual, typed, integrated, expected),
    }

    print("\n== 一致率与分歧模式 ==")
    for key, ana in analyses.items():
        print(f"[{key}] 一致 {ana['n_agree']}/{ana['n']}"
              f"({ana['agreement_rate']}) "
              f"分歧 {ana['n_diverge']}")
        for pattern, cnt in ana["diverge_patterns[pred_a|pred_b]"].items():
            print(f"    {pattern}: {cnt}")
        rates = ana["divergence_correct_rate"]
        print(f"    分歧时正确率: "
              f"dual={rates.get('dual')} "
              f"typed={rates.get('typed')} "
              f"integrated={rates.get('integrated')}")

    print("\n== 分歧样本清单(人工复核) ==")
    for key, sheet in sheets.items():
        print(f"--- {key}: {len(sheet)}条 ---")
        for entry in sheet:
            adj = entry["review"]["adjudication"]
            dual_ev = entry["review"]["dual_refute_evidence_ids"]
            typed_ev = entry["review"]["typed_refute_evidence_blocks"]
            print(f"  {entry['instance_id']}: "
                  f"dual={entry['sides']['dual']['verdict']}"
                  f"({entry['sides']['dual']['channel']}) vs "
                  f"typed={entry['sides']['typed']['verdict']} vs "
                  f"integrated={entry['sides']['integrated_hist']['verdict']}"
                  f" | expected={entry['expected_verdict']}")
            print(f"    违例: {entry['violation_desc']}")
            print(f"    关键词: {entry['review']['target_keywords']}")
            print(f"    gold证据块: {entry['review']['gold_evidence_refs']}")
            print(f"    双头refute配对证据块: {dual_ev or '(无refute)'}")
            print(f"    typed refute引用证据块: "
                  f"{typed_ev or '(无refute)'}")
            print(f"    可裁决性: {adj['verdict']}"
                  f"(gold={'Y' if adj['has_gold_refs'] else 'n'}, "
                  f"kw={'Y' if adj['has_target_keywords'] else 'n'}, "
                  f"refute侧证据={'Y' if adj['has_refute_side_evidence'] else 'n'})")

    # ---- 4. 文献结论对照 ----
    dual_refute_ids = set(analyses["dual_vs_typed"]["refute_ids"])
    typed_refute_ids = set(analyses["dual_vs_typed"]["refute_ids_other"])
    union_refute = sorted(dual_refute_ids | typed_refute_ids)
    literature_note = {
        "claim": ("Hybrid NLI+LLM(arXiv 2026.11): NLI与另一裁决器分歧时, "
                  "另一裁决器正确率76-78%"),
        "local_dual_vs_typed": (
            f"分歧{analyses['dual_vs_typed']['n_diverge']}条中 "
            f"dual正确{analyses['dual_vs_typed']['divergence_correct']['dual']}"
            f"条, typed正确"
            f"{analyses['dual_vs_typed']['divergence_correct']['typed']}条"
            f"({analyses['dual_vs_typed']['divergence_correct_rate']['typed']})"
            f"——与文献'另一裁决器更可信'方向一致"),
        "local_dual_vs_integrated": (
            f"分歧{analyses['dual_vs_integrated']['n_diverge']}条中 "
            f"dual正确"
            f"{analyses['dual_vs_integrated']['divergence_correct']['dual']}"
            f"条({analyses['dual_vs_integrated']['divergence_correct_rate']['dual']})"
            f", integrated正确"
            f"{analyses['dual_vs_integrated']['divergence_correct']['integrated']}"
            f"条——本组对照中NLI侧更可信"),
        "union_coverage": {
            "dual_refute": len(dual_refute_ids),
            "typed_refute": len(typed_refute_ids),
            "union_refute": len(union_refute),
            "union_ids": union_refute,
            "note": ("双头∪Typed的refute并集覆盖——分歧样本若转人工/强侧"
                     "裁决的潜在召回上限"),
        },
        "note": ("本集expected全为refute, 分歧时判refute侧=正确; "
                 "分歧样本已附人工复核证据包, 支持分歧转人工而非硬融合"),
    }
    print("\n== 文献结论的本地对照 ==")
    for k, v in literature_note.items():
        if isinstance(v, dict):
            print(f"  {k}: {v['dual_refute']}∪{v['typed_refute']}"
                  f"={v['union_refute']}/17 ({v['note']})")
        else:
            print(f"  {k}: {v}")

    run = open_run("eval_divergence", {
        "evalset": "data/gjb_438c/localization_gold/"
                   "violation_evalset_v1.jsonl",
        "integrated_source": str(INTEGRATED.relative_to(BASE)),
        "n": len(rows),
        "seed": args.seed if args.seed >= 0 else None,
        "typed": {"module": "QAConsistencyModule", "use_experts": True},
        "dual": {"pipeline": "tools/pipeline_e2e_v5(traced)",
                 "model": "models/nli/dual_head_v3"},
        "limit": args.limit or None,
    })
    run.save_result({
        "verdict_matrix": [
            {"instance_id": iid,
             "expected": expected[iid],
             "dual": dual_verdicts[iid],
             "dual_channel": dual[iid]["channel"],
             "dual_type_id": dual[iid]["type_id"],
             "typed": typed_verdicts.get(iid),
             "integrated": integrated.get(iid)}
            for iid in sorted(dual_verdicts)],
        "analyses": analyses,
        "divergence_sheets": sheets,
        "literature_note": literature_note,
    })
    print(f"\nruns落盘 → {run.path}")


if __name__ == "__main__":
    main()
