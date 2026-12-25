"""An argument that leans on a decision names it (docs/specs/37 §5)."""

import pytest

from app.review.references import missing_reference


@pytest.mark.parametrize(
    "text",
    [
        "Đã có ADR cho việc này, không phải lỗi.",
        "Rủi ro đã được chấp nhận từ quý trước.",
        "This is an accepted risk of the platform.",
        "Team đã chấp nhận rủi ro này rồi.",
        "Việc này đã có quyết định của kiến trúc sư.",
        # What looks like a ticket key and is not one.
        "Đã có ADR, file mã hoá utf-8 và băm sha-256.",
    ],
)
def test_a_decision_claimed_and_not_named_is_missing_its_reference(text: str) -> None:
    assert missing_reference(text)


@pytest.mark.parametrize(
    "text",
    [
        "Đã có ADR-0049 về PII, xem mục 3.",
        "Theo ADR 49 thì kiểm tra thu hồi nằm ở gateway.",
        "Rủi ro đã được chấp nhận, ticket SEC-123.",
        "Rủi ro đã được chấp nhận: https://wiki.example.vn/adr/49",
        "Đã có ADR, file docs/adr/0049-token-revocation.md",
        # Nothing claimed.
        "Hàm này đã kiểm tra tenant ở dòng 40, finding đọc sót.",
        "Không có ADR nào cho việc này nhưng đây không phải lỗi.",
        "Việc này không cần ADR, chỉ là đổi tên biến.",
        "Sẽ bổ sung ADR sau, nhưng finding đọc sai luồng.",
        "MR đã được phê duyệt bởi lead trước khi merge.",
        "",
    ],
)
def test_a_named_decision_or_no_claim_at_all_is_fine(text: str) -> None:
    assert not missing_reference(text)


def test_none_is_no_claim() -> None:
    assert not missing_reference(None)
