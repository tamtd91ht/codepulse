"""The knowledge base of a dự án (docs/specs/35 §3): versions holding every item whole, item
keys stable across imports, comparing two versions, rolling back, applying an approved import."""

import hashlib
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import BizNode, BizVersion

KINDS = ("module", "function", "rule")
LABELS = ("new", "changed", "duplicate", "conflict")
RESOLUTIONS = ("keep_old", "take_new", "edited")
# §10: rules of a whole module sit in its function "Chung"; those of the whole dự án in a module.
SHARED = "chung"
COMMON_KEY = "chung-toan-du-an"
BY_HAND = "Nhập tay"  # the source of a rule typed in the knowledge itself
COMMON_TITLE = "Chung toàn dự án"
SLUG_MAX = 60
TITLE_MAX = 300
BODY_MAX = 8_000
CODE_MAX = 20
SOURCE_MAX = 200
RULE_CODE = re.compile(r"^[A-Za-z]{1,6}[-_. ]?\d{1,4}(?:\.\d{1,4})*[a-z]?$")


def slug(text: str) -> str:
    """ASCII words joined by "-", Vietnamese marks dropped ("Đăng nhập" -> "dang-nhap")."""
    folded = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    ascii_text = folded.encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", ascii_text)
    out = "-".join(words)[:SLUG_MAX].strip("-")
    return out or "muc"


def rule_code(code: str | None) -> str | None:
    """A rule's code as written in the documents (R1, AC-2, BR.10), when it looks like one."""
    value = (code or "").strip()[:CODE_MAX]
    return value if value and RULE_CODE.match(value) else None


def item_key(module: str, function: str | None = None, rule: str | None = None) -> str:
    """`module`, `module/function`, `module/function/r-<code or title>`."""
    parts = [slug(module)]
    if function:
        parts.append(slug(function))
    if rule:
        parts.append(rule_part(rule))
    return "/".join(parts)


def rule_part(rule: str) -> str:
    code = rule_code(rule)
    return "r-" + (slug(code) if code else slug(rule))


def item_hash(kind: str, title: str, body: str) -> str:
    return hashlib.sha256(f"{kind}\0{title.strip()}\0{body.strip()}".encode()).hexdigest()[:16]


def clean_text(value: Any, limit: int) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value or "")).strip()[:limit]


