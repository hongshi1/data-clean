"""E3-A: ArithExp计数通道(110号Track1, TabVer式COUNT函数执行).

数量型claim('正文提到N/M个')的确定性核验——零训练:
  COUNT执行: 在正文类证据块检索成员提及(同义归一预处理)
  集合比对: claim值N vs 执行值K(Evergreen基数claim ∃=N)
  判定: N≠K→refute(计数明细可审计)
集成: 流水线中quantity claim优先走此通道(确定性>神经).
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass

sys.path.insert(0, ".")

#: 同义归一表(计数前预处理——VIO-07'修改vs更新'的关键)
SYN_NORMALIZE = {
    "修改": "更新", "变更": "更新", "检索": "查询",
    "移除": "删除", "新增": "添加", "展示": "显示",
    "缓存修改": "缓存更新", "平版": "平板",
}


@dataclass
class CountResult:
    claim_value: int
    executed_count: int
    total_claimed: int
    matched_members: list[str]
    missing_members: list[str]
    evidence_used: list[int]


def normalize(text: str) -> str:
    for a, b in SYN_NORMALIZE.items():
        text = text.replace(a, b)
    return text


_CN_NUM = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "零": 0}


def extract_claim_count(claim_text: str) -> tuple[int, int] | None:
    """'数量为N/M'、'提到N/M'、'五项'(中文数字) → (N, M)."""
    s = str(claim_text)
    m = re.search(r"(?:数量为|提到|包含|共)\s*(\d+)\s*/\s*(\d+)", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+)\s*/\s*(\d+)", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    # 中文数字: 'N项功能'(单值——总数=执行侧补)
    m = re.search(r"([一二两三四五六七八九十])\s*(?:项|个|条|种)(?:功能)?", s)
    if m and m.group(1) in _CN_NUM:
        return _CN_NUM[m.group(1)], 0  # M=0表示总数未知(执行侧定)
    return None


def count_mentions(members: list[str], evidences: list[str]
                   ) -> tuple[list[str], list[str]]:
    """COUNT执行: 逐成员在(同义归一后)证据中的提及检索."""
    ev_norm = [normalize(str(e)) for e in evidences]
    ev_all = "\n".join(ev_norm)
    matched, missing = [], []
    for mem in members:
        mem_n = normalize(str(mem).strip())
        if not mem_n or len(mem_n) < 2:
            continue
        if mem_n in ev_all:
            matched.append(str(mem))
        else:
            missing.append(str(mem))
    return matched, missing


def verify_quantity_claim(claim_text: str, question: str,
                          answer: str, evidences: list[str]
                          ) -> CountResult | None:
    """计数通道入口: 非数量claim返回None(走NLI).

    COUNT基准(TabVer式——对清单本体执行):
      claim值( answer说N项) vs 表格证据行数(清单本体实际K行)
      (VIO-06本质: '3.2.1文本说5项但表3仅4行')
    """
    counts = extract_claim_count(answer) or extract_claim_count(claim_text)
    if not counts:
        return None
    n_claimed, total = counts
    if not total:
        # 单值claim('五项'): 总数由表格行数补
        total = 0
    # COUNT执行: 表格类证据的行数(清单本体)
    tbl_evs = [e for e in evidences if "<table" in str(e)[:200]]
    if not tbl_evs:
        return None  # 无表格证据: 数量claim走NLI
    row_counts = []
    for te in tbl_evs:
        rows = re.findall(r"<tr[ >]", str(te))
        n_rows = max(len(rows) - 1, 0)  # 减表头
        if n_rows > 0:
            row_counts.append(n_rows)
    if not row_counts:
        return None
    executed = max(row_counts)  # 最大清单表(功能划分表)
    # 成员提及(诊断补充——缺失明细)
    from algorithms.consistency.member_claims import split_member_claims
    claims = split_member_claims(question, answer)
    members = [c.value for c in claims if c.kind == "enum_member"
               and c.value]
    text_evs = [e for e in evidences if "<table" not in str(e)[:100]]
    matched, missing = count_mentions(members, text_evs) if members \
        else ([], [])
    return CountResult(
        claim_value=n_claimed, executed_count=executed,
        total_claimed=total or executed, matched_members=matched,
        missing_members=missing,
        evidence_used=list(range(1, len(tbl_evs) + 1)))


def judge_count(res: CountResult) -> dict:
    """集合比对判定(TabVer式: 执行值vs claim值)."""
    if res.executed_count != res.claim_value:
        return {
            "relation": "refute",
            "type_id": "TERM-03",
            "explanation": (f"计数核验: answer声称{res.claim_value}/"
                            f"{res.total_claimed}, COUNT执行="
                            f"{res.executed_count}"
                            f"(提及{res.matched_members[:3]}…), "
                            f"数量不一致"),
            "count_detail": {
                "claim": res.claim_value, "executed": res.executed_count,
                "matched": res.matched_members,
                "missing": res.missing_members}}
    return {
        "relation": "support",
        "type_id": None,
        "explanation": (f"计数核验: 声称{res.claim_value}与COUNT执行"
                        f"{res.executed_count}一致"),
        "count_detail": {"claim": res.claim_value,
                         "executed": res.executed_count}}


if __name__ == "__main__":
    import sys as _s
    _s.stdout.reconfigure(encoding="utf-8")
    # 真实案例: VIO-06(3.2.1说5项表3仅4行)
    q = "SQL访问功能包括哪些功能？"
    a = "SQL访问功能包括数据库操作、修改数据、查询数据、逐行获取数据、BLOB数据操作五项功能。"
    evs = [
        "SQL访问功能包括：数据库操作、修改数据、查询数据、逐行获取数据、BLOB数据操作功能，此功能在桌面版、平板版、手持版提供并使用",
        "3.2.1 SQL访问（PZXQ-GN-SQLFW）",
        "<table><tr><td>数据库操作</td></tr><tr><td>修改数据</td></tr><tr><td>查询数据</td></tr><tr><td>逐行获取数据</td></tr></table>",
    ]
    res = verify_quantity_claim(a, q, a, evs)
    if res:
        j = judge_count(res)
        print(f"claim: {res.claim_value}/{res.total_claimed}")
        print(f"COUNT执行: {res.executed_count}")
        print(f"判定: {j['relation']} — {j['explanation'][:80]}")
    else:
        print("非数量claim(走NLI)")
