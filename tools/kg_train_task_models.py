"""Train one small YOLO26 detector per scene-5 task.

Datasets live in scenario5/data/scene5_tasks/<task> (built by
kg_prepare_task_datasets.py). Weights and run artifacts are written to
scenario5/models/task/<task>/, and a compact metrics.json is kept for the
report so every number can be traced to a real run.
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "scenario5" / "data" / "scene5_tasks"
OUT = ROOT / "scenario5" / "models" / "task"

# task -> (dataset dir, imgsz, epochs)
TASKS = {
    "hardhat": ("hardhat", 640, 100),
    "mask": ("mask", 640, 100),
    "fall": ("fall", 640, 120),
    "msp": ("msp", 640, 100),
    "count": ("count", 960, 100),
    "vest": ("vest", 640, 100),
    "corridor": ("corridor", 640, 100),
    "smoke": ("smoke", 960, 100),
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", nargs="+", default=list(TASKS))
    ap.add_argument("--weights", default="yolo26s.pt")
    ap.add_argument("--device", default="0")
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--reval", action="store_true",
                    help="Skip training and re-evaluate each task's best.pt")
    args = ap.parse_args()

    from ultralytics import YOLO

    OUT.mkdir(parents=True, exist_ok=True)
    summary = []
    for task in args.tasks:
        folder, imgsz, epochs = TASKS[task]
        data_yaml = DATA / folder / "data.yaml"
        if not data_yaml.exists():
            print(f"[train] skip {task}: missing {data_yaml}")
            continue
        names = yaml.safe_load(data_yaml.read_text(encoding="utf-8"))["names"]
        best = OUT / task / "weights" / "best.pt"
        if not args.reval:
            print(f"[train] {task}: {args.weights} imgsz={imgsz} epochs={epochs} classes={names}")
            model = YOLO(args.weights)
            model.train(
                data=str(data_yaml), imgsz=imgsz, epochs=epochs, batch=args.batch,
                device=args.device, workers=4, seed=0, deterministic=True,
                patience=25, cos_lr=True, close_mosaic=10,
                project=str(OUT), name=task, exist_ok=True, plots=True, verbose=True,
            )
        if not best.exists():
            print(f"[train] skip {task}: no best.pt")
            continue
        best_model = YOLO(str(best))
        metrics = best_model.val(data=str(data_yaml), imgsz=imgsz, device=args.device,
                                 project=str(OUT), name=f"{task}_val", exist_ok=True,
                                 plots=True, verbose=False)
        per_class = {}
        try:
            names_map = getattr(metrics, "names", {}) or {}
            aps50 = metrics.box.ap50
            aps = metrics.box.ap
            for i, name in names_map.items():
                if i < len(aps50) and i < len(aps):
                    per_class[str(name)] = {
                        "ap50": round(float(aps50[i]), 4),
                        "ap50_95": round(float(aps[i]), 4),
                    }
        except Exception as exc:  # noqa: BLE001 - keep run even if per-class dump fails
            print(f"[train] per-class metrics unavailable for {task}: {exc}")
        row = {
            "task": task,
            "weights": args.weights,
            "imgsz": imgsz,
            "epochs": epochs,
            "images": len(list((DATA / folder / "images" / "train").glob("*")))
            + len(list((DATA / folder / "images" / "val").glob("*"))),
            "mAP50": round(float(metrics.box.map50), 4),
            "mAP50_95": round(float(metrics.box.map), 4),
            "precision": round(float(metrics.box.mp), 4),
            "recall": round(float(metrics.box.mr), 4),
            "per_class": per_class,
            "best_pt": str(best.relative_to(ROOT)).replace("\\", "/"),
        }
        (OUT / task / "metrics.json").write_text(
            json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
        summary.append(row)
        print(f"[train] {task} done mAP50={row['mAP50']} mAP50-95={row['mAP50_95']}")

    (OUT / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    # Also copy the combined summary next to the datasets for reporting.
    shutil.copy2(OUT / "summary.json", ROOT / "scenario5" / "data" / "scene5_tasks" / "training_summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
