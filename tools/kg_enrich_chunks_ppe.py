"""Enrich visual chunks with mask / protective-clothing observations.

The base chunks only carry persons and hardhats. This tool runs the trained
mask and vest models on every chunk image, associates each detection to a
person box, and appends ``ppes`` entries so the consistency verifier can
ground mask / ESD claims instead of returning NIE.

Usage:
    python tools/kg_enrich_chunks_ppe.py
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CHUNKS = ROOT / "deploy/nkuDataProject/data/kg_supervision/visual_chunks_real.json"
IMG_DIR = ROOT / "deploy/nkuDataProject/frontend/images/kg"

MASK_STATE = {
    "with_mask": ("worn", "Mask"),
    "without_mask": ("missing", "NO-Mask"),
    "mask_weared_incorrect": ("missing", "NO-Mask"),
}
VEST_STATE = {"vest": ("worn", "worksuit"), "no_vest": ("missing", "NO-worksuit")}


def _center(box: list[float]) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _head_region(box: list[float]) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    return x1 - 0.15 * w, y1, x2 + 0.15 * w, y1 + 0.35 * h


def _inside(point: tuple[float, float], box: tuple[float, float, float, float]) -> bool:
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def _associate(det: dict, persons: list[dict], head: bool) -> int | None:
    if not persons:
        return None
    cx, cy = _center(det["bbox"])
    for i, person in enumerate(persons):
        region = _head_region(person["bbox"]) if head else tuple(person["bbox"])
        if _inside((cx, cy), region):
            return i
    # nearest person centre
    best = min(range(len(persons)),
               key=lambda i: (_center(persons[i]["bbox"])[0] - cx) ** 2
               + (_center(persons[i]["bbox"])[1] - cy) ** 2)
    px, py = _center(persons[best]["bbox"])
    if (px - cx) ** 2 + (py - cy) ** 2 <= (0.6 * abs(persons[best]["bbox"][3]
                                                   - persons[best]["bbox"][1])) ** 2:
        return best
    return None


def main() -> int:
    from scenario5.cv_stack.phone_call_gate import phone_near_head
    from scenario5.cv_stack.task_model_channel import detect

    data = json.loads(CHUNKS.read_text(encoding="utf-8"))
    chunks = data.get("chunks") or {}
    shutil.copy2(CHUNKS, CHUNKS.with_suffix(".json.bak_pseenrich"))

    added_mask = added_vest = 0
    for stem, entry in chunks.items():
        image = IMG_DIR / f"{stem}.jpg"
        if not image.exists():
            continue
        persons = entry.get("persons") or []
        ppes = entry.setdefault("ppes", [])

        for det in detect(str(image), "mask", conf=0.35):
            state_class = MASK_STATE.get(det["label"])
            if not state_class:
                continue
            idx = _associate(det, persons, head=True)
            state, cls = state_class
            ppes.append({"bbox": det["bbox"], "conf": det["conf"], "state": state,
                         "ppe_class": cls, "matched_person": idx,
                         "source": "mask_model"})
            added_mask += 1

        for det in detect(str(image), "vest", conf=0.30):
            state_class = VEST_STATE.get(det["label"])
            if not state_class:
                continue
            idx = _associate(det, persons, head=False)
            state, cls = state_class
            ppes.append({"bbox": det["bbox"], "conf": det["conf"], "state": state,
                         "ppe_class": cls, "matched_person": idx,
                         "source": "vest_proxy"})
            added_vest += 1

        smoke = [d for d in detect(str(image), "smoke", conf=0.20)
                 if d["label"] == "smoking"]
        best_smoke = max(smoke, key=lambda d: d["conf"]) if smoke else None
        entry["cigarette"] = {
            "present": best_smoke is not None,
            "bbox": best_smoke["bbox"] if best_smoke else None,
            "conf": best_smoke["conf"] if best_smoke else None,
            "source": "smoke_model",
        }

        phones = detect(str(image), "phone", conf=0.30)
        if phones:
            near, person_found = phone_near_head(
                image, [d["bbox"] for d in phones])
            entry["calling"] = {"present": near, "bbox": phones[0]["bbox"],
                                "conf": phones[0]["conf"],
                                "person_found": person_found,
                                "source": "phone_model+head_gate"}
        else:
            entry["calling"] = {"present": False, "bbox": None, "conf": None,
                                "person_found": False, "source": "phone_model"}

        obstacles = detect(str(image), "corridor", conf=0.30)
        best_obs = max(obstacles, key=lambda d: d["conf"]) if obstacles else None
        entry["obstacle"] = {
            "present": best_obs is not None,
            "bbox": best_obs["bbox"] if best_obs else None,
            "conf": best_obs["conf"] if best_obs else None,
            "source": "corridor_model",
        }

    CHUNKS.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[enrich] mask={added_mask} vest={added_vest} -> {CHUNKS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
