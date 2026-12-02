"""NER span postfix: rule-based boundary repair on GLM annotations.

问题(M165 v3训练后仍整段识别): GLM对重复文本标注不稳定——
kg 43条中"人员未佩戴安全帽"整段标人员6条 vs 拆分2条, 混合信号
让模型学整段. 边界规范prompt无法100%约束LLM输出.

本脚本: 程序化拆分闸门(规则可审计, 零LLM):
  名词类实体(人员/位置/物品/设备/部件/功能)中若嵌有:
  - PPE词(安全帽/口罩/防静电服...) → 拆出为PPE实体
  - 状态动词(未佩戴/佩戴/穿着...)   → 拆出为状态实体
  - 行为动词(倒地/趴伏/吸烟/堆放...) → 拆出为行为实体
  拆分后: 名词核保留原类型, span按字符位置重算.

用法:
  python tools/ner_span_postfix.py \
    [--in-dir data/gjb_438c/distillation/ner_train] \
    [--scenes kg_supervision engine_maint ...]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
NER_DIR = BASE / "data/gjb_438c/distillation/ner_train"

#: PPE装备词 → PPE类型
PPE_WORDS = ("安全帽", "口罩", "防静电服", "绝缘手套", "防护眼镜",
             "工作服", "劳保鞋")
#: 状态动词 → 状态类型(穿戴类)
STATE_WORDS = ("未佩戴", "佩戴", "未穿着", "穿着", "未戴", "手持")
#: 行为动词 → 行为类型(动作/姿态类)
ACT_WORDS = ("倒地", "趴伏", "坐姿", "吸烟", "抽烟", "接打电话",
             "打电话", "堆放", "占用", "堵塞", "搬运", "操作")

#: 需要拆分的名词类型(动词/PPE不应并入的)
NOUN_LABELS = {"人员", "位置", "物品", "设备", "部件", "功能",
               "参数", "接口", "工序", "工艺", "材料"}

SPLIT_PATTERNS: list[tuple[str, str]] = (
    [(w, "PPE") for w in PPE_WORDS]
    + [(w, "状态") for w in STATE_WORDS]
    + [(w, "行为") for w in ACT_WORDS]
)


def split_entity(text: str, start: int, label: str) -> list[dict] | None:
    """名词实体含PPE/状态/行为词 → 拆分. 无嵌入词返回None(保持原样)."""
    if label not in NOUN_LABELS:
        return None
    # 收集实体内的嵌入词匹配(最长优先)
    hits: list[tuple[int, int, str, str]] = []
    for word, wtype in SPLIT_PATTERNS:
        pos = 0
        while True:
            i = text.find(word, pos)
            if i < 0:
                break
            hits.append((i, i + len(word), word, wtype))
            pos = i + len(word)
    if not hits:
        return None
    hits.sort()  # 按位置
    # 嵌入词部分
    parts: list[dict] = []
    last = 0
    for s, e, word, wtype in hits:
        # 嵌入词前的名词核段
        if s > last:
            core = text[last:s]
            if len(core) >= 1:
                parts.append({"text": core, "label": label,
                              "start": start + last, "end": start + s})
        parts.append({"text": word, "label": wtype,
                      "start": start + s, "end": start + e})
        last = e
    if last < len(text):
        core = text[last:]
        if len(core) >= 1:
            parts.append({"text": core, "label": label,
                          "start": start + last, "end": start + len(text)})
    # 过滤空核与重复类型粘连
    parts = [p for p in parts if p["text"].strip()]
    return parts if parts else None


def fix_row(row: dict) -> tuple[dict, int]:
    """单行标注修复. 返回(修复后行, 拆分次数)."""
    spans = row.get("spans", [])
    new_spans = []
    n_fix = 0
    for sp in spans:
        text = str(sp.get("text", ""))
        label = str(sp.get("label", sp.get("type", "?")))
        start = int(sp.get("start", 0))
        end = int(sp.get("end", start + len(text)))
        parts = split_entity(text, start, label)
        if parts and len(parts) > 1:
            new_spans.extend(parts)
            n_fix += 1
        else:
            new_spans.append({
                "text": text, "label": label, "start": start, "end": end})
    # 排序+去重叠
    new_spans.sort(key=lambda s: s["start"])
    dedup: list[dict] = []
    last_end = -1
    for s in new_spans:
        if s["start"] >= last_end:
            dedup.append(s)
            last_end = s["end"]
    row["spans"] = dedup
    row["n_entities"] = len(dedup)
    return row, n_fix


def main() -> None:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--in-dir", type=Path, default=NER_DIR)
    parser.add_argument("--scenes", nargs="*",
                        default=["kg_supervision", "engine_maint",
                                 "srs", "rd_plan", "quality_defect"])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    total_fix = 0
    for scene in args.scenes:
        path = args.in_dir / f"ner_{scene}.jsonl"
        if not path.exists():
            print(f"skip {scene}: no file")
            continue
        rows = [json.loads(ln) for ln in
                path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        fixed_rows, scene_fix = [], 0
        for r in rows:
            r2, n = fix_row(r)
            fixed_rows.append(r2)
            scene_fix += n
        total_fix += scene_fix
        print(f"{scene}: {len(rows)}行, 拆分修正{scene_fix}处")
        if not args.dry_run and scene_fix:
            path.write_text(
                "\n".join(json.dumps(r, ensure_ascii=False)
                          for r in fixed_rows) + "\n",
                encoding="utf-8")

    if not args.dry_run and total_fix:
        # 重新合并训练集
        merged = args.in_dir / "ner_all_scenes_train.jsonl"
        all_rows = []
        for scene in args.scenes:
            p = args.in_dir / f"ner_{scene}.jsonl"
            if p.exists():
                all_rows.extend(
                    json.loads(ln) for ln in
                    p.read_text(encoding="utf-8").splitlines() if ln.strip())
        merged.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False)
                      for r in all_rows) + "\n", encoding="utf-8")
        print(f"合并: {merged.name} {len(all_rows)}行")
    print(f"total fixes: {total_fix}")


if __name__ == "__main__":
    main()
