"""D2-v2: GLM按40类定义生成增强样本(类别头覆盖扩充).

当前8/40类覆盖 → 目标30+类. 按方案§6表15'对正确回答局部修改':
从teacher底座采样, GLM按指定类别的定义+正例生成矛盾answer,
闸门校验后入训练集(金标与测试集不参与——防泄漏).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")
from algorithms.consistency.dual_head_nli import Taxonomy  # noqa: E402

BASE = Path(".")
TEACHER = BASE / "data/gjb_438c/distillation/d3_teacher_labels_v1.jsonl"
TAX = Taxonomy.load()
CACHE = BASE / "data/llm_cache/dh_typegen.jsonl"
OUT = BASE / "data/gjb_438c/distillation/nli_typegen_aug.jsonl"
SEED = 42

#: 优先扩充的类别(金标已覆盖8类之外的高频可生成类)
TARGET_TYPES = [
    "TERM-01", "TERM-02", "TERM-03", "TERM-06", "TERM-08",
    "GJB-01", "GJB-02", "GJB-04", "GJB-05", "GJB-06",
    "LOGIC-02", "LOGIC-03", "LOGIC-04", "LOGIC-05",
    "PARAM-01", "PARAM-02", "PARAM-03", "PARAM-05", "PARAM-06",
]

#: 类别→矛盾构造指令(按taxonomy定义定制)
_TYPE_INSTR = {
    "TERM-01": "生成的回答使用与证据不同的同义名称指代同一对象(如证据'修改'回答用'更新')",
    "TERM-02": "生成的回答中同一名称指代了与证据不同的两个对象(同名异义)",
    "TERM-03": "生成的回答的枚举集合与证据清单不一致(多一项/少一项/换一个成员)",
    "TERM-06": "生成的回答使用与证据不同的量纲或单位(如证据GHz回答MHz, 证据英寸回答寸)",
    "TERM-08": "生成的回答使用与证据不同的大写/缩写变体(如证据SQLITE3回答Sqlite3)",
    "GJB-01": "生成的回答声称存在合格性/可测试性章节内容, 但证据中并无对应方法条目",
    "GJB-02": "生成的回答声称有故障容错条款, 但证据中无该条目",
    "GJB-04": "生成的回答声称的审计日志功能, 在证据功能清单中不存在",
    "GJB-05": "生成的回答给出的追溯章节号与证据追溯表不一致",
    "GJB-06": "生成的回答描述的异常报警要素(时间/位置/等级/建议)与证据E1内容不符或缺项",
    "LOGIC-02": "生成的回答描述的异常处置步骤与证据用例的E1内容错位(答非所问的处置)",
    "LOGIC-03": "生成的回答的事件时序/步骤顺序与证据步骤编号顺序矛盾",
    "LOGIC-04": "生成的回答的接口流向(发送方/接收方)与证据表格相反",
    "LOGIC-05": "生成的回答的工况/终端形态分支与证据表格不一致(多/少/错形态)",
    "PARAM-01": "生成的回答的时间参数值与证据数值不一致(轻微偏差如100ms→120ms)",
    "PARAM-02": "生成的回答的周期参数与证据不同",
    "PARAM-03": "生成的回答的阈值边界值与证据不一致(如≥改为>)",
    "PARAM-05": "生成的回答的资源占用指标与证据表格不一致",
    "PARAM-06": "生成的回答的参数值域范围与证据描述矛盾",
}


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(ln) for ln in
            p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def load_cache() -> dict:
    if CACHE.exists():
        return {r["key"]: r for r in load_jsonl(CACHE)}
    return {}


def glm_gen(question, evidences, type_id, tax):
    import urllib.request as _ur
    sys.path.insert(0, str(BASE / "tools"))
    from ai_config import GLM_KEY, GLM_URL, GLM_MODEL

    it = None
    for x in tax_items:
        if x.get("id") == type_id:
            it = x
            break
    instr = _TYPE_INSTR.get(type_id, "")
    ev_str = "\n".join(f"ev-{i}: {str(e)[:300]}"
                       for i, e in enumerate(evidences[:4], 1))
    key = f"{type_id}|{question[:40]}|{hash(ev_str[:100])}"
    cache = load_cache()
    if key in cache:
        return cache[key]["result"]

    prompt = f"""你是需求文档不一致样本构造专家。按指定类别生成一个与证据矛盾的回答(用于训练细分类别模型)。

