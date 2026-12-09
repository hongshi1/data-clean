"""Benchmark scene-5 verification latency against a running backend.

Measures:
  - single-QA /verify_qa latency for every record (mean/p50/p95/max);
  - one batch /analyze call with all records (the "开始校验" path).

Usage:
    python tools/kg_bench_verify.py --base http://127.0.0.1:8310
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_QA = ROOT / "deploy/nkuDataProject/data/kg_supervision/qa_dataset_verified_v1.jsonl"


def post(url: str, payload: dict, timeout: int = 120) -> tuple[dict, float]:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    data = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    return data, time.perf_counter() - t0


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(p * (len(ordered) - 1)))))
    return ordered[idx]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8310")
    ap.add_argument("--qa", default=str(DEFAULT_QA))
    ap.add_argument("--limit", type=int, default=112)
    args = ap.parse_args()

    rows = [json.loads(line) for line in Path(args.qa).open(encoding="utf-8") if line.strip()]
    rows = rows[:args.limit]

    times, verdicts = [], {}
    for i in range(len(rows)):
        try:
            data, elapsed = post(f"{args.base}/api/kg_supervision/verify_qa", {"qa_id": i})
            times.append(elapsed)
            v = (data.get("data") or {}).get("verdict")
            verdicts[v] = verdicts.get(v, 0) + 1
        except Exception as exc:  # noqa: BLE001
            print(f"  verify qa_id={i} ERR {type(exc).__name__}: {exc}")

    qa_records = []
    for row in rows:
        out = json.loads(row["conversations"][1]["value"])
        qa_records.append({
            "task": out.get("task", ""),
            "question": row["conversations"][0]["value"],
            "answer": out.get("answer"),
            "evidence": out.get("evidence", []),
            "image_id": row.get("image", ""),
        })
    batch_data, batch_elapsed = post(
        f"{args.base}/api/kg_supervision/analyze", {"qa_records": qa_records}, timeout=300)

    result = {
        "n": len(times),
        "single_mean_ms": round(statistics.mean(times) * 1000, 1) if times else None,
        "single_p50_ms": round(pct(times, 0.50) * 1000, 1) if times else None,
        "single_p95_ms": round(pct(times, 0.95) * 1000, 1) if times else None,
        "single_max_ms": round(max(times) * 1000, 1) if times else None,
        "single_total_s": round(sum(times), 2),
        "verdicts": verdicts,
        "batch_total_ms": round(batch_elapsed * 1000, 1),
        "batch_per_item_ms": round(batch_elapsed * 1000 / max(len(rows), 1), 1),
        "batch_ok": bool(batch_data.get("ok")),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    out = ROOT / "temp" / "scene5_latency.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
