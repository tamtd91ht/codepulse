"""What was deleted in the last 30 days and can come back (docs/specs/38 §9). Nothing is ever
erased: the versions of the knowledge hold its items, documents and sources are only hidden."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from typing import Any

DAYS = 30


@dataclass
class Gone:
    key: str
    kind: str
    code: str | None
    title: str
    version: int  # the last one that has it
    at: datetime
    by: int | None
    inside: int = 0  # items under it that went with it


@dataclass
class Version:
    number: int
    at: datetime
    by: int | None
    items: dict[str, dict[str, Any]]  # key -> {kind, code, title}


def gone(versions: list[Version], moved: Iterable[tuple[str, str]]) -> list[Gone]:
    """Newest first. `versions`: one after the other, the last one the knowledge now. An item that
    only has another key by now (`moved`) did not go."""
    if not versions:
        return []
    now = versions[-1].items
    elsewhere = {a for a, b in moved if b in now} | {b for a, b in moved if a in now}
    went: dict[str, Gone] = {}
    for old, new in pairwise(versions):
        for key in old.items.keys() - new.items.keys():
            i = old.items[key]
            went[key] = Gone(key, i["kind"], i["code"], i["title"], old.number, new.at, new.by)
    left = {k: g for k, g in went.items() if k not in now and k not in elsewhere}
    out = []
    for key, one in left.items():
        parent = key.rsplit("/", 1)[0] if "/" in key else ""
        over = left.get(parent)
        if over is not None and over.version == one.version:
            continue  # comes back with its place
        one.inside = sum(
            1 for k, g in left.items() if k.startswith(key + "/") and g.version == one.version
        )
        out.append(one)
    return sorted(out, key=lambda g: (-g.version, g.key))
