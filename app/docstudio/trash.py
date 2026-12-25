"""What was deleted in the last 30 days and can come back (docs/specs/38 §9). Nothing is ever
erased: the versions of the knowledge hold its items, documents and sources are only hidden."""

from dataclasses import dataclass
from datetime import datetime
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
    """A version by what it changed: the texts and the rest of the items are not needed."""

    number: int
    at: datetime
    by: int | None
    lost: dict[str, dict[str, Any]]  # key -> {kind, code, title}, in the one before, not here
    came: set[str]  # keys here that the one before did not have


Moves = list[tuple[int, dict[str, str]]]  # (the version a change set made, {old key: new key})


def _only_moved(key: str, version: Version, moves: Moves) -> bool:
    """It went from this key and is found at another one in the same version: moved by the change
    set that made it, or put back by a rollback."""
    if any(n == version.number and key in moved for n, moved in moves):
        return True
    at = key
    for n, moved in sorted(moves, key=lambda m: -m[0]):
        if n < version.number:
            at = next((a for a, b in moved.items() if b == at), at)
            if at != key and at in version.came:
                return True
    return False


def gone(versions: list[Version], now: set[str], moves: Moves) -> list[Gone]:
    """Newest first. `versions`: one after the other; `now`: the keys of the knowledge."""
    left: dict[str, Gone] = {}
    for v in versions:
        for key, i in v.lost.items():
            left.pop(key, None)  # what counts is the last time it went
            if key not in now and not _only_moved(key, v, moves):
                left[key] = Gone(key, i["kind"], i["code"], i["title"], v.number - 1, v.at, v.by)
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
