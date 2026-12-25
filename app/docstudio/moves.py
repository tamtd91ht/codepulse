"""Items of the knowledge that changed place (docs/specs/38 §4): a key holds the place, so
whatever names an item by its key is pointed at the new one."""

from typing import Any

from sqlalchemy import Text, delete, func, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from app.docstudio import kb, library
from app.models import BizChangeset, BizDoc, BizNode, BizSource, TestCaseSource
from app.testcases.sources import SCOPE_MARK, scope_digest

Item = dict[str, Any]


def settled(session: Session, bp_id: int, moved: dict[str, str]) -> None:
    """library.Refused while an import still reads or waits on a source under what moves: what
    it proposes is for the old place."""
    nodes = select(BizNode.id).where(BizNode.business_project_id == bp_id, BizNode.key.in_(moved))
    for entry in library.entries_of(session, BizSource.node_id.in_(nodes)):
        library.busy(entry)


def _moved_after(session: Session, bp_id: int, version: int) -> list[dict[str, str]]:
    return [
        m
        for m in session.scalars(
            select(BizChangeset.moved)
            .where(
                BizChangeset.business_project_id == bp_id, BizChangeset.applied_version > version
            )
            .order_by(BizChangeset.applied_version)
        )
        if m
    ]


def _through(keys: list[str], maps: list[dict[str, str]], there: set[str]) -> dict[str, str]:
    """Where each key ends up; only the ones gone from where they were and found again."""
    out = {}
    for key in keys:
        now = key
        for m in maps:
            now = m.get(now, now)
        if now != key and key not in there and now in there:
            out[key] = now
    return out


def since(session: Session, bp_id: int, version: int, keys: list[str]) -> dict[str, str]:
    """Of these keys of an older version, those with another key today."""
    maps = _moved_after(session, bp_id, version)
    if not maps:
        return {}
    there = {i["key"] for i in kb.current_items(session, bp_id)}
    return _through(keys, maps, there)


def undone(
    session: Session, bp_id: int, version: int, now: list[Item], then: list[Item]
) -> dict[str, str]:
    """The moves a rollback to `version` takes back: {key today: key then}."""
    maps = [{v: k for k, v in m.items()} for m in _moved_after(session, bp_id, version)]
    return _through([i["key"] for i in now], maps[::-1], {i["key"] for i in then})


def renamed(
    moved: dict[str, str], refs: dict[str, str], result: dict[str, Any] | None
) -> tuple[dict[str, str], dict[str, Any] | None]:
    refs = {moved.get(k, k): v for k, v in refs.items()}
    if result and result.get("cases"):
        cases = [
            {**c, "refs": [moved.get(k, k) for k in c.get("refs") or []]} for c in result["cases"]
        ]
        result = {**result, "cases": cases}
        if result.get("past_refs"):
            result["past_refs"] = {moved.get(k, k): v for k, v in result["past_refs"].items()}
    return refs, result


def follow(
    session: Session, bp_id: int, moved: dict[str, str], before: list[Item], after: list[Item]
) -> None:
    """Documents with their cases, test cases, and the sources of a function follow. The version
    holding `after` is saved and the dự án is locked."""
    old = list(moved)
    docs = session.scalars(
        select(BizDoc)
        .where(
            BizDoc.business_project_id == bp_id,
            BizDoc.refs.has_any(sql_cast(old, ARRAY(Text)))
            | BizDoc.scope.has_any(sql_cast(old, ARRAY(Text))),
        )
        .order_by(BizDoc.id.desc())
        .with_for_update()
    ).all()
    for doc in docs:
        if doc.kind == "testcases":
            doc.refs, doc.result = renamed(moved, dict(doc.refs or {}), doc.result)
        else:
            doc.refs = renamed(moved, dict(doc.refs or {}), None)[0]
        doc.scope = [moved.get(k, k) for k in doc.scope or []]
    digests: dict[str, tuple[str | None, str | None]] = {}
    for row in session.scalars(
        select(TestCaseSource).where(
            TestCaseSource.business_project_id == bp_id, TestCaseSource.kind == "kb"
        )
    ):
        key = row.item_key or ""
        now = moved.get(key, key)
        if (row.digest or "").startswith(SCOPE_MARK):
            # Holds the keys of all inside: one up to date stays so when only places changed.
            if key not in digests:
                was = kb.descendants(before, [key])
                inside = [i for i in was if i["key"] == key or i["key"].startswith(key + "/")]
                same = [{**i, "key": moved.get(i["key"], i["key"])} for i in inside]
                digests[key] = (scope_digest(before, key), scope_digest(same, now))
            if row.digest == digests[key][0] and now != key:
                row.digest = digests[key][1]
        row.item_key = now if row.item_key else row.item_key
    nodes = {
        n.key: n
        for n in session.scalars(
            select(BizNode).where(
                BizNode.business_project_id == bp_id, BizNode.key.in_([*old, *moved.values()])
            )
        )
    }
    held = {i["key"] for i in after}
    going = [(nodes[a], nodes[b]) for a, b in moved.items() if a in nodes and b in nodes]
    # All read before any is changed: a place may take the key another one leaves.
    sources = {
        gone.id: list(session.scalars(select(BizSource).where(BizSource.node_id == gone.id)))
        for gone, _ in going
    }
    for gone, now_at in going:
        for source in sources[gone.id]:
            source.node_id = now_at.id
    session.flush()
    for gone, _ in going:
        inside_it = select(func.count()).select_from(BizNode).where(BizNode.parent_id == gone.id)
        if gone.key not in held and not session.scalar(inside_it):
            session.execute(delete(BizNode).where(BizNode.id == gone.id))
