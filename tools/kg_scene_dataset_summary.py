"""Summarise the nine scene-5 datasets as a stage-1 deliverable.

Writes scene_list.md / scene_list.csv under scenario5/data/scene5_tasks,
listing image counts, class names and per-class instance counts. Numbers are
read from the actual label files, so they can always be re-derived.
"""
from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "scenario5" / "data" / "scene5_tasks"

SOURCES = {
    "hardhat": ("SHEL5K", "Mendeley Data 10.17632/9rcv8mm682.4", "6 类完整标注"),
    "fall": ("CCTV Fall & Lying Down", "Simuletic / Kaggle", "laying、standing"),
    "mask": ("Face Mask Detection", "andrewmvd / Kaggle", "三态口罩标注"),
    "msp": ("YOLO Smoking/Eating/Sleeping/Phone", "alihassanml / Kaggle", "一模型覆盖抽烟/睡岗/通话"),
    "count": ("Mall Dataset", "Chen et al. / Kaggle 镜像", "头点转伪框"),
    "vest": ("Construction Site Safety", "snehilsanyal / Kaggle", "防护服代理（反光背心）"),
    "corridor": ("Obstacle Detection Dataset", "HuggingFace 镜像", "通道障碍物代理"),
}

SCENARIO = {
    "hardhat": "安全帽佩戴", "fall": "人员倾倒", "vest": "防静电服穿戴",
    "mask": "口罩佩戴", "msp": "抽烟/睡岗/接打电话", "corridor": "通道占用",
    "count": "定员检测",
}


def main() -> int:
    rows = []
    for task, (src, where, note) in SOURCES.items():
        d = DATA / task
        yml = d / "data.yaml"
        if not yml.exists():
            continue
        meta = yaml.safe_load(yml.read_text(encoding="utf-8"))
        names = [meta["names"][i] for i in sorted(meta["names"])] if isinstance(meta["names"], dict) else meta["names"]
        n_train = len(list((d / "images" / "train").glob("*")))
        n_val = len(list((d / "images" / "val").glob("*")))
        counter: Counter[int] = Counter()
        for lab in (d / "labels").rglob("*.txt"):
            for line in lab.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if parts:
                    counter[int(float(parts[0]))] += 1
        inst = ", ".join(f"{names[k]}:{v}" for k, v in sorted(counter.items()) if k < len(names))
        rows.append({
            "task": task,
            "scenario": SCENARIO.get(task, task),
            "source": src,
            "location": where,
            "train": n_train,
            "val": n_val,
            "images": n_train + n_val,
            "classes": "; ".join(names),
            "instances": inst,
            "note": note,
        })

    out_dir = DATA
    with (out_dir / "scene_list.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else [])
        writer.writeheader()
        writer.writerows(rows)

    lines = ["# 场景五九任务数据集清单", "",
             "由 `tools/kg_scene_dataset_summary.py` 从实际标签文件统计生成。", "",
             "| 场景 | 任务键 | 来源 | 训练/验证 | 图像数 | 类别 | 实例数 | 说明 |",
             "|---|---|---|---:|---:|---|---|---|"]
    for r in rows:
        lines.append(
            f"| {r['scenario']} | `{r['task']}` | {r['source']} | {r['train']}/{r['val']} | "
            f"{r['images']} | {r['classes']} | {r['instances']} | {r['note']} |")
    total = sum(r["images"] for r in rows)
    lines += ["", f"合计图像：**{total}** 张。", "",
              "注：防静电服与通道占用为代理数据；正式结论需在对应真实数据上重训。"]
    (out_dir / "scene_list.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[scene] wrote {len(rows)} tasks, {total} images -> scene_list.md/.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
