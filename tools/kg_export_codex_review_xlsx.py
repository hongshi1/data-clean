"""Format scene-5 preannotations as a filterable human-review workbook."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "temp/scene5_expert_annotation_user_reviewed.csv"
OUTPUT = ROOT / "temp/scene5_codex_preannotation_review.xlsx"
IMAGE_DIR = ROOT / "deploy/nkuDataProject/frontend/images/kg"

COLS = [
    ("qa_id", "QA编号"), ("image", "图片文件"), ("task", "检测任务"),
    ("question", "问题"), ("answer", "原答案标签"), ("evidence", "原证据描述"),
    ("visible_observations", "Codex可见观察"), ("codex_verdict", "Codex预标注"),
    ("codex_uncertainty_reasons", "不确定原因"),
    ("codex_reasoning_summary", "Codex理由"), ("codex_review_priority", "复核优先级"),
    ("codex_policy_override", "策略强制调整"), ("rule_verdict", "规则层结果"),
    ("nli_candidate_verdict", "NLI候选结果"), ("nli_top_probability", "NLI候选最高概率"),
    ("nli_margin", "NLI候选间隔"), ("expert_verdict", "专家复核结论"),
    ("expert_reason", "专家复核理由"), ("object_identity_confirmed", "对象身份已确认"),
    ("evidence_sufficient", "证据充分"), ("reviewer", "复核人"),
    ("reviewed_at", "复核日期"), ("notes", "备注"),
    ("codex_human_confirmed", "Codex预标注已复核"),
]

WIDTHS = [10, 22, 18, 36, 12, 38, 42, 14, 25, 52, 14, 24, 14, 16, 18, 16,
          14, 48, 18, 14, 18, 16, 36, 20]


def read_rows() -> list[dict[str, Any]]:
    with open(SOURCE, encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def sheet(wb: Workbook, title: str, rows: list[dict[str, Any]]) -> None:
    ws = wb.create_sheet(title)
    ws.append([label for _, label in COLS])
    for row in sorted(rows, key=lambda r: int(r["qa_id"])):
        ws.append([row.get(key, "") for key, _ in COLS])
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    header_fill = PatternFill("solid", fgColor="1F4E78")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for column, width in enumerate(WIDTHS, 1):
        ws.column_dimensions[get_column_letter(column)].width = width
    ws.row_dimensions[1].height = 32
    idx = {key: pos + 1 for pos, (key, _) in enumerate(COLS)}
    verdict_validation = DataValidation(type="list", formula1='"support,refute,NIE"', allow_blank=True)
    bool_validation = DataValidation(type="list", formula1='"是,否"', allow_blank=True)
    ws.add_data_validation(verdict_validation)
    ws.add_data_validation(bool_validation)
    verdict_validation.add(f"{get_column_letter(idx['expert_verdict'])}2:{get_column_letter(idx['expert_verdict'])}{ws.max_row}")
    for key in ("object_identity_confirmed", "evidence_sufficient"):
        bool_validation.add(f"{get_column_letter(idx[key])}2:{get_column_letter(idx[key])}{ws.max_row}")
    for row_idx in range(2, ws.max_row + 1):
        image_name = ws.cell(row_idx, idx["image"]).value
        image_path = (IMAGE_DIR / image_name).resolve()
        image_cell = ws.cell(row_idx, idx["image"])
        if image_path.exists():
            image_cell.hyperlink = image_path.as_uri()
            image_cell.style = "Hyperlink"
        confirmed = str(ws.cell(row_idx, idx["codex_human_confirmed"]).value).lower() == "true"
        fill = PatternFill("solid", fgColor="E2F0D9" if confirmed else "FFF2CC")
        for cell in ws[row_idx]:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.font = Font(name="Microsoft YaHei", size=9, color="000000")
            if confirmed:
                cell.fill = fill
        ws.row_dimensions[row_idx].height = 58


def main() -> None:
    rows = read_rows()
    confirmed = [r for r in rows if str(r.get("codex_human_confirmed", "")).lower() == "true"]
    pending = [r for r in rows if r not in confirmed]
    wb = Workbook()
    overview = wb.active
    overview.title = "说明"
    for row in [
        ["场景五Codex预标注复核表"],
        ["用途", "辅助人工复核，不是Gold Standard或第三方测试结果"],
        ["总记录数", len(rows)],
        ["用户已确认的Codex预标注", len(confirmed)],
        ["待人工复核", len(pending)],
        ["使用方法", "逐行打开图片，先独立判断，再查看模型意见；填写专家结论、理由、对象身份及证据充分性"],
        ["允许标签", "support / refute / NIE"],
        ["特别说明", "NIE表示证据不足以支持确定结论；未检测到不等于不存在"],
        ["状态说明", "绿色行表示用户已确认Codex预标注；黄色行表示待独立复核"],
        ["禁止用法", "不得将模型预标注直接当成真值，不得用该表未复核行计算模型准确率"],
    ]:
        overview.append(row)
    overview.column_dimensions["A"].width = 28
    overview.column_dimensions["B"].width = 105
    for cell in overview[1]:
        cell.fill = PatternFill("solid", fgColor="1F4E78")
        cell.font = Font(name="Microsoft YaHei", size=13, bold=True, color="FFFFFF")
    for row in overview.iter_rows(min_row=2):
        for cell in row:
            cell.font = Font(name="Microsoft YaHei", size=10, bold=(cell.column == 1))
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    sheet(wb, "待复核", pending)
    sheet(wb, "已确认Codex预标注", confirmed)
    wb.save(OUTPUT)
    print(OUTPUT)
    print(f"total={len(rows)} pending={len(pending)} confirmed={len(confirmed)}")


if __name__ == "__main__":
    main()
