"""Deterministic consistency checks for scene-5 judgment QA pairs.

Implements the partner specification's general checks (task enum, field set,
answer enum, evidence completeness/polarity, terminology, timestamp, boundary,
duration wording) plus per-scenario evidence requirements and cross-sample
answer consistency. Pure functions: no I/O, no model calls.

Reference: 场景5-分场景数据一致性校验范围说明.docx §1.3/§2, and
场景5-...落地实施文档.docx §3.3.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable, Mapping

STANDARD_FIELDS = {"task", "answer", "evidence", "timestamp"}
ANSWER_VALUES = {0, 1, 2}
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
DURATION_WORDS = ["长时间", "持续", "静止超过", "反复", "离开后又返回", "动作过程中"]
BARE_EVIDENCE = {"存在违规", "有违规", "违规", "存在违规行为"}

#: task -> positive labels in the detector provenance
POSITIVE_LABELS = {
    "安全帽佩戴": {"person_no_helmet"},
    "人员倾倒": {"laying"},
    "口罩佩戴": {"without_mask", "mask_weared_incorrect"},
    "抽烟检测": {"smoking"},
    "人员睡岗": {"sleeping"},
    "接打电话": {"phone"},
    "通道占用": {"obstacle"},
}

CORE_TERMS = {
    "安全帽佩戴": ["安全帽"], "人员倾倒": ["倾倒"],
    "防静电服穿戴": ["防静电服"], "口罩佩戴": ["口罩"],
    "人员睡岗": ["睡岗"], "抽烟检测": ["抽烟", "卷烟"],
    "接打电话": ["接打电话", "手机"],
    "通道占用": ["通道占用", "消防通道", "疏散通道", "通道净宽"],
    "定员检测": ["定员"],
}


def _finding(qa_id: str, check: str, ok: bool, message: str,
             severity: str = "error") -> dict:
    return {"qa_id": qa_id, "check": check, "status": "pass" if ok else "fail",
            "severity": severity, "message": message}


def _contains_any(text: str, words: Iterable[str]) -> str | None:
    for word in words:
        if word and word in text:
            return word
    return None


def _evidence_text(evidence: Any) -> str:
    if isinstance(evidence, list):
        return " ".join(str(x) for x in evidence)
    return str(evidence or "")


def check_record(rec: Mapping, spec: Mapping) -> list[dict]:
    """Run all per-record checks and return findings (pass and fail)."""
    qa_id = str(rec.get("id", ""))
    task = str(rec.get("task", ""))
    findings: list[dict] = []
    try:
        out = json.loads(rec.get("output", "{}"))
    except Exception:  # noqa: BLE001 - malformed output is itself a finding
        return [_finding(qa_id, "G0-json", False, "输出不是合法 JSON")]

    # G1 task enum + matches record task
    ok = task in spec["tasks"] and out.get("task") == task
    findings.append(_finding(qa_id, "G1-task", ok,
                             f"task={out.get('task')!r}, record={task!r}"))

    # G2 field set exactly four standard fields
    fields = set(out)
    ok = fields == STANDARD_FIELDS
    findings.append(_finding(qa_id, "G2-fields", ok,
                             f"字段集合={sorted(fields)}"))

    # G3 answer enum
    answer = out.get("answer")
    ok = isinstance(answer, int) and answer in ANSWER_VALUES
    findings.append(_finding(qa_id, "G3-answer", ok, f"answer={answer!r}"))

    # G4 evidence completeness
    evidence = out.get("evidence")
    text = _evidence_text(evidence)
    min_len = 4 if task == "定员检测" else 6
    ok = (isinstance(evidence, list) and len(evidence) >= 1
          and all(str(x).strip() for x in evidence)
          and text.strip() not in BARE_EVIDENCE and len(text.strip()) >= min_len)
    findings.append(_finding(qa_id, "G4-evidence", ok,
                             f"evidence={evidence!r}"))

    # G5 timestamp format (empty allowed)
    ts = out.get("timestamp", "")
    ok = ts == "" or bool(TIMESTAMP_RE.match(str(ts)))
    findings.append(_finding(qa_id, "G5-timestamp", ok, f"timestamp={ts!r}"))

    item = spec["tasks"].get(task, {})

    # G6 terminology
    bad = _contains_any(text, item.get("forbidden", []))
    findings.append(_finding(qa_id, "G6-term", bad is None,
                             f"命中禁用术语: {bad}"))

    # G7 duration wording (single-frame only)
    bad = _contains_any(text + " " + str(rec.get("instruction", "")), DURATION_WORDS)
    findings.append(_finding(qa_id, "G7-duration", bad is None,
                             f"命中时序表述: {bad}"))

    # G8 instruction boundary: no other scenario's core term in evidence
    own = set(CORE_TERMS.get(task, []))
    leaked = []
    for other, terms in CORE_TERMS.items():
        if other == task:
            continue
        for term in terms:
            if term in own:
                continue
            if term in text:
                leaked.append(term)
    findings.append(_finding(qa_id, "G8-boundary", not leaked,
                             f"越界术语: {sorted(set(leaked))}", "warn"))

    # G9 answer-evidence polarity / per-scenario evidence requirement
    ok, msg = _evidence_requirement(task, answer if isinstance(answer, int) else -1, text)
    findings.append(_finding(qa_id, "G9-evidence-polarity", ok, msg))

    # G10 conclusion vs detector provenance (结论与图片一致)
    ok, msg = _provenance_consistency(task, answer, rec.get("meta", {}))
    findings.append(_finding(qa_id, "G10-provenance", ok, msg))

    # G11 quantity consistency (数量指标一致): "N处" must match detections
    if task == "通道占用":
        m = re.search(r"(\d+)\s*处", text)
        n_det = len(rec.get("meta", {}).get("detections") or [])
        if m:
            claimed = int(m.group(1))
            findings.append(_finding(
                qa_id, "G11-count", claimed == n_det,
                f"证据称 {claimed} 处，检测记录 {n_det} 处"))

    return findings


def _evidence_requirement(task: str, answer: int, text: str) -> tuple[bool, str]:
    def has(*words: str) -> bool:
        return all(w in text for w in words)

    if answer == 2:
        return True, "answer=2 允许说明无法确认原因"
    if task == "安全帽佩戴":
        if answer == 1:
            return ("头部" in text and (_contains_any(text, ["未见", "未戴", "未与头部"]) is not None),
                    "answer=1 须写明头部未见帽体或帽体未戴于头部")
        negated = _contains_any(text, ["未戴", "未见", "未与头部"]) is not None
        return (not negated and (has("戴于头部") or "覆盖头顶" in text),
                "answer=0 须写明帽体戴于头部且无否定表述")
    if task == "人员倾倒":
        if answer == 1:
            return (has("躯干", "地面"), "answer=1 须描述躯干与地面关系")
        return (_contains_any(text, ["站立", "支撑", "就坐", "蹲", "弯腰"]) is not None,
                "answer=0 须体现自主支撑姿态")
    if task == "防静电服穿戴":
        if answer == 1:
            return (_contains_any(text, ["未身着", "未穿", "未着"]) is not None,
                    "answer=1 须写明未身着防静电上装")
        return ("身着防静电服" in text, "answer=0 须写明身着防静电服")
    if task == "口罩佩戴":
        if answer == 1:
            return (_contains_any(text, ["口鼻外露", "未佩戴", "未遮盖"]) is not None,
                    "answer=1 须写口鼻外露或口罩未着于面部")
        negated = _contains_any(text, ["未佩戴", "未遮盖", "口鼻外露"]) is not None
        return (not negated and _contains_any(text, ["佩戴于面部", "遮盖口鼻"]) is not None,
                "answer=0 须写口罩遮盖口鼻且无否定表述")
    if task == "人员睡岗":
        if answer == 1:
            return (_contains_any(text, ["贴伏", "趴伏", "眼部闭合"]) is not None,
                    "answer=1 须给出趴伏/头面贴伏的具体姿态")
        return (_contains_any(text, ["作业", "检修", "操作", "站立"]) is not None,
                "answer=0 须体现正常作业或自主支撑")
    if task == "抽烟检测":
        if answer == 1:
            return (has("卷烟", "口部"), "answer=1 须写手指夹持卷烟并置于口部附近")
        return (_contains_any(text, ["非烟", "笔", "吸管", "工具"]) is not None,
                "answer=0 须说明手持非烟物品")
    if task == "接打电话":
        if answer == 1:
            return (has("手机") and (_contains_any(text, ["耳侧", "头侧", "通话"]) is not None),
                    "answer=1 须写手机且手抬至头侧/耳侧")
        return (_contains_any(text, ["未持", "桌面", "屏幕", "对讲机", "座机",
                                     "身前", "查看", "拍照", "未贴耳", "未贴于耳",
                                     "未见人员", "未见手部", "未见手持", "未通话"]) is not None,
                "answer=0 须说明未持手机、设备不在通话位或画面无人")
    if task == "通道占用":
        if answer == 1:
            return (_contains_any(text, ["堆放", "杂物", "设备", "占用"]) is not None,
                    "answer=1 须说明堆放物或占用")
        return (_contains_any(text, ["无堆物", "暂存区", "边线"]) is not None,
                "answer=0 须说明通道无堆物")
    if task == "定员检测":
        if answer == 1:
            return (re.search(r"定员\d+人", text) is not None,
                    "answer=1 须按“定员X人”给出人数")
        return ("画面上无人员" in text, "answer=0 须描述画面上无人员")
    return True, "无分场景附加要求"


def _provenance_consistency(task: str, answer: Any, meta: Mapping) -> tuple[bool, str]:
    if "detections" not in meta:
        return True, "无检测溯源（视觉模型直判样本），跳过溯源一致性"
    if meta.get("detector_answer") == 2:
        return True, "检测器无法判定（answer=2），不构成溯源冲突"
    dets = meta.get("detections") or []
    labels = {str(d.get("label")) for d in dets}
    if task == "定员检测":
        n = len(dets)
        if answer == 1 and n == 0:
            return False, "answer=1 但检测记录为空"
        if answer == 0 and n > 0:
            return False, f"answer=0 但检测到 {n} 个目标"
        return True, "计数与检测记录一致"
    if task == "防静电服穿戴":
        return True, "无专用通道，不参与溯源一致性判定"
    positives = POSITIVE_LABELS.get(task)
    if positives is None:
        return True, "无溯源标签"
    hit = bool(labels & positives)
    if answer == 1 and not hit:
        return False, "answer=1 但检测记录无正例标签"
    if answer == 0 and hit:
        return False, "answer=0 但检测记录含正例标签"
    return True, "结论与检测记录一致"


def check_cross_sample(records: list[Mapping]) -> list[dict]:
    """Same image + task must yield one consistent answer."""
    findings: list[dict] = []
    groups: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for rec in records:
        try:
            out = json.loads(rec.get("output", "{}"))
        except Exception:  # noqa: BLE001
            continue
        key = (str(rec.get("image", "")), str(rec.get("task", "")))
        groups.setdefault(key, []).append((str(rec.get("id", "")), out.get("answer")))
    for (image, task), items in groups.items():
        answers = {a for _, a in items if isinstance(a, int)}
        if len(answers) > 1:
            for qa_id, _ in items:
                findings.append(_finding(
                    qa_id, "X1-cross-sample", False,
                    f"同图同任务结论不一致: {sorted(answers)} ({task} @ {image})"))
    return findings


def summarise(findings: list[dict]) -> dict:
    total = len(findings)
    failed = [f for f in findings if f["status"] == "fail"]
    by_check: dict[str, dict] = {}
    for f in findings:
        slot = by_check.setdefault(f["check"], {"total": 0, "failed": 0})
        slot["total"] += 1
        if f["status"] == "fail":
            slot["failed"] += 1
    return {
        "checks": total,
        "failed": len(failed),
        "pass_rate": round(1 - len(failed) / total, 4) if total else 1.0,
        "by_check": dict(sorted(by_check.items())),
    }
