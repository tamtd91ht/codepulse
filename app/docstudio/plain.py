"""DocStudio without a model (docs/specs/35 §12): what "Đưa vào kho" and "Sinh tài liệu" make when
the person did not choose AI. A source goes in whole as one item of its place; a document is its
template with the tables filled from the knowledge. Nothing here reads or writes the database."""

import re
from collections.abc import Sequence
from typing import Any, Protocol

from app.docstudio import ai, kb, originals

NO_AI = "Không dùng AI"
WHOLE = "Toàn bộ nguồn (không dùng AI)"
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


def needs_ai(source: Source) -> str | None:
    """Why this source cannot go in without a model; None when it can."""
    if source.type == "code":
        return NEEDS_AI["code"]
    if source.shot is None and not source.text.strip():
        return "nguồn không có chữ đọc được"
    return None


def items_of(sources: Sequence[Source]) -> tuple[list[dict[str, Any]], list[str], set[int]]:
    """(proposals, warnings, versions left out): one item a source, at the place it was put,
    under its own name, pointing at the source for its whole text and pictures (§12.12). The same
    shape as `ai.read_import` makes, labels still to be settled."""
    found: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    left: set[int] = set()
    for source in sources:
        why = source.error or needs_ai(source)
        put = None if why else source.place.put("rule", "", None, source.name)
        if put is None:
            left.add(source.version_id)
            warnings.append(f"{source.name}: {why or 'không có chỗ trong cây'}")
            continue
        kind, key, title = put
        picture = source.shot is not None
        # The words of a picture are the note somebody gave it.
        body, whole = originals.excerpt((source.note or "") if picture else source.text)
        for said in SAID:
            if source.meta.get(said):
                warnings.append(f"{source.name}: {SAID[said].format(source.meta[said])}")
        item = kb.make_item(
            kind=kind,
            key=key,
            title=title,
            body=body,
            source={"name": source.name, "where": WHOLE},
            original={
                "version": source.version_id,
                "digest": source.digest or "",
                "kind": "image" if picture else "text",
                "whole": whole and not picture,
            },
        )
        if key in found:
            left.add(source.version_id)
            warnings.append(f"{source.name}: trùng tên với một nguồn khác ở cùng chỗ; đổi tên.")
            continue
        found[key] = {
            **item,
            "id": len(found) + 1,
            "label": "new",
            "matches": None,
            "reason": "Đưa nguyên nguồn vào kho, không dùng AI.",
            "decision": None,
            "resolution": None,
            "edited_body": None,
        }
    return list(found.values()), warnings, left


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
    warnings = ["Bộ ca khung không dùng AI: mỗi quy tắc một ca, bước và kết quả để bạn viết."]
    if len(rules) > ai.MAX_CASES:
        warnings.append(f"Chỉ tạo {ai.MAX_CASES} / {len(rules)} ca; chọn phạm vi hẹp hơn.")
    return out, warnings
