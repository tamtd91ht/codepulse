"""DocStudio without a model (docs/specs/35 §12): what "Đưa vào kho" and "Sinh tài liệu" make when
the person did not choose AI. A source is cut by its own structure, word for word; a document is its
template with the tables filled from the knowledge. Nothing here reads or writes the database."""

import hashlib
import re
from collections.abc import Sequence
from typing import Any, Protocol

from app.docstudio import ai, kb, originals, outline

NO_AI = "Không dùng AI"
WHOLE = "Toàn bộ nguồn (không dùng AI)"
PICTURE = "Ảnh"
MAX_PARTS = 250  # of one source
NEEDS_AI = {
    "code": "nguồn Code cần AI đọc (mã nguồn không được chép vào kho)",
}
SAID = {
    "cut": "phần chữ dài quá {} ký tự nên chỉ hiện phần đầu; bản đầy đủ ở file gốc.",
    "partial": "{} chưa được đọc; xem trong file gốc.",
    "notes": "{} chú thích cuối trang không hiện ở đây; xem trong file gốc.",
    "missed": "{} hình không hiện được ngoài Word (biểu đồ, EMF…); xem trong file gốc.",
}
CELL_MAX = 300
SCOPE_NAMES = 20


class Source(Protocol):
    """What a push knows of one source (app.docstudio.push.Item)."""

    version_id: int
    type: str
    name: str
    note: str | None
    meta: dict[str, Any]
    digest: str | None
    place: ai.Place
    text: str
    shot: Any
    error: str | None
    complete: bool


def needs_ai(source: Source) -> str | None:
    """Why this source cannot go in without a model; None when it can."""
    if source.type == "code":
        return NEEDS_AI["code"]
    if source.shot is None and not source.text.strip():
        return "nguồn không có chữ đọc được"
    return None


def spot(heading: str, first: int, last: int) -> str:
    """Where in the source, as a person finds it again."""
    lines = f"dòng {first}" if first == last else f"dòng {first}-{last}"
    return f"{heading[:120]} · {lines}" if heading else lines


def proposal(
    *,
    key: str,
    title: str,
    body: str,
    code: str | None,
    name: str,
    where: str,
    version: int,
    lines: tuple[int, int] | None,
    digest: str,
    row: bool = False,
    images: dict[str, str] | None = None,
) -> dict[str, Any]:
    """One item of the import: `body` as the source has it, pointing at the lines it stands on. A
    table row is its own text: its lines alone would show without the names of the columns."""
    shown, whole = originals.excerpt(body)
    original = None
    if not row:
        original = {
            "version": version,
            # Only what these lines say: a change elsewhere in the file is not a change here.
            "digest": digest if lines is None else reading_digest(body, images or {}),
            "kind": "text",
            "whole": whole,
            **({"lines": list(lines)} if lines else {}),
        }
    source: dict[str, Any] = {"name": name, "where": where, "version": version}
    if lines:
        source["line"] = lines[0]
    return {
        **kb.make_item(
            kind="rule",
            key=key,
            title=title,
            body=shown,
            code=code,
            source=source,
            original=original,
        ),
        "at": {"version": version, "digest": digest, "lines": list(lines)} if lines else None,
        "size": len(body),
        "label": "new",
        "matches": None,
        "reason": "",
        "decision": None,
        "resolution": None,
        "edited_body": None,
    }


def reading_digest(text: str, images: dict[str, str]) -> str:
    """Of the words and the pictures themselves, whatever number a picture has in the file."""
    said = originals.MARK.sub(lambda m: images.get(m.group(2), m.group(0)), text.strip())
    return hashlib.sha256(said.encode()).hexdigest()


def said(words: str) -> tuple[str | None, str, str]:
    """(code, title, text) of some lines of a source."""
    text = words.strip("\n")
    lines = [line for line in text.split("\n") if line.strip()]
    first = lines[0].strip()
    if head := outline.heading(first):
        return None, outline.named(head[1]), text
    if rule := outline.coded(first):
        return rule[0], outline.short(rule[1]), text
    return None, outline.short(originals.unmark(first)), text


def free(
    taken: set[str], under: str, key: str, code: str | None, title: str
) -> tuple[str, str | None, str]:
    """A key nobody has: the same code twice in a document goes in under its name instead."""
    if key not in taken:
        return key, code, title
    if code:
        title, code = kb.clean_text(f"{code} {title}", kb.TITLE_MAX), None
    n, tried = 2, title
    while f"{under}/{kb.rule_part(tried)}" in taken:
        tried, n = f"{title[: kb.TITLE_MAX - 6]} ({n})", n + 1
    return f"{under}/{kb.rule_part(tried)}", code, tried


def _place_item(kind: str, key: str, title: str, name: str) -> dict[str, Any]:
    return {
        **kb.make_item(kind=kind, key=key, title=title, source={"name": name}),
        "label": "new",
        "matches": None,
        "reason": "",
        "decision": None,
        "resolution": None,
        "edited_body": None,
    }


