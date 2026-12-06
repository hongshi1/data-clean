"""E3-B结构通道测试: 五项文档级检查 + QA路由(确定性内核, 合成文档快照)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from algorithms.consistency.structure_channel import (  # noqa: E402
    ElementRow, _edit1, build_doc_index, check_declaration_implementation,
    check_e1_alarm_topic, check_form_value_domain,
    check_qualification_coverage, check_usecase_parent, judge_structure,
    run_structure_checks, verify_structure_claim)

DEV_DB = BASE / "deploy/nkuDataProject/backend/srs_dev.db"


def _el(seq: int, section: str, kind: str, text: str,
        title: str = "", attrs: dict | None = None) -> ElementRow:
    return ElementRow(seq, section, kind, title, text, attrs or {})


def _cap_table(seq: int, section: str, rows: list[list[str]]) -> ElementRow:
    headers = ["序号", "Use case名称", "项目唯一标识符", "需求描述",
               "需求重用", "方式名称", "运行状态", "对应的任务书功能/性能"]
    return _el(seq, section, "table", "\n".join(",".join(r) for r in rows),
               attrs={"headers": headers, "rows": [headers] + rows})


def _uc_table(seq: int, section: str, name: str, parent: str,
              flow: str, alarm: str) -> ElementRow:
    text = (f"Use Case 名称：{name},Actors：应用软件\n"
            f"概述：本用例是{parent}的扩展用例，描述{name}的过程；\n"
            f"前置条件：无。\n主事件流\n1.{flow}\n"
            f"异常流E1：系统提示{alarm}，用例结束。\n后置条件：无。")
    return _el(seq, section, "table", text)


def _qual_table(seq: int, section: str, rows: list[list[str]],
                caption_seq: int, caption: str,
                elements: list) -> None:
    headers = ["需求名称/标识", "本文档的章节号", "合格性方法", "合格性级别"]
    elements.append(_el(seq, section, "table",
                        "\n".join(",".join(r) for r in rows),
                        attrs={"headers": headers, "rows": [headers] + rows}))
    elements.append(_el(caption_seq, section, "paragraph", caption))


@pytest.fixture()
def doc() -> tuple:
    """合成SRS: 每项检查各埋一处真实结构违例(与VIO-08/09/13/14/16/17同构).

    title遵循elements表约定: 不含markdown前缀与章节号(编号在section字段).
    """
    elements = [
        _el(1, "1.2", "heading", "# 1.2 系统概述", "系统概述"),
        _el(2, "1.2", "paragraph",
            "统一访问功能包括数据查询和访问审计以及日志记录功能。"
            "其中数据查询提供桌面版、平板版、手持版三种版本。"),
        _el(3, "3", "heading", "# 3 需求", "需求"),
        _el(4, "3.2", "heading", "## 3.2 CSCI能力需求", "CSCI能力需求"),
        _el(5, "3.2.1", "heading", "### 3.2.1 数据查询（PZXQ-GN-CX）",
            "数据查询（PZXQ-GN-CX）"),
        _cap_table(6, "3.2.1", [
            ["1", "数据查询", "PZXQ-GN-CX", "提供数据查询功能",
             "沿用", "桌面、平版、手持", "运行阶段", "4.1.1"]]),
        _el(7, "3.2.1.1", "heading", "### 3.2.1.1 数据查询-结果输出",
            "数据查询-结果输出"),
        _uc_table(8, "3.2.1.1", "数据查询", "数据查询",
                  "执行查询请求并解析查询语句返回结果", "初始化"),
        _uc_table(9, "3.2.1.2", "申请句柄", "热点数据缓存",
                  "从连接池获取空闲句柄并返回", "初始化"),
        _el(10, "3.3", "heading", "## 3.3 CSCI外部接口需求",
             "CSCI外部接口需求"),
        _el(11, "3.3", "paragraph", "本系统提供外部接口。"),
        _el(12, "4", "heading", "# 4 合格性规定", "合格性规定"),
    ]
    _qual_table(13, "4", [["数据查询", "3.2.1", "A、B、D", "a、b"]],
                14, "表1 合格性规定", elements)
    index = build_doc_index(elements, "XX数据查询服务软件需求规格说明-终稿")
    return index, run_structure_checks(index)


# ══════════ 单元: 编辑距离 ══════════

def test_edit1_substitution_and_indel() -> None:
    assert _edit1("平版", "平板")  # 错别字(单字符替换)
    assert _edit1("平板", "平版")
    assert _edit1("abc", "ab")  # 单字符删除
    assert not _edit1("平版", "桌面")
    assert not _edit1("访问", "访问")  # 相同不算
    assert not _edit1("abcd", "ab")  # 距离2


# ══════════ 五项检查(合成文档) ══════════

def test_declaration_implementation_missing_capability(doc) -> None:
    index, _ = doc
    findings = check_declaration_implementation(index)
    claims = [f.subject for f in findings]
    assert claims == ["访问审计以及日志记录"]  # 数据查询已链接, 系统名豁免不适用


def test_qualification_coverage_gap(doc) -> None:
    index, _ = doc
    findings = check_qualification_coverage(index)
    assert len(findings) == 1
    d = findings[0].detail
    assert d["covered_sections"] == ["3.2.1"]
    assert d["uncovered_sections"] == ["3.3"]  # 3.2经其3.2.1子节视为已覆盖
    assert d["qualification_table"] == "表1"


def test_e1_alarm_topic_mismatch(doc) -> None:
    index, _ = doc
    findings = check_e1_alarm_topic(index)
    # 数据查询/申请句柄的E1「初始化」均与主题无重合
    assert {f.detail["use_case"] for f in findings} == {"数据查询", "申请句柄"}


def test_usecase_parent_mismatch(doc) -> None:
    index, _ = doc
    findings = check_usecase_parent(index)
    assert len(findings) == 1
    assert findings[0].detail["use_case"] == "申请句柄"
    assert findings[0].detail["claimed_parent"] == "热点数据缓存"
    assert "数据查询" in findings[0].detail["actual_sections"]


def test_form_value_domain_typo(doc) -> None:
    index, _ = doc
    findings = check_form_value_domain(index)
    assert len(findings) == 1
    d = findings[0].detail
    assert d["value"] == "平版" and d["occurrences"][0]["expected"] == "平板"
    assert d["domain"] == ["平板", "手持", "桌面"]


def test_run_structure_checks_aggregates(doc) -> None:
    _, findings = doc
    by_check = {f.check_id for f in findings}
    assert by_check == {"GJB-04", "GJB-01", "GJB-06", "LOGIC-02", "LOGIC-05"}


# ══════════ QA路由与判定 ══════════

def test_route_existence_refute(doc) -> None:
    index, findings = doc
    res = verify_structure_claim(
        "XX服务是否提供访问审计及日志记录功能？",
        "XX服务提供访问审计以及日志记录功能。", findings, index)
    assert res is not None and res.route == "existence"
    judged = judge_structure(res)
    assert judged["relation"] == "refute"
    assert judged["type_id"] == "GJB-04"
    assert "声明-实现链接缺失" in judged["explanation"]
    assert judged["structure_detail"]["finding"]["detail"]["claim"] \
        == "访问审计以及日志记录"


def test_route_existence_support(doc) -> None:
    index, findings = doc
    res = verify_structure_claim("XX服务是否提供数据查询功能？",
                                 "提供数据查询功能。", findings, index)
    assert res is not None
    judged = judge_structure(res)
    assert judged["relation"] == "support" and judged["type_id"] is None


def test_route_claim_mention(doc) -> None:
    index, findings = doc
    res = verify_structure_claim(
        "XX服务按功能需求包含哪些功能（3.2节CSCI能力需求）？",
        "XX服务的CSCI能力需求包括数据查询和访问审计以及日志记录功能。",
        findings, index)
    assert res is not None and res.route == "claim_mention"
    assert judge_structure(res)["relation"] == "refute"


def test_route_coverage(doc) -> None:
    index, findings = doc
    res = verify_structure_claim("本文档所有章节的需求是否都规定了合格性方法？",
                                 "全部需求均规定了合格性方法。", findings, index)
    assert res is not None and res.route == "coverage"
    judged = judge_structure(res)
    assert judged["relation"] == "refute" and judged["type_id"] == "GJB-01"


def test_route_e1_alarm(doc) -> None:
    index, findings = doc
    res = verify_structure_claim("数据查询用例发生异常时系统提示什么？",
                                 "系统提示初始化。", findings, index)
    assert res is not None and res.route == "e1_alarm"
    judged = judge_structure(res)
    assert judged["relation"] == "refute" and judged["type_id"] == "GJB-06"


def test_route_parent(doc) -> None:
    index, findings = doc
    res = verify_structure_claim("申请句柄用例属于哪个功能的扩展用例？",
                                 "申请句柄是热点数据缓存的扩展用例。",
                                 findings, index)
    assert res is not None and res.route == "parent"
    judged = judge_structure(res)
    assert judged["relation"] == "refute" and judged["type_id"] == "LOGIC-02"


def test_route_form(doc) -> None:
    index, findings = doc
    res = verify_structure_claim("数据查询功能以哪些方式名称（终端形态）提供？",
                                 "支持方式包括桌面、平板、手持。",
                                 findings, index)
    assert res is not None and res.route == "form"
    judged = judge_structure(res)
    assert judged["relation"] == "refute" and judged["type_id"] == "LOGIC-05"


def test_route_unmatched_returns_none(doc) -> None:
    index, findings = doc
    res = verify_structure_claim("数据查询的项目唯一标识符是什么？",
                                 "数据查询的标识为PZXQ-GN-CX。", findings, index)
    assert res is None  # 标识类claim不归结构通道(走NLI)


def test_route_e1_alarm_consistent_support() -> None:
    """主题一致的E1(报警词命中用例主题)不产生违例."""
    elements = [
        _el(1, "3.2.1.1", "heading", "### 3.2.1.1 数据查询（PZXQ-GN-CX）",
            "数据查询（PZXQ-GN-CX）"),
        _uc_table(2, "3.2.1.1", "数据查询", "数据查询",
                  "执行查询请求并解析查询语句返回结果", "查询失败"),
        _cap_table(3, "3.2.1", [
            ["1", "数据查询", "PZXQ-GN-CX", "提供数据查询功能",
             "沿用", "桌面、平板、手持", "运行阶段", "4.1.1"]]),
    ]
    index = build_doc_index(elements, "XX数据查询服务")
    findings = run_structure_checks(index)
    assert check_e1_alarm_topic(index) == []
    res = verify_structure_claim("数据查询用例发生异常时系统提示什么？",
                                 "系统提示查询失败。", findings, index)
    assert res is not None
    assert judge_structure(res)["relation"] == "support"


# ══════════ 集成: 开发库文档04(真实违例快照) ══════════

@pytest.mark.skipif(not DEV_DB.exists(), reason="开发库srs_dev.db不存在(子模块)")
def test_doc04_real_findings() -> None:
    from algorithms.consistency.structure_channel import load_doc_elements
    doc_name, elements = load_doc_elements(str(DEV_DB), "04")
    index = build_doc_index(elements, doc_name)
    findings = run_structure_checks(index)
    subjects = {f.check_id: f.subject for f in findings
                if f.check_id in ("GJB-04", "GJB-01", "LOGIC-05")}
    assert subjects["GJB-04"] == "访问审计以及日志记录"
    assert "17/18" in subjects["GJB-01"]
    assert subjects["LOGIC-05"] == "方式名称「平版」"
    e1 = {f.detail["use_case"] for f in findings if f.check_id == "GJB-06"}
    assert "缓存更新" in e1  # VIO-13目标
    parent = {f.detail["use_case"] for f in findings
              if f.check_id == "LOGIC-02"}
    assert parent == {"申请句柄", "释放句柄"}  # VIO-14
    # 三条目标问题的路由(VIO-16/17/13)
    res = verify_structure_claim(
        "数据统一访问服务是否提供访问审计及日志记录功能？",
        "数据统一访问服务提供访问审计以及日志记录功能。", findings, index)
    assert res is not None and judge_structure(res)["type_id"] == "GJB-04"
    res = verify_structure_claim(
        "本文档所有章节的需求是否都规定了合格性方法？",
        "本文档3.1至3.17章节的全部需求均规定了合格性方法。", findings, index)
    assert res is not None and judge_structure(res)["type_id"] == "GJB-01"
    res = verify_structure_claim("缓存更新用例发生异常时系统提示什么？",
                                 "缓存更新发生异常时，系统提示初始化。",
                                 findings, index)
    assert res is not None and judge_structure(res)["type_id"] == "GJB-06"
