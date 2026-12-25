"""Traceability (docs/specs/35 §6): which documents rest on which business items, and which
need writing again because an item they used changed or left the knowledge. Only direct
references count: a change does not spread down the chain."""

from collections.abc import Callable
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


def ancestors(key: str) -> list[str]:
    """The places an item is in, itself last."""
    parts = key.split("/")
    return ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]


def within(key: str, place: str | None) -> bool:
    return not place or key == place or key.startswith(place + "/")


def touches(doc: dict[str, Any], place: str | None) -> bool:
    """A document about something in this module or function (or about everything)."""
    if place and doc.get("imported") and not doc.get("scope"):
        return False  # an upload without a place is about none (38 §11)
    said = [*(doc.get("scope") or []), *(doc.get("refs") or {})]
    return not place or not said or any(within(k, place) for k in said)


def is_ac(item: dict[str, Any]) -> bool:
    return str(item.get("code") or "").upper().startswith("AC")


def matrix(
    items: list[dict[str, Any]],
    docs: list[dict[str, Any]],
    linked: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """One row per current item, each with what rests on it **or on anything inside it**: a
    module counts the cases of its rules, each case once (docs/specs/38 §7).

    `docs`: {id, kind, title, status, refs, cases?}. `linked`: the live cases of the Testcase
    module written from items ({id, refs, status, bugs}), None when the reader may not see them."""
    current = kb.by_key(items)
    rows: dict[str, dict[str, Any]] = {
        i["key"]: {
            "key": i["key"],
            "kind": i["kind"],
            "code": i.get("code"),
            "title": i["title"],
            **{c: [] for c in COLUMNS},
            "cases": 0,  # of the test case sets
            "rules": 0,
            "covered": 0,
            "ac": 0,
            "ac_covered": 0,
            "linked": 0 if linked is not None else None,
            "results": {},  # latest result -> live cases of Testcase
            "bugs": [],  # open ones
        }
        for i in kb.ordered(items)
    }
    tested: set[str] = set()
    for doc in docs:
        found: dict[str, bool] = {}  # row -> one of its items changed since
        for key, digest in (doc.get("refs") or {}).items():
            if key in current:
                for place in ancestors(key):
                    found[place] = found.get(place, False) or current[key]["hash"] != digest
        # One that is gone is told where it was; with nothing left there, on all the document.
        lost = [p for k in doc.get("refs") or {} if k not in current for p in ancestors(k)]
        near = [p for p in lost if p in found] or list(found) or [p for p in lost if p in rows]
        if lost:
            found.update(dict.fromkeys(near, True))
        # An uploaded one rests on no item: it is about the places it was given (38 §11).
        for place in doc.get("places") or []:
            found.update({p: found.get(p, False) for p in ancestors(place)})
            inside = (k for k, i in current.items() if _function(i) and within(k, place))
            found.update({k: found.get(k, False) for k in inside})
        counts: dict[str, int] = {}
        for case in doc.get("cases") or []:
            refs = [r for r in case.get("refs") or [] if r in current]
            tested.update(refs)
            for place in {p for r in refs for p in ancestors(r)}:
                counts[place] = counts.get(place, 0) + 1
        for place, stale in found.items():
            if place not in rows:
                continue
            rows[place]["cases"] += counts.get(place, 0)
            rows[place][doc["kind"]].append(
                {
                    "id": doc["id"],
                    "title": doc["title"],
                    "status": doc["status"],
                    "stale": stale,
                    "cases": counts.get(place) or None,
                }
            )
    for case in linked or []:
        refs = [r for r in case["refs"] if r in current]
        tested.update(refs)
        for place in {p for r in refs for p in ancestors(r)}:
            if (row := rows.get(place)) is None:
                continue
            row["linked"] += 1
            row["results"][case["status"]] = row["results"].get(case["status"], 0) + 1
            row["bugs"] += [b for b in case["bugs"] if b not in row["bugs"]]
    for key, item in current.items():
        if item["kind"] != "rule":
            continue
        for place in ancestors(key):
            if (row := rows.get(place)) is None:
                continue
            row["rules"] += 1
            row["covered"] += key in tested
            row["ac"] += is_ac(item)
            row["ac_covered"] += is_ac(item) and key in tested
    at = kb.placing(items)
    return sorted(rows.values(), key=lambda r: at(str(r["key"])))  # each place, then what is in it


# What a row is shown for. The screen has the same list (dashboards/web/lib/docstudioTrace.ts).
def _untested(row: dict[str, Any]) -> bool:
    return row["kind"] == "rule" and not row["covered"]


def _function(row: dict[str, Any]) -> bool:
    """A function of its own: the shared rules of a module or of the dự án are in none."""
    return row["kind"] == "function" and kb.in_tree(row)


def _without(column: str) -> Callable[[dict[str, Any]], bool]:
    return lambda row: _function(row) and not row[column]


SHOWS: dict[str, Callable[[dict[str, Any]], bool]] = {
    "all": lambda _: True,
    "gaps": _untested,
    "gaps_ac": lambda row: _untested(row) and is_ac(row),
    "no_brd": _without("brd"),
    "no_srs": _without("srs"),
    "no_testcases": _without("testcases"),
    "stale": lambda row: any(c["stale"] for col in COLUMNS for c in row[col]),
    "bugs": lambda row: bool(row["bugs"]) or bool(row["results"].get("failed")),
}


def select(
    rows: list[dict[str, Any]],
    *,
    show: str = "all",
    module: str | None = None,
    kind: str | None = None,
    q: str = "",
) -> list[dict[str, Any]]:
    words = q.strip().lower()
    return [
        r
        for r in rows
        if SHOWS[show](r)
        and within(r["key"], module)
        and (not kind or r["kind"] == kind)
        and words in f"{r['code'] or ''} {r['title']}".lower()
    ]


def totals(rows: list[dict[str, Any]], module: str | None = None) -> dict[str, int]:
    """The numbers of the overview, counted from the very rows the matrix shows."""
    out = {name: len(select(rows, show=name, module=module)) for name in SHOWS}
    rules = select(rows, module=module, kind="rule")
    return {
        **out,
        "rules": len(rules),
        "covered": sum(r["covered"] for r in rules),
        "ac": sum(r["ac"] for r in rules),
        "ac_covered": sum(r["ac_covered"] for r in rules),
        "functions": sum(map(_function, select(rows, module=module))),
    }
