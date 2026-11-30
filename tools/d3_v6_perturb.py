"""v6 refute augmentation: typed corruption operators on support rows.

背景(M161 v5负结果诊断):
  violations17需要7类矛盾, v5训练集 refute 219条 集中于 enum/party/
  chapter/numeric 4类(e5_minimal_pairs的repair方向), 而 identifier 仅1条,
  exception_template/document_name/function_coverage/qualification_coverage
  零覆盖. 模型refute检出=训练记忆(4/17条见过的), 泛化为零.

v6补类型(本脚本, 程序化可审计, 不依赖LLM):
  identifier_break     ~40条  模拟VIO-02/03/04/05: PZXQ ID段交换/颠倒
  enumeration_break    ~40条  模拟VIO-06/07: 枚举成员替换/数量词错位
  traceability_break   ~11条  模拟VIO-10/11: 章节号改不存在的锚点
  document_name_break  ~15条  模拟VIO-15: 服务/文档名互换

每条产物: verdict=refute, issues=[{quote, span, reason}]
验证: 破坏后的ID/成员/章节/名称 不出现在evidence中(确保真矛盾).

用法:
  python tools/d3_v6_perturb.py \
    [--gated data/gjb_438c/distillation/d3_train_v3f_gated.jsonl] \
    [--out data/gjb_438c/distillation/d3_v6_refute_aug.jsonl]
"""
from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
GATED = BASE / "data/gjb_438c/distillation/d3_train_v3f_gated.jsonl"
#: 基底用教师标签全池(support 370行>gated 274, 含ID 99行/章节57行,
#: gate质量闸门会砍掉可用破坏点, 增强行自带程序化验证不需要gate)
TEACHER = (BASE / "data/gjb_438c/distillation/d3_teacher_labels_v1.jsonl")
OUT = (BASE / "data/gjb_438c/distillation/d3_v6_refute_aug.jsonl")

SEED = 42
ID_RE = re.compile(r"PZXQ-[A-Z]{2,6}(?:-[A-Z0-9]{2,10}){1,3}")
CHAPTER_RE = re.compile(r"\d+\.\d+(?:\.\d+)*(?:\s*[a-z]\)?)?")
DOC_NAMES = (
    "数据获取转换分系统", "界面集成框架软件", "服务集成框架软件",
    "数据统一访问服务", "软件部署管理", "运行支撑服务", "报文处理服务",
    "数据运行维护管理", "数据同步共享服务", "动态名录", "语音综合处理",
    "文电处理终端", "统一传输服务终端", "流媒体传输服务",
)
#: 数量词模式("五项功能"/"3种方式"/"两项要求")
QUANT_RE = re.compile(
    r"([0-9一二三四五六七八九十百]+)\s*(项|种|个|条|类|方面|次|层)")
_CN_NUM = "零一二三四五六七八九十"
#: 数量词安全变体(±1; 百/组合数字跳过)
_CN_NUM_MAP = {c: i for i, c in enumerate(_CN_NUM)}


def _quant_variant(num_str: str) -> str | None:
    """数量词±1的错位变体(VIO-06模式: '5项'而表仅4行). 返回None=不可变."""
    if num_str.isdigit():
        n = int(num_str)
        if 0 < n < 99:
            return str(n + 1)
        return None
    if len(num_str) == 1 and num_str in _CN_NUM_MAP:
        n = _CN_NUM_MAP[num_str]
        if 0 < n < 10:
            return _CN_NUM[n + 1]
    return None


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def ev_text(row: dict) -> str:
    return "\n".join(str(e) for e in row.get("evidence", []))


def _ev_ref_of(row: dict, needles: list[str]) -> str | None:
    """第一个包含needle的evidence索引 → 'ev-N'; 全部找不到返回None.

    用作issues.evidence_ref(须指向真实包含正确值的证据块——
    100号spec: 引用要过faithful闸门, 不合格的引用降权).
    """
    for needle in needles:
        if not needle:
            continue
        for idx, e in enumerate(row.get("evidence", []), 1):
            if needle in str(e):
                return f"ev-{idx}"
    return None


#: 算子→rule_id(与gated集的LOGIC-02风格对齐, V6后缀标记来源)
RULE_IDS = {
    "ID": "ID-BIND-V6",
    "ENUM": "ENUM-MISMATCH-V6",
    "TRACE": "TRACE-BROKEN-V6",
    "DOCNAME": "DOC-NAME-V6",
}


def make_aug_row(row: dict, op: str, variant: int, new_answer: str,
                 quote: str, start: int, end: int,
                 reason: str, ev_ref: str | None) -> dict | None:
    """构造refute增强行(训练脚本_target_message要求的5字段issues).

    variant: 同一原行的第几个变体(0起)——避免多变体instance_id同名
    被下游去重静默丢弃.
    """
    if ev_ref is None:
        return None  # 找不到忠实证据引用, 放弃该破坏
    return {
        "corpus": row.get("corpus", ""),
        "instance_id": f"{row['instance_id']}-V6{op}-{variant}",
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
        "source": f"v6_perturb_{op}",
    }


