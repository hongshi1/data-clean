"""Assemble v7 D3 training set: v6 full + v7 typed augmentation.

v7 = d3_train_v6.jsonl (1267行, NIE已降采样600) + v7增强45行
     (ID删段15/段序颠倒15/近形字15——v6剩余失败模式的针对性覆盖)

产出: d3_train_v7.jsonl ~1312行, refute~26%/support~28%/NIE~46%.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
V6 = BASE / "data/gjb_438c/distillation/d3_train_v6.jsonl"
AUG = BASE / "data/gjb_438c/distillation/d3_v7_refute_aug.jsonl"
OUT = BASE / "data/gjb_438c/distillation/d3_train_v7.jsonl"


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> None:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--v6", type=Path, default=V6)
    parser.add_argument("--aug", type=Path, default=AUG)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    v6 = load_jsonl(args.v6)
    aug = load_jsonl(args.aug)
    v6_ids = {r["instance_id"] for r in v6}
    extra = [r for r in aug if r["instance_id"] not in v6_ids]
    merged = v6 + extra

    args.out.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in merged) + "\n",
        encoding="utf-8")
    vd = Counter(r["verdict"] for r in merged)
    n = len(merged)
    print(f"v6={len(v6)} aug={len(aug)} extra={len(extra)} out n={n}")
    for k, v in vd.items():
        print(f"  {k}: {v} ({v / n:.1%})")


if __name__ == "__main__":
    main()
