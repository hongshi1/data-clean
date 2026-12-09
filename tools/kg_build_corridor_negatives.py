"""Add white-background product shots as hard negatives for corridor occupancy.

The corridor proxy detector over-claims on product images (chair/pot on a
plain white background). We sample product-like images from the obstacle
dataset's valid/test splits (unused in training), verify a white border, and
copy them into the corridor training set with empty labels.
"""
from __future__ import annotations

import csv
import io
import json
import random
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
REPO = "ashirkhurram07/Obstacle-Detection-Dataset-YOLO"
BASE = f"https://hf-mirror.com/datasets/{REPO}/resolve/main/"
UA = {"User-Agent": "Mozilla/5.0"}
TARGET = 80
CORRIDOR = ROOT / "scenario5/data/scene5_tasks/corridor"
OBJ_CLASSES = {"Chair", "Plant Pot", "Bench", "Dustbin", "Bicycle Rack"}
MANIFEST = ROOT / "temp/obstacle_manifest.csv"
FILES = ROOT / "temp/obstacle_files.json"


def get(url: str, attempts: int = 4) -> bytes | None:
    for i in range(attempts):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()
        except Exception:  # noqa: BLE001
            time.sleep(1.0 + i)
    return None


def white_border(img_bytes: bytes) -> bool:
    try:
        import io as _io
        im = Image.open(_io.BytesIO(img_bytes)).convert("RGB")
    except Exception:  # noqa: BLE001
        return False
    w, h = im.size
    if w < 200 or h < 200:
        return False
    arr = np.asarray(im, dtype=np.float32)
    border = np.concatenate([
        arr[:10].reshape(-1, 3), arr[-10:].reshape(-1, 3),
        arr[:, :10].reshape(-1, 3), arr[:, -10:].reshape(-1, 3)])
    return float(border.mean()) > 235 and float(border.std()) < 18


def main() -> int:
    meta = json.loads(FILES.read_text(encoding="utf-8"))
    files = [s["rfilename"] for s in meta["siblings"]]
    path_by_name = {Path(f).name: f for f in files
                    if "/images/" in f and f.endswith(".jpg")}
    rows = list(csv.DictReader(io.StringIO(MANIFEST.read_text(encoding="utf-8"))))
    candidates = [
        r for r in rows
        if r.get("split") in ("valid", "test")
        and any(n.strip() in OBJ_CLASSES
                for n in (r.get("class_names_present") or "").replace("|", ",").split(","))
        and (r.get("num_objects") or "").isdigit()
        and int(r["num_objects"]) <= 3
    ]
    rng = random.Random(42)
    rng.shuffle(candidates)
    print(f"candidates={len(candidates)}")

    neg_dir = CORRIDOR / "images/train"
    lab_dir = CORRIDOR / "labels/train"
    neg_dir.mkdir(parents=True, exist_ok=True)
    lab_dir.mkdir(parents=True, exist_ok=True)

    picked = []
    for start in range(0, len(candidates), 24):
        chunk = candidates[start:start + 24]
        def fetch(row):
            name = row["image_filename"]
            rel = path_by_name.get(name)
            if not rel:
                return None
            data = get(BASE + rel)
            if data is None or not white_border(data):
                return None
            return name, data
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(fetch, chunk))
        for item in results:
            if item is None:
                continue
            name, data = item
            stem = f"neg_{Path(name).stem}"
            (neg_dir / f"{stem}.jpg").write_bytes(data)
            (lab_dir / f"{stem}.txt").write_text("", encoding="utf-8")
            picked.append(name)
            if len(picked) >= TARGET:
                break
        print(f"picked={len(picked)}")
        if len(picked) >= TARGET:
            break

    (ROOT / "temp/corridor_negatives.json").write_text(
        json.dumps({"count": len(picked), "files": picked}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print(f"[neg] added {len(picked)} hard negatives to {neg_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
