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
    global _RERANKER
    if _RERANKER is not None:
        return _RERANKER
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    d = Path("models/reranker/qwen3-reranker-0.6b")
    tok = AutoTokenizer.from_pretrained(str(d))
    model = AutoModelForSequenceClassification.from_pretrained(
        str(d), torch_dtype=torch.float16 if torch.cuda.is_available()
        else torch.float32)
    model.eval()
    if torch.cuda.is_available():
        model.to("cuda")
    _RERANKER = (tok, model)
    return _RERANKER


def rerank_evidence(claim: str, evidences: list[str],
                    k: int = 3) -> list[tuple[float, str]]:
    """claim×证据块打分 → Top-K [(score, evidence)].

    分数为相关性(方案§4.2候选重排; 高分=同对象同属性, 反驳证据
    同样高分——匹配≠支持).
    """
    import torch
    tok, model = _load()
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    if getattr(model.config, "pad_token_id", None) is None:
        model.config.pad_token_id = tok.pad_token_id
    pairs = [[str(claim)[:200], str(ev)[:600]] for ev in evidences]
    if not pairs:
        return []
    with torch.no_grad():
        inputs = tok(pairs, padding=True, truncation=True,
                     max_length=384, return_tensors="pt")
        if torch.cuda.is_available():
            inputs = {k2: v.to("cuda") for k2, v in inputs.items()}
        logits = model(**inputs).logits
        scores = torch.sigmoid(logits).flatten().tolist()
        if isinstance(scores, float):
            scores = [scores]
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
