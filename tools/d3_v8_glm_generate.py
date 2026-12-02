"""D3 v8: GLM-generate cross-block contradiction training pairs (M167).

按NER训练范式(M165成功经验)移植到一致性校验学生训练:
  教师生成(GLM直连+矛盾构造规范prompt) → 程序化闸门(quote在answer内
  /evidence_ref有效/生成answer非逐字复制) → span本地计算 → 缓存可复现.

攻击v6剩余9条失败中的跨块类(审计结论: VIO-07/08/10/15):
  - 跨块矛盾: 引用ev-A表述但与ev-B同类信息冲突
  - 细粒度差异: 与证据高相似但近义词/字段错位(需逐块比对才可见)

输出schema与gated集对齐(五字段issues), 直接可训.

用法:
  python tools/d3_v8_glm_generate.py [--n 60] [--limit 3]
    [--out data/gjb_438c/distillation/d3_v8_refute_aug.jsonl]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TEACHER = (BASE / "data/gjb_438c/distillation/d3_teacher_labels_v1.jsonl")
OUT = BASE / "data/gjb_438c/distillation/d3_v8_refute_aug.jsonl"
CACHE = BASE / "data/llm_cache/d3_v8_gen.jsonl"
SEED = 42

#: 矛盾构造规范(核心: 轻微矛盾训练价值>明显矛盾——模型要学
#: "逐块比对"的细粒度检测而非"明显胡编"的粗筛)
_PROMPT = """你是需求文档一致性校验的数据构造专家。给定问题与证据块，生成一个「与证据存在细微矛盾」的回答，用于训练矛盾检测模型。

问题: {question}

证据块:
{evidences}

【矛盾构造规范——严格遵守】
1. 两种矛盾类型选其一（按证据实际情况选最自然的）:
   a. 跨块矛盾: 回答的表述与证据块A一致地引用了某实体/值，但该值
      与证据块B中的同类信息冲突（如A表说5项、B节说6项; A用"修改"、
      B用"更新"）
   b. 细粒度差异: 回答与某证据块原文高度相似（≥80%相同），但有
      1-2处细微改动: 近义词替换（修改→更新）、枚举成员增删一项、
      数值微调、字段/主体错位
2. 回答必须流畅专业、像真实文档陈述——绝不能明显胡编（乱造ID/
   无关内容），矛盾要"藏在细节里"
3. 矛盾点最多2处（多则变成明显错误，训练价值低）
4. 回答长度50-120字，与原答案风格一致
5. 同时输出矛盾定位: quote=回答中的矛盾片段原文, evidence_ref=被
   违反的证据块编号(如ev-2), explanation=与证据哪里冲突(具体到值)

返回JSON:
{{"answer": "...", "issues": [{{"quote": "...", "evidence_ref": "ev-N", "explanation": "..."}}]}}"""


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(ln) for ln in
            path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def load_cache() -> dict[str, dict]:
    if CACHE.exists():
        return {r["key"]: r for r in load_jsonl(CACHE)}
    return {}


def glm_generate(question: str, evidences: list[str]) -> dict | None:
    """GLM直连生成(带缓存; 60s超时; 失败返回None)."""
    import urllib.request as _ur
    sys.path.insert(0, str(BASE / "tools"))
    from ai_config import GLM_KEY, GLM_URL, GLM_MODEL

    ev_str = "\n".join(f"ev-{i}: {str(e)[:400]}"
                       for i, e in enumerate(evidences, 1))
    key = f"{question[:60]}|{hash(tuple(str(e)[:80] for e in evidences))}"
    cache = load_cache()
    if key in cache:
        return cache[key]["result"]

    body = json.dumps({
        "model": GLM_MODEL,
        "messages": [
            {"role": "system", "content": "返回JSON"},
            {"role": "user", "content": _PROMPT.format(
                question=question, evidences=ev_str)},
        ],
        "temperature": 0.3,
        "max_tokens": 800,
    }).encode()
    req = _ur.Request(GLM_URL, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + GLM_KEY,
    })
    try:
        resp = _ur.urlopen(req, timeout=60)
        content = (json.loads(resp.read())
                   .get("choices", [{}])[0]
                   .get("message", {}).get("content", ""))
        content = content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[1]
            content = content.rsplit("```", 1)[0].strip()
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            return None
        result = json.loads(m.group())
        if not isinstance(result, dict) or "answer" not in result:
            return None
        # 缓存(append式, key去重由加载端处理)
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        with open(CACHE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"key": key, "result": result},
                               ensure_ascii=False) + "\n")
        return result
    except Exception as e:
        print(f"  [GLM] 失败: {str(e)[:60]}")
        return None


def gate_check(row: dict, result: dict) -> dict | None:
    """程序化闸门(NER式): quote在answer内/span本地算/ref有效/
    生成answer与原answer非逐字复制(矛盾真实性粗筛)."""
    answer = str(result.get("answer", "")).strip()
    if not (50 <= len(answer) <= 200):
        return None
    # 非逐字复制(与原support answer相似度过高=没构造矛盾)
    orig = str(row.get("answer", ""))
    if answer == orig:
        return None
    issues_out = []
    for iss in (result.get("issues") or [])[:2]:
        quote = str(iss.get("quote", "")).strip()
        ev_ref = str(iss.get("evidence_ref", ""))
        if not quote or quote not in answer:
            continue
        m = re.match(r"ev-(\d+)", ev_ref)
        if not m:
            continue
        idx = int(m.group(1))
        if not (1 <= idx <= len(row.get("evidence", []))):
            continue
        start = answer.find(quote)
        issues_out.append({
            "quote": quote, "span": [start, start + len(quote)],
            "rule_id": "CROSS-V8",
            "evidence_ref": f"ev-{idx}",
            "explanation": str(iss.get("explanation", ""))[:150],
        })
    if not issues_out:
        return None
    return {"answer": answer, "issues": issues_out}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=60)
    parser.add_argument("--limit", type=int, default=0,
                        help="只处理前N行(冒烟测试)")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    import random
    rng = random.Random(SEED)
    rows = [r for r in load_jsonl(TEACHER)
            if r.get("verdict") == "support"
            and len(r.get("evidence", [])) >= 2]
    rng.shuffle(rows)
    rows = rows[:args.n] if not args.limit else rows[:args.limit]
    print(f"基底: {len(rows)} 行(support+多证据块)")

    out_rows = []
    t0 = time.time()
    for i, row in enumerate(rows):
        q = str(row.get("question", ""))
        print(f"  [{i + 1}/{len(rows)}] {q[:36]}...", end="", flush=True)
        result = glm_generate(q, [str(e) for e in row["evidence"]])
        gated = gate_check(row, result) if result else None
        if gated:
            out_rows.append({
                "corpus": row.get("corpus", ""),
                "instance_id": f"{row['instance_id']}-V8-{i}",
                "question": q,
                "answer": gated["answer"],
                "evidence": row["evidence"],
                "verdict": "refute",
                "issues": gated["issues"],
                "orig_label": "support",
                "source": "v8_glm_cross",
            })
            print(f" ✓ {len(gated['issues'])}矛盾")
        else:
            print(" ✗(闸门未过)")
    dt = time.time() - t0
    args.out.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in out_rows)
        + "\n", encoding="utf-8")
    from collections import Counter
    kinds = Counter()
    for r in out_rows:
        for iss in r["issues"]:
            kinds["跨块" if "-" in str(iss.get("explanation", "")) else "x"] += 1
    print(f"\n产出: {args.out.name} {len(out_rows)}行 "
          f"({dt / max(len(rows), 1):.1f}s/条)")


if __name__ == "__main__":
    main()
