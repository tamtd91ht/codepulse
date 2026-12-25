"""The original of a source behind an item of the knowledge (docs/specs/35 §12.12). An item put in
whole, without a model, points at the version of the source it came from: that text, with its
pictures, is what people read. Its `body` is the beginning of it, for searches and lists."""

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.docstudio import kb
from app.models import BizSourceVersion

MARK = re.compile(r"!\[([^\]\n]*)\]\(asset:(\d+)\)")


@dataclass
class Kept:
    """A file kept with a version: `n` 0 the upload itself, 1… the pictures of its text."""

    n: int
    name: str
    mime: str
    data: bytes


def unmark(text: str) -> str:
    """The text with its pictures named only: for a model, a table cell, a search."""
    return MARK.sub(lambda m: f"[{m.group(1)}]", text)


def lines_of(text: str, original: dict[str, Any]) -> str:
    """The part of a source's text an item is: all of it, or the lines it names."""
    if not original.get("lines"):
        return text
    first, last = original["lines"]
    return "\n".join(text.split("\n")[first - 1 : last])


def pictures_in(text: str) -> list[int]:
    return sorted({int(m.group(2)) for m in MARK.finditer(text)})


def excerpt(text: str) -> tuple[str, bool]:
    """(the body an item shows of it, whether that is all of it)."""
    text = text.strip()
    plain = unmark(text)
    if len(plain) > kb.BODY_MAX:
        return plain[: kb.BODY_MAX - 1].rstrip() + "…", False
    return plain, plain == text


def weight(items: list[dict[str, Any]]) -> int:
    """About how long `kb.as_markdown` makes them."""
    return sum(len(i.get("body") or "") + len(i["title"]) + len(i["key"]) + 40 for i in items)


def expand(
    session: Session, items: list[dict[str, Any]], room: int
) -> tuple[list[dict[str, Any]], list[str]]:
    """The items with the whole text of their originals, as far as `room` characters go, and
    what had to stay short. For what reads the knowledge to write from it."""
    short = {
        i["key"]: i["original"]
        for i in items
        if (i.get("original") or {}).get("kind") == "text" and not i["original"].get("whole")
    }
    if not short:
        return items, []
    texts = {
        row.id: row.text
        for row in session.execute(
            select(BizSourceVersion.id, BizSourceVersion.text).where(
                BizSourceVersion.id.in_({int(o["version"]) for o in short.values()})
            )
        )
    }
    size = weight(items)
    out, warnings = [], []
    for item in items:
        original = short.get(item["key"])
        text = texts.get(int(original["version"])) if original else None
        full = unmark(lines_of(text or "", original or {})).strip()
        more = len(full) - len(item.get("body") or "")
        if full and size + more <= room:
            size += more
            item = {**item, "body": full}
        elif full:
            warnings.append(f"{item['title']}: tài liệu quá dài, chỉ dùng phần đầu.")
        out.append(item)
    return out, warnings
