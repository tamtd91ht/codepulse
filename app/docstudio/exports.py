"""Test cases as CSV / Excel (docs/specs/35 §5): one row per case, steps numbered in one cell."""

import csv
import io
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from app.docstudio.ai import CATEGORIES

COLUMNS = (
    "Mã",
    "Tiêu đề",
    "Loại",
    "Ưu tiên",
    "Tiền điều kiện",
    "Dữ liệu test",
    "Bước",
    "Kết quả mong đợi",
    "Rx / AC",
)
PRIORITY = {"critical": "Rất cao", "high": "Cao", "medium": "Trung bình", "low": "Thấp"}
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _safe(value: str) -> str:
    """A cell that a spreadsheet would run as a formula is kept as text (CSV injection)."""
    return "'" + value if value.startswith(FORMULA_START) else value


def rows(cases: list[dict[str, Any]], codes: dict[str, str]) -> list[list[str]]:
    """`codes`: item key -> its rule code or title, for the Rx / AC column."""
    out = []
    for case in cases:
        steps = case.get("steps") or []
        out.append(
            [
                f"TC-{case.get('id')}",
                case.get("title") or "",
                CATEGORIES.get(case.get("category") or "", ("",))[0],
                PRIORITY.get(case.get("priority") or "", ""),
                case.get("preconditions") or "",
                case.get("test_data") or "",
                "\n".join(f"{i}. {s.get('action', '')}" for i, s in enumerate(steps, 1)),
                "\n".join(
                    f"{i}. {s.get('expected', '')}"
                    for i, s in enumerate(steps, 1)
                    if s.get("expected")
                ),
                ", ".join(codes.get(r, r) for r in case.get("refs") or []),
            ]
        )
    return out


def to_csv(cases: list[dict[str, Any]], codes: dict[str, str]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(COLUMNS)
    for row in rows(cases, codes):
        writer.writerow([_safe(c) for c in row])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")  # BOM: Excel reads UTF-8


def to_xlsx(cases: list[dict[str, Any]], codes: dict[str, str], title: str) -> bytes:
    book = Workbook()
    sheet = book.active
    if sheet is None:
        raise RuntimeError("workbook without a sheet")
    sheet.title = "Test case"
    sheet.append(list(COLUMNS))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows(cases, codes):
        sheet.append(row)
    for line in sheet.iter_rows(min_row=2):
        for cell in line:
            if isinstance(cell.value, str) and cell.value.startswith(FORMULA_START):
                cell.data_type = "s"  # text, never a formula
                cell.quotePrefix = True
    widths = (10, 45, 14, 12, 35, 25, 60, 60, 25)
    for i, width in enumerate(widths):
        sheet.column_dimensions[chr(ord("A") + i)].width = width
    for line in sheet.iter_rows(min_row=2):
        for cell in line:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.freeze_panes = "A2"
    book.properties.title = title[:200]
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
