"""kg真实视觉Chunk生成: 用场景五CV管线(YOLO人员+安全帽+姿态)跑演示图集.

将 deploy/nkuDataProject/frontend/images/kg/ 的40张图跑真实检测,
输出 deploy/nkuDataProject/data/kg_supervision/visual_chunks_real.json:
  {source: real_cv, models: {...}, chunks: {<图名(无扩展)>: {
    size: [w, h],
    persons: [{bbox:[x1,y1,x2,y2]像素, conf, pose(倒地/趴伏/站立),
               head_down, prone_like}],
    ppes: [{bbox像素, conf, state(worn/missing), ppe_class, matched_person(人员序号)}]
  }}}

运行: python tools/kg_build_real_chunks.py
(确定性输出: 同图同模型→同结果; 重新生成需删除JSON)
"""
from __future__ import annotations

import json
import argparse
import hashlib
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

IMG_DIR = ROOT / "deploy/nkuDataProject/frontend/images/kg"
OUT_PATH = ROOT / "deploy/nkuDataProject/data/kg_supervision/visual_chunks_real.json"
MAX_PERSONS = 8  # 单图人员上限(图谱可读性)

# ppe_class → 前端ptype
_PPE_TYPE = {"Hardhat": "helmet", "NO-Hardhat": "helmet"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _pose_label(pose_proxy: dict) -> str:
    """Pose geometry is a candidate, not a calibrated pose class."""
    if pose_proxy.get("prone_like") is True:
        return "倒地候选"
    if pose_proxy.get("pose_evidence") and pose_proxy.get("prone_like") is False:
        return "非倒地候选"
    return "未知"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUT_PATH,
                        help="Write candidate output without replacing the protected asset")
    parser.add_argument("--limit", type=int, default=0,
                        help="Process only the first N images for a smoke test")
    parser.add_argument("--open-vocab", action="store_true",
                        help="Also run optional Florence-2 candidates and OCR")
    parser.add_argument("--open-vocab-world", action="store_true",
                        help="Add YOLO-World candidate detections for mask/ESD/smoke/phone/corridor")
    parser.add_argument("--person-weights", type=Path, default=None,
                        help="Override person detector weights (e.g. strong/yolo11x.pt)")
    parser.add_argument("--pose-weights", type=Path, default=None,
                        help="Override pose weights (e.g. strong/yolo11x-pose.pt)")
    parser.add_argument("--imgsz", type=int, default=1280,
                        help="Inference input size; 1280 recovers small distant targets")
    parser.add_argument("--max-persons", type=int, default=MAX_PERSONS,
                        help="Per-image person list cap (detection count is always recorded)")
    args = parser.parse_args()
    import cv2

    from scenario5.cv_stack.helmet_pipeline import extract_chunks

    images = sorted(IMG_DIR.glob("*.jpg"))
    if args.limit > 0:
        images = images[:args.limit]
    if not images:
        print(f"[kg_real] 无图片: {IMG_DIR}")
        return

    chunks: dict[str, dict] = {}
    t0 = time.time()
    for i, img_path in enumerate(images, 1):
        img = cv2.imread(str(img_path))
        if img is None:
            print(f"[kg_real] 跳过(读取失败): {img_path.name}")
            continue
        h, w = img.shape[:2]
        result = extract_chunks(img, img_path,
                                enable_open_vocab=args.open_vocab,
                                person_weights=args.person_weights,
                                pose_weights=args.pose_weights,
                                imgsz=args.imgsz)
        entities = result["chunks"]["entities"]

        # 人员: 按置信度降序, 截 max_persons(真实检出数始终记录)
        persons_raw = [e for e in entities if e.get("type") == "person"]
        persons_raw.sort(key=lambda e: -float(e.get("det_conf", 0)))
        person_detection_count = len(persons_raw)
        persons_truncated = person_detection_count > args.max_persons
        persons_raw = persons_raw[:args.max_persons]
        # chunk_id → 序号映射(ppe的matched_person引用)
        idx_of = {e["chunk_id"]: j for j, e in enumerate(persons_raw)}

        persons = []
        for j, e in enumerate(persons_raw):
            pp = e.get("pose_proxy") or {}
            persons.append({
                "bbox": [round(float(v), 1) for v in e["bbox"]],
                "conf": round(float(e.get("det_conf", 0)), 3),
                "pose": _pose_label(pp),
                "head_down": pp.get("head_down"),
                "prone_like": pp.get("prone_like"),
                "pose_geometry_valid": bool(pp.get("pose_evidence", False)),
                # No scene-5 expert calibration currently exists for turning
                # this geometric proxy into an automatic verdict.
                "pose_evidence": False,
                "pose_decision_calibrated": False,
                "pose_iou": e.get("pose_iou"),
                "pose_proxy": pp,
                "keypoints": e.get("pose_keypoints", []),
            })

        ppes = []
        for e in entities:
            if e.get("type") != "ppe":
                continue
            mp = idx_of.get(e.get("matched_person"))
            if mp is None:  # 未匹配到已保留人员的装备框, 跳过
                continue
            state = {"wearing": "worn", "not_wearing": "missing"}.get(
                str(e.get("wearing_state") or ""), "unknown")
            ppes.append({
                "bbox": [round(float(v), 1) for v in e["bbox"]],
                "conf": round(float(e.get("det_conf", 0)), 3),
                "state": state,
                "ppe_class": e.get("ppe_class", ""),
                "matched_person": mp,
                "match_score": e.get("match_score"),
                "match_method": e.get("match_method"),
                "in_head_region": e.get("in_head_region"),
            })
        ppes.sort(key=lambda p: (p["matched_person"], -p["conf"]))

        open_vocab = []
        for e in entities:
            if e.get("type") != "open_vocab":
                continue
            open_vocab.append({
                "bbox": [round(float(v), 1) for v in e.get("bbox", [])],
                "label": str(e.get("label") or ""),
                "source": str(e.get("source") or "open_vocab"),
                "status": "candidate",
            })
        if args.open_vocab_world:
            from scenario5.cv_stack.open_vocab_channel import detect_candidates
            for c in detect_candidates(img, imgsz=args.imgsz):
                open_vocab.append({**c, "source": "yolo-world",
                                   "status": "candidate"})

        key = img_path.stem
        chunks[key] = {"size": [w, h], "persons": persons,
                       "person_detection_count": person_detection_count,
                       "persons_truncated": persons_truncated,
                       # Model output alone cannot establish exhaustive scene coverage.
                       # Only a separate expert annotation may set this field to True.
                       "person_count_complete": None,
                       "ppes": ppes, "open_vocab": open_vocab}
        n_p = len(persons)
        n_e = len(ppes)
        print(f"[kg_real] {i}/{len(images)} {key}: {n_p}人 {n_e}装备 "
              f"({w}x{h}, conf_top={persons[0]['conf'] if persons else '—'})")

    from scenario5.cv_stack.helmet_pipeline import DET_WEIGHTS, POSE_WEIGHTS
    person_w = args.person_weights or DET_WEIGHTS
    pose_w = args.pose_weights or POSE_WEIGHTS
    out = {
        "schema_version": "2.1",
        "source": "real_cv",
        "models": {
            "person": person_w.name,
            "ppe": "best.pt",
            "pose": pose_w.name,
            "open_vocab": "florence-2-base-ft(optional,candidate-only)",
        },
        "model_sha256": {
            "person": _sha256(person_w),
            "ppe": _sha256(ROOT / "scenario5/models/best.pt"),
            "pose": _sha256(pose_w),
        },
        "inference": {"imgsz": args.imgsz, "max_persons": args.max_persons},
        "thresholds": {
            "person_conf": 0.25, "ppe_conf": 0.30, "pose_conf": 0.15,
            "pose_person_iou": 0.30, "ppe_head_overlap": 0.30,
        },
        "semantics": {
            "pose": "static geometric proxy; unknown when keypoints insufficient",
            "open_vocab": "candidate-only; not a final consistency verdict",
            "missing_detection": "does not imply object absence",
        },
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "max_persons": args.max_persons,
        "n_images": len(chunks),
        "chunks": chunks,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    total_p = sum(len(c["persons"]) for c in chunks.values())
    total_e = sum(len(c["ppes"]) for c in chunks.values())
    print(f"\n[kg_real] 完成: {len(chunks)}图 {total_p}人员框 {total_e}装备框 "
          f"({time.time() - t0:.1f}s) → {args.output}")


if __name__ == "__main__":
    main()
