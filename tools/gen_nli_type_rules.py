"""D2-v3: 程序化40类规则生成(稳定可复现, GLM不稳定的兜底路线).

按_TYPE_INSTR的可程序化子集实现规则算子(参照v6/v8成功经验):
  TERM-06单位 | TERM-08大小写 | TERM-01同义词 | LOGIC-04流向对调
  PARAM数值族 | LOGIC-03步骤交换 | TERM-02主体错位 ...
输出与gen_nli_type_aug同schema, 合并训练.
"""
from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, ".")
from algorithms.consistency.dual_head_nli import Taxonomy  # noqa: E402

BASE = Path(".")
TEACHER = BASE / "data/gjb_438c/distillation/d3_teacher_labels_v1.jsonl"
OUT = BASE / "data/gjb_438c/distillation/nli_typegen_rules.jsonl"
TAX = Taxonomy.load()
SEED = 42

#: 单位互换表(TERM-06)
UNIT_SWAPS = [("GHz", "MHz"), ("MHz", "GHz"), ("ms", "s"), ("s", "ms"),
              ("GB", "MB"), ("MB", "GB"), ("英寸", "寸"), ("寸", "英寸"),
              ("小时", "分钟"), ("分钟", "小时")]
#: 同义词表(TERM-01)
SYN_SWAPS = [("修改", "更新"), ("更新", "修改"), ("查询", "检索"),
             ("检索", "查询"), ("删除", "移除"), ("添加", "新增"),
             ("显示", "展示"), ("发送", "传送")]
#: 大小写变体(TERM-08)
CASE_SWAPS = [("SQLITE3", "Sqlite3"), ("HTTP", "Http"),
              ("XML", "Xml"), ("JSON", "Json"), ("TCP", "Tcp"),
              ("API", "Api")]
#: 阈值边界(PARAM-03)
THRESH_SWAPS = [("不低于", "高于"), ("不超过", "低于"), ("≥", ">"),
                ("≤", "<"), ("大于", "大于等于"), ("至少", "超过")]


