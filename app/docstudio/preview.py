"""The preview of an import (docs/specs/38 §6): its proposals corrected, moved and cut by a person
before they are sent for approval, and what still keeps one out of the knowledge. Pure: the caller
holds the import and reads the source."""

import re
from typing import Any

from app.docstudio import ai, kb, plain

LONG = 1_500  # characters of one item of an import no model read
Item = dict[str, Any]


class NotAllowed(ValueError):
    pass


def held(item: Item) -> str | None:
    """whole: a file as one rule; long: more than a rule holds. For an import without a model."""
    if item.get("label") == "gone" or item["kind"] != "rule":
        return None
    if (item.get("original") or {}).get("kind") == "image":
        return None
    if (item.get("source") or {}).get("where") == plain.WHOLE and not item.get("named"):
        return "whole"
    size = int(item.get("size") or len(item.get("body") or ""))
    if item.get("resolution") == "edited":  # this is what goes in
        size = len(item.get("edited_body") or "")
    return "long" if size > LONG else None


def units(item: Item) -> list[str] | None:
    """The pieces an item of one line can be cut at (a table row, one long paragraph): its
    columns and sentences. None when it is cut at the lines of its source, or is all there not."""
    at, body = item.get("at"), str(item.get("body") or "")
    several = at is not None and at["lines"][1] > at["lines"][0]
    if several or held(item) != "long" or len(body) < int(item.get("size") or 0):
        return None
    if item.get("original") and not item["original"].get("whole"):
        return None
    out = [p for line in body.split("\n") for p in re.split(r"(?<=[.;!?])\s+", line) if p.strip()]
    return out if len(out) > 1 else None


def waiting(items: list[Item], read_by_ai: bool) -> list[Item]:
    """The picked items that cannot go in as they are."""
    if read_by_ai:
        return []
    return [
        i
        for i in items
        if i.get("decision") == "approve" and i.get("stage") != "applied" and held(i)
    ]


def refusal(stuck: list[Item]) -> str:
    names = "; ".join(i["title"][:60] for i in stuck[:5])
    return (
        f"{len(stuck)} mục là cả một file hoặc dài hơn {LONG} ký tự ({names}): "
        "tách mục, sửa ngắn lại, bỏ chọn, hoặc huỷ import rồi đưa vào kho lại với Dùng AI tách mục"
    )


def _next_id(items: list[Item]) -> int:
    return max((int(i["id"]) for i in items), default=0) + 1


def _known(items: list[Item], knowledge: list[Item], nodes: dict[str, str]) -> dict[str, str]:
    """{key: name} of every place there is, here, in the knowledge and in the source tree."""
    places = {i["key"]: i["title"] for i in [*knowledge, *items] if i["kind"] != "rule"}
    return {kb.COMMON_KEY: kb.COMMON_TITLE, **places, **nodes}


def _settled(item: Item, knowledge: list[Item], moved: bool) -> None:
    """Its label again, after its words or its place changed. What it was found to match stays,
    unless a person gave it another place or code; a contradiction is never settled by an edit."""
    if moved and item.get("label") != "conflict":
        item.update(label="new", matches=None)
    item.update(resolution=None, edited_body=None)
    kb.settle_labels([item], knowledge)


def _others(items: list[Item], item_id: int) -> set[str]:
    """The keys taken here. An item only listed as dropped holds none."""
    return {i["key"] for i in items if i["id"] != item_id and i.get("label") != "gone"}


def _found(items: list[Item]) -> list[Item]:
    """An item listed as dropped is not, once one of the import is that very item."""
    said = {k for i in items if i.get("label") != "gone" for k in (i["key"], i.get("matches"))}
    return [i for i in items if i.get("label") != "gone" or i["key"] not in said]


def _place(
    items: list[Item],
    module: str,
    function: str | None,
    knowledge: list[Item],
    nodes: dict[str, str],
) -> str:
    """The key of a function to put a rule in: `module` and `function` are keys of places there
    are, or names of new ones, which are proposed with the rule."""
    known = _known(items, knowledge, nodes)
    top = module if module in known and "/" not in module else kb.slug(module)
    if not function:
        under = f"{top}/{kb.SHARED}"
    elif function in known and function.startswith(top + "/"):
        under = function
    else:
        under = f"{top}/{kb.slug(function)}"
    for kind, key, name in (("module", top, module), ("function", under, function or "")):
        if key in known or key.endswith(f"/{kb.SHARED}"):
            continue
        items.append(
            {
                **kb.make_item(kind=kind, key=key, title=name),
                "id": _next_id(items),
                "label": "new",
                "matches": None,
                "existing": None,
                "reason": "Nơi mới, tạo ở bước xem trước.",
                "decision": "approve",
                "resolution": None,
                "edited_body": None,
            }
        )
    return under


def _tidy(items: list[Item], left: str) -> list[Item]:
    """Without the new places above `left` that nothing is in any more."""
    parts = left.split("/")
    emptied = {"/".join(parts[:n]) for n in range(1, len(parts))}
    for kind in ("function", "module"):
        items = [
            i
            for i in items
            if i["key"] not in emptied
            or i["kind"] != kind
            or i.get("label") != "new"
            or i.get("body")
            or any(o["key"].startswith(i["key"] + "/") for o in items)
        ]
    return items


