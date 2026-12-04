"""E1: 双头NLI端到端推理评测 (violations-17 + 方案§9.2口径).

对照(方案§9.1四组中的两组, 固定证据):
  A. 整段Q+R直接NLI(关系头only)
  B. Claim(=answer)+证据 → 双头(关系+40类)
旧Typed方法0.8047为历史基线引用, 不计入本结果(方案§9.2).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import torch
from transformers import AutoTokenizer

sys.path.insert(0, ".")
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
def predict(model, tokenizer, tax, device, evidence, claim, q_text=None):
    """双头推理: Premise=证据, Hypothesis=claim(或Q+R整段)."""
    hyp = claim if q_text is None else f"{q_text} {claim}"
    enc = tokenizer(str(evidence)[:1600], str(hyp)[:500],
                    truncation=True, max_length=512, return_tensors="pt",
                    padding=True)
    out = model(enc["input_ids"].to(device), enc["attention_mask"].to(device))
    rel = RELATIONS[int(out["relation_logits"].argmax())]
    tid = None
    if rel == "refute":
        tid = tax.type_ids[int(out["type_logits"].argmax())]
    conf = torch.softmax(out["relation_logits"], -1).max().item()
    return {"relation": rel, "type_id": tid, "confidence": round(conf, 3)}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    model, tokenizer, tax, device = load_model()
    vio = [json.loads(ln) for ln in
           VIO.read_text(encoding="utf-8").splitlines() if ln.strip()]

    from collections import Counter
    stats = {"B": Counter(), "B_type": Counter()}
    print(f"{'id':14s} {'gold类':10s} {'关系':>14s} {'预测类':>9s} "
          f"{'conf':>5s}")
    for v in vio:
        ev = "\n".join(str(e["text"]) for e in v.get("evidence", []))
        claim = str(v["answer"])
        # B组: claim+证据双头
        r = predict(model, tokenizer, tax, device, ev, claim)
        gold_rel = "refute"  # 全部金标为refute
        ok = r["relation"] == gold_rel
        stats["B"][ok] += 1
        import re
        m = re.search(r"items\[([^\]]+)\]",
                      v.get("taxonomy_ref") or "")
        gold_tid = m.group(1) if m else "?"
        if ok and r["type_id"]:
            stats["B_type"][r["type_id"] == gold_tid] += 1
        print(f"{v['instance_id']:14s} {gold_tid:10s} "
              f"{r['relation']:>14s} {str(r['type_id']):>9s} "
              f"{r['confidence']:5.2f} {'✓' if ok else '✗'}")

    n = len(vio)
    print("\n=== E1结果(violations-17, 双头B组) ===")
    print(f"refute检出: {stats['B'][True]}/{n} "
          f"({stats['B'][True] / n:.1%})")
    print(f"类别正确(检出条目中): {stats['B_type'][True]}/"
          f"{stats['B_type'][True] + stats['B_type'][False]}")
    print("注: 旧Typed 0.8047为历史基线, 本结果为独立数据流(方案§9.2)")


if __name__ == "__main__":
    main()