def make_item(
    *,
    kind: str,
    key: str,
    title: str,
    body: str = "",
    code: str | None = None,
    source: dict[str, Any] | None = None,
    original: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """`original` (§12.12): {version, digest, kind: text | image, whole}, the source this item is
    word for word. Unless `body` is all of it, it is the original that tells a change."""
    title = clean_text(title, TITLE_MAX) or key
    body = clean_text(body, BODY_MAX)
    said = body
    given = source or {}
    spot: dict[str, Any] = {
        k: int(given[k]) for k in ("version", "line") if isinstance(given.get(k), int)
    }
    # Corrected in the preview of its import: the key and hash the source itself gave it.
    spot |= {k: str(given[k])[:400] for k in ("as", "was") if given.get(k)}
    if original is not None and not original.get("whole"):
        said = f"original\0{original['digest']}"
        if original["kind"] == "image":  # its note is a text of its own
            said += f"\0{body}"
    parent = key.rsplit("/", 1)[0] if "/" in key else None
    return {
        "key": key,
        "kind": kind,
        "parent": parent,
        "code": rule_code(code) if kind == "rule" else None,
        "title": title,
        "body": body,
        "source": {
            "name": clean_text((source or {}).get("name"), SOURCE_MAX),
            "where": clean_text((source or {}).get("where"), SOURCE_MAX),
            **spot,  # the version of the source and the line in it (docs/specs/38 §6)
        },
        "hash": item_hash(kind, title, said),
        **({"original": original} if original else {}),
    }


# What the team says of an item, not its source (docs/specs/38 §9): no part of the hash, so no
# document goes stale over it, and kept when an import or an edit writes the item again.
# `order` of a place: the last part of the keys inside it, as they are to be shown; `pos`: of a
# module among the modules.
OWN = ("priority", "order", "pos")
PRIORITIES = ("high", "medium", "low")
PRIORITY_NAME = {"high": "cao", "medium": "trung bình", "low": "thấp"}


def with_own(new: dict[str, Any], old: dict[str, Any] | None) -> dict[str, Any]:
    return {**{k: old[k] for k in OWN if k in old}, **new} if old else new


def placing(items: Iterable[dict[str, Any]]) -> Callable[[str], tuple[tuple[int, str], ...]]:
    """A key's place in the tree as the team ordered it, each place before what is in it."""
    first: dict[str, int] = {}
    for item in items:
        if isinstance(item.get("pos"), int) and "/" not in item["key"]:
            first[item["key"]] = item["pos"]
        for n, part in enumerate(item.get("order") or []):
            first[f"{item['key']}/{part}"] = n

    def at(key: str) -> tuple[tuple[int, str], ...]:
        parts = key.split("/")
        return tuple(
            (first.get("/".join(parts[: n + 1]), 1_000_000), part) for n, part in enumerate(parts)
        )

    return at


def ordered(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parents before children, then as the team ordered them, then by key: how a version is
    kept and shown."""
    at = placing(items)
    return sorted(items, key=lambda i: (i["key"].count("/"), at(i["key"])))


# -- versions ---------------------------------------------------------------------------------


def current(session: Session, bp_id: int) -> BizVersion | None:
    return session.scalar(
        select(BizVersion)
        .where(BizVersion.business_project_id == bp_id)
        .order_by(BizVersion.number.desc())
        .limit(1)
    )


def version(session: Session, bp_id: int, number: int) -> BizVersion | None:
    return session.scalar(
        select(BizVersion).where(
            BizVersion.business_project_id == bp_id, BizVersion.number == number
        )
    )


def current_items(session: Session, bp_id: int) -> list[dict[str, Any]]:
    head = current(session, bp_id)
    return list(head.items or []) if head else []


def current_hashes(session: Session, bp_id: int) -> list[dict[str, Any]]:
    """The current items without their texts ({key, hash}): enough to tell what changed, for a
    screen that asks about many (the bodies of a large knowledge are megabytes)."""
    row = session.execute(
        text(
            "SELECT i.item ->> 'key' AS key, i.item ->> 'hash' AS hash "
            "FROM (SELECT items FROM biz_versions WHERE business_project_id = :bp "
            "ORDER BY number DESC LIMIT 1) v, jsonb_array_elements(v.items) AS i(item)"
        ),
        {"bp": bp_id},
    )
    return [{"key": r.key, "hash": r.hash} for r in row]


def by_key(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {i["key"]: i for i in items}


def save_version(
    session: Session,
    bp_id: int,
    items: list[dict[str, Any]],
    *,
    user_id: int | None,
    note: str,
    import_id: int | None = None,
    rollback_of: int | None = None,
) -> BizVersion:
    """The next version of the dự án's knowledge. Callers hold the dự án row lock (`lock`)."""
    last = session.scalar(
        select(func.max(BizVersion.number)).where(BizVersion.business_project_id == bp_id)
    )
    row = BizVersion(
        business_project_id=bp_id,
        number=(last or 0) + 1,
        items=ordered(with_parents(items, _node_names(session, bp_id))),
        note=note[:500],
        import_id=import_id,
        rollback_of=rollback_of,
        created_by=user_id,
    )
    row.item_count = len(row.items)
    session.add(row)
    ensure_nodes(session, bp_id, row.items, user_id)
    session.flush()
    return row


def _node_names(session: Session, bp_id: int) -> dict[str, str]:
    rows = session.execute(
        select(BizNode.key, BizNode.name).where(BizNode.business_project_id == bp_id)
    )
    return {key: name for key, name in rows}


def in_tree(item: dict[str, Any]) -> bool:
    """A module or function shown as a node: the shared parts are not places of their own."""
    parts = item["key"].split("/")
    return item["kind"] in ("module", "function") and not (
        parts[0] == COMMON_KEY or (len(parts) > 1 and parts[1] == SHARED)
    )


def ensure_nodes(
    session: Session, bp_id: int, items: list[dict[str, Any]], user_id: int | None
) -> None:
    """The source tree has a node for every module and function of the knowledge, called the
    same (§10.1).
    Callers hold the dự án row lock."""
    nodes = {
        n.key: n
        for n in session.scalars(select(BizNode).where(BizNode.business_project_id == bp_id))
    }
    for item in ordered([i for i in items if in_tree(i)]):
        known = nodes.get(item["key"])
        if known is not None:
            if known.name != item["title"]:  # corrected by hand, or rolled back
                known.name = item["title"]
            continue
        parent = nodes.get(item.get("parent") or "")
        node = BizNode(
            business_project_id=bp_id,
            parent_id=parent.id if parent else None,
            kind="function" if parent else "module",
            name=item["title"],
            key=item["key"],
            created_by=user_id,
        )
        session.add(node)
        session.flush()
        nodes[node.key] = node


def with_parents(
    items: list[dict[str, Any]], names: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """Every item's module and function exist: a rule never hangs without its chain. `names`:
    what the source tree calls them."""
    names = names or {}
    keys = by_key(items)
    out = list(items)
    for item in items:
        parent = item.get("parent")
        while parent and parent not in keys:
            kind = "function" if "/" in parent else "module"
            last = parent.rsplit("/", 1)[-1]
            known = COMMON_TITLE if parent == COMMON_KEY else "Chung" if last == SHARED else last
            stub = make_item(kind=kind, key=parent, title=names.get(parent) or known)
            keys[parent] = stub
            out.append(stub)
            parent = stub["parent"]
    return out


@dataclass
class Change:
    key: str
    change: str  # added | removed | changed
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None


@dataclass
class Comparison:
    added: int = 0
    removed: int = 0
    changed: int = 0
    changes: list[Change] = field(default_factory=list)


class Unchanged(ValueError):
    """An edit that says what the item says already."""


class Original(ValueError):
    """The text is that of a source, longer than an item: it is changed at the source."""


class Taken(ValueError):
    """That place has the rule already: `args[0]` is it."""


def add_rule(
    items: list[dict[str, Any]], place: str, *, code: str | None, title: str, body: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The knowledge with one rule written by hand under `place`: the key of a function, of a
    module (its shared rules) or COMMON_KEY. The key is made as an import makes it, so a later
    import naming it the same finds it. Never over another item, nor a second time under another
    key: an import may have kept an older key when it gave a rule its code (Taken)."""
    under = place if "/" in place else f"{place}/{SHARED}"
    key = f"{under}/{rule_part(code or title)}"
    code = rule_code(code)
    for old in items:
        if old["kind"] != "rule" or old.get("parent") != under:
            continue
        theirs = old.get("code")
        # A code on one side only, or none: the same name is the same rule.
        mine, other = (code, theirs) if code and theirs else (title, old["title"])
        if slug(mine) == slug(other) or old["key"] == key:
            raise Taken(old)
    new = make_item(
        kind="rule", key=key, title=title, body=body, code=code, source={"name": BY_HAND}
    )
    return [*items, new], new


def edit_item(
    items: list[dict[str, Any]], key: str, *, title: str, body: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The knowledge with one item said differently. Its key and its code (which the key is
    made of) stay, so that the documents, test cases and later imports about it still find it.
    KeyError when there is none."""
    old = by_key(items)[key]
    original = old.get("original")
    retyped = clean_text(body, BODY_MAX) != old["body"]
    if original and original["kind"] == "text" and retyped:
        if not original.get("whole"):
            raise Original(key)
        original = None  # corrected by hand: no longer what the source says
    new = make_item(
        kind=old["kind"],
        key=key,
        title=title,
        body=body,
        code=old.get("code"),
        source=old.get("source"),
        original=original,
    )
    if new["hash"] == old["hash"]:
        raise Unchanged(key)
    new = with_own(new, old)
    return [new if i["key"] == key else i for i in items], new


def remove_item(
    items: list[dict[str, Any]], key: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the knowledge without one item and all that is under it, what went). KeyError when
    there is none."""
    by_key(items)[key]
    gone = [i for i in items if i["key"] == key or i["key"].startswith(key + "/")]
    keys = {i["key"] for i in gone}
    return [i for i in items if i["key"] not in keys], gone


def without(
    items: list[dict[str, Any]], keys: Iterable[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the knowledge without the items named, what went). Only what is named goes: a module
    or a function that still holds an item not named stays, since that item needs its place."""
    wanted = set(keys)
    staying = [i["key"] for i in items if i["key"] not in wanted]
    held = {k for k in wanted if any(s.startswith(k + "/") for s in staying)}
    gone = [i for i in items if i["key"] in wanted and i["key"] not in held]
    out = {i["key"] for i in gone}
    return [i for i in items if i["key"] not in out], gone


def from_source(items: list[dict[str, Any]], name: str, root: str | None) -> list[str]:
    """The keys of what a source of this name put under `root` (anywhere when None): an item
    says which source it was last read from, by name."""
    name = clean_text(name, SOURCE_MAX)
    if not name:
        return []
    return [
        i["key"]
        for i in items
        if (i.get("source") or {}).get("name") == name
        and (root is None or i["key"] == root or i["key"].startswith(root + "/"))
    ]


def compare(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> Comparison:
    a, b = by_key(old), by_key(new)
    out = Comparison()
    for key in sorted(set(a) | set(b), key=lambda k: (k.count("/"), k)):
        before, after = a.get(key), b.get(key)
        if before is None:
            out.added += 1
            out.changes.append(Change(key, "added", after=after))
        elif after is None:
            out.removed += 1
            out.changes.append(Change(key, "removed", before=before))
        elif before["hash"] != after["hash"]:
            out.changed += 1
            out.changes.append(Change(key, "changed", before=before, after=after))
    return out


def descendants(items: list[dict[str, Any]], scope: list[str]) -> list[dict[str, Any]]:
    """The items a scope covers: each chosen key, everything under it, and its parents (for the
    context a document needs)."""
    keys = by_key(items)
    chosen = [k for k in scope if k in keys]
    picked: dict[str, dict[str, Any]] = {}
    for item in items:
        if any(item["key"] == k or item["key"].startswith(k + "/") for k in chosen):
            picked[item["key"]] = item
    for key in list(picked):
        parent = picked[key].get("parent")
        while parent and parent in keys and parent not in picked:
            picked[parent] = keys[parent]
            parent = keys[parent].get("parent")
    return ordered(list(picked.values()))


def inherited(items: list[dict[str, Any]], scope: list[str]) -> list[dict[str, Any]]:
    """What a scope inherits besides itself (§10.1): the shared rules of its modules and those
    of the whole dự án. A scope of everything (empty) inherits nothing more."""
    if not scope:
        return []
    have = {i["key"] for i in descendants(items, scope)}
    if not have:
        return []
    roots = [COMMON_KEY, *sorted({f"{k.split('/')[0]}/{SHARED}" for k in scope})]
    return ordered(
        [
            i
            for i in items
            if i["key"] not in have
            and any(i["key"] == r or i["key"].startswith(r + "/") for r in roots)
        ]
    )


def as_markdown(items: list[dict[str, Any]], body_limit: int | None = None) -> str:
    """The items as an outline for a prompt or a skill's input file."""
    lines: list[str] = []
    for item in ordered(items):
        depth = item["key"].count("/")
        head = "#" * (depth + 2)
        code = f"{item['code']} · " if item.get("code") else ""
        weight = PRIORITY_NAME.get(item.get("priority") or "")
        said = f" (ưu tiên {weight})" if weight else ""
        lines.append(f"{head} {code}{item['title']}{said}  `{item['key']}`")
        body = item.get("body") or ""
        if body_limit is not None and len(body) > body_limit:
            body = body[:body_limit] + "…"
        if body:
            lines.append(body)
        lines.append("")
    return "\n".join(lines).strip()


# -- an import's proposals --------------------------------------------------------------------


def moved_on(proposals: list[dict[str, Any]], kb: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`settle_labels`, and which proposals the knowledge changed under since they were last
    shown (their item was corrected, deleted or added meanwhile). Those lose their pick: what the
    approver agreed to was said against a text that is no longer there."""
    before = [((p.get("existing") or {}).get("hash"), p.get("label")) for p in proposals]
    settle_labels(proposals, kb)
    moved = []
    for p, (known, label) in zip(proposals, before, strict=True):
        now = (p["existing"] or {}).get("hash")
        if label == "conflict" and now is not None and p["label"] != "duplicate":
            p["label"] = "conflict"  # settling never decides one
        if now != known and p["label"] != "duplicate":
            p["decision"] = p["resolution"] = p["edited_body"] = None
            moved.append(p)
    return moved


def _shown(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": item["title"],
        "body": item["body"][:1_500],
        "hash": item["hash"],
        "original": item.get("original"),
    }


def carried(proposals: list[dict[str, Any]], kb: list[dict[str, Any]], theirs: set[str]) -> None:
    """In place: what a person corrected or moved in the preview of an earlier version of the
    source (`theirs`: keys it put in the knowledge) is found again under where they put it, and
    keeps their words as long as the source says what it said then."""
    index = {
        i["source"]["as"]: i
        for i in kb
        if i["key"] in theirs and i["kind"] == "rule" and (i.get("source") or {}).get("as")
    }
    taken = {p["key"] for p in proposals}
    for p in proposals:
        mine = index.get(p["key"])
        if p["kind"] != "rule" or mine is None:
            continue
        if mine["key"] != p["key"] and mine["key"] in taken:
            continue
        was = p["hash"]
        same = was == mine["source"].get("was")
        words = mine if same else p
        original = p.get("original") if not same or mine.get("original") else None
        made = make_item(
            kind="rule",
            key=mine["key"],
            title=words["title"],
            body=words["body"],
            code=mine.get("code"),
            source={**p["source"], "as": p["key"], "was": was},
            original=original,
        )
        if original is None:
            p.pop("original", None)
        if same:
            p["named"] = True
            if original is None:
                p["size"] = len(made["body"])
                p["at"] = None
        p.update(made)
        taken.add(made["key"])


def gone(
    proposals: list[dict[str, Any]], kb: list[dict[str, Any]], theirs: Iterable[str]
) -> list[dict[str, Any]]:
    """The rules that came from the sources of an import (`theirs`: their keys) and are not in
    what those say now: proposed to be taken out, never picked by themselves (docs/specs/38 §6)."""
    said = {p["key"] for p in proposals} | {p.get("matches") for p in proposals}
    keys = by_key(kb)
    return [
        {
            **keys[key],
            "label": "gone",
            "matches": key,
            "existing": _shown(keys[key]),
            "reason": "Có ở bản trước của nguồn này, không thấy ở bản mới.",
            "decision": "skip",
            "resolution": None,
            "edited_body": None,
        }
        for key in dict.fromkeys(theirs)
        if key in keys and keys[key]["kind"] == "rule" and key not in said
    ]


def settle_labels(proposals: list[dict[str, Any]], kb: list[dict[str, Any]]) -> None:
    """The server's own check of the AI's labels (docs/specs/35 §4.3), in place: the same key
    and content is a duplicate; the same key with other content is at least a change; a match
    the knowledge does not hold is new."""
    keys = by_key(kb)
    for p in proposals:
        p.pop("filled", None)  # only for putting the answers together (ai.absorb)
        if p.get("label") == "gone":  # an item to take out: it is there, or it went already
            there = keys.get(p["key"])
            p["existing"] = _shown(there) if there else None
            continue
        matched = p.get("matches")
        if matched and (matched not in keys or keys[matched]["kind"] != p["kind"]):
            matched = None  # a rule never replaces a module (or the other way round)
        same = keys.get(p["key"])
        if matched is None and same is not None:
            matched = p["key"]
        p["matches"] = matched
        old = keys.get(matched) if matched else None
        p["existing"] = _shown(old) if old else None
        label = p.get("label") if p.get("label") in LABELS else "new"
        if old is None:
            label = "new"
        elif old["hash"] == p["hash"]:
            label = "duplicate"
        elif label in ("new", "duplicate"):
            label = "changed"
        p["label"] = label


def apply(
    kb: list[dict[str, Any]], proposals: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], int]:
    """The knowledge after the approved proposals (§4.5-6). Returns (items, how many changed).
    A conflict goes in only resolved: kept (nothing), taken, or with the approver's own text."""
    keys = by_key(kb)
    changed = 0
    out: set[str] = set()
    for p in proposals:
        if p.get("decision") != "approve":
            continue
        if p.get("label") == "gone":
            out.add(p["key"])
            continue
        target = p.get("matches") or p["key"]
        label = p.get("label")
        if label == "conflict":
            resolution = p.get("resolution")
            if resolution == "keep_old":
                continue
            if resolution not in ("take_new", "edited"):
                raise ValueError(f"mục mâu thuẫn chưa được xử lý: {p['title']}")
        body = p.get("edited_body") if p.get("resolution") == "edited" else p["body"]
        old = keys.get(target)
        new = make_item(
            kind=p["kind"],
            key=target,
            title=p["title"],
            body=body if body is not None else p["body"],
            code=p.get("code"),
            source=p.get("source"),
            original=None if p.get("resolution") == "edited" else p.get("original"),
        )
        if old is not None and old["hash"] == new["hash"]:
            if old.get("source") != new["source"]:
                keys[target] = {**old, "source": new["source"]}
            if new.get("original"):  # the same words, now with the file they are from
                keys[target] = {**keys[target], "original": new["original"]}
            continue
        keys[target] = with_own(new, old)
        changed += 1
    left, went = without(list(keys.values()), out)
    return ordered(left), changed + len(went)
