"""An uploaded file as a document of the library (docs/specs/38 §11, §12): made the same way
whether a person adds it or the approval of its import does."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.docstudio import kb
from app.models import BizDoc, BizNode, BizSource, BizSourceVersion
from app.models.docstudio import DOC_WRITTEN


def standing(
    session: Session, source_id: int, kind: str | None = None, *, lock: bool = False
) -> list[BizDoc]:
    """The documents this source is, newest first: written, and not replaced since. `lock`:
    read as they are now and held, for whoever changes their status (the dự án locked first)."""
    found = (
        select(BizDoc)
        .join(BizSourceVersion, BizSourceVersion.id == BizDoc.source_version_id)
        .where(
            BizSourceVersion.source_id == source_id,
            BizDoc.status.in_(DOC_WRITTEN),
            BizDoc.replaced_by.is_(None),
        )
        .order_by(BizDoc.id.desc())
    )
    if kind is not None:
        found = found.where(BizDoc.kind == kind)
    if lock:
        found = found.with_for_update(of=BizDoc).execution_options(populate_existing=True)
    return list(session.scalars(found))


def draft(
    session: Session,
    source: BizSource,
    version: BizSourceVersion,
    text: str,
    *,
    kind: str,
    title: str | None,
    scope: list[str],
    base: BizDoc | None,
    by: int | None,
) -> BizDoc:
    """The content of `version` as a draft document; `base`: the approved one it is a newer file
    of. Whoever uploaded the file wrote it, and does not approve it either (§5)."""
    now = datetime.now(UTC)
    name = source.name.rsplit(".", 1)[0] if (version.meta or {}).get("file") else source.name
    doc = BizDoc(
        business_project_id=source.business_project_id,
        kind=kind,
        title=kb.clean_text(" ".join((title or (base.title if base else name)).split()), 200)
        or source.name[:200],
        status="draft",
        by_ai=False,
        imported=True,
        source_version_id=version.id,
        scope=scope,
        body=text,
        base_version=version.kb_version,
        revision_of=base.id if base else None,
        requested_by=by,
        writers=[version.created_by] if version.created_by else [],
        requested_at=now,
        started_at=now,
        finished_at=now,
    )
    session.add(doc)
    session.flush()
    return doc


def of_versions(session: Session, version_ids: list[int]) -> list[dict[str, Any]]:
    """For an import: its uploaded documents (sources of type doc), each with the document it is
    in the library, when it is one. In the order the sources were taken."""
    if not version_ids:
        return []
    rows = session.execute(
        select(BizSourceVersion.id, BizSource.id, BizSource.name, BizNode.key)
        .join(BizSource, BizSource.id == BizSourceVersion.source_id)
        .outerjoin(BizNode, BizNode.id == BizSource.node_id)
        .where(
            BizSourceVersion.id.in_(version_ids),
            BizSource.type == "doc",
            BizSource.deleted_at.is_(None),
        )
        .order_by(BizSourceVersion.id)
    ).all()
    if not rows:
        return []
    ids = [r[1] for r in rows]
    newest: dict[int, int] = {
        source_id: int(version_id)
        for source_id, version_id in session.execute(
            select(BizSourceVersion.source_id, func.max(BizSourceVersion.id))
            .where(BizSourceVersion.source_id.in_(ids))
            .group_by(BizSourceVersion.source_id)
        )
    }
    held: dict[int, int] = {}  # source -> the approved document it is, of whichever file
    for source_id, doc_id in session.execute(
        select(BizSourceVersion.source_id, BizDoc.id)
        .join(BizDoc, BizDoc.source_version_id == BizSourceVersion.id)
        .where(
            BizSourceVersion.source_id.in_(ids),
            BizDoc.status == "approved",
            BizDoc.replaced_by.is_(None),
        )
        .order_by(BizDoc.id)
    ):
        held[source_id] = doc_id
    docs: dict[int, list[BizDoc]] = {}
    for doc in session.scalars(
        select(BizDoc)
        .where(
            BizDoc.source_version_id.in_([r[0] for r in rows]),
            BizDoc.status.in_(DOC_WRITTEN),
        )
        .order_by(BizDoc.id)
    ):
        docs.setdefault(int(doc.source_version_id or 0), []).append(doc)
    return [
        {
            "source_id": source_id,
            "name": name,
            "key": key,  # the module or function the source is at
            # "Thêm vào kho tài liệu" takes the newest file of the source: offered only then.
            "current": newest.get(source_id) == version_id,
            "standing": held.get(source_id),
            "documents": [
                {"id": d.id, "kind": d.kind, "title": d.title, "status": d.status}
                for d in docs.get(version_id, [])
            ],
        }
        for version_id, source_id, name, key in rows
    ]
