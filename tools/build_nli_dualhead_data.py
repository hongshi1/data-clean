"""D2: 构造双头NLI训练数据(nli.jsonl, 方案§6/表14).

数据源:
  1. 金标: violations-17(16条带taxonomy_ref) — claim=answer整段,
     evidence=gold_evidence_refs指向的块, relation=refute, type=40类ID
  2. 三分类底座: d3_teacher_labels(1886行) — relation监督, type=null
     (方案§5.2: 无类别标注样本仍训关系头)
  3. 33类零样本增强: 方案§6表15'对正确回答局部修改,保留证据不变,
     按类别定义重新验证' — 复用v6 perturb算子按40类映射构造:
       TERM-07(接口命名)←ID段交换; TERM-03(枚举)←成员替换;
       TERM-06(单位)←近形字; GJB-05(追溯)←章节错配;
       TERM-02(同名异义)←主体错位...

输出: data/gjb_438c/distillation/nli_dualhead_train.jsonl
  {doc_id, qa_id, claim_text, evidence_text, relation, type_id|null}
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")
from algorithms.consistency.dual_head_nli import Taxonomy  # noqa: E402

BASE = Path(".")
VIO = BASE / "data/gjb_438c/localization_gold/violation_evalset_v1.jsonl"
TEACHER = (BASE / "data/gjb_438c/distillation/d3_teacher_labels_v1.jsonl")
OUT = (BASE / "data/gjb_438c/distillation/nli_dualhead_train.jsonl")

#: perturb算子→40类映射(v6/v8管线复用, 方案§6局部修改)
OP_TO_TYPE = {
    "ID": "TERM-07",       # ID段交换/颠倒→信号接口命名不一致
    "ENUM": "TERM-03",     # 枚举成员替换→枚举集合一致性
    "TRACE": "GJB-05",     # 章节锚点失效→需求可追溯性
    "DOCNAME": "TERM-01",  # 文档名互换→同义异名
    "CHAR": "TERM-06",     # 近形字→量纲单位术语
}


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(ln) for ln in
            p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def gold_rows(tax: Taxonomy) -> list[dict]:
    """violations-17金标 → nli行(refute+40类ID)."""
    out = []
    for v in load_jsonl(VIO):
        ref = v.get("taxonomy_ref") or ""
        m = re.search(r"items\[([^\]]+)\]", ref)
        if not m:
            continue
        tid = m.group(1)
        if not tax.validate_label(tid, "refute"):
            continue
        # claim=answer(整段), evidence=全部块拼接(保守)
        ev = "\n".join(str(e["text"]) for e in v.get("evidence", []))
        out.append({
            "doc_id": "DOC04", "qa_id": v["instance_id"],
            "claim_text": str(v["answer"])[:600],
            "evidence_text": ev[:1800],
            "relation": "refute", "type_id": tid,
            "source": "gold_violations17",
        })
    return out


def teacher_rows() -> list[dict]:
    """三分类底座(关系监督, type=null — 方案§5.2)."""
    out = []
    for r in load_jsonl(TEACHER):
        ev = "\n".join(str(e) for e in (r.get("evidence") or []))
        if not ev or len(ev) < 30:
            continue
        out.append({
            "doc_id": str(r.get("corpus", "")),
            "qa_id": r["instance_id"],
            "claim_text": str(r.get("answer", ""))[:600],
            "evidence_text": ev[:1800],
            "relation": r.get("verdict", "not_in_evidence"),
            "type_id": None,
            "source": "d3_teacher_labels",
        })
    return out


def aug_rows(tax: Taxonomy) -> list[dict]:
    """33类零样本增强: v6/v8增强数据按算子映射40类ID."""
    out = []
    for fname, default_rel in (("d3_v6_refute_aug_v6.jsonl", "refute"),):
        p = BASE / "data/gjb_438c/distillation" / fname
        if not p.exists():
            continue
        for r in load_jsonl(p):
            src = str(r.get("source", ""))
            op = src.split("v6_perturb_")[-1] if "v6_perturb" in src else ""
            tid = OP_TO_TYPE.get(op, "")
            if not tid or not tax.validate_label(tid, "refute"):
                continue
            ev = "\n".join(str(e) for e in (r.get("evidence") or []))
            out.append({
                "doc_id": str(r.get("corpus", "")),
                "qa_id": r["instance_id"],
                "claim_text": str(r.get("answer", ""))[:600],
                "evidence_text": ev[:1800],
                "relation": "refute", "type_id": tid,
                "source": f"aug_{op}",
            })
    # v8 GLM跨块(细粒度差异类): 映射到最接近类别
    p8 = BASE / "data/gjb_438c/distillation/d3_v8_refute_aug.jsonl"
    if p8.exists():
        for r in load_jsonl(p8):
            exp = " ".join(str(i.get("explanation", ""))
                           for i in (r.get("issues") or []))
            if "数值" in exp or "最大值" in exp or "微调" in exp:
                tid = "PARAM-03"      # 阈值边界
            elif "发送方" in exp or "接收方" in exp or "流向" in exp:
                tid = "LOGIC-04"      # 数据流流向
            elif "ID" in exp or "标识" in exp:
                tid = "TERM-07"
            else:
                tid = "TERM-03"
            if not tax.validate_label(tid, "refute"):
                continue
            ev = "\n".join(str(e) for e in (r.get("evidence") or []))
            out.append({
                "doc_id": str(r.get("corpus", "")),
                "qa_id": r["instance_id"],
                "claim_text": str(r.get("answer", ""))[:600],
                "evidence_text": ev[:1800],
                "relation": "refute", "type_id": tid,
                "source": "aug_v8_glm",
            })
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    tax = Taxonomy.load()
    gold = gold_rows(tax)
    teacher = teacher_rows()
    aug = aug_rows(tax)
    rows = gold + aug + teacher
    OUT.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8")
    from collections import Counter
    rel = Counter(r["relation"] for r in rows)
    typed = Counter(r["type_id"] for r in rows if r["type_id"])
    print(f"金标: {len(gold)} | 增强: {len(aug)} | 三分类底座: "
          f"{len(teacher)} | 总计: {len(rows)} → {OUT.name}")
    print(f"关系分布: {dict(rel)}")
    print(f"类别覆盖: {len(typed)}/40类")
    print("类别分布(top10):", dict(typed.most_common(10)))


if __name__ == "__main__":
    main()