def _parts(source: Source, found: dict[str, dict[str, Any]]) -> list[str]:
    """The items of one text (docs/specs/38 §6), put in `found`. What to warn about."""
    place, notes = source.place, []
    parts = outline.read(source.text)
    images = source.meta.get("images") or {}
    lines = source.text.split("\n")
    if len(parts) > MAX_PARTS:
        notes.append(
            f"{source.name}: có {len(parts)} mục, "
            f"chỉ lấy {MAX_PARTS} mục đầu; tách nguồn ra nhiều phần."
        )
        parts = parts[:MAX_PARTS]
        source.complete = False
    only = len(parts) == 1 and parts[0].code is None
    if only or not parts:  # nothing to cut it by: a person does, or a model
        put = place.put("rule", "", None, source.name)
        if put is None:
            return [f"{source.name}: không có chỗ trong cây"]
        key, _, title = free(set(found), put[1].rsplit("/", 1)[0], put[1], None, put[2])
        item = proposal(
            key=key,
            title=title,
            body=source.text,
            code=None,
            name=source.name,
            where=WHOLE,
            version=source.version_id,
            lines=(1, len(lines)),
            digest=source.digest or "",
            images=images,
        )
        item["reason"] = "Không thấy tiêu đề, bảng mã hay R1 / AC-1 để tách: cả nguồn là một mục."
        found[key] = item
        return notes
    doubled = 0
    for part in parts:
        function = "" if place.function_key else (part.functions[-1] if part.functions else "")
        title = originals.unmark(part.title)[: kb.TITLE_MAX]
        put = place.put("rule", function, part.code, title)
        if put is None:
            continue
        under = put[1].rsplit("/", 1)[0]
        if function and under not in found:
            found[under] = _place_item("function", under, function[: kb.TITLE_MAX], source.name)
        key, code, title = free(set(found), under, put[1], kb.rule_code(part.code), put[2])
        doubled += key != put[1] and part.code is not None
        item = proposal(
            key=key,
            title=title,
            body=part.text,
            code=code,
            name=source.name,
            where=spot(part.under, part.first, part.last),
            version=source.version_id,
            lines=(part.first, part.last),
            digest=source.digest or "",
            row=part.row,
            images=images,
        )
        if part.aside:
            item["decision"] = "skip"
            item["reason"] = "Phần về chính tài liệu (mục lục, lịch sử, phê duyệt): chưa chọn."
        found[key] = item
    if doubled:
        notes.append(f"{source.name}: {doubled} mã dùng lại trong tài liệu, mục sau để trống mã.")
    return notes


def items_of(sources: Sequence[Source]) -> tuple[list[dict[str, Any]], list[str], set[int]]:
    """(proposals, warnings, versions left out): a text cut by its own structure, word for word,
    a picture as one item (docs/specs/38 §6, 35 §12.12). The same shape as `ai.read_import` makes,
    labels still to be settled."""
    found: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    left: set[int] = set()
    for source in sources:
        why = source.error or needs_ai(source)
        if why:
            left.add(source.version_id)
            warnings.append(f"{source.name}: {why}")
            continue
        for kind in SAID:
            if source.meta.get(kind):
                warnings.append(f"{source.name}: {SAID[kind].format(source.meta[kind])}")
        if source.shot is None:
            warnings += _parts(source, found)
            continue
        put = source.place.put("rule", "", None, source.name)
        if put is None:
            left.add(source.version_id)
            warnings.append(f"{source.name}: không có chỗ trong cây")
            continue
        key, _, title = free(set(found), put[1].rsplit("/", 1)[0], put[1], None, put[2])
        # The words of a picture are the note somebody gave it.
        item = _place_item("rule", key, title, source.name)
        item.update(
            kb.make_item(
                kind="rule",
                key=key,
                title=title,
                body=originals.excerpt(source.note or "")[0],
                source={"name": source.name, "where": PICTURE, "version": source.version_id},
                original={
                    "version": source.version_id,
                    "digest": source.digest or "",
                    "kind": "image",
                    "whole": False,
                },
            )
        )
        found[key] = item
    items = list(found.values())
    for n, item in enumerate(items, start=1):
        item["id"] = n
    return items, warnings, left


# -- documents ------------------------------------------------------------------------------------


def _cell(text: str, limit: int = CELL_MAX) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    if len(flat) > limit:
        flat = flat[: limit - 1].rstrip() + "…"
    return flat.replace("\\", "\\\\").replace("|", "\\|")


def _is_ac(rule: dict[str, Any]) -> bool:
    return str(rule.get("code") or "").upper().startswith("AC")


