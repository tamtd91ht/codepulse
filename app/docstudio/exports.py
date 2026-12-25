"""Test cases as CSV / Excel (docs/specs/35 §5): one row per case, steps numbered in one cell;
and in the two sheets a test management tool imports (§12.4): Text, one row a case, and Steps,
one row a step."""

import csv
import io
from collections.abc import Sequence
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from app.docstudio.ai import CATEGORIES
from app.docstudio.templates import CASE_COLUMNS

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


def _picked(columns: Sequence[str] | None) -> list[int]:
    return [CASE_COLUMNS.index(c) for c in columns or CASE_COLUMNS]


def rows(
    cases: list[dict[str, Any]],
    codes: dict[str, str],
    columns: Sequence[str] | None = None,
    prefix: str = "TC",
) -> list[list[str]]:
    """`codes`: item key -> its rule code or title, for the Rx / AC column. `columns` and
    `prefix`: of the dự án's template (38 §10)."""
    picked = _picked(columns)
    out = []
    for case in cases:
        steps = case.get("steps") or []
        line = [
            f"{prefix}-{case.get('id')}",
            case.get("title") or "",
            CATEGORIES.get(case.get("category") or "", ("",))[0],
            PRIORITY.get(case.get("priority") or "", ""),
            case.get("preconditions") or "",
            case.get("test_data") or "",
            "\n".join(f"{i}. {s.get('action', '')}" for i, s in enumerate(steps, 1)),
            "\n".join(
                f"{i}. {s.get('expected', '')}" for i, s in enumerate(steps, 1) if s.get("expected")
            ),
            ", ".join(codes.get(r, r) for r in case.get("refs") or []),
        ]
        out.append([line[i] for i in picked])
    return out


def to_csv(
    cases: list[dict[str, Any]],
    codes: dict[str, str],
    columns: Sequence[str] | None = None,
    prefix: str = "TC",
) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([COLUMNS[i] for i in _picked(columns)])
    for row in rows(cases, codes, columns, prefix):
        writer.writerow([_safe(c) for c in row])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")  # BOM: Excel reads UTF-8


def to_xlsx(
    cases: list[dict[str, Any]],
    codes: dict[str, str],
    title: str,
    columns: Sequence[str] | None = None,
    prefix: str = "TC",
) -> bytes:
    book = Workbook()
    sheet = book.active
    if sheet is None:
        raise RuntimeError("workbook without a sheet")
    sheet.title = "Test case"
    sheet.append([COLUMNS[i] for i in _picked(columns)])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows(cases, codes, columns, prefix):
        sheet.append(row)
    for line in sheet.iter_rows(min_row=2):
        for cell in line:
            if isinstance(cell.value, str) and cell.value.startswith(FORMULA_START):
                cell.data_type = "s"  # text, never a formula
                cell.quotePrefix = True
    widths = (10, 45, 14, 12, 35, 25, 60, 60, 25)
    for n, i in enumerate(_picked(columns)):
        sheet.column_dimensions[chr(ord("A") + n)].width = widths[i]
    for line in sheet.iter_rows(min_row=2):
        for cell in line:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.freeze_panes = "A2"
    book.properties.title = title[:200]
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


# -- the import sheets (§12.4) ---------------------------------------------------------------------

TEMPLATE_COLUMNS = (
    "ID",
    "Section",
    "References",
    "Attachments",
    "Title",
    "Preconditions",
    "Created By",
    "Created On",
    "Priority",
    "Steps",
    "Expected Result",
    "Steps (Step)",
    "Steps (Expected Result)",
    "Suite",
    "Suite ID",
    "Type",
    "Updated By",
    "Updated On",
)
TEMPLATE_WIDTHS = (10, 24, 12, 10, 48, 40, 14, 18, 10, 40, 40, 48, 48, 10, 9, 11, 14, 18)
TEMPLATE_PRIORITY = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}


def template_rows(
    cases: list[dict[str, Any]],
    codes: dict[str, str],
    form: str,
    *,
    section: str = "",
    by: str = "",
    on: str = "",
    prefix: str = "TC",
) -> list[list[str]]:
    """`form` "text": a case is one row, its steps numbered in Steps and what is expected in
    Expected Result. "steps": a step is one row in Steps (Step) / Steps (Expected Result), and
    only a case's first row names it."""
    out: list[list[str]] = []
    for case in cases:
        steps = case.get("steps") or []
        head = [""] * len(TEMPLATE_COLUMNS)
        head[0] = f"{prefix}-{case.get('id')}"
        head[1] = section
        head[2] = ", ".join(codes.get(r, r) for r in case.get("refs") or [])
        head[4] = case.get("title") or ""
        head[5] = case.get("preconditions") or ""
        head[6] = head[16] = by
        head[7] = head[17] = on
        head[8] = TEMPLATE_PRIORITY.get(case.get("priority") or "", "")
        head[15] = CATEGORIES.get(case.get("category") or "", ("",))[0]
        if form == "text":
            head[9] = "\n".join(f"{i}. {s.get('action', '')}" for i, s in enumerate(steps, 1))
            head[10] = "\n".join(
                f"{i}. {s.get('expected', '')}" for i, s in enumerate(steps, 1) if s.get("expected")
            )
            out.append(head)
            continue
        for i, step in enumerate(steps or [{}]):
            row = head if i == 0 else [""] * len(TEMPLATE_COLUMNS)
            row[11] = f"{i + 1}. {step.get('action', '')}" if steps else ""
            row[12] = step.get("expected") or ""
            out.append(row)
    return out


def to_template(
    cases: list[dict[str, Any]],
    codes: dict[str, str],
    form: str,
    title: str,
    *,
    section: str = "",
    by: str = "",
    on: str = "",
    prefix: str = "TC",
) -> bytes:
    book = Workbook()
    sheet = book.active
    if sheet is None:
        raise RuntimeError("workbook without a sheet")
    sheet.title = "Sheet1"
    sheet.append(list(TEMPLATE_COLUMNS))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    lines = template_rows(cases, codes, form, section=section, by=by, on=on, prefix=prefix)
    for row in lines:
        sheet.append(row)
    for line in sheet.iter_rows(min_row=2):
        for cell in line:
            if isinstance(cell.value, str) and cell.value.startswith(FORMULA_START):
                cell.data_type = "s"  # text, never a formula
                cell.quotePrefix = True
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for i, width in enumerate(TEMPLATE_WIDTHS):
        sheet.column_dimensions[chr(ord("A") + i)].width = width
    sheet.freeze_panes = "A2"
    book.properties.title = title[:200]
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def table(columns: tuple[str, ...], lines: list[list[str | int]], title: str, form: str) -> bytes:
    """Any table as "csv" or "xlsx", with no cell a spreadsheet would run or refuse."""
    lines = [
        [ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in line]
        for line in lines
    ]
    if form == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(columns)
        writer.writerows([_safe(v) if isinstance(v, str) else v for v in line] for line in lines)
        return ("\ufeff" + buffer.getvalue()).encode("utf-8")
    book = Workbook()
    sheet = book.active
    if sheet is None:
        raise RuntimeError("workbook without a sheet")
    sheet.title = title
    sheet.append(list(columns))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for line in lines:
        sheet.append(line)
    for made in sheet.iter_rows(min_row=2):
        for cell in made:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if isinstance(cell.value, str) and cell.value.startswith(FORMULA_START):
                cell.data_type = "s"
                cell.quotePrefix = True
    for n, name in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(n)].width = max(14, min(len(name) + 6, 40))
    sheet.freeze_panes = "A2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
