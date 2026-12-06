r"""E3-C: CLATTER式三中间指标评测(violations-17, E2-v5流水线审计).

CLATTER(arXiv 2506.05243)把长答案事实校验拆成分解→归因→聚合三步,
并主张对中间步骤分别度量而非只看端点指标. 本脚本把三指标落到本地
v5流水线(计数通道+成员claim拆分+reranker配对+双头NLI,
tools/pipeline_e2e_v5.py):

  decomposition completeness(分解完整性)
      answer的关键名词段被成员claim集合(claim_text+value)覆盖的比例
      (宏平均=逐实例均值, 微平均=逐段合计); 名词段类型: 标识符/
      章节号/数量词/全称量词/拉丁词/中文名词块(标点+虚词切分),
      确定性正则抽取, 零模型调用.
  attribution correctness(归因正确性)
      每个claim级refute判定的配对证据可核性: 证据块确实包含该claim
      的矛盾对象——claim的value/subject/关键名词段(计数通道为其
      matched/missing成员清单)至少一个出现在配对证据原文或同义归一
      (count_channel.SYN_NORMALIZE)形式中; 附证据块与gold_evidence_
      refs的重叠诊断.
  aggregation consistency(聚合逻辑性)
      QA verdict与per-claim判定的声明逻辑函数一致(任一refute→refute,
      全support→support, 否则not_in_evidence); 附幽灵refute(无refute
      claim却判refute)/被压制refute(有refute claim却不判refute)/
      claim截断(>CLAIM_CAP条)审计.

动机: 端点检出率(9~10/17)看不到分层失败——未检出实例可能卡在分解
(claim未承载违例语义)或归因(配对证据未命中矛盾块), 三指标给出
可定位的中间诊断, 替代单一endpoint F1.

复现注记: qwen3-reranker的score.weight在checkpoint中缺失(加载报告
MISSING), 每进程随机初始化→配对存在跨进程方差(pipeline_e2e_v5
历史10/17与本次运行的差异来源); 本脚本--seed(默认0)在模型加载前
固定torch RNG, 使本脚本内的配对与判定可复现.

落盘: runs协议(eval_clatter_metrics). 用法:
  python tools/eval_clatter_metrics.py [--limit N] [--seed 0]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from algorithms.consistency.count_channel import (  # noqa: E402
    judge_count,
    normalize as syn_normalize,
    verify_quantity_claim,
)
from algorithms.consistency.evidence_reranker import pair_topk  # noqa: E402
from algorithms.consistency.member_claims import (  # noqa: E402
    split_member_claims)
from tools.run_utils import open_run  # noqa: E402

VIO = BASE / "data/gjb_438c/localization_gold/violation_evalset_v1.jsonl"
CLAIM_CAP = 10   # 与 pipeline_e2e_v5.run_pipeline 的 claims[:10] 一致
TOPK = 3         # 与 run_pipeline 的 pair_topk(k=3) 一致

# ---------------------------------------------------------------------------
# 分解完整性: answer关键名词段抽取(确定性, 零模型)
# ---------------------------------------------------------------------------
_RE_IDENTIFIER = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+")
_RE_SECTION = re.compile(r"\d+(?:\.\d+)+")
_RE_NUMERAL = re.compile(
    r"[一二两三四五六七八九十百]+(?=[项个条种行处章图])"
    r"|\d+(?:\.\d+)?(?=[项个条种行处章图])")
#: 全称量词是承载语义的判定词(如VIO-17的"全部…均"), 单独成段
_RE_QUANTIFIER = re.compile(r"全部|所有|均|都")
_RE_LATIN = re.compile(r"[A-Za-z]{2,}")
_RE_PUNCT = re.compile(
    r"[，。；：、！？,;:!?()（）\s「」『』\"'《》〈〉\[\]·—…～]")
#: 虚词/连接词: 切分中文名词块(多字词优先, 再按单字虚词切)
_FUNC_MULTI = re.compile(
    r"以及|并且|或者|位于|对应|追溯|包括|包含|提到|提供|规定|属于|"
    r"均为|是为|扩展|描述")
_FUNC_CHARS = "的为和与及或等就将在至到把被其该所"
_CN_DIGIT = {"零": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_numeral_value(text: str) -> int | None:
    """'五'→5, '十二'→12; 非纯中文数词返回None."""
    s = str(text)
    if not s or not all(ch in _CN_DIGIT or ch == "十" for ch in s):
        return None
    if "十" in s:
        left, _, right = s.partition("十")
        tens = _CN_DIGIT.get(left, 1)
        ones = _CN_DIGIT.get(right, 0)
        return tens * 10 + ones
    return _CN_DIGIT[s] if len(s) == 1 else None


def extract_key_segments(answer: str) -> list[tuple[str, str]]:
    """answer → 去重的[(segment, type)]关键名词段.

    抽取顺序即优先级: 先typed段(标识符/章节号/数量词/全称量词/拉丁词,
    命中即从工作串移除), 再对余文按标点+虚词切中文名词块(长度≥2).
    """
    segs: list[tuple[str, str]] = []
    seen: set[str] = set()
    rest = str(answer)

    def _take(pattern: re.Pattern[str], kind: str) -> None:
        nonlocal rest
        found = pattern.findall(rest)
        for item in found:
            if item not in seen:
                seen.add(item)
                segs.append((item, kind))
        if found:
            rest = pattern.sub(" ", rest)

    _take(_RE_IDENTIFIER, "identifier")
    _take(_RE_SECTION, "section")
    _take(_RE_NUMERAL, "numeral")
    _take(_RE_QUANTIFIER, "quantifier")
    _take(_RE_LATIN, "latin")
    for chunk in _RE_PUNCT.split(rest):
        for sub in _FUNC_MULTI.split(chunk):
            for seg in re.split(f"[{_FUNC_CHARS}]", sub):
                seg = seg.strip()
                if len(seg) >= 2 and seg not in seen:
                    seen.add(seg)
                    segs.append((seg, "cjk"))
    return segs


def completeness_of(answer: str,
                    member_claims: list[dict[str, Any]]) -> dict[str, Any]:
    """分解完整性: answer关键名词段被claim池(claim_text+value)覆盖比例.

    数量词段额外允许阿拉伯数字形式对claim value的等值命中
    (answer'五项' ↔ quantity claim value'5').
    """
    segments = extract_key_segments(answer)
    pool_text = "\n".join(str(c.get("claim_text", "")) for c in member_claims)
    values = [str(c.get("value", "")) for c in member_claims
              if c.get("value")]
    covered: list[str] = []
    uncovered: list[str] = []
    by_type: dict[str, list[int]] = {}
    for seg, kind in segments:
        hit = seg in pool_text or any(seg in v for v in values)
        if not hit and kind == "numeral":
            digit = _cn_numeral_value(seg)
            if digit is not None:
                hit = (any(str(digit) == v for v in values)
                       or re.search(rf"(?<!\d){digit}(?!\d)",
                                    pool_text) is not None)
        by_type.setdefault(kind, [0, 0])
        by_type[kind][1] += 1
        if hit:
            covered.append(seg)
            by_type[kind][0] += 1
        else:
            uncovered.append(seg)
    total = len(segments)
    return {
        "n_segments": total,
        "n_covered": len(covered),
        "ratio": round(len(covered) / total, 4) if total else None,
        "uncovered": uncovered,
        "by_type": {k: {"covered": c, "total": t}
                    for k, (c, t) in by_type.items()},
    }


# ---------------------------------------------------------------------------
# 追踪版流水线(与 pipeline_e2e_v5.run_pipeline 判定逻辑逐行同构)
# ---------------------------------------------------------------------------
def _member_claim_records(question: str,
                          answer: str) -> list[dict[str, Any]]:
    return [{"claim_text": c.claim_text, "kind": c.kind,
             "value": c.value, "subject": c.subject}
            for c in split_member_claims(question, answer)]


def run_pipeline_traced(model, tokenizer, tax, device, question: str,
                        answer: str,
                        evidence_pairs: list[tuple[str, str]]
                        ) -> dict[str, Any]:
    """run_pipeline的追踪版: 判定同构, 逐claim附带配对证据与分解全量.

    与 tools/pipeline_e2e_v5.run_pipeline 的差异仅在记录:
      claims[]         实际参与判定的claim(含计数通道claim), 带
                       evidence_ids/evidence_texts(配对Top-K)
      member_claims[]  B阶段分解全量(不截断, completeness用)
      n_claims_dropped 超过CLAIM_CAP被丢弃的claim数
    """
    from tools.pipeline_e2e_v5 import predict  # 延迟导入: torch重依赖

    ev_texts = [str(t) for _, t in evidence_pairs]
    text2id: dict[str, str] = {}
    for eid, text in evidence_pairs:
        text2id.setdefault(str(text), str(eid))

    def ids_of(texts: list[str]) -> list[str]:
        out: list[str] = []
        for t in texts:
            eid = text2id.get(str(t))
            if eid and eid not in out:
                out.append(eid)
        return out

    # E3-A: 计数通道优先(与run_pipeline一致: verify_quantity_claim→
    # judge_count, 仅refute短路)
    cres = verify_quantity_claim(answer, question, answer, ev_texts)
    if cres:
        cj = judge_count(cres)
        if cj["relation"] == "refute":
            tbl_texts = [e for e in ev_texts if "<table" in str(e)[:200]]
            count_claim = {
                "claim_text": (f"数量claim: 声称{cres.claim_value}/"
                               f"{cres.total_claimed}, COUNT执行="
                               f"{cres.executed_count}"),
                "kind": "quantity",
                "relation": cj["relation"],
                "type_id": cj["type_id"],
                "value": str(cres.claim_value),
                "subject": "",
                # 计数通道的矛盾对象=成员清单(matched+missing)
                "objects": [str(m) for m in
                            cres.matched_members + cres.missing_members],
                "evidence_texts": tbl_texts,
                "evidence_ids": ids_of(tbl_texts),
            }
            return {
                "verdict": "refute", "type_id": cj["type_id"],
                "channel": "count", "claims": [count_claim],
                "member_claims": _member_claim_records(question, answer),
                "n_claims_dropped": 0,
                "count_detail": cj.get("count_detail"),
            }

    # B→C→D: 成员claim + reranker配对 + 双头NLI(与run_pipeline一致)
    member_claims = _member_claim_records(question, answer)
    results: list[dict[str, Any]] = []
    for c in member_claims[:CLAIM_CAP]:
        top_ev = pair_topk(c["claim_text"], ev_texts, k=TOPK)
        r = predict(model, tokenizer, tax, device,
                    "\n".join(str(e) for e in top_ev), c["claim_text"])
        results.append({
            "claim_text": c["claim_text"], "kind": c["kind"],
            "relation": r["relation"], "type_id": r["type_id"],
            "value": c["value"], "subject": c["subject"],
            "evidence_texts": [str(e) for e in top_ev],
            "evidence_ids": ids_of(top_ev),
        })
    rels = [x["relation"] for x in results]
    if "refute" in rels:
        tids = [x["type_id"] for x in results
                if x["relation"] == "refute" and x["type_id"]]
        return {
            "verdict": "refute",
            "type_id": Counter(tids).most_common(1)[0][0] if tids else None,
            "channel": "nli", "claims": results,
            "member_claims": member_claims,
            "n_claims_dropped": max(0, len(member_claims) - CLAIM_CAP),
        }
    verdict = "support" if rels and all(r == "support" for r in rels) \
        else "not_in_evidence"
    return {
        "verdict": verdict, "type_id": None, "channel": "nli",
        "claims": results, "member_claims": member_claims,
        "n_claims_dropped": max(0, len(member_claims) - CLAIM_CAP),
    }


# ---------------------------------------------------------------------------
# 归因正确性 + 聚合逻辑性
# ---------------------------------------------------------------------------
def attribution_of(traced: dict[str, Any],
                   gold_refs: list[str] | None = None) -> dict[str, Any]:
    """claim级refute判定的evidence_ref可核性.

    可核 = 矛盾对象至少一个出现在配对证据原文(或SYN_NORMALIZE同义
    归一形式)中; 计数通道refute的对象=matched/missing成员清单.
    gold_refs非None时附记配对证据与gold定位块的重叠(诊断字段,
    不计入rate——归因正确性衡量"证据可核", 非"定位命中").
    """
    judgments: list[dict[str, Any]] = []
    for c in traced["claims"]:
        if c.get("relation") != "refute":
            continue
        ev_text = "\n".join(str(e) for e in c.get("evidence_texts", []))
        ev_norm = syn_normalize(ev_text)
        if c.get("kind") == "quantity":
            objects = list(c.get("objects", [])) + [c.get("value", "")]
        else:
            objects = [c.get("value", ""), c.get("subject", "")]
            objects += [s for s, _ in
                        extract_key_segments(str(c.get("claim_text", "")))]
        objects = [str(o).strip() for o in objects
                   if o and len(str(o).strip()) >= 2]
        unique = list(dict.fromkeys(objects))
        matched = [o for o in unique if o in ev_text or o in ev_norm]
        ev_ids = list(c.get("evidence_ids", []))
        judgments.append({
            "claim_text": str(c.get("claim_text", ""))[:60],
            "kind": c.get("kind"), "type_id": c.get("type_id"),
            "evidence_ids": ev_ids,
            "n_objects_checked": len(unique),
            "objects_matched": matched,
            "verifiable": bool(matched),
            "gold_overlap": sorted(set(ev_ids) & set(gold_refs or [])),
        })
    n = len(judgments)
    n_ok = sum(1 for j in judgments if j["verifiable"])
    return {
        "n_refute_judgments": n,
        "n_verifiable": n_ok,
        "rate": round(n_ok / n, 4) if n else None,
        "judgments": judgments,
    }


def aggregate_verdict(relations: list[str]) -> str:
    """v5声明的聚合逻辑函数(与run_pipeline实现一致).

    任一refute→refute; 全support→support; 否则(含空集)→not_in_evidence.
    """
    if relations and "refute" in relations:
        return "refute"
    if relations and all(r == "support" for r in relations):
        return "support"
    return "not_in_evidence"


def aggregation_of(traced: dict[str, Any]) -> dict[str, Any]:
    """聚合逻辑性: 实际verdict vs per-claim判定的逻辑函数."""
    rels = [c["relation"] for c in traced["claims"]]
    expected = aggregate_verdict(rels)
    actual = traced["verdict"]
    return {
        "consistent": actual == expected,
        "expected_from_claims": expected,
        "actual_verdict": actual,
        "phantom_refute": actual == "refute" and "refute" not in rels,
        "suppressed_refute": actual != "refute" and "refute" in rels,
        "n_claims_evaluated": len(rels),
        "n_claims_dropped": traced["n_claims_dropped"],
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def load_violations(path: Path = VIO) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != 17:
        raise ValueError(f"violations评测集应17条, 实际{len(rows)}")
    return rows


def _fmt_ratio(x: float | None) -> str:
    return "-" if x is None else f"{x:.3f}"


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

    per_instance: list[dict[str, Any]] = []
    for row in rows:
        question, answer = str(row["question"]), str(row["answer"])
        gold_refs = [str(r) for r in row.get("gold_evidence_refs", [])]
        evidence_pairs = [(str(e["evidence_id"]), str(e["text"]))
                          for e in row.get("evidence", [])]
        traced = run_pipeline_traced(model, tokenizer, tax, device,
                                     question, answer, evidence_pairs)
        comp = completeness_of(answer, traced["member_claims"])
        att = attribution_of(traced, gold_refs)
        agg = aggregation_of(traced)
        per_instance.append({
            "instance_id": row["instance_id"],
            "category": row["violation_category"],
            "item_id": row.get("item_id"),
            "expected": row["expected_verdict"],
            "verdict": traced["verdict"], "type_id": traced["type_id"],
            "channel": traced["channel"],
            "detected": traced["verdict"] == "refute",
            "n_member_claims": len(traced["member_claims"]),
            "completeness": comp, "attribution": att, "aggregation": agg,
            "claims": traced["claims"],
        })
        att_rate = att["rate"]
        print(f"  {row['instance_id']} [{traced['channel']:>5s}] "
              f"{traced['verdict']:>15s} "
              f"comp={_fmt_ratio(comp['ratio'])} "
              f"attr={_fmt_ratio(att_rate)}"
              f"({att['n_verifiable']}/{att['n_refute_judgments']}) "
              f"agg={'ok' if agg['consistent'] else 'VIOLATION'} "
              f"det={'Y' if traced['verdict'] == 'refute' else 'n'}")

    # ---- 汇总 ----
    n = len(per_instance)
    ratios = [p["completeness"]["ratio"] for p in per_instance
              if p["completeness"]["ratio"] is not None]
    seg_total = sum(p["completeness"]["n_segments"] for p in per_instance)
    seg_cov = sum(p["completeness"]["n_covered"] for p in per_instance)
    by_type: dict[str, list[int]] = {}
    for p in per_instance:
        for kind, stat in p["completeness"]["by_type"].items():
            acc = by_type.setdefault(kind, [0, 0])
            acc[0] += stat["covered"]
            acc[1] += stat["total"]
    n_ref = sum(p["attribution"]["n_refute_judgments"] for p in per_instance)
    n_ver = sum(p["attribution"]["n_verifiable"] for p in per_instance)
    n_agg_ok = sum(1 for p in per_instance if p["aggregation"]["consistent"])
    n_detect = sum(1 for p in per_instance if p["detected"])
    undetected = [p for p in per_instance if not p["detected"]]

    summary = {
        "n": n,
        "decomposition_completeness": {
            "macro": round(sum(ratios) / len(ratios), 4) if ratios else None,
            "micro": (round(seg_cov / seg_total, 4) if seg_total else None),
            "segments_total": seg_total,
            "segments_covered": seg_cov,
            "by_type": {k: {"covered": c, "total": t,
                            "rate": round(c / t, 4) if t else None}
                        for k, (c, t) in by_type.items()},
        },
        "attribution_correctness": {
            "n_refute_judgments": n_ref,
            "n_verifiable": n_ver,
            "rate": round(n_ver / n_ref, 4) if n_ref else None,
            "n_instances_with_refute": sum(
                1 for p in per_instance
                if p["attribution"]["n_refute_judgments"] > 0),
        },
        "aggregation_consistency": {
            "n_consistent": n_agg_ok,
            "rate": round(n_agg_ok / n, 4) if n else None,
            "phantom_refutes": [p["instance_id"] for p in per_instance
                                if p["aggregation"]["phantom_refute"]],
            "suppressed_refutes": [p["instance_id"] for p in per_instance
                                   if p["aggregation"]["suppressed_refute"]],
            "instances_with_truncated_claims": [
                p["instance_id"] for p in per_instance
                if p["aggregation"]["n_claims_dropped"] > 0],
        },
        "endpoint_detection": {
            "n_refute": n_detect, "n": n,
            "rate": round(n_detect / n, 4) if n else None,
        },
        "undetected_decomposition_hints": [
            {"instance_id": p["instance_id"], "verdict": p["verdict"],
             "completeness": p["completeness"]["ratio"],
             "uncovered_segments": p["completeness"]["uncovered"][:8]}
            for p in undetected],
    }

    print(f"\n== E3-C CLATTER三中间指标 (n={n}, seed={args.seed}) ==")
    comp_s = summary["decomposition_completeness"]
    print(f"decomposition completeness: macro={_fmt_ratio(comp_s['macro'])} "
          f"micro={seg_cov}/{seg_total}({_fmt_ratio(comp_s['micro'])})")
    for kind, stat in comp_s["by_type"].items():
        print(f"  {kind:12s}: {stat['covered']}/{stat['total']}"
              f"({_fmt_ratio(stat['rate'])})")
    att_s = summary["attribution_correctness"]
    print(f"attribution correctness: {n_ver}/{n_ref}"
          f"({_fmt_ratio(att_s['rate'])}) "
          f"[含refute判定的实例: {att_s['n_instances_with_refute']}]")
    agg_s = summary["aggregation_consistency"]
    print(f"aggregation consistency: {n_agg_ok}/{n}"
          f"({_fmt_ratio(agg_s['rate'])}) "
          f"幽灵refute={len(agg_s['phantom_refutes'])} "
          f"被压制refute={len(agg_s['suppressed_refutes'])} "
          f"截断实例={len(agg_s['instances_with_truncated_claims'])}")
    print(f"端点检出(参照): refute {n_detect}/{n}")
    print("未检出实例的分解完整性(分层诊断):")
    for hint in summary["undetected_decomposition_hints"]:
        print(f"  {hint['instance_id']} {hint['verdict']:>15s} "
              f"comp={_fmt_ratio(hint['completeness'])} "
              f"未覆盖段={hint['uncovered_segments'][:5]}")

    run = open_run("eval_clatter_metrics", {
        "evalset": str(VIO.relative_to(BASE)),
        "n": len(rows),
        "seed": args.seed if args.seed >= 0 else None,
        "claim_cap": CLAIM_CAP,
        "topk": TOPK,
        "model": "models/nli/dual_head_v3",
        "limit": args.limit or None,
    })
    run.save_result({"summary": summary, "per_instance": per_instance})
    print(f"\nruns落盘 → {run.path}")


if __name__ == "__main__":
    main()