# ── 算子1: identifier_break (VIO-02/03/04/05模式) ──────────────

def identifier_break(rows: list[dict], rng: random.Random,
                     target: int = 40) -> list[dict]:
    """answer里的每个PZXQ ID都可做段级破坏: 尾段/中段互换, 或双段顺序颠倒.

    每行允许多个变体(不同ID位置), 上限2条/行防过拟合基底.
    """
    out: list[dict] = []
    for row in rows:
        if len(out) >= target:
            break
        ans = str(row["answer"])
        ev = ev_text(row)
        n_variants = 0
        for m in ID_RE.finditer(ans):
            if n_variants >= 2 or len(out) >= target:
                break
            if m.group() not in ev:
                continue  # answer的ID须真实存在于evidence(否则原行非support)
            old_id = m.group()
            # evidence里的其他ID池(sorted: set迭代序依赖PYTHONHASHSEED,
            # 须固定序否则rng路径进程间漂移→不可复现)
            ev_ids = sorted(i for i in set(ID_RE.findall(ev))
                            if i != old_id)
            parts = old_id.split("-")  # e.g. PZXQ GN SQLFW SJKGB
            new_id = None
            mode = ""
            if len(parts) >= 4 and ev_ids:
                # (a) 尾段换成其他ID的尾段 (VIO-02: 表4 SJKGBGN vs 节标题SJKGB)
                donor = rng.choice(ev_ids).split("-")
                if len(donor) >= 2 and donor[-1] != parts[-1]:
                    new_id = "-".join(parts[:-1] + [donor[-1]])
                    mode = "id_tail_swap"
                # (b) 双段顺序颠倒 (VIO-04: DMSC-DXHFW vs DXHFW-DMSC)
                elif parts[-1] != parts[-2]:
                    new_id = "-".join(parts[:-2] + [parts[-1], parts[-2]])
                    mode = "id_segment_flip"
            elif len(parts) >= 4 and parts[-1] != parts[-2]:
                new_id = "-".join(parts[:-2] + [parts[-1], parts[-2]])
                mode = "id_segment_flip"
            if not new_id and len(parts) >= 2:
                # (c) 尾段字符级变异 (VIO-05: BLOBSJCZ段缺失/错置形态),
                #     最后一字母后移一位——evidence中必然不存在
                tail = parts[-1]
                if tail.isalpha():
                    ch = chr(ord(tail[-1]) + 1)
                    new_id = "-".join(parts[:-1] + [tail[:-1] + ch])
                    mode = "id_char_mutate"
            if not new_id or new_id == old_id or new_id in ev:
                continue
            start = m.start()
            new_answer = ans[:start] + new_id + ans[m.end():]
            aug = make_aug_row(
                row, "ID", n_variants, new_answer, new_id,
                start, start + len(new_id),
                f"标识符错误: {old_id} → {new_id} ({mode}), 证据中不存在该ID",
                _ev_ref_of(row, [old_id]))
            if aug:
                out.append(aug)
                n_variants += 1
    return out


# ── 算子2: enumeration_break (VIO-06/07模式) ──────────────────

def _enum_members(text: str) -> list[str]:
    """顿号/逗号列举的成员(≥2字的名词段)."""
    segs = re.split(r"[、，,]", text)
    return [s.strip("。；;：: ") for s in segs
            if len(s.strip()) >= 2 and not s.strip().isdigit()]


def enumeration_break(rows: list[dict], rng: random.Random,
                      target: int = 40) -> list[dict]:
    """两类破坏: (a)枚举成员替换(措辞匹配时) (b)数量词±1错位(VIO-06模式).

    (b)不依赖成员与evidence的措辞匹配——narrative语料主通路.
    """
    # 成员词池: 全体answer的枚举成员(供替换用)
    member_pool: list[str] = []
    for row in rows:
        member_pool.extend(
            m for m in _enum_members(str(row.get("answer", "")))[:3]
            if len(m) >= 3)
    out: list[dict] = []
    for row in rows:
        if len(out) >= target:
            break
        ans = str(row.get("answer", ""))
        ev = ev_text(row)
        n_variants = 0

        # (b) 数量词错位: "五项功能"→"六项功能"(表里实际5行)
        for qm in QUANT_RE.finditer(ans):
            if n_variants >= 2 or len(out) >= target:
                break
            new_num = _quant_variant(qm.group(1))
            if not new_num or new_num == qm.group(1):
                continue
            new_word = new_num + qm.group(2)
            if new_word in ev:
                continue  # 新数量恰与证据一致则非矛盾
            new_answer = (ans[:qm.start()] + new_word
                          + ans[qm.end():])
            needles = ([qm.group(), qm.group(2)]
                       + _enum_members(ans)[:3])
            aug = make_aug_row(
                row, "ENUM", n_variants, new_answer, new_word,
                qm.start(), qm.start() + len(new_word),
                f"数量错位: 「{qm.group(1)}{qm.group(2)}」→「{new_word}」, "
                f"证据中的实际条目数与{new_num}不符",
                _ev_ref_of(row, needles))
            if aug:
                out.append(aug)
                n_variants += 1
            break  # 每行数量词只破坏一次

        # (a) 枚举成员替换(措辞与证据匹配时)
        members = _enum_members(ans)
        if len(members) < 2 or n_variants >= 2:
            continue
        cand = [i for i, m in enumerate(members)
                if len(m) >= 3 and m in ev and ans.count(m) == 1]
        rng.shuffle(cand)
        for idx in cand:
            if n_variants >= 2 or len(out) >= target:
                break
            old = members[idx]
            repl = None
            for _ in range(30):
                cand_r = rng.choice(member_pool)
                if (cand_r not in ev and cand_r != old
                        and len(cand_r) >= 3 and cand_r not in ans):
                    repl = cand_r
                    break
            if not repl:
                continue
            pos = ans.find(old)
            if pos < 0:
                continue
            new_answer = ans[:pos] + repl + ans[pos + len(old):]
            aug = make_aug_row(
                row, "ENUM", n_variants, new_answer, repl,
                pos, pos + len(repl),
                f"枚举成员错误: 「{old}」→「{repl}」, 证据中的列表无此成员",
                _ev_ref_of(row, [old]))
            if aug:
                out.append(aug)
                n_variants += 1
    return out


