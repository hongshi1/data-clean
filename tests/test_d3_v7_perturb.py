"""v7 typed refute augmentation: snapshot + determinism tests.

锁定(tools/d3_v7_perturb.py, M163):
  - 产物规模与算子分布(ID 30 = drop 15 + flip 15, CHAR 15, 共45)
  - issues schema 5字段(quote/span/rule_id/evidence_ref/explanation)
  - 忠实性: quote不在evidence中(真矛盾), span与quote一致
  - 确定性: 固定seed重跑产物instance_id集合一致
"""
from __future__ import annotations

import random
import sys
from collections import Counter
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "tools"))

from d3_v7_perturb import (  # noqa: E402
    id_drop_segment,
    id_flip_boost,
    load_jsonl,
    near_char_swap,
    ev_text,
)

AUG = BASE / "data/gjb_438c/distillation/d3_v7_refute_aug.jsonl"
TEACHER = (BASE / "data/gjb_438c/distillation/d3_teacher_labels_v1.jsonl")

EXPECTED_DIST = {"v7_perturb_ID": 30, "v7_perturb_CHAR": 15}
NEED_FIELDS = {"quote", "span", "rule_id", "evidence_ref", "explanation"}


@pytest.fixture(scope="module")
def aug_rows() -> list[dict]:
    return load_jsonl(AUG)


@pytest.fixture(scope="module")
def support_pool() -> list[dict]:
    return [r for r in load_jsonl(TEACHER)
            if r.get("verdict") == "support"]


def test_dist_snapshot(aug_rows: list[dict]) -> None:
    dist = Counter(r["source"] for r in aug_rows)
    assert dict(dist) == EXPECTED_DIST
    assert len(aug_rows) == 45
    # drop/flip各15(从explanation区分)
    kinds = Counter(
        "drop" if "缺段" in r["issues"][0]["explanation"] else "flip"
        for r in aug_rows if r["source"] == "v7_perturb_ID")
    assert dict(kinds) == {"drop": 15, "flip": 15}


def test_issue_schema(aug_rows: list[dict]) -> None:
    for r in aug_rows:
        assert r["verdict"] == "refute"
        assert len(r["issues"]) == 1
        issue = r["issues"][0]
        assert NEED_FIELDS.issubset(issue), \
            f"{r['instance_id']} 缺字段: {NEED_FIELDS - set(issue)}"


def test_faithfulness(aug_rows: list[dict]) -> None:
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
    rerun = (id_drop_segment(support_pool, rng, 15)
             + id_flip_boost(support_pool, rng, 15)
             + near_char_swap(support_pool, rng, 15))
    rerun_ids = {r["instance_id"] for r in rerun}
    file_ids = {r["instance_id"] for r in load_jsonl(AUG)}
    assert rerun_ids == file_ids, "seed=42重跑与产物不一致(不可复现)"