def _rows_for(heading: str, rules: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    """The rules a section's table lists, and the code prefix of rows numbered here."""
    name = heading.lower()
    if "acceptance" in name:
        return [r for r in rules if _is_ac(r)], ""
    if "quy tắc" in name:
        return [r for r in rules if not _is_ac(r)], ""
    if "yêu cầu chức năng" in name:
        return rules, "FR-"
    return [], ""


def _row(header: list[str], rule: dict[str, Any], number: int, prefix: str) -> str:
    code = str(rule.get("code") or "")
    said = rule["title"] + (f": {rule['body']}" if rule.get("body") else "")
    cells = []
    for raw in header:
        h = raw.strip().lower()
        if h.startswith("mã"):
            cells.append(f"{prefix}{number}" if prefix else code or f"#{number}")
        elif h.startswith("nguồn") or "liên quan" in h:
            cells.append(code if prefix else "")  # which rule a numbered row comes from
        elif h.startswith(("quy tắc", "yêu cầu")) or "điều kiện" in h or h == "then":
            cells.append(_cell(said))
        elif h.startswith("ghi chú"):
            cells.append(_cell(str((rule.get("source") or {}).get("name") or ""), 120))
        else:
            cells.append("")
    return "| " + " | ".join(cells) + " |"


def _split_row(line: str) -> list[str]:
    return [c for c in line.strip().strip("|").split("|")]


def _fills(header: list[str]) -> bool:
    """Whether a table has a column the text of a rule goes in; another table is left alone."""
    names = [h.strip().lower() for h in header]
    return any(
        h.startswith(("quy tắc", "yêu cầu")) or "điều kiện" in h or h == "then" for h in names
    )


def _named(items: list[dict[str, Any]], scope: list[str]) -> list[str]:
    """What the document is about, by name: what was chosen (a rule by its function), or with
    no choice the modules of the tree."""
    keys = kb.by_key(items)
    out: list[str] = []
    for key in scope or [i["key"] for i in items if i["kind"] == "module" and kb.in_tree(i)]:
        item = keys.get(key)
        while item is not None and item["kind"] == "rule":
            item = keys.get(item.get("parent") or "")
        if item is not None and item["title"] not in out:
            out.append(item["title"])
    return out


def doc_body(
    template: str,
    items: list[dict[str, Any]],
    shared: list[dict[str, Any]],
    scope: list[str] | None = None,
) -> tuple[str, list[str]]:
    """(Markdown, warnings): the template as it is, its title and scope named, and the tables of
    its rule sections filled from the knowledge. What needs writing stays for the person."""
    rules = [i for i in items + shared if i["kind"] == "rule"]
    names = _named(items, scope or [])
    used: set[str] = set()  # a section's rules go in its first table that takes them
    lines = template.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    heading = ""
    filled = 0
    n = 0
    while n < len(lines):
        line = lines[n]
        if line.startswith("# ") and names:
            # A function: a name is text, never a replacement pattern (a backslash in it).
            line = re.sub(r"<[^>]*>", lambda _m: ", ".join(names[:3]), line, count=1)
        elif line.startswith("## "):
            heading = line[3:]
        elif "Trong phạm vi" in line and names:
            line = re.sub(r"<[^>]*>", lambda _m: ", ".join(names[:SCOPE_NAMES]), line, count=1)
        table = (
            line.lstrip().startswith("|")
            and n + 1 < len(lines)
            and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[n + 1]) is not None
        )
        if not table:
            out.append(line)
            n += 1
            continue
        end = n + 2
        while end < len(lines) and lines[end].lstrip().startswith("|"):
            end += 1
        chosen, prefix = _rows_for(heading, rules)
        header = _split_row(line)
        if heading in used or not _fills(header):
            chosen = []
        out += lines[n : n + 2]
        if chosen:
            used.add(heading)
            out += [_row(header, r, k, prefix) for k, r in enumerate(chosen, start=1)]
            filled += len(chosen)
        else:
            out += lines[n + 2 : end]
        n = end
    body = "\n".join(out).strip() + "\n"
    warnings = [
        f"Bản khung không dùng AI: {filled} dòng lấy từ kho, các mục còn lại để bạn viết."
        if filled
        else "Bản khung không dùng AI: mẫu không có bảng quy tắc nào để điền từ kho."
    ]
    if len(body) > ai.DOC_MAX:
        body = body[: ai.DOC_MAX]
        warnings.append("Tài liệu quá dài: phần cuối bị cắt; chọn phạm vi hẹp hơn.")
    return body, warnings


def cases(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """One empty case a rule of the scope, tied to it, for the person to write the steps."""
    rules = [i for i in items if i["kind"] == "rule"]
    out = [
        {
            "id": n,
            "title": kb.clean_text(
                (f"{r['code']} - " if r.get("code") else "") + f"Kiểm tra: {r['title']}", 300
            ),
            "category": "functional",
            "priority": "medium",
            "preconditions": "",
            "test_data": "",
            "steps": [],
            "refs": [r["key"]],
        }
        for n, r in enumerate(rules[: ai.MAX_CASES], start=1)
    ]
    warnings = ["Bộ khung không dùng AI: mỗi quy tắc một test case, bước và kết quả để bạn viết."]
    if len(rules) > ai.MAX_CASES:
        warnings.append(f"Chỉ tạo {ai.MAX_CASES} / {len(rules)} test case; chọn phạm vi hẹp hơn.")
    return out, warnings