# ── 算子3: traceability_break (VIO-10/11模式) ─────────────────

def traceability_break(rows: list[dict], rng: random.Random,
                       target: int = 12) -> list[dict]:
    """章节号改成不存在的锚点(末段.99 / 互换)."""
    out: list[dict] = []
    for row in rows:
        if len(out) >= target:
            break
        ans = str(row["answer"])
        ev = ev_text(row)
        for m in CHAPTER_RE.finditer(ans):
            ref = m.group().rstrip()
            if ref in ev and ref.count(".") >= 1:
                # 末段改成99(VIO-11: 指向不存在的3.2.1.7节)
                parts = ref.split(".")
                parts[-1] = "99"
                new_ref = ".".join(parts)
                if new_ref in ev:
                    continue
                new_answer = (ans[:m.start()] + new_ref
                              + ans[m.end():])
                aug = make_aug_row(
                    row, "TRACE", 0, new_answer, new_ref,
                    m.start(), m.start() + len(new_ref),
                    f"追溯锚点失效: {ref} → {new_ref}, 证据中无此章节",
                    _ev_ref_of(row, [ref]))
                if aug:
                    out.append(aug)
                break
    return out


# ── 算子4: document_name_break (VIO-15模式) ───────────────────

def document_name_break(rows: list[dict], rng: random.Random,
                        target: int = 15) -> list[dict]:
    """answer中的服务/文档名替换成另一文档名(证据中不存在), 每行所有hit."""
    out: list[dict] = []
    for row in rows:
        if len(out) >= target:
            break
        ans = str(row["answer"])
        ev = ev_text(row)
        n_variants = 0
        for hit in DOC_NAMES:
            if n_variants >= 2 or len(out) >= target:
                break
            if hit not in ans or hit not in ev or ans.count(hit) != 1:
                continue
            # 替换名: 不在evidence且与hit不同
            repl = next((n for n in DOC_NAMES
                         if n != hit and n not in ev and n not in ans), None)
            if not repl:
                continue
            pos = ans.find(hit)
            new_answer = ans[:pos] + repl + ans[pos + len(hit):]
            aug = make_aug_row(
                row, "DOCNAME", n_variants, new_answer, repl,
                pos, pos + len(repl),
                f"文档名错误: 「{hit}」→「{repl}」, 证据所属文档为{hit}",
                _ev_ref_of(row, [hit]))
            if aug:
                out.append(aug)
                n_variants += 1
    return out


def main() -> None:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, default=TEACHER,
                        help="support基底池(默认教师标签全池)")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--limit-per-op", type=int, default=0,
                        help="每算子条数上限(0=默认target; 冒烟测试用)")
    args = parser.parse_args()

    rng = random.Random(args.seed)
    pool = load_jsonl(args.base)
    support = [r for r in pool if r.get("verdict") == "support"]
    print(f"base={args.base.name} n={len(pool)} support基底={len(support)}")

    targets = {"ID": 40, "ENUM": 40, "TRACE": 30, "DOCNAME": 15}
    if args.limit_per_op:
        targets = {k: args.limit_per_op for k in targets}

    augs = (identifier_break(support, rng, targets["ID"])
            + enumeration_break(support, rng, targets["ENUM"])
            + traceability_break(support, rng, targets["TRACE"])
            + document_name_break(support, rng, targets["DOCNAME"]))

    # 去重(同一原行可能被多算子命中——保留每(原行,算子)一条)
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
    # 负完整性检查: 全部refute且破坏物不在证据内
    bad = [r for r in uniq if r["verdict"] != "refute"
           or r["issues"][0]["quote"] in ev_text(r)]
    print(f"integrity: {len(bad)} bad rows")


if __name__ == "__main__":
    main()
