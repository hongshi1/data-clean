"""E2-v4: 完整流水线(成员级claim + reranker配对 + v3双头).

升级vs v3流水线:
  B: member_claims.split_member_claims(枚举型answer拆逐成员)
  C: evidence_reranker.pair_topk(qwen3 Cross-Encoder, 规则回退)
  D: dual_head_v3逐claim
  E: QA聚合(任一refute→refute, 类别投票)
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
from algorithms.consistency.dual_head_nli import (  # noqa: E402
    RELATIONS, DualHeadNLI, Taxonomy)
from algorithms.consistency.evidence_reranker import pair_topk  # noqa: E402
from algorithms.consistency.member_claims import (  # noqa: E402
    split_member_claims)

BASE = Path(".")
MODEL_DIR = BASE / "models/nli/dual_head_v3"
VIO = BASE / "data/gjb_438c/localization_gold/violation_evalset_v1.jsonl"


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


def run_pipeline(model, tokenizer, tax, device, q, answer, evidences):
    claims = split_member_claims(q, answer)
    results = []
    for c in claims[:10]:
        top_ev = pair_topk(c.claim_text, evidences, k=3)
        r = predict(model, tokenizer, tax, device,
                    "\n".join(str(e) for e in top_ev), c.claim_text)
        results.append({
            "claim": c.claim_text[:40], "kind": c.kind,
            "relation": r["relation"], "type_id": r["type_id"],
            "n_ev": len(top_ev)})
    rels = [x["relation"] for x in results]
    if "refute" in rels:
        verdict = "refute"
        tids = [x["type_id"] for x in results
                if x["relation"] == "refute" and x["type_id"]]
        type_id = Counter(tids).most_common(1)[0][0] if tids else None
    elif rels and all(r == "support" for r in rels):
        verdict = "support"
        type_id = None
    else:
        verdict = "not_in_evidence"
        type_id = None
    return {"verdict": verdict, "type_id": type_id, "claims": results}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    model, tokenizer, tax, device = load_model()
    vio = [json.loads(ln) for ln in
           VIO.read_text(encoding="utf-8").splitlines() if ln.strip()]

    stats = Counter()
    type_stats = Counter()
    print(f"{'id':14s} {'gold':9s} {'verdict':>15s} {'类':>8s} claims")
    for v in vio:
        q, a = str(v["question"]), str(v["answer"])
        evs = [str(e["text"]) for e in v.get("evidence", [])]
        res = run_pipeline(model, tokenizer, tax, device, q, a, evs)
        ok = res["verdict"] == "refute"
        stats[ok] += 1
        m = re.search(r"items\[([^\]]+)\]", v.get("taxonomy_ref") or "")
        gold = m.group(1) if m else "?"
        if ok:
            type_stats[res["type_id"] == gold] += 1
        print(f"{v['instance_id']:14s} {gold:9s} "
              f"{res['verdict']:>15s} {str(res['type_id']):>8s} "
              f"{len(res['claims']):6d} {'✓' if ok else '✗'}")

    n = len(vio)
    print("\n=== E2-v4(成员claim+reranker+v3双头) ===")
    print(f"refute检出: {stats[True]}/{n} ({stats[True] / n:.1%})")
    if type_stats:
        print(f"类别正确: {type_stats[True]}/"
              f"{type_stats[True] + type_stats[False]}")


if __name__ == "__main__":
    main()
