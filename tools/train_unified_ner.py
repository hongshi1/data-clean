"""微调统一五场景NER模型: chinese-roberta-wwm-ext → token classification.

训练数据: data/gjb_438c/distillation/ner_train/ner_all_scenes_train.jsonl
           (283条, 466实体, 5场景15类型)
基座模型: models/nli/chinese-roberta-wwm-ext (本地)
输出: models/ner/unified_ner_v1

用法: python tools/train_unified_ner.py [--epochs 5] [--batch 8]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.stdout.reconfigure(encoding="utf-8")

TRAIN_PATH = (BASE / "data/gjb_438c/distillation/ner_train"
              "/ner_all_scenes_train.jsonl")
BASE_MODEL = BASE / "models/nli/chinese-roberta-wwm-ext"
OUT_DIR = BASE / "models/ner/unified_ner_v1"


def load_data(path: Path) -> tuple[list[dict], list[str]]:
    """加载训练数据 → (samples, label_list)."""
    rows = [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]
    labels = {"O"}
    for r in rows:
        for s in r.get("spans", []):
            labels.add("B-" + s["label"])
            labels.add("I-" + s["label"])
    label_list = sorted(labels)
    print(f"数据: {len(rows)}条, 标签数: {len(label_list)} "
          f"(B-*/I-*/O)")
    dist = Counter()
    for r in rows:
        for s in r.get("spans", []):
            dist[s["label"]] += 1
    print(f"实体分布: {dict(dist.most_common(10))}")
    return rows, label_list


def char_to_token_labels(text: str, spans: list[dict],
                         tokenizer, label_list: list[str],
                         max_len: int = 512) -> dict:
    """字符级span → token级BIO标签(经tokenizer对齐)."""
    # 编码
    encoding = tokenizer(text, max_length=max_len, truncation=True,
                         padding="max_length", return_offsets_mapping=True)
    input_ids = encoding["input_ids"]
    attention_mask = encoding["attention_mask"]
    offsets = encoding["offset_mapping"]

    # 字符级标签初始化
    char_labels = ["O"] * len(text)
    for s in spans:
        start, end = s["start"], s["end"]
        label = s["label"]
        if start < len(char_labels) and end <= len(char_labels):
            char_labels[start] = "B-" + label
            for i in range(start + 1, end):
                char_labels[i] = "I-" + label

    # token级标签(按offset对齐)
    token_labels = []
    for i, (tok_start, tok_end) in enumerate(offsets):
        if tok_start == 0 and tok_end == 0:  # padding/special tokens
            token_labels.append(-100)
        else:
            # 取token覆盖的第一个非O字符标签
            best = "O"
            for ci in range(tok_start, min(tok_end, len(char_labels))):
                if char_labels[ci] != "O":
                    if ci == tok_start:
                        best = char_labels[ci]
                        break
                    elif best == "O":
                        best = char_labels[ci]
                        break
            if best == "O" and token_labels and token_labels[-1] != -100:
                # 继续上一个B/I的I标签(仅当确实是实体内部)
                # 简化: 如果上一个token是B-X或I-X且当前token完全在实体内
                prev = label_list[token_labels[-1]] if token_labels[-1] >= 0 else "O"
                if prev.startswith(("B-", "I-")) and tok_start < len(char_labels):
                    # 检查是否在实体span内
                    in_span = any(s["start"] <= tok_start < s["end"]
                                  for s in spans)
                    if in_span:
                        best = "I-" + prev[2:]
            token_labels.append(label_list.index(best))

    return {"input_ids": input_ids,
            "attention_mask": attention_mask,
            "labels": token_labels}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--lr", type=float, default=3e-5)
    parser.add_argument("--max-len", type=int, default=512)
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    parser.add_argument("--labels", type=Path, default=TRAIN_PATH)
    args = parser.parse_args()

    # 加载数据
    rows, label_list = load_data(args.labels)
    label2id = {label: i for i, label in enumerate(label_list)}

    # 加载tokenizer和模型
    import torch
    from transformers import (AutoModelForTokenClassification,
                               AutoTokenizer, Trainer,
                               TrainingArguments, set_seed)

    set_seed(42)
    tokenizer = AutoTokenizer.from_pretrained(str(BASE_MODEL))
    model = AutoModelForTokenClassification.from_pretrained(
        str(BASE_MODEL), num_labels=len(label_list))

    # 准备数据
    random.seed(42)
    random.shuffle(rows)
    split = int(len(rows) * 0.9)
    train_rows = rows[:split]
    dev_rows = rows[split:]
    print(f"train: {len(train_rows)}, dev: {len(dev_rows)}")

    def encode_batch(data_rows):
        encoded = []
        for r in data_rows:
            features = char_to_token_labels(
                r["text"], r.get("spans", []), tokenizer,
                label_list, args.max_len)
            encoded.append(features)
        return encoded

    train_encoded = encode_batch(train_rows)
    dev_encoded = encode_batch(dev_rows)

    class NERDataset(torch.utils.data.Dataset):
        def __init__(self, data):
            self.data = data

        def __len__(self):
            return len(self.data)

        def __getitem__(self, idx):
            item = self.data[idx]
            return {k: torch.tensor(v) for k, v in item.items()}

    train_ds = NERDataset(train_encoded)
    dev_ds = NERDataset(dev_encoded)

    # 训练
    args.out_dir.mkdir(parents=True, exist_ok=True)
    training_args = TrainingArguments(
        output_dir=str(args.out_dir),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch,
        per_device_eval_batch_size=args.batch,
        learning_rate=args.lr,
        warmup_steps=50,
        weight_decay=0.01,
        logging_steps=10,
        eval_strategy="epoch" if dev_encoded else "no",
        save_strategy="epoch",
        load_best_model_at_end=bool(dev_encoded),
        metric_for_best_model="eval_loss",
        fp16=torch.cuda.is_available(),
        report_to="none",
        seed=42,
    )

    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=train_ds,
        eval_dataset=dev_ds if dev_encoded else None,
    )

    print(f"\n训练开始: {args.epochs} epochs, "
          f"batch={args.batch}, lr={args.lr}")
    print(f"基座: {BASE_MODEL}")
    print(f"标签: {len(label_list)} ({', '.join(label_list[:8])}...)")
    print(f"设备: {'cuda' if torch.cuda.is_available() else 'cpu'}")

    trainer.train()

    # 保存
    trainer.save_model(str(args.out_dir))
    tokenizer.save_pretrained(str(args.out_dir))

    # 保存标签映射
    meta = {
        "label_list": label_list,
        "label2id": label2id,
        "n_labels": len(label_list),
        "train_samples": len(train_rows),
        "dev_samples": len(dev_rows),
        "total_entities": sum(len(r.get("spans", [])) for r in rows),
        "scenes": list(set(r.get("scene", "") for r in rows)),
        "base_model": str(BASE_MODEL),
    }
    (args.out_dir / "ner_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n模型已保存: {args.out_dir}")
    print(f"标签数: {len(label_list)}")
    print(f"训练样本: {len(train_rows)}")


if __name__ == "__main__":
    main()
