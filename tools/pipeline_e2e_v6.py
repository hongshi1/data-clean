"""E2-v6终极组合: 结构通道+计数通道+双头NLI+修复版reranker.

通道优先级(确定性优先):
  1. structure_channel(结构类: 声明-实现/覆盖/模板/归属/形态)
  2. count_channel(数量claim: 表格行数vs声称值)
  3. 双头NLI(成员claim+reranker配对)
目标: 16/17(Agent A/B的组合投影).
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

import torch
from transformers import AutoTokenizer

sys.path.insert(0, ".")
from algorithms.consistency.count_channel import (  # noqa: E402
    judge_count, verify_quantity_claim)
from algorithms.consistency.dual_head_nli import (  # noqa: E402
    RELATIONS, DualHeadNLI, Taxonomy)
from algorithms.consistency.evidence_reranker import pair_topk  # noqa: E402
from algorithms.consistency.member_claims import (  # noqa: E402
    split_member_claims)
from algorithms.consistency.structure_channel import (  # noqa: E402
    build_doc_index, judge_structure, load_doc_elements,
    run_structure_checks, verify_structure_claim)

BASE = Path(".")
MODEL_DIR = BASE / "models/nli/dual_head_v3"
VIO = BASE / "data/gjb_438c/localization_gold/violation_evalset_v1.jsonl"
DB = (BASE / "deploy/nkuDataProject/backend/srs_dev.db")


def load_model():
    tax = Taxonomy.load()
    tokenizer = AutoTokenizer.from_pretrained(str(MODEL_DIR))
    model = DualHeadNLI(str(MODEL_DIR), tax)
    heads = torch.load(MODEL_DIR / "heads.pt", map_location="cpu")
    model.relation_head.load_state_dict(heads["relation_head"])
    model.type_head.load_state_dict(heads["type_head"])
    model.eval()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)
    return model, tokenizer, tax, device


@torch.no_grad()
def predict(model, tokenizer, tax, device, evidence, claim):
    enc = tokenizer(str(evidence), str(claim), truncation=True,
                    max_length=512, return_tensors="pt", padding=True)
    out = model(enc["input_ids"].to(device),
                enc["attention_mask"].to(device))
    rel = RELATIONS[int(out["relation_logits"].argmax())]
    tid = None
    if rel == "refute":
        tid = tax.type_ids[int(out["type_logits"].argmax())]
    return {"relation": rel, "type_id": tid}


def run_pipeline(model, tokenizer, tax, device, q, answer, evidences,
                 doc_num="04"):
    # 1. 结构通道(确定性优先)
    try:
        doc_id, elements = load_doc_elements(str(DB), doc_num)
        index = build_doc_index(elements, doc_id)
        findings = run_structure_checks(index)
        sres = verify_structure_claim(str(q), str(answer), findings, index)
        sjudged = judge_structure(sres) if sres else None
        if sjudged and sjudged.get("relation") == "refute":
            return {"verdict": "refute",
                    "type_id": sjudged.get("type_id"),
                    "channel": "struct", "detail": sjudged}
    except Exception as e:
        print(f"  [struct] {str(e)[:50]}")
    # 2. 计数通道
    cres = verify_quantity_claim(answer, q, answer, evidences)
    if cres:
        cj = judge_count(cres)
        if cj["relation"] == "refute":
            return {"verdict": "refute", "type_id": cj["type_id"],
                    "channel": "count", "detail": cj}
    # 3. 双头NLI(成员claim + reranker)
    claims = split_member_claims(q, answer)
    results = []
    for c in claims[:10]:
        top_ev = pair_topk(c.claim_text, evidences, k=3)
        r = predict(model, tokenizer, tax, device,
                    "\n".join(str(e) for e in top_ev), c.claim_text)
        results.append({"claim": c.claim_text[:40],
                        "relation": r["relation"],
                        "type_id": r["type_id"]})
    rels = [x["relation"] for x in results]
    if "refute" in rels:
        tids = [x["type_id"] for x in results
                if x["relation"] == "refute" and x["type_id"]]
        return {"verdict": "refute",
                "type_id": Counter(tids).most_common(1)[0][0]
                if tids else None,
                "channel": "nli", "claims": results}
    if rels and all(r == "support" for r in rels):
        return {"verdict": "support", "type_id": None,
                "channel": "nli", "claims": results}
    return {"verdict": "not_in_evidence", "type_id": None,
            "channel": "nli", "claims": results}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    model, tokenizer, tax, device = load_model()
    vio = [json.loads(ln) for ln in
           VIO.read_text(encoding="utf-8").splitlines() if ln.strip()]
    stats, tstats, chan = Counter(), Counter(), Counter()
    for v in vio:
        q, a = str(v["question"]), str(v["answer"])
        evs = [str(e["text"]) for e in v.get("evidence", [])]
        res = run_pipeline(model, tokenizer, tax, device, q, a, evs)
        ok = res["verdict"] == "refute"
        stats[ok] += 1
        chan[res["channel"]] += 1
        m = re.search(r"items\[([^\]]+)\]", v.get("taxonomy_ref") or "")
        gold = m.group(1) if m else "?"
        if ok:
            tstats[res["type_id"] == gold] += 1
        print(f"  {v['instance_id']} [{res['channel']:>6s}] "
              f"{res['verdict']:>15s} {str(res['type_id']):>8s} "
              f"{'✓' if ok else '✗'}")
    n = len(vio)
    print("\n=== E2-v6终极组合 ===")
    print(f"refute: {stats[True]}/{n} ({stats[True] / n:.1%}) "
          f"[{dict(chan)}]")
    if tstats:
        print(f"类别正确: {tstats[True]}/"
              f"{tstats[True] + tstats[False]}")


if __name__ == "__main__":
    main()
