"""Web addresses given with a report (docs/specs/32 §12): checked, kept, shown; never opened by
the server."""

from urllib.parse import urlsplit

MAX_LINKS = 10
MAX_LINK = 1_000


class BadLink(ValueError):
    """The message is for the person."""


def check(raw: str) -> str:
    url = raw.strip()
    said = f"“{url[:80]}”"
    if len(url) > MAX_LINK:
        raise BadLink(f"link {said} dài quá {MAX_LINK} ký tự")
    if any(c.isspace() or not c.isprintable() or c in '<>"`\\' for c in url):
        raise BadLink(f"link {said} có ký tự không hợp lệ")
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        _ = parts.port
    except ValueError:
        raise BadLink(f"link {said} không đúng") from None
    if parts.scheme.lower() not in ("http", "https") or not host:
        raise BadLink(f"link {said} cần bắt đầu bằng http:// hoặc https://")
    if "." not in host and ":" not in host and host != "localhost":
        raise BadLink(f"link {said} thiếu tên miền")
    if parts.username or parts.password:
        raise BadLink("link không được chứa tài khoản hoặc mật khẩu")
    return url


def check_all(raw: list[str]) -> list[str]:
    out = list(dict.fromkeys(check(u) for u in raw if u.strip()))
    if len(out) > MAX_LINKS:
        raise BadLink(f"tối đa {MAX_LINKS} link mỗi phản ánh")
    return out
