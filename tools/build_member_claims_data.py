"""D2-v4: 成员级claim训练数据(对齐v4推理分布——训练/推理一致).

当前v2训练数据的claim_text=整段answer, 但v4推理用成员级claim
——分布错位. 本脚本用member_claims重新构造:
  teacher底座(1885) → 每行answer拆成员claim → 逐claim配证据
  (规则Top-K) → (claim, evidence, relation)三元组
  + 金标/增强样本(claim级已是原子)保持
输出: nli_dualhead_train_v3.jsonl
"""
from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")
from algorithms.consistency.member_claims import (  # noqa: E402
    split_member_claims)

BASE = Path(".")
TEACHER = BASE / "data/gjb_438c/distillation/d3_teacher_labels_v1.jsonl"
V2_TRAIN = BASE / "data/gjb_438c/distillation/nli_dualhead_train_v2.jsonl"
OUT = BASE / "data/gjb_438c/distillation/nli_dualhead_train_v3.jsonl"
SEED = 42

_ID_RE = re.compile(r"PZXQ-[A-Z]{2,6}(?:-[A-Z0-9]{2,10}){1,4}")


def load_jsonl(p):
    return [json.loads(ln) for ln in
            p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def pair_topk_rule(claim, evidences, k=3):
    """规则配对(与v4推理同构——训练推理一致性)."""
    words = [w for w in re.split(r"[，。、；：\s的为是在和与及（()）]",
                                 str(claim)) if len(w) >= 2][:6]
    scored = sorted(
        ((sum(1 for w in words if w in str(ev))
          / (1 + len(str(ev)) / 1500), str(ev))
         for ev in evidences), reverse=True)
    return [ev for s, ev in scored[:k] if s > 0] or [str(evidences[0])]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    rng = random.Random(SEED)

    # 1. 金标+增强样本(claim级已原子, 保留)
    keep = [r for r in load_jsonl(V2_TRAIN)
            if r.get("source") in ("gold_violations17", "aug_v6_perturb_ID",
                                   "aug_v6_perturb_ENUM",
                                   "aug_v6_perturb_TRACE",
                                   "aug_v6_perturb_DOCNAME",
                                   "aug_v8_glm", "typegen_glm",
                                   "typegen_rules")]
    print(f"保留金标/增强: {len(keep)}行(claim级已原子)")

    # 2. teacher底座 → 成员级claim拆分
    rows = [r for r in load_jsonl(TEACHER)
            if r.get("verdict") in ("support", "not_in_evidence")]
    rng.shuffle(rows)
    out = list(keep)
    n_claims = 0
    for r in rows:
        answer = str(r.get("answer", ""))
        if len(answer) < 20 or len(answer) > 800:
            continue
        evs = [str(e) for e in (r.get("evidence") or [])]
        if len(evs) < 2:
            continue
        claims = split_member_claims(str(r.get("question", "")), answer)
        rel = r.get("verdict")
        for c in claims[:8]:
            # refute样本的成员claim不能标support(局部修改型refute的
            # 正确成员仍是support——保守: refute行只保留typed/数量claim)
            if rel == "refute" and c.kind == "enum_member":
                continue
            top_ev = pair_topk_rule(c.claim_text, evs, k=3)
            out.append({
                "doc_id": str(r.get("corpus", "")),
                "qa_id": f"{r['instance_id']}-C{n_claims}",
                "claim_text": c.claim_text[:300],
                "evidence_text": "\n".join(top_ev)[:1500],
                "relation": rel,
                "type_id": None,
                "source": "member_split"})
            n_claims += 1
    OUT.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in out) + "\n",
        encoding="utf-8")
    from collections import Counter
    print(f"成员claim拆分: {n_claims}条新样本")
    print(f"总计: {len(out)}行 → {OUT.name}")
    print("关系分布:", dict(Counter(r["relation"] for r in out)))
    typed = Counter(r["type_id"] for r in out if r.get("type_id"))
    print(f"类别覆盖: {len(typed)}/40")


if __name__ == "__main__":
    main()
