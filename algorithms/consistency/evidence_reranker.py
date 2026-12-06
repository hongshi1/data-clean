"""C阶段: qwen3-reranker证据配对(方案模块二·学习式重排).

每claim对全部证据块Cross-Encoder打分 → Top-K(初始K=3, 方案§4.2).
对比规则版(主体/属性词匹配): 反驳证据也是匹配正例(方案§4.3——
'值不同仍是有效候选').
模型: models/reranker/qwen3-reranker-0.6b(本地).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, ".")

_RERANKER = None


def _load():
    """Qwen3-Reranker正确加载: causal LM式yes/no打分.

    本地checkpoint的cls score层缺失(随机初始化→排序不稳定);
    官方语义=拼接'Query: q Document: d'→last token的yes/no
    logits差(M170修复, lm_head存在且确定性).
    """
    global _RERANKER
    if _RERANKER is not None:
        return _RERANKER
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    d = Path("models/reranker/qwen3-reranker-0.6b")
    tok = AutoTokenizer.from_pretrained(str(d))
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(
        str(d), torch_dtype=torch.float16 if torch.cuda.is_available()
        else torch.float32)
    model.eval()
    if torch.cuda.is_available():
        model.to("cuda")
    yes_ids = tok.encode("yes", add_special_tokens=False)
    no_ids = tok.encode("no", add_special_tokens=False)
    _RERANKER = (tok, model, yes_ids[-1], no_ids[-1])
    return _RERANKER


def rerank_evidence(claim: str, evidences: list[str],
                    k: int = 3) -> list[tuple[float, str]]:
    """claim×证据块打分 → Top-K [(score, evidence)].

    分数=yes-no logits差(相关为正; 反驳证据同样高分——
    匹配≠支持, 方案§4.3).
    """
    import torch
    tok, model, yes_id, no_id = _load()
    pairs = [f"Query: {str(claim)[:200]} Document: {str(ev)[:600]}"
             for ev in evidences]
    if not pairs:
        return []
    enc = tok(pairs, padding=True, truncation=True, max_length=384,
              return_tensors="pt")
    enc = {k2: v.to(model.device) for k2, v in enc.items()}
    with torch.no_grad():
        logits = model(**enc).logits
    scores = []
    for i in range(len(pairs)):
        n = int(enc["attention_mask"][i].sum())
        last = logits[i, n - 1]
        scores.append(float(last[yes_id] - last[no_id]))
    ranked = sorted(zip(scores, evidences), key=lambda x: -x[0])
    return ranked[:k]


def pair_topk(claim: str, evidences: list[str], k: int = 3,
              use_reranker: bool = True) -> list[str]:
    """配对入口: reranker优先, 失败回退规则(主体词匹配)."""
    if use_reranker and evidences:
        try:
            ranked = rerank_evidence(claim, evidences, k)
            if ranked:
                return [ev for _, ev in ranked]
        except Exception as e:
            print(f"[rerank] 回退规则: {str(e)[:60]}")
    # 规则回退(与pipeline_e2e同构)
    import re
    words = [w for w in re.split(r"[，。、；：\s的为是在和与及（()）]",
                                 str(claim)) if len(w) >= 2][:6]
    scored = sorted(
        ((sum(1 for w in words if w in str(ev))
          / (1 + len(str(ev)) / 1500), str(ev))
         for ev in evidences), reverse=True)
    return [ev for s, ev in scored[:k] if s > 0] or [str(evidences[0])]


if __name__ == "__main__":
    import sys as _s
    _s.stdout.reconfigure(encoding="utf-8")
    claim = "热点数据缓存包括缓存修改功能"
    evs = [
        "3.2.3 热点数据缓存（PZXQ-GN-RDSJHC）",
        "热点数据缓存包括缓存添加功能、缓存修改功能、缓存查询功能",
        "热点数据缓存所有能力标识表，见表32所示",
        "<table><tr><td>缓存更新</td><td>PZXQ-GN-RDSJHC-HGXG</td></tr></table>",
        "SQL访问功能包括：数据库操作、修改数据、查询数据",
    ]
    for s, ev in rerank_evidence(claim, evs, k=5):
        print(f"  {s:.4f}  {ev[:60]}")