def edit(
    items: list[Item],
    item_id: int,
    given: dict[str, Any],
    knowledge: list[Item],
    nodes: dict[str, str],
) -> list[Item]:
    """`given`: any of title, code, body, and module with function (see `_place`). Its key follows
    its code and its place; the source it came from stays with it."""
    items = [dict(i) for i in items]
    item = next((i for i in items if i["id"] == item_id), None)
    if item is None:
        raise NotAllowed("mục không còn trong import: tải lại")
    if item.get("label") == "gone":
        raise NotAllowed("mục bị bỏ chỉ chọn gỡ hoặc giữ")
    title = kb.clean_text(given.get("title", item["title"]), kb.TITLE_MAX)
    if not title:
        raise NotAllowed("mục cần có tên")
    code = item.get("code")
    if "code" in given:
        code = kb.rule_code(given["code"])
        if given["code"] and code is None:
            raise NotAllowed("mã có dạng R1, AC-2, BR.10")
    original, body = item.get("original"), item["body"]
    if given.get("body") is not None and kb.clean_text(given["body"], kb.BODY_MAX) != body:
        if original and not original.get("whole"):
            raise NotAllowed("mục có ảnh hoặc dài hơn một mục: tách mục trước rồi sửa chữ")
        original, body = None, kb.clean_text(given["body"], kb.BODY_MAX)
        item["size"] = len(body)
        item["at"], item["named"] = None, True  # what somebody wrote, no longer the source
    key = item["key"]
    if item["kind"] == "rule":
        under = item["parent"]
        if given.get("module"):
            under = _place(items, given["module"], given.get("function"), knowledge, nodes)
        # Renamed in place it keeps its key: what the knowledge has under it stays the same item.
        if under != item["parent"] or code != item.get("code"):
            key = f"{under}/{kb.rule_part(code or title)}"
    elif given.get("module") or given.get("code"):
        raise NotAllowed("chỉ chuyển và đặt mã cho quy tắc")
    if key in _others(items, item_id):
        raise NotAllowed(f"import đã có một mục khác ở nơi đó với cùng mã hoặc tên ({title[:60]})")
    before = item["key"]
    source = dict(item.get("source") or {})
    source.setdefault("as", before)  # the next version of the source finds it again by these
    source.setdefault("was", item["hash"])
    made = kb.make_item(
        kind=item["kind"],
        key=key,
        title=title,
        body=body,
        code=code,
        source=source,
        original=original,
    )
    if title != item["title"]:
        item["named"] = True
    if original is None:
        item.pop("original", None)
    item.update(made)
    _settled(item, knowledge, key != before)
    items = _found(items)
    return _tidy(items, before) if key != before else items


def cut(
    items: list[Item],
    item_id: int,
    starts: list[int],
    text: str,
    knowledge: list[Item],
    images: dict[str, str] | None = None,
) -> list[Item]:
    """One item into several: `starts` are the lines of the source where a new one begins, or for
    an item of one line its `units`, counted from 1. Every word and picture stays; the first part
    keeps the item's code and key, but for a whole file, which had the name of the file."""
    items = [dict(i) for i in items]
    n = next((k for k, i in enumerate(items) if i["id"] == item_id), None)
    if n is None:
        raise NotAllowed("mục không còn trong import: tải lại")
    item = items[n]
    at, pieces = item.get("at"), units(item)
    if pieces is None and not at:
        raise NotAllowed("mục này không còn gắn với dòng nào của nguồn nên không tách được")
    if pieces is not None or not at:
        first, last = 1, len(pieces or [])
    else:
        first, last = int(at["lines"][0]), int(at["lines"][1])
    edges = sorted({s for s in starts if first < s <= last})
    if not edges:
        raise NotAllowed("chọn ít nhất một dòng để bắt đầu mục mới")
    if len(items) + len(edges) > ai.MAX_ITEMS:
        raise NotAllowed(f"một import giữ tối đa {ai.MAX_ITEMS} mục")
    lines = text.split("\n")
    under = item["key"].rsplit("/", 1)[0]
    taken = _others(items, item_id)
    whole = (item.get("source") or {}).get("where") == plain.WHOLE
    out: list[Item] = []
    for a, b in zip([first, *edges], [*(e - 1 for e in edges), last], strict=True):
        words = "\n".join(pieces[a - 1 : b] if pieces else lines[a - 1 : b])
        if not words.strip():
            continue
        code, title, body = plain.said(words)
        if not out:
            code = item.get("code") or code
            if not whole:
                title = item["title"]
        key = item["key"] if not out and not whole else f"{under}/{kb.rule_part(code or title)}"
        key, code, title = plain.free(taken, under, key, code, title)
        taken.add(key)
        made = plain.proposal(
            key=key,
            title=title,
            body=body,
            code=code,
            name=item["source"]["name"],
            where=str(item["source"].get("where") or "") if pieces else plain.spot("", a, b),
            version=int((at or item["source"]).get("version") or 0),
            lines=None if pieces else (a, b),
            digest=str((at or {}).get("digest") or ""),
            row=bool(pieces),
            images=images,
        )
        if pieces and item["source"].get("line"):
            made["source"]["line"] = item["source"]["line"]
        made["id"] = item["id"] if not out else _next_id([*items, *out])
        made["decision"] = "approve"
        _settled(made, knowledge, True)
        out.append(made)
    if len(out) < 2:
        raise NotAllowed("cách tách này chỉ còn một mục có chữ")
    return _found(items[:n] + out + items[n + 1 :])
