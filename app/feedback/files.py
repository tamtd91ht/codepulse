"""Files attached to a report (docs/specs/32 §11, user 2026-12-25): documents and pictures only.

A file is taken by its extension **and** its content: the name must end in one of the listed
extensions and the bytes must be what that extension says (a renamed program is refused). The
content type stored is the one of the extension, never the one the browser sent.
"""

import io
import zipfile
from pathlib import PurePosixPath
from xml.etree.ElementTree import ParseError

from app.assistant.importers import ImportError_, _safe_xml, _zip_ok

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILES = 5
UPLOADS_PER_DAY = 30  # a person, across their reports (re-uploads count)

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


def _wide(name: str) -> bytes:
    return name.encode("utf-16-le")


# Names of the streams in an OLE file's directory (kept as UTF-16).
_OLE_STREAMS = {".doc": (_wide("WordDocument"),), ".xls": (_wide("Workbook"), _wide("Book"))}
_OLE_MACROS = _wide("_VBA_PROJECT")  # the macro project of Word and of Excel


def _legacy(ext: str, data: bytes) -> bool:
    """A Word / Excel 97-2003 file of the kind named (not another OLE file such as an
    installer), carrying no VBA project."""
    if not data.startswith(_OLE):
        return False
    return any(name in data for name in _OLE_STREAMS[ext]) and _OLE_MACROS not in data


_PARTS = ("word/", "xl/", "docProps/", "_rels/", "customXml/")
_UNSAFE_PARTS = ("vbaproject", "/embeddings/", "/activex/")
_UNSAFE_TYPES = (b"macroenabled", b"vbaproject", b"activex", b"oleobject")
_MAX_ENTRIES = 3_000
_MAX_XML = 2 * 1024 * 1024


def _office(data: bytes, main: str) -> bool:
    """An Office Open XML file of the kind named and nothing else: its main part is there,
    every entry is a part of such a document, and it has no macro project, embedded object,
    ActiveX control or link to an outside template."""
    try:
        _zip_ok(data, "Office")  # unpacks to no more than a document would
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            names = [e.filename for e in entries]
            if len(names) > _MAX_ENTRIES or main not in names:
                return False
            if "[Content_Types].xml" not in names:
                return False
            for entry in entries:
                name = entry.filename
                if name != "[Content_Types].xml" and not name.startswith(_PARTS):
                    return False
                if any(mark in f"/{name.lower()}" for mark in _UNSAFE_PARTS):
                    return False
                listing = name == "[Content_Types].xml"
                if not listing and not name.lower().endswith(".rels"):
                    continue
                if entry.file_size > _MAX_XML:
                    return False
                text = archive.read(entry)
                if listing and any(mark in text.lower() for mark in _UNSAFE_TYPES):
                    return False
                # Read as XML, never by pattern: a crafted part would make a search very slow.
                for tag in _safe_xml(text, "Office").iter():
                    if tag.get("TargetMode", "").lower() != "external":
                        continue
                    if not tag.get("Type", "").lower().endswith("/hyperlink"):
                        return False
    except (
        ImportError_,
        ParseError,
        zipfile.BadZipFile,
        ValueError,
        OSError,
        RuntimeError,
        NotImplementedError,
    ):
        return False
    return True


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
        return _legacy(ext, data)
    if ext == ".docx":
        return head.startswith(_ZIP) and _office(data, "word/document.xml")
    if ext == ".xlsx":
        return head.startswith(_ZIP) and _office(data, "xl/workbook.xml")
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
