"""Traceability (docs/specs/35 §6): which documents rest on which business items, and which
need writing again because an item they used changed or left the knowledge. Only direct
references count: a change does not spread down the chain."""

from dataclasses import dataclass, field
from typing import Any

from app.docstudio import kb

COLUMNS = ("brd", "srs", "testcases", "automation")


@dataclass
class Staleness:
    changed: list[str] = field(default_factory=list)  # keys whose content changed
    removed: list[str] = field(default_factory=list)  # keys gone from the knowledge

    @property
    def stale(self) -> bool:
        return bool(self.changed or self.removed)


def staleness(refs: dict[str, str], current: dict[str, dict[str, Any]]) -> Staleness:
    out = Staleness()
    for key, digest in sorted(refs.items()):
        item = current.get(key)
        if item is None:
            out.removed.append(key)
        elif item["hash"] != digest:
            out.changed.append(key)
    return out


def refs_of(items: list[dict[str, Any]]) -> dict[str, str]:
    return {i["key"]: i["hash"] for i in items}


def case_refs(cases: list[dict[str, Any]], scope_refs: dict[str, str]) -> dict[str, str]:
    """A test case document rests on the items its cases test (each with its hash at
    generation, from the scope's refs)."""
    used = {r for c in cases for r in c.get("refs") or []}
    return {k: v for k, v in scope_refs.items() if k in used}


def matrix(items: list[dict[str, Any]], docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per current item: per column, the documents referring to it, each marked stale
    when it used another content of the item. `docs`: {id, kind, title, status, refs, cases?}."""
    current = kb.by_key(items)
    rows: dict[str, dict[str, Any]] = {
        i["key"]: {
            "key": i["key"],
            "kind": i["kind"],
            "code": i.get("code"),
            "title": i["title"],
            **{c: [] for c in COLUMNS},
        }
        for i in kb.ordered(items)
    }
    for doc in docs:
        refs: dict[str, str] = doc.get("refs") or {}
        per_key: dict[str, int] = {}
        for case in doc.get("cases") or []:
            for r in case.get("refs") or []:
                per_key[r] = per_key.get(r, 0) + 1
        for key, digest in refs.items():
            row = rows.get(key)
            if row is None:
                continue
            row[doc["kind"]].append(
                {
                    "id": doc["id"],
                    "title": doc["title"],
                    "status": doc["status"],
                    "stale": current[key]["hash"] != digest,
                    "cases": per_key.get(key) or None,
                }
            )
    return list(rows.values())
