"""v7 refute augmentation: operators for v6's residual failure modes.

v6验收后剩余9条失败的审计结论(矛盾源均在evidence内, 真实缺陷):
  跨证据块对比 4条 (VIO-07/08/10/15): 两块证据对同一实体表述不一
  ID深层形态    2条 (VIO-04段序颠倒 / VIO-05缺段——正确ID在ev-4可见)
  字符级差异    1条 (VIO-09: answer「平板」 vs 表内「平版」)
  (表格行内语义2条 VIO-12/14-归属部分, 程序化难, 留v8/LLM)

v7算子(本脚本, 零LLM可审计, 只做结构破坏——quote不在evidence的
integrity检查天然适用):
  id_drop_segment   ~15条  VIO-05: 五段ID删中段
  id_flip_boost     ~15条  VIO-04: 段序颠倒(tail_swap降级为兜底)
  near_char_swap    ~15条  VIO-09: 近形字替换(共享片段内)

注: 归属主体错位(VIO-14形态)曾实现SUBJ算子后删除——语义有效性
依赖功能树层级(替换成兄弟/父功能不构成矛盾), 程序化验证不可靠,
3条产出全为假矛盾; 跨块语义矛盾留给v8的LLM生成+人工闸门.

用法:
  python tools/d3_v7_perturb.py \
    [--base data/gjb_438c/distillation/d3_teacher_labels_v1.jsonl] \
    [--out data/gjb_438c/distillation/d3_v7_refute_aug.jsonl]
"""
from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TEACHER = (BASE / "data/gjb_438c/distillation/d3_teacher_labels_v1.jsonl")
OUT = (BASE / "data/gjb_438c/distillation/d3_v7_refute_aug.jsonl")
SEED = 42

ID_RE = re.compile(r"PZXQ-[A-Z]{2,6}(?:-[A-Z0-9]{2,10}){1,4}")

#: 近形/近音字对(只取不易误伤语义的安全对)
NEAR_CHARS = {
    "板": "版", "版": "板", "形": "型", "型": "形",
    "查": "察", "示": "士", "置": "值", "值": "置",
    "须": "需", "镜": "境", "境": "镜", "绿": "录",
}

RULE_IDS = {
    "ID": "ID-DEEP-V7",
    "CHAR": "CHAR-NEAR-V7",
}


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def ev_text(row: dict) -> str:
    return "\n".join(str(e) for e in row.get("evidence", []))


def _ev_ref_of(row: dict, needles: list[str]) -> str | None:
    for needle in needles:
        if not needle:
            continue
        for idx, e in enumerate(row.get("evidence", []), 1):
            if needle in str(e):
                return f"ev-{idx}"
    return None


def make_aug_row(row: dict, op: str, variant: int, new_answer: str,
                 quote: str, start: int, end: int,
                 reason: str, ev_ref: str | None) -> dict | None:
    if ev_ref is None:
        return None
    return {
        "corpus": row.get("corpus", ""),
        "instance_id": f"{row['instance_id']}-V7{op}-{variant}",
        "question": row["question"],
        "answer": new_answer,
        "evidence": row["evidence"],
        "verdict": "refute",
        "issues": [{
            "quote": quote,
            "span": [start, end],
            "rule_id": RULE_IDS[op],
            "evidence_ref": ev_ref,
            "explanation": reason,
        }],
        "orig_label": "support",
        "source": f"v7_perturb_{op}",
    }


# ── 算子1: id_drop_segment (VIO-05模式) ────────────────────────

def id_drop_segment(rows: list[dict], rng: random.Random,
                    target: int = 15) -> list[dict]:
    """五段ID删除中段(非PZXQ首段): BLOBSJCZ-BLOBSJCR → BLOBSJCR."""
    out: list[dict] = []
    for row in rows:
        if len(out) >= target:
            break
        ans = str(row.get("answer", ""))
        ev = ev_text(row)
        for m in ID_RE.finditer(ans):
            if len(out) >= target:
                break
            old_id = m.group()
            if old_id not in ev:
                continue
            parts = old_id.split("-")
            if len(parts) < 5:
                continue  # 需要五段以上才有"删中段"空间
            # 删除中间段(索引1..len-2随机, 不动首段和尾段)
            drop_i = rng.randint(1, len(parts) - 2)
            new_parts = parts[:drop_i] + parts[drop_i + 1:]
            new_id = "-".join(new_parts)
            if new_id in ev:
                continue
            start = m.start()
            new_answer = ans[:start] + new_id + ans[m.end():]
            aug = make_aug_row(
                row, "ID", 0, new_answer, new_id,
                start, start + len(new_id),
                f"标识符缺段: {old_id} → {new_id} "
                f"(删{parts[drop_i]}段), 证据中无此ID",
                _ev_ref_of(row, [old_id]))
            if aug:
                out.append(aug)
            break
    return out