问题: {question}

证据块:
{ev_str}

目标类别: {type_id} ({(it or {}).get('name', '')})
构造要求: {instr}

规则: 回答50-100字、流畅专业、矛盾藏在细节里(最多1处); 同时给出矛盾定位。
返回JSON: {{"answer": "...", "quote": "矛盾片段", "evidence_ref": "ev-N", "explanation": "与证据哪里冲突"}}"""

    body = json.dumps({
        "model": GLM_MODEL,
        "messages": [{"role": "system", "content": "返回JSON"},
                     {"role": "user", "content": prompt}],
        "temperature": 0.3, "max_tokens": 500,
    }).encode()
    req = _ur.Request(GLM_URL, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + GLM_KEY})
    try:
        content = (json.loads(_ur.urlopen(req, timeout=60).read())
                   .get("choices", [{}])[0]
                   .get("message", {}).get("content", "")).strip()
        if content.startswith("```"):
            content = re.sub(r"^```[a-zA-Z]*\s*", "", content)
            content = re.sub(r"```\s*$", "", content).strip()
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            return None
        result = json.loads(m.group())
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        with open(CACHE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"key": key, "result": result},
                               ensure_ascii=False) + "\n")
        return result
    except Exception as e:
        print(f"  [GLM] {type_id} 失败: {str(e)[:50]}")
        return None


def main() -> None:
    import random
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-type", type=int, default=6)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    global tax_items
    tax_items = json.loads(
        Path("knowledge/consistency_taxonomy_v3.json")
        .read_text(encoding="utf-8"))["items"]

    rng = random.Random(SEED)
    base_rows = [r for r in load_jsonl(TEACHER)
                 if r.get("verdict") in ("support", "not_in_evidence")]
    rng.shuffle(base_rows)

    out, t0 = [], time.time()
    bi = 0
    for type_id in TARGET_TYPES:
        for j in range(args.per_type):
            if args.limit and len(out) >= args.limit:
                break
            row = base_rows[bi % len(base_rows)]
            bi += 1
            res = glm_gen(str(row["question"]),
                          [str(e) for e in row["evidence"][:4]],
                          type_id, TAX)
            if not res:
                continue
            answer = str(res.get("answer", "")).strip()
            quote = str(res.get("quote", "")).strip()
            if (not answer or not (50 <= len(answer) <= 200)
                    or quote not in answer):
                continue
            m = re.match(r"ev-(\d+)", str(res.get("evidence_ref", "")))
            if not m or not (1 <= int(m.group(1))
                             <= len(row["evidence"])):
                continue
            if answer == str(row.get("answer", "")):
                continue
            ev = "\n".join(str(e) for e in row["evidence"])[:1800]
            out.append({
                "doc_id": str(row.get("corpus", "")),
                "qa_id": f"{row['instance_id']}-T{type_id}-{j}",
                "claim_text": answer[:600],
                "evidence_text": ev,
                "relation": "refute", "type_id": type_id,
                "source": "typegen_glm",
                "explanation": str(res.get("explanation", ""))[:150],
            })
            print(f"  ✓ {type_id} ({len(out)})",
                  f"{answer[:30]}", flush=True)
    OUT.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in out) + "\n",
        encoding="utf-8")
    from collections import Counter
    print(f"\n产出: {len(out)}条 "
          f"({(time.time() - t0) / max(len(out), 1):.1f}s/条)")
    print("类别覆盖:", dict(Counter(r["type_id"] for r in out)))


if __name__ == "__main__":
    main()
