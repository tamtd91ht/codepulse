"""Does an argument that leans on a decision name it? (docs/specs/37 §5; user 2026-12-25:
"nhiều khiếu nại chỉ viết 'đã có ADR' mà không chỉ ra được ADR nào").

A dispute or a close argument that says the team decided, accepted the risk or has an ADR can
only be checked when it says which one. The words that make that claim, and what counts as
naming the decision: an ADR code, a ticket key, a link, or the path of a document.
"""

import re

# The argument says a decision exists.
CLAIM = re.compile(
    r"\bADRs?\b|accepted[ _-]?risk|rủi ro (?:này |đó )?đã (?:được )?chấp nhận|"
    r"(?:đã|được) chấp nhận rủi ro|đã (?:có|được) (?:quyết định|phê duyệt)",
    re.IGNORECASE,
)
# "không có ADR", "chưa có ADR nào", "no ADR": says there is none, which claims nothing.
DENIAL = re.compile(
    r"(?:không|chưa|chẳng|thiếu|no|without)\s+(?:hề\s+)?(?:có\s+|tìm thấy\s+|thấy\s+)?"
    r"(?:một\s+|an?\s+|any\s+)?ADRs?\b(?:\s+nào)?",
    re.IGNORECASE,
)
# What names the decision: ADR-0049 / ADR 49 / ADR#49, a ticket key (ABC-123), a link, a
# document's path or file name.
REFERENCE = re.compile(
    r"\bADR[-_ #]{0,2}\d{1,5}\b|\b[A-Z][A-Z0-9]{1,9}-\d{1,7}\b|https?://\S+|"
    r"[\w./-]+\.(?:md|adoc|rst|pdf|docx?)\b",
    re.IGNORECASE,
)
ASK = (
    "Lý do nói đã có ADR / quyết định chấp nhận rủi ro nhưng chưa dẫn căn cứ cụ thể. Thêm mã ADR "
    "(vd. ADR-0049), mã ticket (vd. SEC-123), link hoặc đường dẫn file tài liệu để người duyệt "
    "và AI kiểm được; nếu rủi ro đã được chấp nhận thì dùng Yêu cầu đóng (chấp nhận rủi ro) "
    "thay vì khiếu nại."
)


def missing_reference(text: str | None) -> bool:
    """The argument claims a decision and names none."""
    said = DENIAL.sub(" ", text or "")
    return bool(CLAIM.search(said)) and not REFERENCE.search(text or "")
