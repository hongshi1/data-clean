"""E2: 完整流水线对照实验 (方案§9.1: 整段NLI vs Claim+配对+NLI).

流水线(B→C→D→E):
  B: decompose_claims(Q, A) → 原子claims[] (answer_claims_v2)
  C: 每claim与证据块配对: 主体/属性匹配+相关度 → Top-K证据
  D: 双头NLI逐claim推理 (premise=Top-K证据, hypothesis=claim)
  E: QA聚合(方案§8.3): 任一claim refute→QA refute; 类别=refute
     claims的type投票

对照: A组=整段answer+全证据(v1现状) vs B组=完整流水线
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
from algorithms.consistency.answer_claims_v2 import decompose_claims  # noqa: E402
from algorithms.consistency.dual_head_nli import (  # noqa: E402
    RELATIONS, DualHeadNLI, Taxonomy)

BASE = Path(".")
MODEL_DIR = BASE / "models/nli/dual_head_v1"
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


def pair_evidence(claim, evidences, k=3):
    """C阶段: 主体/属性词匹配+长度归一 → Top-K证据块(规则版配对).

    qwen3-reranker为升级路径; 规则版先行验证claim级增益.
    """
    # claim主体/属性词(≥2字名词段)
    words = [w for w in re.split(
        r"[，。、；：\s的为是在和与及（()）]", str(claim))
        if len(w) >= 2][:6]
    scored = []
    for i, ev in enumerate(evidences):
        ev_s = str(ev)
        hits = sum(1 for w in words if w in ev_s)
        # 证据长度惩罚(超长表块降权, 避免截断噪声)
        score = hits / (1 + len(ev_s) / 1500)
        scored.append((score, i, ev_s))
    scored.sort(reverse=True)
    return [s[2] for s in scored[:k] if s[0] > 0] or [str(evidences[0])]


def run_pipeline(model, tokenizer, tax, device, q, answer, evidences):
    """B→C→D→E: 完整流水线, 返回QA级判定+claim明细."""
    claims = decompose_claims(str(q), str(answer))
    if not claims:
        # claim抽取失败: 整段兜底(方案§8.3空claim进复核日志)
        r = predict(model, tokenizer, tax, device,
                    "\n".join(str(e) for e in evidences[:3]), answer)
        return {"verdict": r["relation"], "type_id": r["type_id"],
                "claims": [], "fallback": True}
    results = []
    for c in claims[:8]:
        top_ev = pair_evidence(c.text, evidences)
        r = predict(model, tokenizer, tax, device,
                    "\n".join(top_ev), c.text)
        results.append({
            "claim": c.text[:50], "kind": c.kind,
            "relation": r["relation"], "type_id": r["type_id"],
            "n_ev": len(top_ev)})
    # QA聚合(方案§8.3): 任一refute→refute; 全support→support; 否则NIE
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
    return {"verdict": verdict, "type_id": type_id,
            "claims": results, "fallback": False}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    model, tokenizer, tax, device = load_model()
    vio = [json.loads(ln) for ln in
           VIO.read_text(encoding="utf-8").splitlines() if ln.strip()]

    stats = Counter()
    type_stats = Counter()
    print(f"{'id':14s} {'gold':8s} {'流水线':>14s} {'类':>8s} "
          f"{'claims':>6s}")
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
        print(f"{v['instance_id']:14s} {gold:8s} "
              f"{res['verdict']:>14s} {str(res['type_id']):>8s} "
              f"{len(res['claims']):6d} {'✓' if ok else '✗'}")

    n = len(vio)
    print("\n=== E2流水线结果(完整B→C→D→E) ===")
    print(f"refute检出: {stats[True]}/{n} ({stats[True] / n:.1%})")
    if type_stats:
        print(f"类别正确: {type_stats[True]}/"
              f"{type_stats[True] + type_stats[False]}")


if __name__ == "__main__":
    main()
