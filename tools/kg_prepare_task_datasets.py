"""Build compact YOLO datasets for the nine scene-5 tasks.

Each task keeps a small, reproducible sample (the partner plan asks for about
90 images per scenario). We read directly from the downloaded archives and
never extract an entire package, so peak disk usage stays low. After training
the archives can be deleted; only the sampled datasets and the weights remain.

Usage:
    python tools/kg_prepare_task_datasets.py --task all
    python tools/kg_prepare_task_datasets.py --task mask fall msp
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import time
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DL = ROOT / "temp" / "scene5_dl"
OUT = ROOT / "scenario5" / "data" / "scene5_tasks"
SEED = 42
UA = {"User-Agent": "Mozilla/5.0"}


def _split(items: list, ratio: float = 0.8) -> tuple[list, list]:
    rng = random.Random(SEED)
    items = sorted(items)
    rng.shuffle(items)
    n_val = max(1, round(len(items) * (1 - ratio)))
    return items[:-n_val], items[-n_val:]


def _write_yaml(task_dir: Path, names: list[str]) -> None:
    lines = [
        f"path: {task_dir.as_posix()}",
        "train: images/train",
        "val: images/val",
        f"nc: {len(names)}",
        "names:",
    ]
    lines += [f"  {i}: {n}" for i, n in enumerate(names)]
    (task_dir / "data.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _voc_to_yolo(xml_bytes: bytes, class_map: dict[str, int]) -> list[str]:
    root = ElementTree.fromstring(xml_bytes)
    size = root.find("size")
    if size is None:
        return []
    w = float(size.findtext("width") or 0)
    h = float(size.findtext("height") or 0)
    if w <= 0 or h <= 0:
        return []
    rows = []
    for obj in root.iter("object"):
        name = (obj.findtext("name") or "").strip()
        if name not in class_map:
            continue
        box = obj.find("bndbox")
        if box is None:
            continue
        x1, y1 = float(box.findtext("xmin")), float(box.findtext("ymin"))
        x2, y2 = float(box.findtext("xmax")), float(box.findtext("ymax"))
        cx, cy = (x1 + x2) / 2 / w, (y1 + y2) / 2 / h
        bw, bh = (x2 - x1) / w, (y2 - y1) / h
        rows.append(f"{class_map[name]} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}")
    return rows


def _save(task: str, samples: list[tuple[str, bytes, list[str]]], names: list[str]) -> dict:
    """samples: (stem, image_bytes, label_rows)."""
    task_dir = OUT / task
    if task_dir.exists():
        shutil.rmtree(task_dir)
    for sub in ("images/train", "images/val", "labels/train", "labels/val"):
        (task_dir / sub).mkdir(parents=True, exist_ok=True)

    stems = [s[0] for s in samples]
    train, val = _split(stems)
    by_stem = {s[0]: s for s in samples}
    cls_counter: Counter[int] = Counter()
    for split, chosen in (("train", train), ("val", val)):
        for stem in chosen:
            _, img, rows = by_stem[stem]
            ext = ".jpg"
            (task_dir / "images" / split / f"{stem}{ext}").write_bytes(img)
            (task_dir / "labels" / split / f"{stem}.txt").write_text(
                "\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
            for r in rows:
                cls_counter[int(r.split()[0])] += 1
    _write_yaml(task_dir, names)
    info = {
        "task": task,
        "images": len(samples),
        "train": len(train),
        "val": len(val),
        "classes": names,
        "instances": {names[k] if k < len(names) else str(k): v
                      for k, v in sorted(cls_counter.items())},
    }
    print(f"[prep] {task}: {info['images']} images (train {len(train)} / val {len(val)}) "
          f"instances={info['instances']}")
    return info


# ---------------------------------------------------------------- hardhat ----
def prep_hardhat() -> dict:
    raw = OUT / "_raw" / "hardhat"
    pairs = sorted(p.stem for p in raw.glob("*.xml") if (raw / f"{p.stem}.png").exists())
    names = ["helmet", "head", "head_with_helmet", "person_with_helmet",
             "person_no_helmet", "face"]
    cmap = {n: i for i, n in enumerate(names)}
    samples = []
    skipped = []
    for stem in pairs:
        png = raw / f"{stem}.png"
        if png.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
            skipped.append(stem)
            continue
        try:
            rows = _voc_to_yolo((raw / f"{stem}.xml").read_bytes(), cmap)
        except ElementTree.ParseError:
            skipped.append(stem)
            continue
        if rows:
            samples.append((stem, png.read_bytes(), rows))
    if skipped:
        print(f"[prep] hardhat: skipped {len(skipped)} malformed pairs (e.g. {skipped[:3]})")
    return _save("hardhat", samples, names)


# ------------------------------------------------------------------- mask ----
def prep_mask() -> dict:
    names = ["with_mask", "without_mask", "mask_weared_incorrect"]
    cmap = {n: i for i, n in enumerate(names)}
    with zipfile.ZipFile(DL / "mask.zip") as z:
        xmls = sorted(n for n in z.namelist() if n.startswith("annotations/") and n.endswith(".xml"))
        rng = random.Random(SEED)
        xmls = rng.sample(xmls, min(300, len(xmls)))
        samples = []
        for x in xmls:
            stem = Path(x).stem
            img_name = f"images/{stem}.png"
            if img_name not in z.namelist():
                continue
            rows = _voc_to_yolo(z.read(x), cmap)
            if rows:
                samples.append((stem, z.read(img_name), rows))
    return _save("mask", samples, names)


# ------------------------------------------------------------------- fall ----
def prep_fall() -> dict:
    names = ["laying", "standing"]
    with zipfile.ZipFile(DL / "fall.zip") as z:
        labels = sorted(n for n in z.namelist()
                        if n.startswith("laying_dataset/labels/") and n.endswith(".txt"))
        samples = []
        for lab in labels:
            stem = Path(lab).stem
            img = f"laying_dataset/images/{stem}.png"
            if img not in z.namelist():
                continue
            rows = []
            for line in z.read(lab).decode("utf-8", "ignore").splitlines():
                parts = line.split()
                if len(parts) >= 5:
                    rows.append(" ".join(parts[:5]))
            if rows:
                samples.append((stem, z.read(img), rows))
    return _save("fall", samples, names)


# ------------------------------------------------- smoking/sleeping/phone ----
def prep_msp() -> dict:
    """One multi-class model covers smoking, sleeping and phone use."""
    names = ["smoking", "eating", "sleeping", "phone"]
    wanted = {0, 2, 3}
    per_class = 160
    with zipfile.ZipFile(DL / "msp.zip") as z:
        train_labels = [n for n in z.namelist()
                        if n.startswith("data/train/labels/") and n.endswith(".txt")]
        buckets: dict[int, list[str]] = {c: [] for c in wanted}
        parsed: dict[str, list[str]] = {}
        for lab in train_labels:
            rows = []
            present = set()
            for line in z.read(lab).decode("utf-8", "ignore").splitlines():
                parts = line.split()
                if len(parts) >= 5:
                    c = int(float(parts[0]))
                    if c in wanted:
                        rows.append(" ".join(parts[:5]))
                        present.add(c)
            if not rows:
                continue
            parsed[lab] = rows
            for c in present:
                buckets[c].append(lab)
        rng = random.Random(SEED)
        chosen: dict[str, list[str]] = {}
        for c, items in buckets.items():
            for lab in rng.sample(items, min(per_class, len(items))):
                chosen[lab] = parsed[lab]
        samples = []
        for lab, rows in sorted(chosen.items()):
            stem = Path(lab).stem
            img = f"data/train/images/{stem}.jpg"
            if img not in z.namelist():
                continue
            samples.append((stem, z.read(img), rows))
    return _save("msp", samples, names)


# ------------------------------------------------------------------ count ----
def prep_count() -> dict:
    """Mall dataset: head points -> small pseudo boxes for a counting detector."""
    import scipy.io as sio

    names = ["head"]
    with zipfile.ZipFile(DL / "mall.zip") as z:
        frames = sorted(n for n in z.namelist()
                        if n.startswith("frames/frames/") and n.lower().endswith(".jpg"))
        mat = ROOT / "temp" / "mall_gt.mat"
        mat.write_bytes(z.read("mall_gt.mat"))
        d = sio.loadmat(mat)
        counts = d["count"].ravel()
        locs = d["frame"]
        rng = random.Random(SEED)
        idx = sorted(rng.sample(range(min(len(frames), 2000)), 260))
        samples = []
        for i in idx:
            name = frames[i]
            pts = locs[0, i][0, 0]["loc"]
            if pts is None or len(pts) == 0:
                continue
            rows = []
            for px, py in pts:
                bw = bh = 22.0
                cx, cy = px / 640.0, py / 480.0
                w, h = bw / 640.0, bh / 480.0
                rows.append(f"0 {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}")
            samples.append((f"mall_{i:04d}", z.read(name), rows))
        gt = {f"mall_{i:04d}": int(counts[i]) for i in idx}
    info = _save("count", samples, names)
    info["mean_gt_count"] = round(float(np.mean(list(gt.values()))), 2)
    (OUT / "count" / "gt_counts.json").write_text(json.dumps(gt, indent=2), encoding="utf-8")
    return info


# ------------------------------------------------ protective-vest proxy ----
def prep_vest() -> dict:
    """CSS Safety Vest / NO-Safety Vest as a proxy for protective clothing."""
    src_names = ["Hardhat", "Mask", "NO-Hardhat", "NO-Mask", "NO-Safety Vest",
                 "Person", "Safety Cone", "Safety Vest", "machinery", "vehicle"]
    keep = {"Person": 0, "Safety Vest": 1, "NO-Safety Vest": 2}
    names = ["person", "vest", "no_vest"]
    with zipfile.ZipFile(DL / "css.zip") as z:
        labels = [n for n in z.namelist()
                  if n.startswith("css-data/train/labels/") and n.endswith(".txt")]
        rng = random.Random(SEED)
        rng.shuffle(labels)
        samples = []
        for lab in labels:
            rows = []
            present = set()
            for line in z.read(lab).decode("utf-8", "ignore").splitlines():
                parts = line.split()
                if len(parts) < 5:
                    continue
                cname = src_names[int(float(parts[0]))]
                if cname in keep:
                    c = keep[cname]
                    present.add(c)
                    rows.append(f"{c} " + " ".join(parts[1:5]))
            if 1 in present or 2 in present:  # keep images with vest evidence
                stem = Path(lab).stem
                img = f"css-data/train/images/{stem}.jpg"
                if img in z.namelist():
                    samples.append((stem, z.read(img), rows))
            if len(samples) >= 260:
                break
    return _save("vest", samples, names)


# ---------------------------------------------------------- smoking (dedicated) ----
def prep_smoke() -> dict:
    """Dedicated single-class smoking set, with a few background images.

    The shared msp model has weak smoking AP because cigarettes are tiny; this
    set is trained separately at a higher input resolution.
    """
    names = ["smoking"]
    pos_target, neg_target = 520, 160
    with zipfile.ZipFile(DL / "msp.zip") as z:
        train_labels = [n for n in z.namelist()
                        if n.startswith("data/train/labels/") and n.endswith(".txt")]
        rng = random.Random(SEED)
        rng.shuffle(train_labels)
        pos: list[tuple[str, list[str]]] = []
        neg: list[tuple[str, list[str]]] = []
        for lab in train_labels:
            rows = []
            for line in z.read(lab).decode("utf-8", "ignore").splitlines():
                parts = line.split()
                if len(parts) >= 5 and int(float(parts[0])) == 0:
                    rows.append("0 " + " ".join(parts[1:5]))
            bucket = pos if rows else neg
            target = pos_target if rows else neg_target
            if len(bucket) < target:
                bucket.append((lab, rows))
            if len(pos) >= pos_target and len(neg) >= neg_target:
                break
        picked = pos + neg
        samples = []
        for lab, rows in picked:
            stem = Path(lab).stem
            img = f"data/train/images/{stem}.jpg"
            if img in z.namelist():
                samples.append((stem, z.read(img), rows))
    return _save("smoke", samples, names)


# --------------------------------------------------------------- corridor ----
OBSTACLE_CLASSES = {
    "Dustbin", "Traffic Cone", "Teraffic Barrel", "Plant Pot", "Electrical Box",
    "Chair", "Bench", "Bicycle Rack", "Guard rail", "Fire hydrant",
}


def prep_corridor() -> dict:
    """Obstacle dataset (HF mirror) as a walkway-occupancy proxy.

    ``images_manifest.csv`` lists the classes present in every image, so the
    sample is chosen locally and only ~160 image/label pairs are fetched.
    """
    from concurrent.futures import ThreadPoolExecutor

    import csv
    import io

    repo = "ashirkhurram07/Obstacle-Detection-Dataset-YOLO"
    base = f"https://hf-mirror.com/datasets/{repo}/resolve/main/"

    def get(url: str, attempts: int = 6) -> bytes | None:
        for attempt in range(attempts):
            try:
                req = urllib.request.Request(url, headers=UA)
                return urllib.request.urlopen(req, timeout=60).read()
            except Exception:  # noqa: BLE001 - transient mirror errors, retried
                time.sleep(1.5 * (attempt + 1))
        return None

    files_raw = get(f"https://hf-mirror.com/api/datasets/{repo}", attempts=8)
    if files_raw is None:
        raise RuntimeError("cannot fetch obstacle dataset file list (network flaky)")
    files = [s["rfilename"] for s in json.loads(files_raw)["siblings"]]
    img_by_stem = {Path(f).stem: f for f in files
                   if f.startswith("train/images/") and f.endswith(".jpg")}
    lab_by_stem = {Path(f).stem: f for f in files
                   if f.startswith("train/labels/") and f.endswith(".txt")}

    manifest_raw = get(base + "images_manifest.csv", attempts=6)
    if manifest_raw is None:
        raise RuntimeError("cannot fetch obstacle manifest")
    rows = list(csv.DictReader(io.StringIO(manifest_raw.decode("utf-8", "ignore"))))
    candidates = [
        r for r in rows
        if r.get("split") == "train"
        and any(name.strip() in OBSTACLE_CLASSES
                for name in (r.get("class_names_present") or "").replace("|", ",").split(","))
    ]
    rng = random.Random(SEED)
    rng.shuffle(candidates)
    candidates = candidates[:220]

    def fetch_one(row: dict) -> tuple[str, list[str]] | None:
        stem = Path(row["image_filename"]).stem
        lab_rel, img_rel = lab_by_stem.get(stem), img_by_stem.get(stem)
        if not lab_rel or not img_rel:
            return None
        lab_raw = get(base + lab_rel)
        img_raw = get(base + img_rel)
        if lab_raw is None or img_raw is None:
            return None
        boxes = []
        for line in lab_raw.decode("utf-8", "ignore").splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            if meta_names[int(float(parts[0]))] in OBSTACLE_CLASSES:
                boxes.append("0 " + " ".join(parts[1:5]))
        if not boxes:
            return None
        return (stem, img_raw, boxes)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(fetch_one, candidates))
    samples = [r for r in results if r is not None][:160]
    return _save("corridor", samples, ["obstacle"])


meta_names = ["Bike", "Building", "Car", "Person", "Stairs", "Traffic sign",
              "Electrical Pole", "Road", "Motorcycle", "Dustbin", "Dog", "Manhole",
              "Tree", "Guard rail", "Pedestrian crosswalk", "Truck", "Bus", "Bench",
              "Traffic Cone", "Fire hydrant", "Teraffic Barrel", "Plant Pot",
              "Electrical Box", "Chair", "Bicycle Rack"]

TASKS = {
    "hardhat": prep_hardhat,
    "mask": prep_mask,
    "fall": prep_fall,
    "msp": prep_msp,
    "count": prep_count,
    "vest": prep_vest,
    "corridor": prep_corridor,
    "smoke": prep_smoke,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", nargs="+", default=["all"])
    args = ap.parse_args()
    todo = list(TASKS) if args.task == ["all"] else args.task
    report = []
    for t in todo:
        if t not in TASKS:
            raise SystemExit(f"unknown task: {t}")
        report.append(TASKS[t]())
    (OUT / "prepare_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
