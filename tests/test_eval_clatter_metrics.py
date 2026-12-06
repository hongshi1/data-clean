"""E3-C确定性内核单测: 关键名词段抽取/分解覆盖/聚合逻辑/归因可核性.

对应 tools/eval_clatter_metrics.py 的纯函数部分(零模型/零数据文件),
锁定CLATTER三中间指标的确定性语义; 模型侧(v5流水线追踪)不在单测范围.
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from tools.eval_clatter_metrics import (  # noqa: E402
    aggregate_verdict,
    attribution_of,
    completeness_of,
    extract_key_segments,
)


def test_extract_key_segments_identifier_answer() -> None:
    """标识符型answer: ID/名词块/标识符类型分别成段."""
    segs = extract_key_segments(
        "数据库关闭能力的项目唯一标识符为PZXQ-GN-SJKCZ-SJKGB。")
    kinds = dict(segs)
    assert kinds["PZXQ-GN-SJKCZ-SJKGB"] == "identifier"
    assert kinds["数据库关闭能力"] == "cjk"
    assert kinds["项目唯一标识符"] == "cjk"


def test_extract_key_segments_enum_and_quantifier() -> None:
    """枚举型answer: 顿号列举成员各自成段; 全称量词单独成段."""
    segs = extract_key_segments(
        "热点数据缓存包括缓存添加功能、缓存修改功能、缓存查询功能。")
    texts = {s for s, _ in segs}
    assert "热点数据缓存" in texts
    assert "缓存修改功能" in texts
    segs2 = extract_key_segments("本文档3.1至3.17章节的全部需求均规定了合格性方法。")
    kinds2 = dict(segs2)
    assert kinds2["3.1"] == "section"
    assert kinds2["3.17"] == "section"
    assert kinds2["全部"] == "quantifier"
    assert kinds2["均"] == "quantifier"


def test_extract_key_segments_numeral_and_latin() -> None:
    """数量词(中文/阿拉伯)与拉丁词成段; 单字符拉丁词丢弃."""
    segs = extract_key_segments("SQL访问功能包括五项功能, 共14个用例。")
    kinds = dict(segs)
    assert kinds["五"] == "numeral"
    assert kinds["14"] == "numeral"
    assert kinds["SQL"] == "latin"


def test_completeness_identifier_only_claims_low() -> None:
    """只有identifier claim时, answer名词段覆盖=1/3(分解不完整的诊断)."""
    answer = "数据库关闭能力的项目唯一标识符为PZXQ-GN-SJKCZ-SJKGB。"
    claims = [{"claim_text": "PZXQ-GN-SJKCZ-SJKGB", "kind": "identifier",
               "value": "PZXQ-GN-SJKCZ-SJKGB", "subject": "数据库关闭能力"}]
    comp = completeness_of(answer, claims)
    assert comp["n_segments"] == 3
    assert comp["n_covered"] == 1
    assert comp["uncovered"] == ["数据库关闭能力", "项目唯一标识符"]


def test_completeness_enum_member_claims_cover_members() -> None:
    """枚举成员claim逐成员覆盖answer列举语义."""
    answer = "热点数据缓存包括缓存添加功能、缓存修改功能、缓存查询功能。"
    claims = [
        {"claim_text": f"热点数据缓存包括{mem}", "kind": "enum_member",
         "value": mem, "subject": "热点数据缓存"}
        for mem in ("缓存添加功能", "缓存修改功能", "缓存查询功能")]
    comp = completeness_of(answer, claims)
    assert comp["n_covered"] == comp["n_segments"]
    assert comp["ratio"] == 1.0


def test_completeness_numeral_digit_form_equality() -> None:
    """中文数量词段经数字形式对claim value等值命中('五'↔value'5')."""
    claims = [{"claim_text": "SQL访问功能的数量为5", "kind": "quantity",
               "value": "5", "subject": "SQL访问功能"}]
    comp = completeness_of("SQL访问功能共五项。", claims)
    assert "五" not in comp["uncovered"]


def test_aggregate_verdict_rules() -> None:
    """声明聚合函数: 任一refute→refute; 全support→support; 其余NIE."""
    assert aggregate_verdict(["support", "refute"]) == "refute"
    assert aggregate_verdict(["refute", "not_in_evidence"]) == "refute"
    assert aggregate_verdict(["support", "support"]) == "support"
    assert aggregate_verdict(["support", "not_in_evidence"]) \
        == "not_in_evidence"
    assert aggregate_verdict([]) == "not_in_evidence"


def test_attribution_refute_evidence_contains_object() -> None:
    """refute判定: 配对证据含claim矛盾对象(含同义归一)→可核."""
    traced = {"claims": [{
        "claim_text": "热点数据缓存包括缓存修改功能", "kind": "enum_member",
        "relation": "refute", "type_id": "TERM-03",
        "value": "缓存修改功能", "subject": "热点数据缓存",
        "evidence_texts": ["表32 热点数据缓存所有能力能力标识……缓存更新……"],
        "evidence_ids": ["DOC04-VIO-07-ev-000184"],
    }]}
    att = attribution_of(traced, ["DOC04-VIO-07-ev-000184"])
    assert att["n_refute_judgments"] == 1
    assert att["n_verifiable"] == 1  # subject '热点数据缓存'在证据中
    assert att["judgments"][0]["gold_overlap"] == ["DOC04-VIO-07-ev-000184"]


def test_attribution_synonym_normalized_object() -> None:
    """矛盾对象仅以同义归一形式出现('缓存修改'→证据'缓存更新')→仍可核."""
    traced = {"claims": [{
        "claim_text": "缓存修改功能存在", "kind": "enum_member",
        "relation": "refute", "type_id": "TERM-03",
        "value": "缓存修改", "subject": "缓存",
        "evidence_texts": ["表32: 缓存更新 PZXQ-GN-RDSJHC-HCGX"],
        "evidence_ids": ["ev-x"],
    }]}
    att = attribution_of(traced)
    assert att["n_verifiable"] == 1  # SYN_NORMALIZE: 修改→更新


def test_attribution_unrelated_evidence_not_verifiable() -> None:
    """配对证据与claim对象无重合→不可核(归因失败的诊断信号)."""
    traced = {"claims": [{
        "claim_text": "连接池管理包括申请句柄", "kind": "enum_member",
        "relation": "refute", "type_id": "TERM-03",
        "value": "申请句柄", "subject": "连接池管理",
        "evidence_texts": ["3.4 CSCI内部接口需求 见表53"],
        "evidence_ids": ["ev-y"],
    }]}
    att = attribution_of(traced)
    assert att["n_verifiable"] == 0
    assert att["rate"] == 0.0


def test_attribution_count_channel_uses_member_objects() -> None:
    """计数通道refute: 矛盾对象=matched/missing成员清单."""
    traced = {"claims": [{
        "claim_text": "数量claim: 声称5/5, COUNT执行=4", "kind": "quantity",
        "relation": "refute", "type_id": "TERM-03", "value": "5",
        "subject": "",
        "objects": ["数据库操作", "修改数据"],
        "evidence_texts": ["<table><tr><td>数据库操作</td></tr></table>"],
        "evidence_ids": ["ev-tbl"],
    }]}
    att = attribution_of(traced)
    assert att["n_verifiable"] == 1
    assert "数据库操作" in att["judgments"][0]["objects_matched"]


def test_attribution_no_refute_judgments() -> None:
    """无refute判定时rate=None(不计入归因分母)."""
    traced = {"claims": [{
        "claim_text": "x", "kind": "semantic", "relation": "support",
        "type_id": None, "value": "", "subject": "",
        "evidence_texts": [], "evidence_ids": [],
    }]}
    att = attribution_of(traced)
    assert att["n_refute_judgments"] == 0
    assert att["rate"] is None
