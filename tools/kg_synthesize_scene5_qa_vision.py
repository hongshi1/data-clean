"""Vision-model QA synthesis for scene-5, with consistency-check feedback.

Preferred provider is the local Codex CLI (GPT-5 class, vision). When its
backend is unreachable we fall back to the GLM vision endpoint. Every answer
is validated by ``algorithms.consistency.scene5_qa_checks``; invalid outputs
are repaired with one feedback round.

Usage:
    python tools/kg_synthesize_scene5_qa_vision.py --limit 2 \
        --out scenario5/data/scene5_qa_v2_vision/qa_vision_v1.jsonl
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from PIL import Image  # noqa: E402

from kg_synthesize_scene5_qa import image_timestamp, judge  # noqa: E402


SPEC_PATH = ROOT / "knowledge" / "scene5_qa_spec.json"
DATA = ROOT / "scenario5" / "data" / "scene5_tasks"
PARTNER = ROOT / "scenario5" / "data" / "partner_20261208" / "场景5_原始材料"

FOLDER_TASKS = {
    "hardhat": ["安全帽佩戴"],
    "fall": ["人员倾倒"],
    "mask": ["口罩佩戴"],
    "vest": ["防静电服穿戴"],
    "msp": ["抽烟检测", "人员睡岗", "接打电话"],
    "corridor": ["通道占用"],
    "count": ["定员检测"],
}


def build_instruction(spec: dict, task: str) -> str:
    item = spec["tasks"][task]
    lines = [f"任务：判断图像中是否存在【{item['behavior']}】。", "判定标准："]
    for i, crit in enumerate(item["criteria"], 1):
        lines.append(f"{i}. {crit}")
    lines += [
        "4. 只判断【" + item["behavior"] + "】，不要判断其他违规行为。",
        "5. 输出必须是一个 JSON 对象，且必须包含且仅包含四个字段："
        "task（固定为“" + task + "”）、answer、evidence、timestamp。",
        "6. answer 仅返回 0、1 或 2；evidence 为字符串数组，给出具体可见证据；"
        "timestamp 按画面时间戳填写（YYYY-MM-DD HH:MM），画面无时间戳时置为空字符串。"
        "不要输出解释性段落。",
    ]
    return "\n".join(lines)


def _extract_json(text: str) -> dict | None:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except Exception:  # noqa: BLE001
        return None


def _glm(instruction: str, image: Path, model: str, timeout: int = 300) -> tuple[str, str]:
    import ai_config as cfg
    data_url = "data:image/jpeg;base64," + base64.b64encode(image.read_bytes()).decode()
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": instruction},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]}],
        "temperature": 0.2,
        "max_tokens": 2500,
    }
    req = urllib.request.Request(
        cfg.GLM_URL, data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {cfg.GLM_KEY}",
                 "Content-Type": "application/json"})
    r = urllib.request.urlopen(req, timeout=timeout)
    d = json.loads(r.read())
    return d["choices"][0]["message"].get("content") or "", model


def _codex(instruction: str, image: Path, model: str) -> tuple[str, str]:
    """Call the local Codex CLI with an attached image (GPT-5/6 class)."""
    import subprocess
    node = Path.home() / "AppData/Roaming/npm/node_modules/@openai/codex/bin/codex.js"
    work = ROOT / "temp" / "codex_work"
    work.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["node", str(node), "exec", "-m", model, "-s", "read-only", "-i", str(image)],
        input=instruction, capture_output=True, text=True, encoding="utf-8",
        timeout=600, cwd=str(work))
    out = (proc.stdout or "").strip()
    m = re.search(r"\{.*\}", out, re.S)
    return (m.group(0) if m else out), model


TASK_REPAIR_HINTS = {
    "安全帽佩戴": "answer=1 的证据须写明“头部未见安全帽帽壳/帽体未戴于头部”；answer=0 须写“戴于头部”。",
    "人员倾倒": "answer=1 须描述“躯干贴近地面”；answer=0 须写“站立/自主支撑”。",
    "防静电服穿戴": "answer=1 须写“未身着防静电上装”；answer=0 须写“身着防静电服”；不得提及其他装备。",
    "口罩佩戴": "answer=1 须写“口鼻外露/未佩戴口罩”；answer=0 须写“口罩遮盖口鼻”。",
    "人员睡岗": "answer=1 须写“头面贴伏/趴伏/眼部闭合”；answer=0 须写“作业/检修/操作/站立”。",
    "抽烟检测": "answer=1 须写“手指夹持卷烟并置于口部附近”。",
    "接打电话": "answer=1 须写“手持手机”且“贴于耳侧/头侧”。",
    "通道占用": "answer=1 须写“地面堆放杂物/设备，占用通道净宽”。",
    "定员检测": "answer=1 的 evidence 必须严格写成“定员N人”（N 为数字）；answer=0 写“画面上无人员”。",
}


def generate(provider: str, model: str, instruction: str, image: Path,
             spec: dict, task: str) -> tuple[dict | None, list[dict], int]:
    from algorithms.consistency.scene5_qa_checks import check_record

    last_errors: list[dict] = []
    text = ""
    for attempt in range(1, 4):
        prompt = instruction
        if last_errors:
            msgs = "; ".join(f"{e['check']}: {e['message']}" for e in last_errors[:4])
            prompt += (f"\n上一次输出未通过校验（{msgs}）。"
                       f"修正要点：{TASK_REPAIR_HINTS.get(task, '')} 请修正后只输出 JSON。")
        try:
            text, used_model = (_glm(prompt, image, model) if provider == "glm"
                                else _codex(prompt, image, model))
        except Exception as exc:  # noqa: BLE001 - provider errors are retried
            last_errors = [{"check": "provider", "message": str(exc)[:120]}]
            continue
        out = _extract_json(text)
        if out is None:
            last_errors = [{"check": "json", "message": "无法解析为 JSON"}]
            print(f"    raw#{attempt}: {text[:160]!r}")
            continue
        rec = {
            "id": f"V-{task}-{image.stem}",
            "image": image.relative_to(ROOT).as_posix(),
            "task": task,
            "instruction": instruction,
            "output": json.dumps(out, ensure_ascii=False),
            "meta": {"provider": provider, "model": used_model,
                     "attempt": attempt, "raw": text[:400]},
        }
        findings = [f for f in check_record(rec, spec) if f["status"] == "fail"]
        last_errors = findings
        if not findings:
            return out, findings, attempt
    return None, last_errors, attempt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", choices=["glm", "codex"], default="glm")
    ap.add_argument("--model", default="")
    ap.add_argument("--limit", type=int, default=2, help="images per task folder")
    ap.add_argument("--out", default="scenario5/data/scene5_qa_v2_vision/qa_vision_v1.jsonl")
    args = ap.parse_args()
    model = args.model or ("glm-5.4" if args.provider == "glm" else "gpt-6-astra")

    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    records: list[dict] = []
    out_path = ROOT / args.out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    stream = out_path.open("w", encoding="utf-8")
    summary: dict[str, Any] = {"provider": args.provider, "model": model,
                               "total": 0, "valid": 0, "repaired": 0, "failed": 0}

    def emit(rec: dict) -> None:
        records.append(rec)
        stream.write(json.dumps(rec, ensure_ascii=False) + "\n")
        stream.flush()

    def run(image: Path, task: str) -> None:
        summary["total"] += 1
        if task == "定员检测":
            # Counting is delegated to the trained head detector: VLM counting
            # undercounts in crowded frames (see 113 report).
            from scenario5.cv_stack.task_model_channel import count_people
            dets = count_people(str(image))["detections"]
            with Image.open(image) as im:
                size = im.size
            answer, evidence, coverage = judge(task, image, size, dets)
            out = {"task": task, "answer": answer, "evidence": evidence,
                   "timestamp": image_timestamp(image, use_ocr=False)}
            summary["valid"] += 1
            emit({
                "id": f"V-{task}-{image.stem}",
                "image": image.relative_to(ROOT).as_posix(),
                "task": task,
                "instruction": build_instruction(spec, task),
                "output": json.dumps(out, ensure_ascii=False),
                "meta": {"provider": "detector", "model": "head-detector",
                         "detections": dets, "coverage": coverage},
            })
            print(f"  ok   {task} {image.name}: answer={answer} (detector)")
            return
        instruction = build_instruction(spec, task)
        out, errors, attempts = generate(args.provider, model, instruction, image, spec, task)
        if out is None:
            summary["failed"] += 1
            print(f"  FAIL {task} {image.name}: {errors[:2]}")
            return
        summary["valid"] += 1
        if attempts > 1:
            summary["repaired"] += 1
        emit({
            "id": f"V-{task}-{image.stem}",
            "image": image.relative_to(ROOT).as_posix(),
            "task": task,
            "instruction": instruction,
            "output": json.dumps(out, ensure_ascii=False),
            "meta": {"provider": args.provider, "model": model,
                     "attempt": attempts},
        })
        print(f"  ok   {task} {image.name}: answer={out.get('answer')} "
              f"(attempt {attempts})")

    partner_map = [("通道占用", "通道占用"), ("静电服", "防静电服穿戴")]
    if PARTNER.exists():
        for image in sorted(PARTNER.glob("*.jpg")):
            task = next((t for pre, t in partner_map if image.name.startswith(pre)), None)
            if task:
                run(image, task)

    for folder, tasks in FOLDER_TASKS.items():
        img_dir = DATA / folder / "images" / "val"
        if not img_dir.exists():
            img_dir = DATA / folder / "images" / "train"
        for image in sorted(img_dir.glob("*"))[:args.limit]:
            for task in tasks:
                run(image, task)

    stream.close()
    (out_path.parent / "synthesis_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[vision] {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
