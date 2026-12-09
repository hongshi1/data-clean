"""Tests for the scene-5 QA consistency checks (pure, no model calls)."""
from __future__ import annotations

import json

from algorithms.consistency.scene5_qa_checks import (
    check_cross_sample, check_record, summarise)

SPEC = json.loads(
    __import__("pathlib").Path("knowledge/scene5_qa_spec.json").read_text(encoding="utf-8"))


def _rec(task: str, answer: int, evidence: list[str], timestamp: str = "",
         meta: dict | None = None, instruction: str = "") -> dict:
    return {
        "id": f"T-{task}-{answer}",
        "image": "x.jpg",
        "task": task,
        "instruction": instruction or f"任务：判断图像中是否存在【{task}】。",
        "output": json.dumps({"task": task, "answer": answer,
                              "evidence": evidence, "timestamp": timestamp},
                             ensure_ascii=False),
        "meta": meta or {},
    }


def _failed(findings: list[dict]) -> set[str]:
    return {f["check"] for f in findings if f["status"] == "fail"}


def test_valid_records_pass_all_checks() -> None:
    records = [
        _rec("安全帽佩戴", 1, ["人员头部未见安全帽帽壳，帽体未戴于头部"],
             meta={"detections": [{"label": "person_no_helmet", "conf": 0.8}]}),
        _rec("口罩佩戴", 0, ["人员口罩佩戴于面部、遮盖口鼻"],
             meta={"detections": [{"label": "with_mask", "conf": 0.9}]}),
        _rec("定员检测", 1, ["定员5人"],
             meta={"detections": [{"label": "head", "conf": 0.8}]}),
        _rec("通道占用", 1, ["右侧地面堆放杂物、设备，占用通道净宽"],
             meta={"detections": [{"label": "obstacle", "conf": 0.7}]}),
    ]
    for rec in records:
        failed = _failed(check_record(rec, SPEC))
        assert failed == set(), (rec["task"], failed)


def test_task_enum_and_field_set() -> None:
    rec = _rec("安全帽佩戴", 1, ["人员头部未见安全帽帽壳，帽体未戴于头部"])
    out = json.loads(rec["output"])
    out["task"] = "未戴安全帽检测"
    out["result"] = "违规"
    rec["output"] = json.dumps(out, ensure_ascii=False)
    failed = _failed(check_record(rec, SPEC))
    assert "G1-task" in failed and "G2-fields" in failed


def test_answer_enum_and_bare_evidence() -> None:
    rec = _rec("安全帽佩戴", 1, ["存在违规"])
    out = json.loads(rec["output"])
    out["answer"] = 3
    rec["output"] = json.dumps(out, ensure_ascii=False)
    failed = _failed(check_record(rec, SPEC))
    assert "G3-answer" in failed and "G4-evidence" in failed


def test_forbidden_term_and_duration() -> None:
    rec = _rec("防静电服穿戴", 1, ["人员没有穿着工装"])
    failed = _failed(check_record(rec, SPEC))
    assert "G6-term" in failed

    rec2 = _rec("人员睡岗", 1, ["人员长时间持续趴伏在桌面"])
    assert "G7-duration" in _failed(check_record(rec2, SPEC))


def test_polarity_requirement() -> None:
    # answer=0 but evidence says helmet missing -> polarity conflict
    rec = _rec("安全帽佩戴", 0, ["人员头部未见安全帽帽壳，帽体未戴于头部"])
    assert "G9-evidence-polarity" in _failed(check_record(rec, SPEC))
    # answer=1 but evidence describes correct wearing
    rec2 = _rec("口罩佩戴", 1, ["人员口罩佩戴于面部、遮盖口鼻"])
    assert "G9-evidence-polarity" in _failed(check_record(rec2, SPEC))


def test_provenance_consistency() -> None:
    rec = _rec("安全帽佩戴", 1, ["人员头部未见安全帽帽壳，帽体未戴于头部"],
               meta={"detections": []})
    assert "G10-provenance" in _failed(check_record(rec, SPEC))


def test_quantity_consistency() -> None:
    """证据称 3 处，检测记录 1 处 → 数量指标冲突."""
    rec = _rec("通道占用", 1, ["地面共有3处堆放杂物，占用通道净宽"],
               meta={"detections": [{"label": "obstacle", "conf": 0.8}]})
    assert "G11-count" in _failed(check_record(rec, SPEC))


def test_phone_no_person_evidence_passes() -> None:
    """设备图无人时, answer=0 证据“未见人员/未见手持”应通过."""
    rec = _rec("接打电话", 0, ["画面仅有一台电子设备，未见人员或手部，未见手持设备贴耳通话"])
    assert "G9-evidence-polarity" not in _failed(check_record(rec, SPEC))


def test_detector_uncertain_skips_provenance() -> None:
    """检测器判 2 时, 视觉结论不构成溯源冲突."""
    rec = _rec("抽烟检测", 1, ["画面中人员手指夹持卷烟，置于口部附近"],
               meta={"detections": [], "detector_answer": 2})
    assert "G10-provenance" not in _failed(check_record(rec, SPEC))


def test_cross_sample_conflict() -> None:
    a = _rec("安全帽佩戴", 1, ["人员头部未见安全帽帽壳，帽体未戴于头部"])
    b = _rec("安全帽佩戴", 0, ["人员头部可见，安全帽戴于头部、帽壳覆盖头顶"])
    b["image"] = a["image"]
    findings = check_cross_sample([a, b])
    assert any(f["check"] == "X1-cross-sample" and f["status"] == "fail"
               for f in findings)


def test_summarise_counts() -> None:
    findings = [
        {"qa_id": "a", "check": "G1-task", "status": "pass", "severity": "error"},
        {"qa_id": "b", "check": "G1-task", "status": "fail", "severity": "error"},
    ]
    s = summarise(findings)
    assert s["checks"] == 2 and s["failed"] == 1
    assert s["by_check"]["G1-task"] == {"total": 2, "failed": 1}
