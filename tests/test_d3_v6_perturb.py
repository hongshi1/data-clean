"""v6 typed refute augmentation: snapshot + determinism tests.

锁定(tools/d3_v6_perturb.py, M162):
  - 产物规模与算子分布(ID 36/ENUM 8/TRACE 30/DOCNAME 6, 共80)
  - issues schema 5字段(quote/span/rule_id/evidence_ref/explanation)
  - 忠实性: quote不在evidence中(真矛盾), evidence_ref指向真实证据块
  - 确定性: 固定seed重跑产物instance_id集合一致
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "tools"))

from d3_v6_perturb import (  # noqa: E402
    DOC_NAMES,
    enumeration_break,
    ev_text,
    identifier_break,
    load_jsonl,
    document_name_break,
    traceability_break,
)

AUG = BASE / "data/gjb_438c/distillation/d3_v6_refute_aug.jsonl"
TEACHER = (BASE / "data/gjb_438c/distillation/d3_teacher_labels_v1.jsonl")

EXPECTED_DIST = {
    "v6_perturb_ID": 36, "v6_perturb_ENUM": 13,
    "v6_perturb_TRACE": 30, "v6_perturb_DOCNAME": 6,
}
NEED_FIELDS = {"quote", "span", "rule_id", "evidence_ref", "explanation"}


@pytest.fixture(scope="module")
def aug_rows() -> list[dict]:
    return load_jsonl(AUG)


@pytest.fixture(scope="module")
def support_pool() -> list[dict]:
    return [r for r in load_jsonl(TEACHER)
            if r.get("verdict") == "support"]


def test_dist_snapshot(aug_rows: list[dict]) -> None:
    from collections import Counter
    dist = Counter(r["source"] for r in aug_rows)
    assert dict(dist) == EXPECTED_DIST
    assert len(aug_rows) == sum(EXPECTED_DIST.values()) == 85


def test_issue_schema(aug_rows: list[dict]) -> None:
    for r in aug_rows:
        assert r["verdict"] == "refute"
        assert len(r["issues"]) == 1
        issue = r["issues"][0]
        assert NEED_FIELDS.issubset(issue), \
            f"{r['instance_id']} 缺字段: {NEED_FIELDS - set(issue)}"


def test_faithfulness(aug_rows: list[dict]) -> None:
    """quote不在evidence(真矛盾) + evidence_ref指向真实存在的块."""
    for r in aug_rows:
        issue = r["issues"][0]
        ev = ev_text(r)
        assert issue["quote"] not in ev, \
            f"{r['instance_id']} 破坏物出现在证据中(非矛盾)"
        idx = int(str(issue["evidence_ref"]).split("-")[1])
        assert 1 <= idx <= len(r["evidence"]), \
            f"{r['instance_id']} evidence_ref越界"
        span = issue["span"]
        assert isinstance(span, list) and len(span) == 2
        assert 0 <= span[0] < span[1] <= len(r["answer"])
        assert r["answer"][span[0]:span[1]] == issue["quote"], \
            f"{r['instance_id']} span与quote不一致"


def test_determinism(support_pool: list[dict]) -> None:
    """固定seed重跑: instance_id集合与产物一致(可复现)."""
    rng = random.Random(42)
    rerun = (identifier_break(support_pool, rng, 40)
             + enumeration_break(support_pool, rng, 40)
             + traceability_break(support_pool, rng, 30)
             + document_name_break(support_pool, rng, 15))
    rerun_ids = {r["instance_id"] for r in rerun}
    file_ids = {r["instance_id"] for r in load_jsonl(AUG)}
    assert rerun_ids == file_ids, "seed=42重跑与产物不一致(不可复现)"


def test_docname_pool_nonempty() -> None:
    """文档名池非空且含已知服务名(破坏算子的先验)."""
    assert len(DOC_NAMES) >= 10
    assert "数据统一访问服务" in DOC_NAMES
