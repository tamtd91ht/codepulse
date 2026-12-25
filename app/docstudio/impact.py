"""What rests on items of the knowledge (docs/specs/38 §3): said before they are taken out."""

from typing import Any

from pydantic import BaseModel

from app.docstudio import kb, trace


class DocHit(BaseModel):
    id: int
    kind: str
    title: str
    status: str
    cases: int  # of a test case set: how many test one of the items


class Impact(BaseModel):
    modules: int = 0
    functions: int = 0
    rules: int = 0
    names: list[str] = []  # the first of them, as the person knows them
    docs: list[DocHit] = []
    cases: int = 0
    restored: int = 0  # a rollback: items of then that are not there today
    version: int | None = None  # the knowledge this was worked out on

    @property
    def items(self) -> int:
        return self.modules + self.functions + self.rules


NAMES_MAX = 200


def under(items: list[dict[str, Any]], keys: list[str]) -> list[dict[str, Any]]:
    """The items named and everything inside them."""
    wanted = {k for k in keys if k}
    return [i for i in items if i["key"] in wanted or any(p in wanted for p in _parents(i["key"]))]


def _parents(key: str) -> list[str]:
    parts = key.split("/")
    return ["/".join(parts[:n]) for n in range(1, len(parts))]


def named(item: dict[str, Any]) -> str:
    return f"{item['code']} · {item['title']}" if item.get("code") else str(item["title"])


def of(
    items: list[dict[str, Any]], docs: list[dict[str, Any]], known: dict[str, str] | None = None
) -> Impact:
    """`docs`: {id, kind, title, status, refs, cases}, the written documents of the dự án.
    `known`: {key in a change set: key the documents know the item by}."""
    out = Impact(names=[named(i) for i in kb.ordered(items)[:NAMES_MAX]])
    for item in items:
        if item["kind"] == "module":
            out.modules += 1
        elif item["kind"] == "function":
            out.functions += 1
        else:
            out.rules += 1
    keys = {(known or {}).get(i["key"], i["key"]) for i in items}
    for doc in docs:
        if not keys & set(doc.get("refs") or {}):
            continue
        cases = sum(1 for c in doc.get("cases") or [] if keys & set(c.get("refs") or []))
        out.cases += cases
        out.docs.append(
            DocHit(
                id=doc["id"],
                kind=doc["kind"],
                title=doc["title"],
                status=doc["status"],
                cases=cases,
            )
        )
    return out


def rolled_back(
    now: list[dict[str, Any]], then: list[dict[str, Any]], docs: list[dict[str, Any]]
) -> Impact:
    """Going back to `then`: the items of today it lacks or says differently, how many come back,
    and the documents up to date today that will not be."""
    diff = kb.compare(now, then)
    today, back = kb.by_key(now), kb.by_key(then)
    hit = [
        d
        for d in docs
        if not trace.staleness(d["refs"], today).stale and trace.staleness(d["refs"], back).stale
    ]
    out = of([c.before for c in diff.changes if c.before], hit)
    out.restored = diff.added
    return out
