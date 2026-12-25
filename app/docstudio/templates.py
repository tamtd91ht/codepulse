# ruff: noqa: E501 - the OOXML parts and templates are kept as written
"""The default BRD / SRS templates (docs/specs/35 §5): the sections the request names. An admin
replaces them for every dự án or for one (`biz_templates`)."""

import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.docstudio import kb
from app.models import BizTemplate

TEMPLATE_KINDS = ("brd", "srs")  # those a model fills, heading by heading
TEMPLATE_MAX = 30_000

BRD = """# BRD - <Tên chức năng / module>

## 1. Mục đích
<Vấn đề nghiệp vụ cần giải quyết, giá trị mang lại, ai hưởng lợi.>

## 2. Phạm vi
- **Trong phạm vi:** <các chức năng, màn hình, đối tượng người dùng>
- **Ngoài phạm vi:** <những gì không làm ở đợt này>

## 3. Luồng nghiệp vụ
<Luồng chính từng bước, luồng thay thế, luồng ngoại lệ. Có thể dùng bảng Bước | Tác nhân | Hành động | Kết quả.>

## 4. User story
| Mã | Là (vai trò) | Tôi muốn | Để |
|---|---|---|---|
| US-1 | | | |

## 5. Giao diện (GUI)
<Màn hình, trường dữ liệu (tên, kiểu, bắt buộc, giới hạn), nút và hành vi, thông báo lỗi.>

## 6. Acceptance Criteria
| Mã | Điều kiện (Given / When / Then) | Quy tắc liên quan |
|---|---|---|
| AC-1 | | |

## 7. Quy tắc nghiệp vụ (Rx)
| Mã | Quy tắc | Ghi chú |
|---|---|---|
| R1 | | |

## 8. Câu hỏi mở
- <Điểm chưa rõ, cần BA / khách hàng xác nhận>
"""

SRS = """# SRS - <Tên hệ thống / module>

## 1. Giới thiệu
<Mục đích tài liệu, phạm vi, thuật ngữ, tài liệu liên quan (BRD).>

## 2. Yêu cầu chức năng
| Mã | Yêu cầu | Đầu vào | Xử lý | Đầu ra | Nguồn (Rx / AC) |
|---|---|---|---|---|---|
| FR-1 | | | | | |

## 3. Yêu cầu phi chức năng
<Hiệu năng (thời gian phản hồi, tải), bảo mật (xác thực, phân quyền, dữ liệu nhạy cảm), khả dụng, khả năng mở rộng, log / giám sát.>

## 4. API
| Method | Path | Mô tả | Request | Response | Lỗi |
|---|---|---|---|---|---|

## 5. Dữ liệu
<Thực thể, trường, kiểu, ràng buộc, quan hệ; dữ liệu lưu bao lâu.>

## 6. Ràng buộc
<Kỹ thuật, pháp lý, tích hợp hệ thống ngoài, phụ thuộc.>

## 7. Câu hỏi mở
- <Điểm chưa rõ>
"""

# docs/specs/38 §10. `{{…}}` is where the system writes; the rest is the team's own text.
ACCEPTANCE = """# {{tieu_de}}

## 1. Thông tin chung

{{thong_tin_chung}}

## 2. Phạm vi nghiệm thu

{{pham_vi}}

## 3. Kết quả kiểm thử

{{ket_qua_kiem_thu}}

## 4. Tồn tại và ghi chú

<...>

## 5. Kết luận

<Đồng ý nghiệm thu / Nghiệm thu có điều kiện / Không nghiệm thu>

## 6. Ký xác nhận

| Bên | Họ tên | Chữ ký | Ngày |
|---|---|---|---|
| Bên giao | | | |
| Bên nhận | | | |
"""
PLACES = ("tieu_de", "du_an", "ngay", "thong_tin_chung", "pham_vi", "ket_qua_kiem_thu")
NEEDED = ("pham_vi", "ket_qua_kiem_thu")  # a report without them accepts nothing
PLACE = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")

