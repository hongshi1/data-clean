"""E3-B: 文档结构完整性通道(Track 2, 文档级结构索引→跨章节链接核验).

双头NLI流水线在violations-17上漏检的5条结构类失败(VIO-09/13/14/16/17)
本质不是条目内语义矛盾, 而是跨章节结构缺失——本通道用确定性规则
(与E3-A count_channel同哲学: 零LLM/零训练)从elements构建文档结构索引
并执行五项检查:

  结构索引(DocStructureIndex, 从elements构建):
    章节树(heading序列) + 能力清单(「所有能力标识」表+3.2.x节标题)
    + 合格性方法表(表80) + 用例描述表(Use Case表) + 概述声明段落(1.x)

  五项文档级检查(→ StructureFinding列表):
    GJB-04 声明-实现链接: 1.x概述的功能枚举 vs 3.2能力清单(VIO-16)
    GJB-01 合格性覆盖: 3.x需求章节 vs 合格性方法表行(VIO-17)
    GJB-06 E1报警主题: 用例表E1提示词 vs 用例主题词(VIO-13, 与LOGIC-02同源)
    LOGIC-02 用例归属: 概述声称的父能力 vs 所在章节祖先(VIO-14)
    LOGIC-05 方式名称值域: 终端形态token vs 1.x封闭值域, 编辑距离1=错别字(VIO-09)

  路由(verify_structure_claim): question/answer模式→对应结构检查;
  不匹配返回None(该实例走NLI通道). 判定(judge_structure)输出与
  count_channel.judge_count同构: {relation, type_id, explanation, 结构明细}.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field

#: 声明枚举模式: 「X功能包括A、B、C和D。」(1.x概述侧)
CLAIM_RE = re.compile(r"([\u4e00-\u9fffA-Za-z0-9]{2,12}?)功能包括([^。；]{4,90}?)[。；]")
#: 用例表字段
UC_NAME_RE = re.compile(r"Use\s*Case\s*名称[:：]\s*([^,，\n]{2,20})")
#: E1报警模板: 「异常流E1：系统提示X，用例结束。」→ X为信息性内容
E1_ALARM_RE = re.compile(r"异常流E1[:：]\s*系统提示([^,，。;；\n]{2,20})[,，。]")
#: 概述归属模板: 「本用例是Y的扩展用例」
UC_PARENT_RE = re.compile(r"概述[:：]\s*本用例是(.{2,20}?)的扩展用例")
#: 终端形态封闭值域声明: 「提供桌面版、平板版、手持版三种版本」
FORM_DOMAIN_RE = re.compile(r"提供([^。；]{2,40}?)三种版本")

#: 弱义bigram(出现在大量能力名中, 不能作为链接证据——如「日志记录」的
#: 「记录」命中「数据记录」属跨义匹配)
GENERIC_BIGRAMS = frozenset({
    "访问", "数据", "记录", "功能", "管理", "提供", "支持", "服务",
    "系统", "需求", "软件", "接口", "操作",
})


def _norm(s: str) -> str:
    """空白归一(表头/标识中空格不稳定: 'Use case名称'→'Usecase名称')."""
    return re.sub(r"[\s\u3000]+", "", str(s))


def _claim_norm(s: str) -> str:
    """claim侧归一: 「以及/和」连接词统一(问题用'及', 文档用'以及')."""
    return _norm(s).replace("以及", "及")


def _bigrams(s: str) -> set[str]:
    t = re.sub(r"[^\w\u4e00-\u9fff]", "", str(s))
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _edit1(a: str, b: str) -> bool:
    """编辑距离≤1(等长单字符替换或单字符增删)——错别字判定."""
    if a == b:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if abs(len(a) - len(b)) == 1:
        short, long = (a, b) if len(a) < len(b) else (b, a)
        i = j = 0
        skipped = False
        while i < len(short) and j < len(long):
            if short[i] == long[j]:
                i += 1
                j += 1
            elif skipped:
                return False
            else:
                skipped = True
                j += 1
        return True
    return False


@dataclass
class ElementRow:
    """elements表一行(解析/切片产物: heading/paragraph/table/figure)."""
    seq: int
    section: str
    kind: str
    title: str
    text: str
    attrs: dict = field(default_factory=dict)


@dataclass
class StructureFinding:
    """一项文档级结构违例(检查输出, 路由匹配的对象)."""
    check_id: str  # GJB-04 / GJB-01 / GJB-06 / LOGIC-02 / LOGIC-05
    subject: str  # 人可读违例主体
    detail: dict  # 结构明细(可审计: 位置/两侧证据/比对结果)

    def to_dict(self) -> dict:
        return {"check_id": self.check_id, "subject": self.subject,
                "detail": self.detail}


@dataclass
class StructureResult:
    """一条QA实例的结构核验中间产物(与CountResult同位)."""
    route: str  # existence / claim_mention / coverage / e1_alarm / parent / form
    check_id: str | None
    subject: str  # 路由提取的检测对象(功能名/用例名/覆盖声明)
    finding: StructureFinding | None  # None=结构核验通过(support)


@dataclass
class CapabilityTable:
    """「所有能力标识」表(Use case名称|项目唯一标识符|需求描述|方式名称…)."""
    seq: int
    section: str
    capability_names: list[str]
    registry_text: str  # 名称+需求描述(链接判定语料)
    form_tokens: list[str]  # 方式名称列token展开(值域核验用)


@dataclass
class UseCaseTable:
    """用例描述表(Use Case 名称/概述/主事件流/异常流E1/后置条件)."""
    seq: int
    section: str
    name: str
    alarm: str  # E1「系统提示X」的信息性内容X(空=无模板化E1)
    claimed_parent: str  # 概述声称的父能力(空=无归属声明)
    topic_text: str  # 去E1行后的表全文(主题词源)


@dataclass
class DocStructureIndex:
    """文档结构索引: 章节树+功能清单+合格性表+用例表(从elements构建)."""
    doc_name: str
    headings: dict[str, str]  # section → title
    chapter_sections: list[str]  # 3.x顶层需求章节(排序)
    capability_tables: list[CapabilityTable]
    registry_text: str  # 3.2实现侧语料(能力表+3.2.x节标题)
    declaration_claims: list[dict]  # 1.x声明: {group, section, items}
    qualification_rows: list[dict]  # 合格性表: {requirement, section, methods}
    qualification_table_seq: int | None
    qualification_table_no: str  # 文档内表号(如「表80」, 未找到时空串)
    use_cases: list[UseCaseTable]
    form_domain: list[str]  # 1.x声明的终端形态封闭值域

    def top_level_capabilities(self) -> list[str]:
        """3.2.x顶层能力名(标题去ID括号取首段)——权威能力清单的简报视图."""
        out: list[str] = []
        for sec in sorted(self.headings):
            if not re.fullmatch(r"3\.2\.\d+", sec):
                continue
            title = self.headings[sec]
            core = re.sub(r"（[^）]*）", "", title)
            first = re.split(r"[-－]", core)[0]
            if len(first) >= 2:
                out.append(first)
        return out

    def section_capability_names(self, section: str) -> list[str]:
        """章节自身及全部祖先的能力名(标题去编号/ID括号, 按'-'拆分).

        含自身: 能力标识表所在章节的标题即其归属能力(如3.2.1.2的
        「SQL访问-修改数据」); 祖先用于用例归属比对.
        """
        out: list[str] = []
        seen: set[str] = set()
        parts = str(section).split(".")
        for i in range(1, len(parts) + 1):
            sec = ".".join(parts[:i])
            title = self.headings.get(sec, "")
            if not title:
                continue
            core = re.sub(r"（[^）]*）", "", title)
            for p in re.split(r"[-－]", core):
                if len(p) >= 2 and p not in seen:
                    seen.add(p)
                    out.append(p)
        return out


# ══════════ elements加载(sqlite) ══════════

def load_doc_elements(db_path: str, doc_no: str) -> tuple[str, list[ElementRow]]:
    """从开发库读取一份SRS的全部elements(qa_sources.name + elements行)."""
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT name FROM qa_sources WHERE source_id=? AND scene='srs'",
            (str(doc_no),)).fetchone()
        if row is None:
            raise ValueError(f"qa_sources中无SRS文档 source_id={doc_no!r}")
        doc_name = str(row[0])
        raw = conn.execute(
            "SELECT seq, section, kind, title, text, attrs FROM elements "
            "WHERE source_id=(SELECT id FROM qa_sources WHERE source_id=?) "
            "ORDER BY seq", (str(doc_no),)).fetchall()
    finally:
        conn.close()
    elements = [ElementRow(r[0], str(r[1] or ""), str(r[2] or ""),
                           str(r[3] or ""), str(r[4] or ""),
                           json.loads(r[5]) if r[5] and r[5] != "{}" else {})
                for r in raw]
    return doc_name, elements


# ══════════ 结构索引构建 ══════════

def _table_headers(el: ElementRow) -> list[str]:
    return [_norm(h) for h in el.attrs.get("headers", [])]


def _table_rows(el: ElementRow, headers: list[str]) -> list[list[str]]:
    rows = el.attrs.get("rows", [])
    if rows and [_norm(str(c)) for c in rows[0]] == headers:
        rows = rows[1:]  # 首行重复表头(解析器行为)
    return rows


def _capability_table(el: ElementRow) -> CapabilityTable | None:
    """「所有能力标识」表识别: 表头含「项目唯一标识符」."""
    headers = _table_headers(el)
    if "项目唯一标识符" not in headers or "Usecase名称" not in headers:
        return None
    name_i = headers.index("Usecase名称")
    desc_i = headers.index("需求描述") if "需求描述" in headers else None
    form_i = headers.index("方式名称") if "方式名称" in headers else None
    names: list[str] = []
    reg_parts: list[str] = []
    form_tokens: list[str] = []
    for row in _table_rows(el, headers):
        cells = [str(c) for c in row]
        if len(cells) <= name_i or not _norm(cells[name_i]):
            continue
        names.append(_norm(cells[name_i]))
        reg_parts.append(cells[name_i])
        if desc_i is not None and len(cells) > desc_i:
            reg_parts.append(cells[desc_i])
        if form_i is not None and len(cells) > form_i:
            form_tokens.extend(
                t.strip() for t in re.split(r"[、,，/]", cells[form_i])
                if t.strip())
    return CapabilityTable(el.seq, el.section, names,
                           _norm("\n".join(reg_parts)), form_tokens)


def _use_case_table(el: ElementRow) -> UseCaseTable | None:
    nm = UC_NAME_RE.search(el.text)
    if not nm:
        return None
    name = nm.group(1).strip()
    e1 = E1_ALARM_RE.search(el.text)
    pm = UC_PARENT_RE.search(el.text)
    topic = el.text.replace(e1.group(0), "") if e1 else el.text
    return UseCaseTable(el.seq, el.section, name,
                        e1.group(1).strip() if e1 else "",
                        pm.group(1).strip() if pm else "",
                        topic)


def _declaration_claims(elements: list[ElementRow]) -> list[dict]:
    """1.x概述侧的功能枚举声明: {group, section, items}."""
    claims: list[dict] = []
    for el in elements:
        if el.kind != "paragraph" or not el.section.startswith("1."):
            continue
        for m in CLAIM_RE.finditer(el.text):
            group, items_str = m.group(1), m.group(2)
            items = [x for x in re.split(r"[、]", items_str) if x.strip()]
            if items:  # 末项内含「和」连接词再拆
                sub = re.split(r"和", items[-1])
                items = items[:-1] + sub if len(sub) > 1 else items
            items = [_norm(x).removesuffix("功能")
                     for x in items if len(_norm(x)) >= 2]
            if len(items) >= 2:
                claims.append({"group": group, "section": el.section,
                               "items": items})
    return claims


def _qualification_rows(elements: list[ElementRow]
                        ) -> tuple[list[dict], int | None, str]:
    """合格性方法表(表头含「合格性」): 行 + 元素seq + 文档内表号(表N)."""
    for pos, el in enumerate(elements):
        if el.kind != "table":
            continue
        headers = _table_headers(el)
        if not any("合格性" in h for h in headers):
            continue
        sec_i = next((i for i, h in enumerate(headers) if "章节" in h), None)
        rows = _table_rows(el, headers)
        out = []
        for row in rows:
            cells = [str(c) for c in row]
            if len(cells) < 2:
                continue
            out.append({"requirement": cells[0],
                        "section": cells[sec_i] if sec_i is not None
                        and len(cells) > sec_i else "",
                        "methods": cells[2] if len(cells) > 2 else ""})
        if out:
            table_no = ""
            for nxt in elements[pos + 1:pos + 4]:  # 表题紧随表后(「表80 …」)
                m = re.match(r"\s*表(\d+)", nxt.text)
                if m:
                    table_no = f"表{m.group(1)}"
                    break
            return out, el.seq, table_no
    return [], None, ""


def _form_domain(elements: list[ElementRow]) -> list[str]:
    """1.x声明的终端形态封闭值域: 「提供桌面版、平板版、手持版三种版本」."""
    domain: set[str] = set()
    for el in elements:
        if el.kind != "paragraph" or not el.section.startswith("1."):
            continue
        for m in FORM_DOMAIN_RE.finditer(el.text):
            for tok in re.split(r"[、,，]", m.group(1)):
                tok = tok.strip().removesuffix("版")
                if len(tok) >= 2:
                    domain.add(tok)
    return sorted(domain)


def build_doc_index(elements: list[ElementRow],
                    doc_name: str = "") -> DocStructureIndex:
    """从elements构建文档结构索引(章节树+功能清单+合格性表+用例表)."""
    headings = {el.section: el.title for el in elements
                if el.kind == "heading" and el.section}
    chapter_sections = sorted(
        (s for s in headings if re.fullmatch(r"3\.\d+", s)),
        key=lambda s: int(s.split(".")[1]))
    cap_tables = [t for t in (_capability_table(el) for el in elements
                              if el.kind == "table") if t]
    registry_parts = [t.registry_text for t in cap_tables]
    registry_parts.extend(title for sec, title in headings.items()
                          if sec.startswith("3."))
    use_cases = [u for u in (_use_case_table(el) for el in elements
                             if el.kind == "table") if u]
    qual_rows, qual_seq, qual_no = _qualification_rows(elements)
    return DocStructureIndex(
        doc_name=doc_name, headings=headings,
        chapter_sections=chapter_sections, capability_tables=cap_tables,
        registry_text=_norm("\n".join(registry_parts)),
        declaration_claims=_declaration_claims(elements),
        qualification_rows=qual_rows, qualification_table_seq=qual_seq,
        qualification_table_no=qual_no,
        use_cases=use_cases, form_domain=_form_domain(elements))


# ══════════ 五项文档级检查 ══════════

def _linked(item: str, index: DocStructureIndex) -> bool:
    """声明项与3.2实现侧的链接判定: 子串(强)或非弱义bigram重叠(弱).

    「访问审计以及日志记录」: 整串与分件(访问审计/日志记录)均不在注册表,
    且非弱义bigram(审计/日志)无命中 → 未链接; 弱义「记录」命中
    「数据记录」不计为证据(跨义词).
    """
    it = _norm(item)
    if it and it in index.registry_text:
        return True
    components = [c for c in re.split(r"以及|和|及|与", it) if len(c) >= 2]
    for comp in components:
        if comp in index.registry_text:
            return True
        strong = {b for b in _bigrams(comp) if b not in GENERIC_BIGRAMS}
        if strong & _bigrams(index.registry_text):
            return True
    return False


def check_declaration_implementation(
        index: DocStructureIndex) -> list[StructureFinding]:
    """GJB-04: 1.x声称的功能在3.2能力清单是否存在(声明-实现链接)."""
    findings: list[StructureFinding] = []
    for claim in index.declaration_claims:
        for item in claim["items"]:
            if item and item in _norm(index.doc_name):
                continue  # 以系统自身命名的声明不是能力条目
            if _linked(item, index):
                continue
            findings.append(StructureFinding(
                "GJB-04", item,
                {"claim": item, "declared_in": claim["section"],
                 "claim_group": f"{claim['group']}功能",
                 "registry_top_capabilities": index.top_level_capabilities(),
                 "registry_capability_count": len({
                     n for t in index.capability_tables
                     for n in t.capability_names}),
                 "registry_table_sections": [t.section
                                             for t in index.capability_tables]}))
    return findings


def check_qualification_coverage(
        index: DocStructureIndex) -> list[StructureFinding]:
    """GJB-01: 3.x需求章节 vs 合格性方法表行(覆盖缺口)."""
    if not index.qualification_rows:
        return []
    covered = {_norm(r["section"]) for r in index.qualification_rows}
    uncovered = [c for c in index.chapter_sections
                 if not any(cov == c or cov.startswith(c + ".")
                            for cov in covered)]
    if not uncovered:
        return []
    q_label = index.qualification_table_no or \
        f"elements[{index.qualification_table_seq}]"
    return [StructureFinding(
        "GJB-01", f"合格性覆盖缺口({len(uncovered)}/{len(index.chapter_sections)}章)",
        {"covered_sections": sorted(covered),
         "uncovered_sections": uncovered,
         "chapter_sections": index.chapter_sections,
         "qualification_table": q_label,
         "qualification_table_seq": index.qualification_table_seq,
         "qualification_rows": index.qualification_rows})]


def check_e1_alarm_topic(index: DocStructureIndex) -> list[StructureFinding]:
    """GJB-06: E1报警内容与用例主题(名称/概述/主事件流)的内容词重合.

    模板字段归属错误(从其他用例复制的E1): 报警词的bigram与
    去E1后的用例表全文无任何重合 → 错位(VIO-13: 缓存更新的
    「系统提示初始化」与缓存/更新/sql主题无重合).
    """
    findings: list[StructureFinding] = []
    for uc in index.use_cases:
        if not uc.alarm:
            continue
        if _bigrams(uc.alarm) & _bigrams(uc.topic_text):
            continue
        findings.append(StructureFinding(
            "GJB-06", f"{uc.name}的E1报警「{uc.alarm}」",
            {"use_case": uc.name, "section": uc.section,
             "e1_alarm": uc.alarm, "table_seq": uc.seq,
             "topic_source": "用例名称+概述+主事件流(去E1行)",
             "alt_type": "LOGIC-02"}))
    return findings


def check_usecase_parent(index: DocStructureIndex) -> list[StructureFinding]:
    """LOGIC-02: 概述归属(「本用例是Y的扩展用例」) vs 所在章节(含祖先)能力."""
    findings: list[StructureFinding] = []
    for uc in index.use_cases:
        if not uc.claimed_parent:
            continue
        names = index.section_capability_names(uc.section)
        if _norm(uc.claimed_parent) in {_norm(a) for a in names}:
            continue
        findings.append(StructureFinding(
            "LOGIC-02", f"{uc.name}归属「{uc.claimed_parent}」",
            {"use_case": uc.name, "section": uc.section,
             "claimed_parent": uc.claimed_parent,
             "actual_sections": names, "table_seq": uc.seq}))
    return findings


def check_form_value_domain(index: DocStructureIndex) -> list[StructureFinding]:
    """LOGIC-05: 方式名称token vs 1.x封闭值域(编辑距离1=错别字)."""
    if not index.form_domain:
        return []
    domain = set(index.form_domain)
    occurrences: dict[str, list[dict]] = {}
    for table in index.capability_tables:
        parts = index.section_capability_names(table.section)
        for row_i, token in enumerate(table.form_tokens):
            if token in domain:
                continue
            near = [d for d in sorted(domain) if _edit1(token, d)]
            if not near:
                continue  # 全新形态值(非错别字)不在本检查范围
            occurrences.setdefault(token, []).append({
                "table_seq": table.seq, "table_section": table.section,
                "capability_parts": parts, "row_index": row_i,
                "expected": near[0]})
    return [StructureFinding(
        "LOGIC-05", f"方式名称「{tok}」",
        {"value": tok, "domain": sorted(domain),
         "occurrences": occ, "n_occurrences": len(occ)})
            for tok, occ in sorted(occurrences.items())]


def run_structure_checks(index: DocStructureIndex) -> list[StructureFinding]:
    """执行全部五项文档级结构检查(每文档一次, 供逐QA路由)."""
    return (check_declaration_implementation(index)
            + check_qualification_coverage(index)
            + check_e1_alarm_topic(index)
            + check_usecase_parent(index)
            + check_form_value_domain(index))


# ══════════ QA路由与判定 ══════════

def _finding_by_subject(findings: list[StructureFinding], target: str,
                        check_id: str | None = None
                        ) -> StructureFinding | None:
    """按subject/claim匹配文档级finding(可限定检查类型).

    路由①(功能存在性)必须限定GJB-04——否则用例归属类finding的
    subject包含功能名时会被误路由.
    """
    pool = [f for f in findings if check_id is None or f.check_id == check_id]
    t = _claim_norm(target)
    for f in pool:
        if _claim_norm(f.subject) == t or _claim_norm(f.detail.get(
                "claim", "")) == t:
            return f
    for f in pool:  # 包含匹配兜底(双向)
        s = _claim_norm(f.subject)
        c = _claim_norm(str(f.detail.get("claim", "")))
        if (len(t) >= 4 and (t in s or t in c)) or (len(s) >= 4 and s in t):
            return f
    return None


def _uc_finding(findings: list[StructureFinding], check_id: str,
                name: str) -> StructureFinding | None:
    n = _norm(name)
    for f in findings:
        if f.check_id != check_id:
            continue
        if n and n in _norm(f.detail.get("use_case", "")):
            return f
    return None


def verify_structure_claim(question: str, answer: str,
                           findings: list[StructureFinding],
                           index: DocStructureIndex
                           ) -> StructureResult | None:
    """结构通道路由: question/answer模式→对应结构检查.

    非结构类claim返回None(走NLI); 匹配且无违例→support型StructureResult;
    匹配但检测对象在文档中不存在(无从核验)→None.
    """
    q, a = str(question), str(answer)
    # ① 功能存在性: 「是否提供X功能?」(VIO-16) — 仅匹配GJB-04声明链接违例
    if "是否提供" in q:
        m = re.search(r"是否提供(.{2,24}?)功能", q)
        if m:
            x = m.group(1)
            f = _finding_by_subject(findings, x, "GJB-04")
            if f:
                return StructureResult("existence", f.check_id, x, f)
            if _linked(x, index):
                return StructureResult("existence", None, x, None)
            return None  # 文档未提及该功能(声明与实现侧均无)→走NLI
    # ② 能力断言提及未链接功能: answer把1.x声明纳入能力需求(VIO-08/16)
    for f in findings:
        if f.check_id != "GJB-04":
            continue
        if _claim_norm(f.detail.get("claim", "")) in _claim_norm(a):
            return StructureResult("claim_mention", "GJB-04",
                                   f.detail["claim"], f)
    # ③ 合格性全覆盖断言: 「所有/全部…合格性」(VIO-17)
    if ("合格性" in q or "合格性" in a) and any(
            w in q + a for w in ("所有", "全部", "均", "都")):
        f = next((x for x in findings if x.check_id == "GJB-01"), None)
        if f:
            return StructureResult("coverage", "GJB-01", "合格性全覆盖", f)
        return StructureResult("coverage", None, "合格性全覆盖", None)
    # ④ 用例异常提示: 「X用例发生异常时…提示」(VIO-13)
    if "用例" in q and ("异常" in q or "异常" in a):
        m = re.search(r"^(.{2,16}?)用例", q)
        if m:
            name = m.group(1).strip()
            f = _uc_finding(findings, "GJB-06", name)
            if f:
                return StructureResult("e1_alarm", "GJB-06", name, f)
            uc = next((u for u in index.use_cases
                       if _norm(name) in _norm(u.name)), None)
            if uc is not None and uc.alarm:
                return StructureResult("e1_alarm", None, name, None)
            return None  # 用例未知或无模板化E1→走NLI
    # ⑤ 用例归属: 「X用例属于哪个功能的扩展用例」(VIO-14)
    if "扩展用例" in q and ("属于" in q or "哪个功能" in q):
        m = re.search(r"^(.{2,20}?)用例属于", q)
        if m:
            names = [n.strip() for n in re.split(r"和", m.group(1))
                     if len(n.strip()) >= 2]
            for name in names:
                f = _uc_finding(findings, "LOGIC-02", name)
                if f:
                    return StructureResult("parent", "LOGIC-02", name, f)
            known = [n for n in names if any(_norm(n) in _norm(u.name)
                                             for u in index.use_cases)]
            if known:
                return StructureResult("parent", None, known[0], None)
    # ⑥ 方式名称(终端形态): 「X功能以哪些方式名称提供」(VIO-09)
    if "方式名称" in q or "终端形态" in q:
        m = re.search(r"^(.{2,12}?)功能", q)
        if m:
            cap = m.group(1)
            for f in findings:
                if f.check_id != "LOGIC-05":
                    continue
                hits = [o for o in f.detail.get("occurrences", [])
                        if _norm(cap) in _norm("".join(
                            o.get("capability_parts", [])))]
                if hits:
                    return StructureResult("form", "LOGIC-05", cap, f)
            known = any(_norm(cap) in _norm("".join(
                index.section_capability_names(t.section)))
                for t in index.capability_tables)
            if known:
                return StructureResult("form", None, cap, None)
    return None


_EXPLAIN = {
    "GJB-04": ("结构核验: 声明-实现链接缺失——[{subject}]在{where}被声明"
               "({group}), 但3.2权威能力清单(表2及3.2.x节, 共{ncap}项:"
               "{caps})无对应能力条目"),
    "GJB-01": ("结构核验: 合格性覆盖缺口——answer声称全部需求均有合格性"
               "方法, 但{qtable}仅{qrows}行、覆盖{covered}, "
               "{n_unc}个需求章节无合格性方法: {unc}"),
    "GJB-06": ("结构核验: E1报警要素与用例主题错位——用例[{uc}]"
               "({sec})的E1为「系统提示{alarm}」, 该提示词与用例主题"
               "(名称/概述/主事件流)无内容词重合, 疑似从其他用例复制的"
               "错位模板字段"),
    "LOGIC-02": ("结构核验: 用例归属错误——用例[{uc}]({sec})概述声称是"
                 "「{claimed}」的扩展用例, 但其所在章节(含祖先)的能力为"
                 "{actual}"),
    "LOGIC-05": ("结构核验: 方式名称值域冲突——{n}处能力标识表的"
                 "方式名称列出现「{value}」, 不在文档声明的终端形态值域"
                 "{domain}内, 与「{expected}」编辑距离1(错别字)"),
}


def judge_structure(res: StructureResult) -> dict:
    """结构通道判定(与judge_count同构): {relation, type_id, explanation, 结构明细}."""
    if res.finding is None:
        return {
            "relation": "support", "type_id": None,
            "explanation": f"结构核验通过: [{res.subject}]与文档结构索引"
                           f"无违例(路由={res.route})",
            "structure_detail": {"route": res.route, "subject": res.subject,
                                 "finding": None}}
    f = res.finding
    d = f.detail
    if f.check_id == "GJB-04":
        expl = _EXPLAIN["GJB-04"].format(
            subject=d["claim"], where=d["declared_in"],
            group=d["claim_group"],
            ncap=d.get("registry_capability_count", 0),
            caps="、".join(d.get("registry_top_capabilities", [])))
    elif f.check_id == "GJB-01":
        expl = _EXPLAIN["GJB-01"].format(
            qtable=d.get("qualification_table", "合格性表"),
            qrows=len(d["qualification_rows"]),
            covered="、".join(d["covered_sections"]),
            n_unc=len(d["uncovered_sections"]),
            unc="、".join(d["uncovered_sections"][:8])
            + ("…" if len(d["uncovered_sections"]) > 8 else ""))
    elif f.check_id == "GJB-06":
        expl = _EXPLAIN["GJB-06"].format(
            uc=d["use_case"], sec=d["section"], alarm=d["e1_alarm"])
    elif f.check_id == "LOGIC-02":
        expl = _EXPLAIN["LOGIC-02"].format(
            uc=d["use_case"], sec=d["section"], claimed=d["claimed_parent"],
            actual="、".join(d["actual_sections"]))
    else:
        occ = d.get("occurrences", [])
        expl = _EXPLAIN["LOGIC-05"].format(
            n=d.get("n_occurrences", len(occ)), value=d["value"],
            domain="、".join(d["domain"]),
            expected=occ[0]["expected"] if occ else "?")
    return {
        "relation": "refute", "type_id": f.check_id,
        "explanation": expl,
        "structure_detail": {"route": res.route, "subject": res.subject,
                             "finding": f.to_dict()}}


if __name__ == "__main__":
    import sys as _s
    _s.stdout.reconfigure(encoding="utf-8")
    # 冒烟: 直接对开发库文档04跑五项检查(真实违例应被检出)
    _name, _els = load_doc_elements(
        "deploy/nkuDataProject/backend/srs_dev.db", "04")
    _idx = build_doc_index(_els, _name)
    for _f in run_structure_checks(_idx):
        print(f"[{_f.check_id:>8s}] {_f.subject}")