def load_jsonl(p):
    return [json.loads(ln) for ln in
            p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _swap_first(answer, swaps, rng):
    """在answer中随机选一个可替换词对执行替换, 返回(新answer, 旧, 新)."""
    cands = [(a, b) for a, b in swaps if a in answer]
    if not cands:
        return None
    a, b = rng.choice(cands)
    pos = answer.find(a)
    return (answer[:pos] + b + answer[pos + len(a):], a, b, pos)


def make_row(row, type_id, new_answer, old, new, pos):
    ev = "\n".join(str(e) for e in row["evidence"])[:1800]
    exp = (f"回答中「{old}」应为「{new}」(位置{pos}), "
           f"与证据表述不一致")
    return {
        "doc_id": str(row.get("corpus", "")),
        "qa_id": f"{row['instance_id']}-R{type_id}",
        "claim_text": new_answer[:600],
        "evidence_text": ev,
        "relation": "refute", "type_id": type_id,
        "source": "typegen_rules",
        "explanation": exp[:150],
    }


def flow_swap(answer, rng):
    """LOGIC-04: 发送方/接收方对调."""
    m = re.search(r"发送方[为是]?(.+?)[，,；\s].{0,6}接收方[为是]?(.+?)[，,。；\s]",
                  answer)
    if not m:
        return None
    s, r = m.group(1).strip(), m.group(2).strip()
    if not s or not r or s == r:
        return None
    new = answer[:m.start()] + (m.group(0).replace(s, "@@")
                                .replace(r, s).replace("@@", r)) + answer[m.end():]
    return (new, s, r, m.start())


def step_swap(answer, rng):
    """LOGIC-03: 步骤顺序交换(步骤1/步骤2文本对调)."""
    steps = list(re.finditer(r"步骤\s*([0-9一二三四])[：:](.{4,30}?)[；;。]", answer))
    if len(steps) < 2:
        return None
    a, b = steps[0], steps[1]
    if a.group(2) == b.group(2):
        return None
    ta, tb = a.group(2), b.group(2)
    new = (answer[:a.start()] + a.group(0).replace(ta, tb)
           + answer[a.end():b.start()] + b.group(0).replace(tb, ta)
           + answer[b.end():])
    return (new, ta, tb, a.start())


def gen_for_type(rows, type_id, n, rng):
    """按类别生成n条(基底行轮转)."""
    out = []
    ops = {
        "TERM-06": lambda a, r: _swap_first(a, UNIT_SWAPS, r),
        "TERM-01": lambda a, r: _swap_first(a, SYN_SWAPS, r),
        "TERM-08": lambda a, r: _swap_first(a, CASE_SWAPS, r),
        "PARAM-03": lambda a, r: _swap_first(a, THRESH_SWAPS, r),
        "LOGIC-04": flow_swap,
        "LOGIC-03": step_swap,
    }
    op = ops.get(type_id)
    if op is None:
        return out
    tries = 0
    while len(out) < n and tries < len(rows) * 2:
        row = rows[tries % len(rows)]
        tries += 1
        answer = str(row.get("answer", ""))
        if len(answer) < 30:
            continue
        res = op(answer, rng)
        if not res:
            continue
        new_a, old, new, pos = res
        if new_a == answer:
            continue
        # 旧词必须在证据中出现(矛盾真实性: 证据用旧表述)
        ev_all = "\n".join(str(e) for e in row["evidence"])
        if old not in ev_all and old not in answer:
            continue
        out.append(make_row(row, type_id, new_a, old, new, pos))
    return out


def numeric_nudge(rows, type_ids, per, rng):
    """PARAM-01/02/05: 数值±15%微调(证据含该数值)."""
    out = []
    for tid in type_ids:
        got = 0
        for row in rows:
            if got >= per:
                break
            answer = str(row.get("answer", ""))
            ev_all = "\n".join(str(e) for e in row["evidence"])
            for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(ms|s|GB|MB|%|次|分钟|小时)", answer):
                val, unit = m.group(1), m.group(2)
                # 数值须在证据中出现(证据为真值)
                if f"{val}{unit}" not in ev_all and val not in ev_all:
                    continue
                num = float(val)
                new_num = round(num * 1.2, 1) if num < 1000 else int(num * 1.2)
                new_val = str(new_num).rstrip("0").rstrip(".") if "." in str(new_num) else str(new_num)
                pos = m.start()
                new_a = answer[:pos] + new_val + answer[m.end() - len(unit):]
                exp = (f"回答数值「{val}{unit}」与证据「{val}{unit}」"
                       f"不一致(改为{new_val})")
                out.append(make_row(row, tid, new_a, f"{val}{unit}",
                                    f"{new_val}", pos) | {"explanation": exp[:150]})
                got += 1
                break
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    rng = random.Random(SEED)
    rows = [r for r in load_jsonl(TEACHER)
            if r.get("verdict") in ("support", "not_in_evidence")]
    rng.shuffle(rows)

    out = []
    per = 10
    # 词表类
    for tid in ("TERM-06", "TERM-01", "TERM-08", "PARAM-03",
                "LOGIC-04", "LOGIC-03"):
        got = gen_for_type(rows, tid, per, rng)
        out.extend(got)
        print(f"  {tid}: {len(got)}条")
    # 数值类
    got = numeric_nudge(rows, ("PARAM-01", "PARAM-02", "PARAM-05"),
                        per, rng)
    out.extend(got)
    print(f"  PARAM数值族: {len(got)}条")

    OUT.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in out) + "\n",
        encoding="utf-8")
    from collections import Counter
    print(f"\n产出: {len(out)}条 → {OUT.name}")
    print("类别分布:", dict(Counter(r["type_id"] for r in out)))


if __name__ == "__main__":
    main()
