"""Files attached to a report (docs/specs/32 §11, user 2026-12-25): documents and pictures only.

A file is taken by its extension **and** its content: the name must end in one of the listed
extensions and the bytes must be what that extension says (a renamed program is refused). The
content type stored is the one of the extension, never the one the browser sent.
"""

import io
import zipfile
from pathlib import PurePosixPath

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILES = 5

_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP = b"PK\x03\x04"
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# extension -> content type
TYPES: dict[str, str] = {
    ".doc": "application/msword",
    ".docx": _DOCX,
    ".xls": "application/vnd.ms-excel",
    ".xlsx": _XLSX,
    ".csv": "text/csv",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}
# Shown in the page itself; everything else only downloads.
INLINE_IMAGES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"})
ALLOWED = (
    "Word (.doc, .docx), Excel (.xls, .xlsx), .csv, .pdf, .txt "
    "và ảnh (.png, .jpg, .gif, .webp, .bmp)"
)


class Refused(ValueError):
    """The file is not one a report takes; the message is for the person."""


def clean_name(filename: str) -> str:
    name = PurePosixPath(filename.replace("\\", "/")).name
    name = "".join(ch for ch in name if ch.isprintable()).strip().strip(".")
    return name[:255]


def _office(data: bytes, part: str) -> bool:
    """An Office Open XML file of the kind named, carrying no macro project."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
    except (zipfile.BadZipFile, ValueError, OSError):
        return False
    if "[Content_Types].xml" not in names or not any(n.startswith(part) for n in names):
        return False
    return not any(n.lower().endswith("vbaproject.bin") for n in names)


def _text(data: bytes) -> bool:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # UTF-16 with its mark (Excel's "Unicode text")
        try:
            data.decode("utf-16")
        except UnicodeDecodeError:
            return False
        return True
    return b"\x00" not in data


def _matches(ext: str, data: bytes) -> bool:
    head = data[:16]
    if ext == ".pdf":
        return head.startswith(b"%PDF-")
    if ext in (".doc", ".xls"):
        return head.startswith(_OLE)
    if ext == ".docx":
        return head.startswith(_ZIP) and _office(data, "word/")
    if ext == ".xlsx":
        return head.startswith(_ZIP) and _office(data, "xl/")
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == ".bmp":
        return head.startswith(b"BM")
    return _text(data)  # .txt, .csv


def check(filename: str, data: bytes) -> tuple[str, str]:
    """(name to keep, content type) of an accepted file; Refused otherwise."""
    name = clean_name(filename)
    ext = PurePosixPath(name).suffix.lower()
    if not name or ext not in TYPES:
        raise Refused(f"chỉ nhận {ALLOWED}")
    if not data:
        raise Refused("file rỗng")
    if len(data) > MAX_FILE_BYTES:
        raise Refused(f"file lớn hơn {MAX_FILE_BYTES // 1024 // 1024} MB")
    if not _matches(ext, data):
        raise Refused(f"nội dung file không phải {ext}; chỉ nhận {ALLOWED}")
    return name, TYPES[ext]