CASE_CATEGORIES = ("functional", "negative", "boundary", "uiux", "security", "performance")
CASE_PRIORITIES = ("critical", "high", "medium", "low")
CASE_COLUMNS = (
    "id",
    "title",
    "category",
    "priority",
    "preconditions",
    "test_data",
    "steps",
    "expected",
    "refs",
)
CASE_PREFIX = re.compile(r"^[A-Z][A-Z0-9_-]{0,11}$")
CASE_DEFAULT: dict[str, Any] = {
    "prefix": "TC",
    "categories": list(CASE_CATEGORIES),
    "priorities": list(CASE_PRIORITIES),
    "columns": list(CASE_COLUMNS),
    "guide": "",
}
DEFAULTS = {
    "brd": BRD,
    "srs": SRS,
    "acceptance": ACCEPTANCE,
    "testcases": json.dumps(CASE_DEFAULT, ensure_ascii=False),
}


def _chosen(raw: Any, known: tuple[str, ...], what: str) -> list[str]:
    out = [k for k in known if isinstance(raw, list) and k in raw]
    if not out:
        raise ValueError(f"chọn ít nhất một {what}")
    return out


def case_rules(text: str) -> dict[str, Any]:
    """The test case template as kept, or ValueError with what is wrong in it."""
    try:
        raw = json.loads(text)
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        raise ValueError("mẫu test case không đọc được")
    prefix = str(raw.get("prefix") or "").strip().upper()
    if not CASE_PREFIX.match(prefix):
        raise ValueError("tiền tố mã gồm 1-12 chữ hoa, số, - hoặc _, bắt đầu bằng chữ")
    columns = raw.get("columns")
    if not isinstance(columns, list) or "title" not in columns:
        raise ValueError("bảng xuất cần có cột Tiêu đề")
    return {
        "prefix": prefix,
        "categories": _chosen(raw.get("categories"), CASE_CATEGORIES, "loại"),
        "priorities": _chosen(raw.get("priorities"), CASE_PRIORITIES, "mức ưu tiên"),
        # In the order the team put them.
        "columns": [c for c in dict.fromkeys(map(str, columns)) if c in CASE_COLUMNS],
        "guide": kb.clean_text(raw.get("guide"), 2_000),
    }


def cases_for(session: Session, bp_id: int | None) -> dict[str, Any]:
    text, _where = template_for(session, "testcases", bp_id)
    try:
        return case_rules(text)
    except ValueError:  # kept by another version: the set is still written and downloaded
        return dict(CASE_DEFAULT)


def checked(kind: str, text: str) -> str:
    """A template as it is kept, or ValueError with what the person has to change."""
    if kind == "testcases":
        return json.dumps(case_rules(text), ensure_ascii=False)
    if not headings(text):
        raise ValueError("mẫu cần ít nhất một tiêu đề `## …`")
    if kind == "acceptance":
        used = PLACE.findall(text)
        odd = [p for p in used if p not in PLACES]
        if odd:
            raise ValueError("không có chỗ điền {{" + odd[0][:40] + "}}")
        lost = [p for p in NEEDED if p not in used]
        if lost:
            raise ValueError("mẫu thiếu chỗ điền {{" + lost[0] + "}}")
    return text


def filled(template: str, parts: dict[str, str]) -> str:
    """In one pass: what is written in is never read as a place to fill."""
    return PLACE.sub(lambda m: parts.get(m.group(1), m.group(0)), template)


def template_for(session: Session, kind: str, bp_id: int | None) -> tuple[str, str]:
    """(body, where it came from: project | shared | default) for a dự án."""
    if bp_id is not None:
        own = session.scalar(
            select(BizTemplate.body).where(
                BizTemplate.kind == kind, BizTemplate.business_project_id == bp_id
            )
        )
        if own:
            return own, "project"
    shared = session.scalar(
        select(BizTemplate.body).where(
            BizTemplate.kind == kind, BizTemplate.business_project_id.is_(None)
        )
    )
    if shared:
        return shared, "shared"
    return DEFAULTS[kind], "default"


def headings(template: str) -> list[str]:
    """The `##` sections a generated document must keep (a warning when one is missing)."""
    return [
        line[3:].strip()
        for line in template.splitlines()
        if line.startswith("## ") and line[3:].strip()
    ]


def missing_sections(template: str, body: str) -> list[str]:
    have = {h.lower() for h in headings(body)}
    return [h for h in headings(template) if h.lower() not in have]
