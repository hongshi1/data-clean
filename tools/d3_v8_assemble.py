"""Assemble v8 D3 training set: v6 full + GLM cross-block augmentation.

v8 = d3_train_v6.jsonl(1267, v6最优组成: gated+89fix+85类型化增强
+NIE降采样600) + d3_v8_refute_aug.jsonl(GLM跨块/细粒度矛盾生成,
  过程序化闸门)——攻击v6剩余失败中的跨块类(VIO-07/08/10/15).
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
V6 = BASE / "data/gjb_438c/distillation/d3_train_v6.jsonl"
AUG = BASE / "data/gjb_438c/distillation/d3_v8_refute_aug.jsonl"
OUT = BASE / "data/gjb_438c/distillation/d3_train_v8.jsonl"


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(ln) for ln in
            path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def main() -> None:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--v6", type=Path, default=V6)
    parser.add_argument("--aug", type=Path, default=AUG)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    v6 = load_jsonl(args.v6)
    aug = load_jsonl(args.aug) if args.aug.exists() else []
    v6_ids = {r["instance_id"] for r in v6}
    extra = [r for r in aug if r["instance_id"] not in v6_ids]
    merged = v6 + extra

    args.out.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in merged) + "\n",
        encoding="utf-8")
    vd = Counter(r["verdict"] for r in merged)
    n = len(merged)
    print(f"v6={len(v6)} v8aug={len(aug)} extra={len(extra)} out n={n}")
    for k, v in vd.items():
        print(f"  {k}: {v} ({v / n:.1%})")
    src = Counter(r.get("source", "gated/teacher") for r in merged)
    print("source:", dict(src))


if __name__ == "__main__":
    main()
