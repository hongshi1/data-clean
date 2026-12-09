"""Export the user-confirmed scene-5 QA to the prototype frontend.

- copies each QA image into frontend/images/kg/ with a v4_ prefix;
- writes data/kg_supervision/qa_dataset_verified_v1.jsonl in the prototype's
  conversations format (user question + gpt JSON answer).

The backend reads it when KG_QA_DATASET points at the generated file.

Usage:
    python tools/kg_export_qa_to_frontend.py
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "deploy/nkuDataProject/frontend"
IMAGES = FRONTEND / "images" / "kg"
OUT = ROOT / "deploy/nkuDataProject/data/kg_supervision/qa_dataset_verified_v1.jsonl"
SRC = ROOT / "scenario5/data/scene5_qa_v4_confirmed/qa_confirmed_v1.jsonl"


def main() -> int:
    records = [json.loads(line) for line in SRC.open(encoding="utf-8") if line.strip()]
    IMAGES.mkdir(parents=True, exist_ok=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)

    # 九场景轮换: 列表不会连续出现同一场景
    order_names = ["安全帽佩戴", "人员倾倒", "防静电服穿戴", "口罩佩戴",
                   "人员睡岗", "抽烟检测", "接打电话", "通道占用", "定员检测"]
    groups = {name: [r for r in records if r.get("task") == name] for name in order_names}
    ordered: list[dict] = []
    for i in range(max((len(v) for v in groups.values()), default=0)):
        for name in order_names:
            if i < len(groups[name]):
                ordered.append(groups[name][i])

    rows = []
    seen: dict[str, str] = {}
    for rec in ordered:
        src = ROOT / rec["image"]
        if not src.exists():
            print(f"[export] missing image: {src}")
            continue
        suffix = src.suffix.lower() or ".jpg"
        name = f"v4_{src.stem}{suffix}"
        if name in seen and seen[name] != str(src):
            name = f"v4_{src.stem}_{len(seen)}{suffix}"
        seen[name] = str(src)
        shutil.copy2(src, IMAGES / name)

        out = json.loads(rec["output"])
        rows.append({
            "conversations": [
                {"from": "user", "value": rec["instruction"]},
                {"from": "gpt", "value": json.dumps(out, ensure_ascii=False)},
            ],
            "image": name,
            "task": out.get("task", rec.get("task", "")),
            "source": "gpt6_confirmed",
        })

    with OUT.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"[export] {len(rows)} QA -> {OUT}")
    print(f"[export] images copied to {IMAGES}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