# ── 算子2: id_flip_boost (VIO-04模式) ──────────────────────────

def id_flip_boost(rows: list[dict], rng: random.Random,
                  target: int = 15) -> list[dict]:
    """段序颠倒优先的ID破坏(与v6的tail_swap互补, 只做flip)."""
    out: list[dict] = []
    for row in rows:
        if len(out) >= target:
            break
        ans = str(row.get("answer", ""))
        ev = ev_text(row)
        for m in ID_RE.finditer(ans):
            if len(out) >= target:
                break
            old_id = m.group()
            if old_id not in ev:
                continue
            parts = old_id.split("-")
            if len(parts) < 4 or parts[-1] == parts[-2]:
                continue
            new_id = "-".join(parts[:-2] + [parts[-1], parts[-2]])
            if new_id in ev:
                continue
            start = m.start()
            new_answer = ans[:start] + new_id + ans[m.end():]
            aug = make_aug_row(
                row, "ID", 1, new_answer, new_id,
                start, start + len(new_id),
                f"标识符段序颠倒: {old_id} → {new_id}, "
                f"证据中ID段序为{parts[-2]}-{parts[-1]}",
                _ev_ref_of(row, [old_id]))
            if aug:
                out.append(aug)
            break
    return out


# ── 算子3: near_char_swap (VIO-09模式) ─────────────────────────

def near_char_swap(rows: list[dict], rng: random.Random,
                   target: int = 15) -> list[dict]:
    """answer与evidence共享片段内的近形字替换(字符级精确对比).

    quote=整个被改后的片段(span覆盖全片段)——单字quote会在evidence
    中高频误命中(integrity检查), 且长片段的定位信号更有训练价值.
    """
    out: list[dict] = []
    for row in rows:
        if len(out) >= target:
            break
        ans = str(row.get("answer", ""))
        ev = ev_text(row)
        n_variants = 0
        for size in (8, 6, 4):
            if n_variants >= 1 or len(out) >= target:
                break
            for i in range(0, len(ans) - size):
                frag = ans[i:i + size]
                if frag not in ev or ans.count(frag) != 1:
                    continue
                # 片段内找一个可近形替换的字
                for j, ch in enumerate(frag):
                    if ch not in NEAR_CHARS:
                        continue
                    new_frag = (frag[:j] + NEAR_CHARS[ch]
                                + frag[j + 1:])
                    if new_frag in ev:
                        continue
                    pos = i + j
                    new_answer = (ans[:pos] + NEAR_CHARS[ch]
                                  + ans[pos + 1:])
                    aug = make_aug_row(
                        row, "CHAR", n_variants, new_answer,
                        new_frag, i, i + size,
                        f"近形字错误: 「{ch}」→「{NEAR_CHARS[ch]}」, "
                        f"证据原文为「{frag}」",
                        _ev_ref_of(row, [frag]))
                    if aug:
                        out.append(aug)
                        n_variants += 1
                    break
                break
    return out


def main() -> None:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, default=TEACHER)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--limit-per-op", type=int, default=0)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    pool = load_jsonl(args.base)
    support = [r for r in pool if r.get("verdict") == "support"]
    print(f"base={args.base.name} n={len(pool)} support基底={len(support)}")

    targets = {"DROP": 15, "FLIP": 15, "CHAR": 15}
    if args.limit_per_op:
        targets = {k: args.limit_per_op for k in targets}

    augs = (id_drop_segment(support, rng, targets["DROP"])
            + id_flip_boost(support, rng, targets["FLIP"])
            + near_char_swap(support, rng, targets["CHAR"]))

    seen: set[str] = set()
    uniq = []
    for r in augs:
        if r["instance_id"] not in seen:
            seen.add(r["instance_id"])
            uniq.append(r)

    args.out.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in uniq) + "\n",
        encoding="utf-8")
    by_src = Counter(r["source"] for r in uniq)
    print(f"out={args.out} n={len(uniq)}")
    for src, n in by_src.items():
        print(f"  {src}: {n}")
    bad = [r for r in uniq if r["verdict"] != "refute"
           or r["issues"][0]["quote"] in ev_text(r)]
    print(f"integrity: {len(bad)} bad rows")


if __name__ == "__main__":
    main()
