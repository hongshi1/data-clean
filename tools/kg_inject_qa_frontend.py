"""Inject the verified 112 QA into the prototype's KG_DEMO.qa_pairs array.

Keeps the array order identical to qa_dataset_verified_v1.jsonl so that the
frontend index (idx) still equals the backend qa_id. Adds an `at` field with
the human-readable answer for the list column; `a` stays JSON for the checks.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "deploy/nkuDataProject/frontend/js/consist/kg_supervision.js"
QA = ROOT / "deploy/nkuDataProject/data/kg_supervision/qa_dataset_verified_v1.jsonl"
SPEC = ROOT / "knowledge/scene5_qa_spec.json"

SCENE_NUM = {
    "安全帽佩戴": "s1", "人员倾倒": "s2", "防静电服穿戴": "s3",
    "口罩佩戴": "s4", "人员睡岗": "s5", "抽烟检测": "s6",
    "接打电话": "s7", "通道占用": "s8", "定员检测": "s9",
}
ANSWER_TEXT = {0: "不存在", 1: "存在", 2: "无法确认"}

QUESTION_TPL = {
    "安全帽佩戴": [
        "图中人员是否都规范佩戴了安全帽？",
        "画面里有没有人头部未戴安全帽？",
        "请检查该帧中人员的安全帽佩戴是否合规。",
        "是否存在头部可见但未见安全帽帽壳的人员？",
        "这张图里能看到未佩戴安全帽的违规情况吗？",
    ],
    "人员倾倒": [
        "画面中是否有人倒地？",
        "是否存在人员倾倒、躯干贴近地面的情形？",
        "请判断图中人员是否出现非支撑性倒地姿态。",
        "有没有人员躺在地上、四肢未支撑的情况？",
        "该帧是否存在人员倾倒事件？",
    ],
    "防静电服穿戴": [
        "人员是否穿着防静电服？",
        "画面里有没有人未穿防静电上装？",
        "请检查着装是否符合防静电要求。",
        "是否存在便装或外套外穿进入静电敏感区的情况？",
        "该帧人员的防静电服穿戴是否合规？",
    ],
    "口罩佩戴": [
        "画面中人员是否佩戴口罩？",
        "有没有人口鼻外露、未戴口罩？",
        "请检查口罩是否遮盖口鼻。",
        "是否存在未规范佩戴口罩的人员？",
        "该帧口罩佩戴是否合规？",
    ],
    "人员睡岗": [
        "画面中是否有人趴伏睡岗？",
        "是否存在头面贴伏桌面的休息姿态？",
        "请判断人员是否在岗位上入睡。",
        "有没有人闭眼趴伏、未处于作业状态？",
        "该帧是否存在睡岗行为？",
    ],
    "抽烟检测": [
        "画面中是否有人抽烟？",
        "是否存在手指夹持卷烟置于口部的情形？",
        "请检查有无人员正在吸烟。",
        "有没有人手持卷烟靠近口部？",
        "该帧是否存在违规抽烟？",
    ],
    "接打电话": [
        "画面中是否有人接打电话？",
        "是否存在手持手机贴耳通话的人员？",
        "请判断有无人员作业期间通话。",
        "有没有人把手机举到耳边？",
        "该帧是否存在接打电话行为？",
    ],
    "通道占用": [
        "通道是否被杂物占用？",
        "画面里通道地面有没有堆放物？",
        "请检查疏散通道是否被堵塞。",
        "是否存在堆物侵入通道净宽？",
        "该帧通道是否保持畅通？",
    ],
    "定员检测": [
        "画面中统计到多少人？",
        "请给出该区域的可辨识人数。",
        "该帧定员人数是多少？",
        "请清点画面中的人员数量。",
        "能否确认画面中的人员总数？",
    ],
}



def js(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def main() -> int:
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in QA.open(encoding="utf-8") if line.strip()]

    entries = []
    counters: dict[str, int] = {}
    for row in rows:
        task = row.get("task", "")
        out = json.loads(row["conversations"][1]["value"])
        behavior = spec["tasks"].get(task, {}).get("behavior", task)
        evidence = "；".join(out.get("evidence") or [])
        at = f"{ANSWER_TEXT.get(out.get('answer'), '')}：{evidence}"
        ev = Path(row["image"]).stem
        templates = QUESTION_TPL.get(task) or [f"判断图像中是否存在【{behavior}】？"]
        idx = counters.get(task, 0)
        counters[task] = idx + 1
        question = templates[idx % len(templates)]
        entries.append(
            "    {q:" + js(question)
            + ",a:" + js(json.dumps(out, ensure_ascii=False))
            + ",at:" + js(at)
            + ",ev:" + js(ev)
            + ",im:" + js(row["image"])
            + ",doc:" + js(task)
            + ",num:" + js(SCENE_NUM.get(task, "s1"))
            + ",typ:" + js("T7_consistency") + "},")

    text = JS.read_text(encoding="utf-8")
    pattern = re.compile(r"(const KG_DEMO = \{\s*\n  qa_pairs: \[\n)(.*?)(\n  \]\n\};)",
                         re.S)
    m = pattern.search(text)
    if not m:
        raise SystemExit("qa_pairs block not found")
    new = m.group(1) + "\n".join(entries) + m.group(3)
    JS.write_text(text[:m.start()] + new + text[m.end():], encoding="utf-8")
    print(f"[inject] {len(entries)} QA entries -> {JS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
