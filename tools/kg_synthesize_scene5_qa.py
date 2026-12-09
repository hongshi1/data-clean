"""Synthesise tri-state judgment QA pairs for the nine scene-5 tasks.

Follows the partner specification:
  - one QA per (image, task), standard fields {task, answer, evidence, timestamp}
  - answer 1 = violation present, 0 = absent, 2 = cannot confirm
  - evidence must describe visible form, no temporal wording
  - answers come from the trained task detectors; when coverage is not
    established the answer is 2 (never guessed)

Usage:
    python tools/kg_synthesize_scene5_qa.py --limit 12 --out temp/scene5_qa_synth.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA = ROOT / "scenario5" / "data" / "scene5_tasks"
PARTNER = ROOT / "scenario5" / "data" / "partner_20261208" / "场景5_原始材料"
SPEC_PATH = ROOT / "knowledge" / "scene5_qa_spec.json"

POS_CONF = 0.40

#: dataset folder -> tasks judged on its images
FOLDER_TASKS = {
    "hardhat": ["安全帽佩戴"],
    "fall": ["人员倾倒"],
    "mask": ["口罩佩戴"],
    "vest": ["防静电服穿戴"],
    "msp": ["抽烟检测", "人员睡岗", "接打电话"],
    "corridor": ["通道占用"],
    "count": ["定员检测"],
}

#: task -> model task key
MODEL_KEY = {
    "安全帽佩戴": "helmet", "人员倾倒": "fall", "防静电服穿戴": "vest",
    "口罩佩戴": "mask", "抽烟检测": "smoke", "人员睡岗": "sleep",
    "接打电话": "phone", "通道占用": "corridor", "定员检测": "count",
}

CROSS_TASK_TERMS = {
    "安全帽", "安全帽佩戴", "倾倒", "防静电服", "口罩", "睡岗",
    "抽烟", "卷烟", "接打电话", "通道占用", "定员",
}


def build_instruction(spec: dict, task: str) -> str:
    item = spec["tasks"][task]
    lines = [f"任务：判断图像中是否存在【{item['behavior']}】。", "判定标准："]
    for i, crit in enumerate(item["criteria"], 1):
        lines.append(f"{i}. {crit}")
    lines += [
        "4. 只判断【" + item["behavior"] + "】，不要判断其他违规行为。",
        "5. 必须只输出合法 JSON，answer字段仅返回 0、1 或 2，"
        "evidence字段给出具体证据描述，timestamp字段按画面时间戳信息填写，"
        "画面无时间戳时置为空，不要输出解释性段落。",
    ]
    return "\n".join(lines)


def image_timestamp(path: Path, use_ocr: bool = False) -> str:
    try:
        exif = Image.open(path).getexif()
        raw = exif.get(306)
        if raw:
            return str(raw)[:16].replace(":", "-", 2)
    except Exception:  # noqa: BLE001 - missing/broken EXIF is not fatal
        pass
    if use_ocr:
        try:
            from scenario5.cv_stack.open_vocab_detector import extract_text
            texts = " ".join(item.get("text", "") for item in extract_text(path))
            m = re.search(r"(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})\s+(\d{1,2}):(\d{2})",
                          texts)
            if m:
                y, mo, d, hh, mm = (int(g) for g in m.groups())
                return f"{y:04d}-{mo:02d}-{d:02d} {hh:02d}:{mm:02d}"
        except Exception:  # noqa: BLE001 - OCR is optional
            pass
    return ""


def _position(bbox: list[float], size: tuple[int, int]) -> str:
    w, h = size
    cx, cy = (bbox[0] + bbox[2]) / 2 / max(w, 1), (bbox[1] + bbox[3]) / 2 / max(h, 1)
    horiz = "左侧" if cx < 0.34 else ("右侧" if cx > 0.66 else "中部")
    vert = "上方" if cy < 0.34 else ("下方" if cy > 0.66 else "中部")
    return f"{horiz}{vert}"


def _best(dets: list[dict], labels: set[str]) -> dict | None:
    hits = [d for d in dets if d["label"] in labels and d["conf"] >= POS_CONF]
    return max(hits, key=lambda d: d["conf"]) if hits else None


def judge(task: str, path: Path, size: tuple[int, int],
          dets: list[dict]) -> tuple[int, list[str], str]:
    """Return (answer, evidence, coverage_note)."""
    if task == "安全帽佩戴":
        pos = _best(dets, {"person_no_helmet"})
        neg = _best(dets, {"head_with_helmet", "person_with_helmet"})
        head = _best(dets, {"head", "face", "helmet"})
        if pos:
            return 1, [f"{_position(pos['bbox'], size)}人员头部未见安全帽帽壳，帽体未戴于头部"], "positive"
        if neg:
            return 0, ["人员头部可见，安全帽戴于头部、帽壳覆盖头顶"], "negative"
        if head:
            return 2, ["头部可见但帽体状态不明确，无法确认是否佩戴安全帽"], "ambiguous"
        return 2, ["未识别到清晰人员头部，无法确认安全帽佩戴状态"], "no_head"

    if task == "人员倾倒":
        pos = _best(dets, {"laying"})
        neg = _best(dets, {"standing"})
        if pos:
            return 1, [f"{_position(pos['bbox'], size)}人员躯干贴近地面，四肢呈非支撑性姿态"], "positive"
        if neg:
            return 0, ["人员呈站立或自主支撑姿态，未见倾倒"], "negative"
        return 2, ["未识别到完整人员躯干，无法确认躯干与地面关系"], "no_body"

    if task == "防静电服穿戴":
        # No dedicated ESD detector: never guess, report uncertainty.
        return 2, ["缺少防静电服专用检测能力，无法确认着装是否符合要求"], "no_channel"

    if task == "口罩佩戴":
        pos = _best(dets, {"without_mask", "mask_weared_incorrect"})
        neg = _best(dets, {"with_mask"})
        if pos and pos["label"] == "without_mask":
            return 1, [f"{_position(pos['bbox'], size)}人员口鼻外露，未佩戴口罩"], "positive"
        if pos:
            return 1, [f"{_position(pos['bbox'], size)}人员口罩未遮盖口鼻，未规范佩戴"], "positive"
        if neg:
            return 0, ["人员口罩佩戴于面部、遮盖口鼻"], "negative"
        return 2, ["面部背向、遮挡或未检出清晰人脸，无法确认口罩佩戴"], "no_face"

    if task == "抽烟检测":
        pos = _best(dets, {"smoking"})
        other = _best(dets, {"eating"})
        if pos:
            return 1, [f"{_position(pos['bbox'], size)}人员手指夹持卷烟，置于口部附近"], "positive"
        if other:
            return 2, ["手部与口部接近，疑似进食，细管物与卷烟难辨"], "confusable"
        return 2, ["未识别到手持卷烟及口部附近动作，无法确认抽烟行为"], "no_target"

    if task == "人员睡岗":
        pos = _best(dets, {"sleeping"})
        other = _best(dets, {"eating", "phone", "smoking"})
        if pos:
            return 1, [f"{_position(pos['bbox'], size)}人员头面部贴伏、眼部闭合，呈趴伏休息姿态"], "positive"
        if other:
            return 0, ["人员处于进食或通话等可见作业状态，未见趴伏入睡姿态"], "negative"
        return 2, ["未识别到清晰人员头面姿态，无法确认是否睡岗"], "no_posture"

    if task == "接打电话":
        phones = [d for d in dets
                  if d["label"] == "phone" and d["conf"] >= POS_CONF]
        if phones:
            from scenario5.cv_stack.phone_call_gate import phone_near_head
            near, person_found = phone_near_head(
                path, [d["bbox"] for d in phones])
            if near:
                return 1, [f"{_position(phones[0]['bbox'], size)}人员手持手机贴于耳侧/头侧，呈通话姿态"], "positive"
            if person_found:
                return 0, ["人员手持手机但未贴于耳侧，手机位于身前或桌面，未见通话姿态"], "negative"
            return 0, ["画面中仅见手机设备，未见人员持机贴耳通话"], "negative"
        other = _best(dets, {"eating", "smoking"})
        if other:
            return 2, ["手部持物接近头侧，设备类型难辨，无法确认是否为手机"], "confusable"
        return 2, ["未识别到手持手机及贴耳动作，无法确认接打电话行为"], "no_target"

    if task == "通道占用":
        pos = _best(dets, {"obstacle"})
        if pos:
            return 1, [f"{_position(pos['bbox'], size)}地面堆放杂物或设备，堆积物占用通道净宽"], "positive"
        return 2, ["未检出明显堆放物，但单帧无法确认通道净宽是否被占用"], "incomplete_view"

    if task == "定员检测":
        heads = [d for d in dets if d["conf"] >= POS_CONF]
        n = len(heads)
        if n > 0:
            return 1, [f"定员{n}人"], "counted"
        return 0, ["画面上无人员"], "counted_zero"

    raise KeyError(task)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=12, help="images sampled per task folder")
    ap.add_argument("--out", default="temp/scene5_qa_synth.jsonl")
    ap.add_argument("--ocr-timestamp", action="store_true",
                    help="OCR burned-in timestamps when EXIF is absent (partner images)")
    args = ap.parse_args()

    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    from scenario5.cv_stack.task_model_channel import detect, count_people

    records: list[dict[str, Any]] = []

    def add(image: Path, task: str, dets: list[dict], size: tuple[int, int],
            ocr: bool = False) -> None:
        answer, evidence, coverage = judge(task, image, size, dets)
        output = {"task": task, "answer": answer, "evidence": evidence,
                  "timestamp": image_timestamp(image, use_ocr=ocr)}
        rec = {
            "id": f"S5-{MODEL_KEY[task]}-{image.stem}",
            "image": image.relative_to(ROOT).as_posix(),
            "task": task,
            "instruction": build_instruction(spec, task),
            "input": image.relative_to(ROOT).as_posix(),
            "output": json.dumps(output, ensure_ascii=False),
            "meta": {"coverage": coverage, "detections": dets,
                     "model_task": MODEL_KEY[task]},
        }
        records.append(rec)

    # partner images (real field images for corridor / ESD)
    partner_map = {"通道占用": "通道占用", "静电服": "防静电服穿戴"}
    if PARTNER.exists():
        for image in sorted(PARTNER.glob("*.jpg")):
            task = next((t for pre, t in partner_map.items() if image.name.startswith(pre)), None)
            if task is None:
                continue
            with Image.open(image) as im:
                size = im.size
            key = MODEL_KEY[task]
            dets = detect(str(image), key) if key != "count" else count_people(str(image))["detections"]
            add(image, task, dets, size, ocr=args.ocr_timestamp)

    for folder, tasks in FOLDER_TASKS.items():
        img_dir = DATA / folder / "images" / "val"
        if not img_dir.exists():
            img_dir = DATA / folder / "images" / "train"
        images = sorted(img_dir.glob("*"))[:args.limit]
        for image in images:
            with Image.open(image) as im:
                size = im.size
            for task in tasks:
                key = MODEL_KEY[task]
                if key == "count":
                    dets = count_people(str(image))["detections"]
                else:
                    dets = detect(str(image), key)
                add(image, task, dets, size)

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    answers = {a: sum(1 for r in records if json.loads(r["output"])["answer"] == a)
               for a in (0, 1, 2)}
    print(f"[synth] {len(records)} QA pairs -> {out}")
    print("[synth] answer distribution:", answers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
