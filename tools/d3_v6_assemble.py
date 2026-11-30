"""Assemble v6 D3 training set (M162: typed refute augmentation).

组成(对照v5: 只加89条support侧fix——反而加剧类别失衡):
  1. gated 1336行(v3f_gated, 含89 paired refute + 241其他refute)
  2. + 89 fix行(v5继承: e5 minimal pair的support侧)
  3. + 80 类型化refute增强(d3_v6_perturb.py:
     ID 36/TRACE 30/ENUM 8/DOCNAME 6——补violations17的类型缺口)
  4. NIE降采样 843→600(100号spec E1启示1; seed固定可复现)

产出: d3_train_v6.jsonl ~1262行, refute~24%/support~29%/NIE~47%.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
GATED = BASE / "data/gjb_438c/distillation/d3_train_v3f_gated.jsonl"
V5 = BASE / "data/gjb_438c/distillation/d3_train_v5.jsonl"
AUG = BASE / "data/gjb_438c/distillation/d3_v6_refute_aug.jsonl"
OUT = BASE / "data/gjb_438c/distillation/d3_train_v6.jsonl"
SEED = 42
NIE_TARGET = 600


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> None:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--gated", type=Path, default=GATED)
    parser.add_argument("--v5", type=Path, default=V5,
                        help="v5集(取其中的89条fix行)")
    parser.add_argument("--aug", type=Path, default=AUG)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--nie-target", type=int, default=NIE_TARGET)
    args = parser.parse_args()

    gated = load_jsonl(args.gated)
    v5 = load_jsonl(args.v5)
    aug = load_jsonl(args.aug)

    fix_rows = [r for r in v5 if r.get("source") == "minimal_pair_fix"]
    print(f"gated={len(gated)} v5={len(v5)} aug={len(aug)} "
          f"fix行={len(fix_rows)}")

    merged = gated + fix_rows + aug

    # NIE降采样(固定seed, 只删gated集内的NIE——增强/fix行全保留)
    rng = random.Random(SEED)
    nie_idx = [i for i, r in enumerate(merged[:len(gated)])
               if r["verdict"] == "not_in_evidence"]
    n_drop = max(0, len(nie_idx) - args.nie_target)
    drop_set = set(rng.sample(nie_idx, n_drop)) if n_drop else set()
    final = [r for i, r in enumerate(merged) if i not in drop_set]

    args.out.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in final) + "\n",
        encoding="utf-8")
    vd = Counter(r["verdict"] for r in final)
    n = len(final)
    print(f"out={args.out} n={n} (NIE降采样-{n_drop})")
    for k, v in vd.items():
        print(f"  {k}: {v} ({v / n:.1%})")
    # 类型溯源统计
    src = Counter(r.get("source", "gated/teacher") for r in final)
    print("source dist:", dict(src))


if __name__ == "__main__":
    main()
