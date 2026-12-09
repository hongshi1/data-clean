"""Codex/GPT assisted pre-annotation for scene-5 image QA records.

Outputs are model suggestions, never gold labels. The command groups selected
QA records by image, attaches that image to ``codex exec``, enforces a JSON
schema, validates conservative tri-state semantics, and writes an auditable
runs-protocol artifact without editing the source dataset.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "deploy/nkuDataProject/data/kg_supervision/qa_dataset.jsonl"
IMAGE_DIR = ROOT / "deploy/nkuDataProject/frontend/images/kg"
SCHEMA = ROOT / "temp/scene5_codex_batch_schema.json"
sys.path.insert(0, str(ROOT / "tools"))

from run_utils import open_run  # noqa: E402


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_records() -> list[dict[str, Any]]:
    records = []
    with open(DATASET, encoding="utf-8") as stream:
        for qa_id, line in enumerate(stream):
            row = json.loads(line)
            conv = row.get("conversations") or []
            question = next((str(x.get("value") or "") for x in conv
                             if x.get("from") == "user"), "")
            raw = next((str(x.get("value") or "") for x in conv
                        if x.get("from") == "gpt"), "{}")
            answer = json.loads(raw)
            records.append({"qa_id": qa_id, "image": str(row.get("image") or ""),
                            "question": question, "task": str(answer.get("task") or ""),
                            "answer": answer.get("answer"),
                            "evidence": answer.get("evidence") or []})
    return records


def prompt_for(image: str, records: list[dict[str, Any]]) -> str:
    payload = [{"qa_id": r["qa_id"], "task": r["task"],
                "question": r["question"], "candidate_answer": r["answer"],
                "candidate_evidence": r["evidence"]} for r in records]
    return (
        "你是科研生产现场图片问答数据的预标注助手。只依据附加图片和下列问答记录判断，"
        "不要读取项目文件，不使用外部知识，不推测图外内容。\n\n"
        f"图片文件名：{image}\n待核验记录：\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + "\n\n逐条核验candidate_evidence是否得到图片支持。support表示同一对象的可见状态支持声明；"
        "refute表示同一对象清楚可见且状态与声明相反；NIE表示对象不能唯一定位、遮挡或过小、"
        "画面可能未完整覆盖、需要连续时间或业务规则，或图片不足以确定。"
        "未检测到不等于不存在；局部可见不能推出全称结论；睡岗、通话时长等持续行为在单张图上必须NIE。"
        "不输出人数、概率或模型置信度。结果是预标注，必须保留人工复核优先级。"
        "输出annotations数组，qa_id必须与输入完全一致，不添加其他字段。"
    )


def validate(records: list[dict[str, Any]], output: dict[str, Any]) -> list[dict[str, Any]]:
    annotations = output.get("annotations")
    if not isinstance(annotations, list):
        raise ValueError("annotations must be an array")
    expected = {int(r["qa_id"]) for r in records}
    actual = {int(a.get("qa_id", -1)) for a in annotations}
    if expected != actual or len(annotations) != len(expected):
        raise ValueError(f"qa_id mismatch: expected={expected}, actual={actual}")
    by_id = {int(r["qa_id"]): r for r in records}
    for ann in annotations:
        record = by_id[int(ann["qa_id"])]
        reasons = ann.get("uncertainty_reasons") or []
        text = " ".join([record["task"], record["question"],
                         " ".join(str(x) for x in record["evidence"])])
        force_reason = None
        if any(word in text for word in ("长时间", "持续", "通话时间", "睡岗")):
            force_reason = "temporal_evidence_missing"
        elif (any(word in text for word in ("人员数量", "限定人数", "定员"))
              or re.search(r"\d+\s*人", text)):
            force_reason = "count_not_exhaustive"
        elif ("人员" in text and
              any(word in text for word in ("所有", "全部", "均", "都"))):
            # 全称声明同样需要证明画面覆盖了全部人员, 单图无法证明时拒判.
            force_reason = "count_not_exhaustive"
        if force_reason is not None:
            ann["verdict"] = "NIE"
            ann["evidence_sufficient"] = False
            ann["review_priority"] = "high"
            if force_reason not in reasons:
                reasons.append(force_reason)
            ann["uncertainty_reasons"] = [r for r in reasons if r != "none"]
        if ann["verdict"] == "NIE":
            ann["evidence_sufficient"] = False
            if reasons == ["none"] or not reasons:
                ann["uncertainty_reasons"] = ["other"]
            ann["review_priority"] = "high"
        elif not ann.get("evidence_sufficient") or not ann.get("object_identity_confirmed"):
            ann["verdict"] = "NIE"
            ann["evidence_sufficient"] = False
            ann["review_priority"] = "high"
            ann["uncertainty_reasons"] = reasons or ["ambiguous_reference"]
        ann["preannotation_only"] = True
        ann["human_confirmed"] = False
        ann["policy_override"] = force_reason
    return annotations


def run_codex(model: str, image: Path, prompt: str, out_path: Path) -> dict[str, Any]:
    executable = shutil.which("codex") or shutil.which("codex.cmd")
    if not executable:
        raise RuntimeError("codex CLI not found in PATH")
    cmd = [executable, "exec", "-", "--ephemeral", "--sandbox", "read-only",
           "--model", model, "--output-schema", str(SCHEMA), "--image", str(image),
           "--output-last-message", str(out_path), "--color", "never"]
    proc = subprocess.run(cmd, input=prompt, text=True, encoding="utf-8",
                          cwd=ROOT, capture_output=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout)[-2000:])
    return json.loads(out_path.read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--qa-id", type=int, action="append",
                        help="Select a QA id; repeat for multiple records")
    parser.add_argument("--model", default="gpt-5.6-sol")
    parser.add_argument("--skip-json", action="append", type=Path, default=[],
                        help="Existing result.json files; their QA IDs are skipped")
    parser.add_argument("--resume-dir", action="append", type=Path, default=[],
                        help="Resume completed image calls from partial run dirs with log.jsonl")
    args = parser.parse_args()
    all_records = load_records()
    selected_ids = set(args.qa_id or [])
    excluded: set[int] = set()
    for path in args.skip_json:
        payload = json.loads(path.read_text(encoding="utf-8"))
        excluded.update(int(x["qa_id"]) for x in payload.get("annotations", []))
    resumed_annotations: list[dict[str, Any]] = []
    for run_dir in args.resume_dir:
        log_path = run_dir / "log.jsonl"
        if not log_path.exists():
            continue
        for line in log_path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            image_name = str(event.get("image") or "")
            qa_ids = [int(x) for x in event.get("qa_ids") or []]
            raw_path = run_dir / f"raw_{Path(image_name).stem}.json"
            if not raw_path.exists():
                continue
            raw = json.loads(raw_path.read_text(encoding="utf-8"))
            selected = [r for r in all_records if r["qa_id"] in qa_ids]
            anns = validate(selected, raw)
            image_path = IMAGE_DIR / image_name
            prompt = prompt_for(image_name, selected)
            for ann in anns:
                qa_id = int(ann["qa_id"])
                if qa_id in excluded:
                    continue
                ann.update({"image": image_name, "model": args.model,
                            "image_sha256": sha256(image_path),
                            "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                            "resumed_from": str(run_dir)})
                resumed_annotations.append(ann)
                excluded.add(qa_id)
    records = [r for r in all_records
               if (not selected_ids or r["qa_id"] in selected_ids)
               and r["qa_id"] not in excluded]
    if not records:
        raise SystemExit("No matching QA records")
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        grouped[record["image"]].append(record)
    config = {"model": args.model, "qa_ids": sorted(r["qa_id"] for r in records),
              "images": sorted(grouped), "schema_sha256": sha256(SCHEMA),
              "source_dataset_sha256": sha256(DATASET),
              "preannotation_only": True, "human_confirmation_required": True}
    run = open_run("scene5_codex_preannotation", config,
                   root=ROOT / "scenario5" / "runs")
    results = list(resumed_annotations)
    for image_name, image_records in sorted(grouped.items()):
        image_path = IMAGE_DIR / image_name
        if not image_path.exists():
            raise FileNotFoundError(image_path)
        raw_path = run.path / f"raw_{image_path.stem}.json"
        prompt = prompt_for(image_name, image_records)
        output = run_codex(args.model, image_path, prompt, raw_path)
        annotations = validate(image_records, output)
        for annotation in annotations:
            annotation.update({"image": image_name, "model": args.model,
                               "image_sha256": sha256(image_path),
                               "prompt_sha256": hashlib.sha256(
                                   prompt.encode("utf-8")).hexdigest()})
            results.append(annotation)
        run.log(image=image_name, qa_ids=[r["qa_id"] for r in image_records],
                verdicts={str(a["qa_id"]): a["verdict"] for a in annotations})
    results.sort(key=lambda x: int(x["qa_id"]))
    run.save_result({"notice": "GPT/Codex pre-annotations only; human confirmation required",
                     "annotations": results})
    run.write_text("preannotations.jsonl", "".join(
        json.dumps(r, ensure_ascii=False) + "\n" for r in results))
    print(run.path)
    print(json.dumps({r["qa_id"]: r["verdict"] for r in results}, ensure_ascii=False))


if __name__ == "__main__":
    main()
