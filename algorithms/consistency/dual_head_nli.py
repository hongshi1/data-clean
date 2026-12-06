"""Taxonomy loader/validator + 双头NLI模型骨架 (方案模块三).

方案要求(§2.2/§5): 40类标签从taxonomy.json读取, 校验合法ID/
eligible_relations; 双头=共享编码器+关系头(3类)+类别头(40类,
refute条件mask); L = CE(relation) + lambda * CE(type | refute).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import torch
from torch import nn
from transformers import AutoModel

TAXONOMY_PATH = Path("knowledge/consistency_taxonomy_v3.json")
RELATIONS = ("support", "refute", "not_in_evidence")
LAMBDA_TYPE = 1.0


@dataclass(frozen=True)
class Taxonomy:
    """正式40类标签表(校验后只读)."""

    type_ids: tuple[str, ...]
    names: dict[str, str]
    eligible: dict[str, tuple[str, ...]]
    id2idx: dict[str, int]

    @classmethod
    def load(cls, path: Path = TAXONOMY_PATH) -> "Taxonomy":
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw.get("items") or []
        if len(items) != 40:
            raise ValueError(
                f"taxonomy.items={len(items)} != 40, 拒绝加载"
                "(方案§2.2: 不得自行新增或修改类别)")
        type_ids, names, eligible, id2idx = [], {}, {}, {}
        for it in items:
            tid = str(it.get("id", "")).strip()
            if not tid or tid in id2idx:
                raise ValueError(f"非法/重复type_id: {tid!r}")
            rel = it.get("eligible_relations") or ["refute"]
            bad = [r for r in rel if r not in RELATIONS]
            if bad:
                raise ValueError(f"{tid} eligible_relations非法: {bad}")
            type_ids.append(tid)
            names[tid] = str(it.get("name", ""))
            eligible[tid] = tuple(rel)
            id2idx[tid] = len(id2idx)
        return cls(tuple(type_ids), names, eligible, id2idx)

    def validate_label(self, type_id: str, relation: str) -> bool:
        """训练标签合法性(方案§5.2: 类别只在eligible关系上训练)."""
        return (type_id in self.id2idx
                and relation in self.eligible.get(type_id, ()))

    def type_mask(self, relation: str) -> torch.Tensor:
        """40类mask: relation下可训练的类别=1."""
        m = torch.zeros(len(self.type_ids))
        for i, tid in enumerate(self.type_ids):
            if relation in self.eligible[tid]:
                m[i] = 1.0
        return m


class DualHeadNLI(nn.Module):
    """共享编码器+关系头(3)+类别头(40) — 方案§5.1架构."""

    def __init__(self, encoder_name: str = "models/nli/chinese-roberta-wwm-ext",
                 taxonomy: Taxonomy | None = None):
        super().__init__()
        self.tax = taxonomy or Taxonomy.load()
        self.encoder = AutoModel.from_pretrained(encoder_name)
        hid = self.encoder.config.hidden_size
        self.relation_head = nn.Linear(hid, len(RELATIONS))
        self.type_head = nn.Linear(hid, len(self.tax.type_ids))
        self.dropout = nn.Dropout(0.1)

    def forward(self, input_ids, attention_mask,
                relation_label=None, type_label=None):
        """返回loss(有标签时)与logits.

        L = CE(relation) + lambda * CE(type, 仅eligible类别样本)
        (方案§5.2; 无类别标注样本只训关系头).
        """
        out = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
        pooled = self.dropout(
            out.last_hidden_state[:, 0])  # [CLS]
        rel_logits = self.relation_head(pooled)
        typ_logits = self.type_head(pooled)
        loss = None
        if relation_label is not None:
            loss = nn.functional.cross_entropy(rel_logits, relation_label)
            if type_label is not None:
                # 条件mask: type>=0(有标注) 且 relation∈eligible
                # (三分类底座样本type=-1: 只训关系头; 负索引曾误入CE)
                valid = torch.tensor(
                    [int(t) >= 0 and self.tax.validate_label(
                        self.tax.type_ids[int(t)], RELATIONS[int(r)])
                     for t, r in zip(type_label, relation_label)],
                    device=rel_logits.device)
                if valid.any():
                    # 类别均衡权重(M168 v2诊断: TERM-03多数类偏置→
                    # 预测塌缩; 逆频率加权, 方案§7.2'类别加权')
                    tl_idx = type_label[valid]
                    counts = torch.bincount(tl_idx, minlength=40).float()
                    weights = 1.0 / (counts + 1.0).sqrt()
                    w = weights[tl_idx]
                    w = w / w.sum() * len(w)
                    tl = loss + LAMBDA_TYPE * nn.functional.cross_entropy(
                        typ_logits[valid], tl_idx, weight=None,
                        reduction="none")
                    tl = (tl * w).mean()
                    loss = tl
        return {"loss": loss, "relation_logits": rel_logits,
                "type_logits": typ_logits}


def build_nli_input(tokenizer, claim_text: str,
                    evidence_text: str) -> dict:
    """Premise=配对证据, Hypothesis=claim (方案§5.1输入约定)."""
    return tokenizer(evidence_text, claim_text, truncation=True,
                     max_length=512, return_tensors="pt",
                     padding="max_length")


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    tax = Taxonomy.load()
    print(f"taxonomy: {len(tax.type_ids)}类 "
          f"({tax.type_ids[0]}..{tax.type_ids[-1]})")
    refutable = [t for t in tax.type_ids
                 if "refute" in tax.eligible[t]]
    print(f"eligible@refute: {len(refutable)}/40类")
    # 骨架自检(不加载权重, 仅结构)
    m = DualHeadNLI.__new__(DualHeadNLI)
    m.tax = tax
    print(f"relation_head: 3, type_head: {len(tax.type_ids)}")
    mask = tax.type_mask("refute")
    print(f"refute-mask非零: {int(mask.sum())}")
    print("OK — 骨架就绪, 训练数据构造进入D2")
