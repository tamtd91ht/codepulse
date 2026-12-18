# ruff: noqa: E501 - the OOXML parts and templates are kept as written
"""The default BRD / SRS templates (docs/specs/35 §5): the sections the request names. An admin
replaces them for every dự án or for one (`biz_templates`)."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import BizTemplate

TEMPLATE_KINDS = ("brd", "srs")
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

DEFAULTS = {"brd": BRD, "srs": SRS}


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
