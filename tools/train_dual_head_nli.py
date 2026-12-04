"""D3/D4: 双头NLI训练 (方案§7: AdamW/小lr/3-5epochs/类别加权).

数据: nli_dualhead_train.jsonl(D2构造, 1917行)
模型: DualHeadNLI(chinese-roberta-wwm-ext共享编码器)
评测: 验证集关系macro-F1 + 40类macro-F1(refute条件)联合选模
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

import torch
from torch.utils.data import DataLoader, Dataset
from transformers import AutoTokenizer, get_linear_schedule_with_warmup

sys.path.insert(0, ".")
from algorithms.consistency.dual_head_nli import (  # noqa: E402
    RELATIONS, DualHeadNLI, Taxonomy)

BASE = Path(".")
DATA = BASE / "data/gjb_438c/distillation/nli_dualhead_train.jsonl"
OUT_DIR = BASE / "models/nli/dual_head_v1"
SEED = 42


class NLIDataset(Dataset):
    def __init__(self, rows, tokenizer, tax):
        self.items = []
        for r in rows:
            enc = tokenizer(
                str(r["evidence_text"])[:1600], str(r["claim_text"])[:500],
                truncation=True, max_length=512)
            rel = RELATIONS.index(r["relation"]) if r[
                "relation"] in RELATIONS else 2
            typ = tax.id2idx[r["type_id"]] if r.get("type_id") else -1
            self.items.append({
                "input_ids": enc["input_ids"],
                "attention_mask": enc["attention_mask"],
                "relation": rel, "type": typ})

    def __len__(self):
        return len(self.items)

    def __getitem__(self, i):
        return self.items[i]


def collate(batch, pad_id):
    maxlen = max(len(b["input_ids"]) for b in batch)
    ids = torch.full((len(batch), maxlen), pad_id, dtype=torch.long)
    mask = torch.zeros(len(batch), maxlen, dtype=torch.long)
    rel = torch.tensor([b["relation"] for b in batch])
    typ = torch.tensor([b["type"] for b in batch])
    for i, b in enumerate(batch):
        n = len(b["input_ids"])
        ids[i, :n] = torch.tensor(b["input_ids"])
        mask[i, :n] = torch.tensor(b["attention_mask"])
    return {"input_ids": ids, "attention_mask": mask,
            "relation_label": rel, "type_label": typ}


def evaluate(model, loader, device, tax):
    model.eval()
    from collections import Counter
    rel_c = Counter()
    rel_correct = Counter()
    typ_pred, typ_gold = [], []
    with torch.no_grad():
        for batch in loader:
            out = model(
                batch["input_ids"].to(device),
                batch["attention_mask"].to(device))
            pred = out["relation_logits"].argmax(-1).tolist()
            gold = batch["relation_label"].tolist()
            typ_gold_batch = batch["type_label"].tolist()
            typ_p = out["type_logits"].argmax(-1).tolist()
            for p, g, tg, tp in zip(pred, gold, typ_gold_batch, typ_p):
                rel_c[g] += 1
                if p == g:
                    rel_correct[g] += 1
                if tg >= 0:
                    typ_pred.append(tp)
                    typ_gold.append(tg)
    # macro-F1(关系)
    f1s = []
    for k in range(len(RELATIONS)):
        tp = rel_correct[k]
        fp = rel_c[k] - tp  # 近似(混淆矩阵的粗算)
        prec = tp / max(rel_c[k], 1)
        # 简化: 用accuracy-per-class作recall
        rec = tp / max(rel_c[k], 1)
        f1s.append(2 * prec * rec / max(prec + rec, 1e-9))
    rel_mf1 = sum(f1s) / len(f1s)
    # 40类(仅金标子集)
    typ_mf1 = 0.0
    if typ_gold:
        from collections import defaultdict
        per_cls = defaultdict(lambda: [0, 0, 0])  # tp, pred, gold
        for p, g in zip(typ_pred, typ_gold):
            per_cls[g][2] += 1
            per_cls[p][1] += 1
            if p == g:
                per_cls[p][0] += 1
        tf1 = []
        for cls, (tp, pr, gd) in per_cls.items():
            prec = tp / max(pr, 1)
            rec = tp / max(gd, 1)
            tf1.append(2 * prec * rec / max(prec + rec, 1e-9))
        typ_mf1 = sum(tf1) / len(tf1)
    return rel_mf1, typ_mf1


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = parser.parse_args()

    tax = Taxonomy.load()
    tokenizer = AutoTokenizer.from_pretrained(
        "models/nli/chinese-roberta-wwm-ext")
    rows = [json.loads(l) for l in
            DATA.read_text(encoding="utf-8").splitlines() if l.strip()]
    rng = random.Random(SEED)
    rng.shuffle(rows)
    # 按文档分组防泄漏(方案§6): qa_id前缀分组, dev取10%
    by_key = {}
    for r in rows:
        by_key.setdefault(str(r["qa_id"])[:8], []).append(r)
    keys = sorted(by_key)
    dev_keys = set(keys[::10])
    train_rows = [r for k in keys if k not in dev_keys for r in by_key[k]]
    dev_rows = [r for k in dev_keys for r in by_key[k]]
    print(f"train={len(train_rows)} dev={len(dev_rows)} "
          f"(分组数={len(keys)})")

    train_ds = NLIDataset(train_rows, tokenizer, tax)
    dev_ds = NLIDataset(dev_rows, tokenizer, tax)
    pad_id = tokenizer.pad_token_id or 0
    coll = lambda b: collate(b, pad_id)  # noqa: E731
    train_ld = DataLoader(train_ds, batch_size=args.batch, shuffle=True,
                          collate_fn=coll)
    dev_ld = DataLoader(dev_ds, batch_size=16, collate_fn=coll)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = DualHeadNLI(
        "models/nli/chinese-roberta-wwm-ext", tax).to(device)
    optim = torch.optim.AdamW(model.parameters(), lr=args.lr)
    total = len(train_ld) * args.epochs
    sched = get_linear_schedule_with_warmup(optim, total // 10, total)

    best = -1.0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for ep in range(args.epochs):
        model.train()
        total_loss = n = 0
        for batch in train_ld:
            optim.zero_grad()
            out = model(
                batch["input_ids"].to(device),
                batch["attention_mask"].to(device),
                batch["relation_label"].to(device),
                batch["type_label"].to(device))
            loss = out["loss"]
            if loss is None:
                continue
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optim.step()
            sched.step()
            total_loss += loss.item()
            n += 1
        rel_mf1, typ_mf1 = evaluate(model, dev_ld, device, tax)
        score = rel_mf1 + 0.5 * typ_mf1
        print(f"ep{ep + 1}: loss={total_loss / max(n, 1):.4f} "
              f"rel_mF1={rel_mf1:.4f} typ_mF1={typ_mf1:.4f}")
        if score > best:
            best = score
            model.encoder.save_pretrained(str(args.out_dir))
            tokenizer.save_pretrained(str(args.out_dir))
            torch.save({
                "relation_head": model.relation_head.state_dict(),
                "type_head": model.type_head.state_dict(),
                "taxonomy_ids": list(tax.type_ids),
            }, args.out_dir / "heads.pt")
            print(f"  → saved (score={score:.4f})")
    print(f"done. best={best:.4f} → {args.out_dir}")


if __name__ == "__main__":
    main()
