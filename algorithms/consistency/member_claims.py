"""B阶段升级: Q+R联合成员级claim拆分(方案模块一完整实现).

当前decompose_claims对枚举型answer只出1条语义claim——
'正文提到4/8, 缺失A/B/C/D'应拆: 数量claim + 逐缺失成员claim.
升级策略(方案§3.3'固定格式抽取+问答补全'):
  1. Q侧: 提取主体/属性实体(NER式词段) 作claim主语补全
  2. 数量claim: 'X提到了N/M' 模式
  3. 枚举claim: '缺失/包含/另有'后的顿号列举逐成员成claim
  4. typedclaim: 数值/标识符(复用answer_claims_v2)
每claim带span(answer字符区间, Unicode左闭右开, 方案§3.2).
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass

sys.path.insert(0, ".")
from algorithms.consistency.answer_claims_v2 import (  # noqa: E402
    decompose_claims as typed_decompose)

#: 数量模式: '提到了N/M', '包含N项', '共N个'
_QUANT = re.compile(
    r"(?:提到|包含|列出|有|共)[了]?\s*(\d+)\s*(?:/\s*(\d+))?\s*"
    r"(项|个|条|种|行|处)")
#: 列举引导: '缺失：', '包括'(冒号可选) + 顿号列举
_ENUM_LEAD = re.compile(
    r"(缺失|包括|包含|另有|为|是)[：:]?\s*([^.。]{6,200})")
_SPLIT = re.compile(r"[、,，;；]")
#: 主体提取: Q中'X功能/接口/用例/表'词段
_SUBJECT = re.compile(r"([\u4e00-\u9fa5A-Za-z0-9]{2,12})"
                      r"(?:功能|接口|用例|表格|模块|需求|服务)")


@dataclass
class MemberClaim:
    claim_text: str
    kind: str          # quantity / enum_member / typed / semantic
    span: tuple[int, int] | None
    subject: str = ""  # Q侧补全的主体
    value: str = ""


def q_subject(question: str) -> str:
    m = _SUBJECT.search(str(question))
    return (m.group(0) if m else str(question)[:8])


def split_member_claims(question: str, answer: str) -> list[MemberClaim]:
    """Q+R联合拆分: 数量 + 逐枚举成员 + typed."""
    out: list[MemberClaim] = []
    answer = str(answer)
    subj = q_subject(question)

    # 1. 数量claim
    for m in _QUANT.finditer(answer):
        n, d = m.group(1), m.group(2)
        val = f"{n}/{d}" if d else n
        out.append(MemberClaim(
            claim_text=f"{subj}的数量为{val}",
            kind="quantity", span=(m.start(), m.end()),
            subject=subj, value=val))
        break  # 每answer一条数量claim

    # 2. 枚举成员claim(缺失/包括后的顿号列举)
    for lead in _ENUM_LEAD.finditer(answer):
        items_part = lead.group(2)
        members = [x.strip() for x in _SPLIT.split(items_part)
                   if len(x.strip()) >= 2]
        if len(members) < 2:
            continue
        for mem in members[:12]:
            pos = answer.find(mem, lead.start())
            verb = lead.group(1)
            out.append(MemberClaim(
                claim_text=f"{subj}{verb}{mem}",
                kind="enum_member",
                span=(pos, pos + len(mem)) if pos >= 0 else None,
                subject=subj, value=mem))
        break  # 只处理第一组列举

    # 3. typed claim(数值/标识符/引用, 复用answer_claims_v2)
    for c in typed_decompose(str(question), answer)[:6]:
        if c.kind in ("numeric", "identifier", "quoted"):
            out.append(MemberClaim(
                claim_text=str(c.text)[:80], kind=c.kind,
                span=tuple(c.span) if c.span else None,
                subject=subj, value=str(c.value)))

    # 4. 兜底: 无任何claim时整段语义claim
    if not out:
        out.append(MemberClaim(
            claim_text=answer[:80], kind="semantic",
            span=(0, min(len(answer), 80)), subject=subj))
    return out


if __name__ == "__main__":
    import sys as _s
    _s.stdout.reconfigure(encoding="utf-8")
    # 真实案例测试(用户贴过的QA)
    tests = [
        ("表格「表4 开发工程生成用例描述」列出了14个功能，正文是否全部提到了这些功能？如有缺失请指出。",
         "正文提到了0/14个功能。缺失：开发人员, 概述, 前置条件, 主事件流, 的动作, 开发人员打开软件开发, 在工程中找到, 将用户运行的软件加载到内存中, 在模板工程中新建组件,"),
        ("数据库关闭用例的项目唯一标识符是什么？",
         "数据库关闭能力的项目唯一标识符为PZXQ-GN-SJKCZ-SJKGB。"),
        ("热点数据缓存包括哪些功能？",
         "热点数据缓存包括缓存添加功能、缓存修改功能、缓存查询功能。"),
    ]
    for q, a in tests:
        claims = split_member_claims(q, a)
        print(f"Q: {q[:40]}…")
        print(f"  → {len(claims)} claims:")
        for c in claims:
            print(f"    [{c.kind:12s}] {c.claim_text[:50]} "
                  f"span={c.span}")
        print()
