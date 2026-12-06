"""统一核验流水线封装(M170): 三通道单入口(方案§8.1输出schema).

通道(确定性优先路由):
  1. structure_channel — 文档结构完整性(声明-实现/覆盖/模板/归属/形态)
  2. count_channel     — 数量claim计数核验(表格行数vs声称值)
  3. dual_head NLI     — 成员claim + qwen3-reranker配对(关系+40类)

用法:
    from algorithms.consistency.verification_pipeline import (
        VerificationPipeline)
    vp = VerificationPipeline()          # 惰性加载(首次调用时)
    r = vp.verify(question, answer, evidences, doc_num="04")
    # r = {verdict, type_id, type_name, channel, claims[], detail}

设计约束(方案§8.2/§8.3):
  - 输出字段可溯源: quote/span来自claim原文; type_id经taxonomy校验;
    evidence来自实际输入(不虚构ID)
  - QA聚合: 任一claim refute→refute; 全support→support; 否则NIE
  - 通道短路: 结构/计数refute直接返回(确定性优先)
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from algorithms.consistency.count_channel import (  # noqa: E402
    judge_count, verify_quantity_claim)
from algorithms.consistency.dual_head_nli import (  # noqa: E402
    RELATIONS, DualHeadNLI, Taxonomy)
from algorithms.consistency.member_claims import (  # noqa: E402
    split_member_claims)
from algorithms.consistency.structure_channel import (  # noqa: E402
    StructureResult, build_doc_index, judge_structure,
    load_doc_elements, run_structure_checks, verify_structure_claim)

_DEFAULT_DB = (Path(__file__).resolve().parents[2]
               / "deploy/nkuDataProject/backend/srs_dev.db")
_DEFAULT_MODEL = (Path(__file__).resolve().parents[2]
                  / "models/nli/dual_head_v3")


class VerificationPipeline:
    """三通道统一核验(方案§8结构化输出).

    惰性加载: 双头/reranker模型与结构索引在首次verify时构建;
    同文档结构索引缓存复用(逐文档一次DB读).
    """

    def __init__(self, model_dir: Path | str = _DEFAULT_MODEL,
                 db_path: Path | str = _DEFAULT_DB,
                 use_reranker: bool = True):
        self.model_dir = Path(model_dir)
        self.db_path = Path(db_path)
        self.use_reranker = use_reranker
        self._model = None
        self._tokenizer = None
        self._tax = None
        self._device = None
        self._pair = None
        self._struct_cache: dict[str, Any] = {}

    # ── 惰性加载 ──
    def _load_nli(self):
        if self._model is not None:
            return
        import torch
        from transformers import AutoTokenizer
        self._tax = Taxonomy.load()
        self._tokenizer = AutoTokenizer.from_pretrained(str(self.model_dir))
        self._model = DualHeadNLI(str(self.model_dir), self._tax)
        heads = torch.load(self.model_dir / "heads.pt", map_location="cpu")
        self._model.relation_head.load_state_dict(heads["relation_head"])
        self._model.type_head.load_state_dict(heads["type_head"])
        self._model.eval()
        self._device = "cuda" if torch.cuda.is_available() else "cpu"
        self._model.to(self._device)

    def _pair_topk(self, claim: str, evidences: list[str], k: int = 3
                   ) -> list[str]:
        if self.use_reranker and evidences:
            if self._pair is None:
                from algorithms.consistency.evidence_reranker import (
                    pair_topk)
                self._pair = pair_topk
            try:
                return self._pair(claim, evidences, k)
            except Exception as e:
                print(f"[pipeline] rerank回退: {str(e)[:50]}")
        # 规则回退
        words = [w for w in re.split(
            r"[，。、；：\s的为是在和与及（()）]", str(claim))
            if len(w) >= 2][:6]
        scored = sorted(
            ((sum(1 for w in words if w in str(ev))
              / (1 + len(str(ev)) / 1500), str(ev))
             for ev in evidences), reverse=True)
        return [ev for s, ev in scored[:k] if s > 0] or [str(evidences[0])]

    def _struct_context(self, doc_num: str):
        if doc_num not in self._struct_cache:
            doc_id, elements = load_doc_elements(str(self.db_path), doc_num)
            index = build_doc_index(elements, doc_id)
            findings = run_structure_checks(index)
            self._struct_cache[doc_num] = (index, findings)
        return self._struct_cache[doc_num]

    # ── 通道实现 ──
    def _channel_structure(self, q, answer, doc_num) -> dict | None:
        try:
            index, findings = self._struct_context(doc_num)
            res: StructureResult | None = verify_structure_claim(
                q, answer, findings, index)
            judged = judge_structure(res) if res else None
            if judged and judged.get("relation") == "refute":
                return judged
        except Exception as e:
            print(f"[pipeline] struct通道异常: {str(e)[:60]}")
        return None

    def _channel_count(self, q, answer, evidences) -> dict | None:
        cres = verify_quantity_claim(answer, q, answer, evidences)
        if cres:
            judged = judge_count(cres)
            if judged.get("relation") == "refute":
                return judged
        return None

    def _channel_nli(self, q, answer, evidences) -> dict:
        import torch
        self._load_nli()
        claims = split_member_claims(q, answer)
        results = []
        for c in claims[:10]:
            top_ev = self._pair_topk(c.claim_text, evidences, k=3)
            premise = "\n".join(str(e) for e in top_ev)
            enc = self._tokenizer(premise, c.claim_text, truncation=True,
                                  max_length=512, return_tensors="pt",
                                  padding=True)
            with torch.no_grad():
                out = self._model(
                    enc["input_ids"].to(self._device),
                    enc["attention_mask"].to(self._device))
            rel = RELATIONS[int(out["relation_logits"].argmax())]
            tid = None
            if rel == "refute":
                tid = self._tax.type_ids[
                    int(out["type_logits"].argmax())]
            results.append({
                "claim": c.claim_text, "kind": c.kind,
                "span": list(c.span) if c.span else None,
                "relation": rel, "type_id": tid,
                "evidence_used": len(top_ev)})
        return self._aggregate(results)

    def _aggregate(self, claim_results: list[dict]) -> dict:
        """QA聚合(方案§8.3: 任一refute→refute; 全support→support)."""
        rels = [x["relation"] for x in claim_results]
        if "refute" in rels:
            tids = [x["type_id"] for x in claim_results
                    if x["relation"] == "refute" and x["type_id"]]
            type_id = Counter(tids).most_common(1)[0][0] if tids else None
            return {"verdict": "refute", "type_id": type_id,
                    "claims": claim_results}
        if rels and all(r == "support" for r in rels):
            return {"verdict": "support", "type_id": None,
                    "claims": claim_results}
        return {"verdict": "not_in_evidence", "type_id": None,
                "claims": claim_results}

    # ── 统一入口 ──
    def verify(self, question: str, answer: str,
               evidences: list[str], doc_num: str = "04") -> dict:
        """单入口核验: 返回方案§8.1结构化结果.

        {verdict, type_id, type_name, channel, claims[], detail}
        """
        q, a = str(question), str(answer)
        evs = [str(e) for e in evidences]
        # 通道1: 结构(确定性)
        s = self._channel_structure(q, a, doc_num)
        if s:
            return self._format("struct", s)
        # 通道2: 计数(确定性)
        c = self._channel_count(q, a, evs)
        if c:
            return self._format("count", c)
        # 通道3: 双头NLI
        n = self._channel_nli(q, a, evs)
        return self._format("nli", n)

    def _format(self, channel: str, res: dict) -> dict:
        # 结构/计数通道的判定键为relation, NLI聚合为verdict——统一
        verdict = res.get("verdict") or res.get("relation") \
            or "not_in_evidence"
        type_id = res.get("type_id")
        type_name = (self._tax.names.get(type_id, "")
                     if self._tax and type_id else "")
        return {
            "verdict": verdict,
            "type_id": type_id,
            "type_name": type_name,
            "channel": channel,
            "claims": res.get("claims", []),
            "detail": res.get("explanation") or res.get("detail") or "",
        }


if __name__ == "__main__":
    import sys as _s
    _s.stdout.reconfigure(encoding="utf-8")
    vp = VerificationPipeline()
    r = vp.verify(
        "数据库关闭用例的项目唯一标识符是什么？",
        "数据库关闭能力的项目唯一标识符为PZXQ-GN-SJKCZ-SJKGB。",
        ["3.4 CSCI内部接口需求",
         "数据统一访问服务软件内部接口需求表见表53。",
         "<table><tr><td>数据库关闭</td><td>PZXQ-GN-SJKCZ-SJKGBGN</td></tr></table>"],
        doc_num="04")
    print(f"verdict={r['verdict']} channel={r['channel']} "
          f"type={r['type_id']}")
    print(f"detail: {r['detail'][:80]}")
