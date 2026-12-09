"""Sample-download SHEL5K (Mendeley) for the scene-5 hardhat task.

Mendeley exposes per-file download URLs, so we fetch only the images and
VOC XMLs we need instead of the full 1.3 GB archive. Sampling is seeded
and reproducible.

Usage:
    python tools/kg_download_shel5k.py --count 150 --out scenario5/data/scene5_tasks/hardhat/raw
    python tools/kg_download_shel5k.py --probe   # inspect a few XML label names
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
API = "https://data.mendeley.com/public-api/datasets/9rcv8mm682"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def fetch_meta(cache: Path) -> dict:
    if not cache.exists():
        req = urllib.request.Request(API, headers=UA)
        raw = urllib.request.urlopen(req, timeout=120).read()
        cache.write_bytes(raw)
    return json.loads(cache.read_text(encoding="utf-8"))


def download(url: str, dest: Path, *, attempts: int = 4) -> None:
    """Download with content validation; retries transient/rate-limited responses."""
    if dest.exists() and dest.stat().st_size > 0:
        if _valid(dest):
            return
        dest.unlink()
    last = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers=UA)
            data = urllib.request.urlopen(req, timeout=120).read()
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.write_bytes(data)
            if not _valid(tmp):
                tmp.unlink()
                raise ValueError(f"invalid content ({len(data)} bytes)")
            tmp.replace(dest)
            return
        except Exception as exc:  # noqa: BLE001 - retry policy below
            last = exc
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"download failed after {attempts} attempts: {last}")


def _valid(path: Path) -> bool:
    head = path.read_bytes()[:16]
    if path.suffix.lower() == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if path.suffix.lower() == ".xml":
        return head.lstrip().startswith((b"<?xml", b"<annotation", b"<ANNOTATION"))
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=150)
    ap.add_argument("--out", default="scenario5/data/scene5_tasks/_raw/hardhat")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    out_dir = ROOT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = fetch_meta(ROOT / "temp" / "shel5k_meta.json")
    files = meta.get("files", [])
    by_name: dict[str, dict] = {}
    for f in files:
        by_name[f["filename"]] = f
    pngs = sorted(n for n in by_name if n.lower().endswith(".png"))
    print(f"[shel5k] metadata files={len(files)} pngs={len(pngs)} version={meta.get('version')}")

    rng = random.Random(args.seed)
    picked = rng.sample(pngs, min(args.count, len(pngs)))

    if args.probe:
        names = Counter()
        for name in picked[:5]:
            fn = by_name[name.replace(".png", ".xml")]
            xml_path = out_dir / (Path(name).stem + ".xml")
            download(fn["content_details"]["download_url"], xml_path)
            root = ElementTree.parse(xml_path).getroot()
            for obj in root.iter("object"):
                nm = obj.findtext("name")
                names[nm] += 1
        print("[shel5k] probe object names:", dict(names))
        return 0

    from concurrent.futures import ThreadPoolExecutor, as_completed

    def grab(name: str) -> bool:
        stem = Path(name).stem
        xml_fn = by_name.get(stem + ".xml")
        if xml_fn is None:
            return False
        download(by_name[name]["content_details"]["download_url"], out_dir / f"{stem}.png")
        download(xml_fn["content_details"]["download_url"], out_dir / f"{stem}.xml")
        return True

    ok = fail = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(grab, name): name for name in picked}
        for i, fut in enumerate(as_completed(futures), 1):
            name = futures[fut]
            try:
                if fut.result():
                    ok += 1
                else:
                    fail += 1
            except Exception as exc:  # noqa: BLE001 - per-file network errors are logged, not fatal
                print(f"  WARN {name}: {type(exc).__name__} {str(exc)[:80]}", file=sys.stderr)
                fail += 1
            if i % 30 == 0:
                print(f"[shel5k] {i}/{len(picked)} ok={ok} fail={fail}")
    print(f"[shel5k] done ok={ok} fail={fail} -> {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
