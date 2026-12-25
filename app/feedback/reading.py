"""What the analysis reads of a report's attachments (docs/specs/32 §12): the text of documents,
and a few pictures for the model to look at. Everything here is data somebody uploaded."""

import logging
from dataclasses import dataclass

from app.assistant.importers import ImportError_, from_file

log = logging.getLogger(__name__)

TEXT_EACH = 12_000
TEXT_ALL = 30_000
PICTURES = 3
PICTURE_BYTES = 5 * 1024 * 1024
# What the model's reader opens; .bmp is not.
PICTURE_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


@dataclass(frozen=True)
class Doc:
    name: str
    text: str  # empty: could not be read, `note` says why
    note: str = ""


@dataclass(frozen=True)
class Picture:
    file: str  # the name it is given to the model under
    name: str
    data: bytes


def _text(name: str, data: bytes) -> str:
    if name.lower().endswith(".csv"):
        for codec in ("utf-8-sig", "utf-16", "cp1258"):
            try:
                return data.decode(codec)
            except UnicodeError:
                continue
        return data.decode("utf-8", "replace")
    return from_file(name, data)


def read(files: list[tuple[str, str, bytes]]) -> tuple[list[Doc], list[Picture]]:
    """`files`: (name, content type, bytes), in the order attached."""
    docs: list[Doc] = []
    pictures: list[Picture] = []
    left = TEXT_ALL
    for name, content_type, data in files:
        if content_type.startswith("image/"):
            ext = PICTURE_EXT.get(content_type)
            if ext and len(data) <= PICTURE_BYTES and len(pictures) < PICTURES:
                pictures.append(Picture(f"anh-{len(pictures) + 1}{ext}", name, data))
            else:
                docs.append(Doc(name, "", "ảnh không gửi cho AI (loại, dung lượng hoặc số lượng)"))
            continue
        try:
            text = _text(name, data).strip()
        except ImportError_ as exc:
            docs.append(Doc(name, "", f"không đọc được: {exc}"))
            continue
        except Exception:
            log.warning("feedback attachment not readable", extra={"kind": content_type})
            docs.append(Doc(name, "", "không đọc được"))
            continue
        kept = text[: min(TEXT_EACH, max(0, left))]
        left -= len(kept)
        note = "không có chữ" if not text else "đã cắt bớt" if len(kept) < len(text) else ""
        docs.append(Doc(name, kept, note))
    return docs, pictures
