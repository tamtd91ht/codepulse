"""The trash of DocStudio (docs/specs/38 §9): what was deleted in the last 30 days. Items of the
knowledge come back through a change set (`op: restore`), documents and sources here."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.routers.docstudio import _names
from app.api.security import CurrentPrincipal
from app.docstudio import kb, library, trash
from app.docstudio import service as ds
from app.models import AuditLog, BizChangeset, BizDoc, BizSource, BizSourceVersion, BizVersion
from app.models.docstudio import DOC_OPEN

router = APIRouter(tags=["docstudio"])
SessionDep = Annotated[Session, Depends(get_session)]
VERSIONS_MAX = 100  # looked through for deleted items
SHOWN_MAX = 300


class TrashItem(BaseModel):
    key: str
    kind: str
    code: str | None
    title: str
    version: int
    inside: int
    at: datetime
    by: str | None


class TrashRow(BaseModel):
    id: int
    kind: str
    title: str
    at: datetime
    by: str | None


class TrashOut(BaseModel):
    days: int
    more: bool  # not all of it is shown: older deletions were left out
    items: list[TrashItem]
    docs: list[TrashRow]
    sources: list[TrashRow]
    can_items: bool
    can_docs: bool
    can_sources: bool


class RestoreIn(BaseModel):
    docs: list[int] = Field(default_factory=list, max_length=200)
    sources: list[int] = Field(default_factory=list, max_length=200)


def _since() -> datetime:
    return datetime.now(UTC) - timedelta(days=trash.DAYS)


CHANGED = text(
    "WITH k AS (SELECT v.number, i.item ->> 'key' AS key, i.item ->> 'kind' AS kind, "
    "i.item ->> 'code' AS code, i.item ->> 'title' AS title "
    "FROM biz_versions v, jsonb_array_elements(v.items) AS i(item) "
    "WHERE v.business_project_id = :bp AND v.number BETWEEN :first AND :last) "
    "SELECT a.number + 1 AS number, 'lost' AS what, a.key, a.kind, a.code, a.title FROM k a "
    "LEFT JOIN k b ON b.number = a.number + 1 AND b.key = a.key "
    "WHERE b.key IS NULL AND a.number < :last "
    "UNION ALL "
    "SELECT b.number, 'came', b.key, b.kind, b.code, b.title FROM k b "
    "LEFT JOIN k a ON a.number = b.number - 1 AND a.key = b.key "
    "WHERE a.key IS NULL AND b.number > :first"
)


def _versions(session: Session, bp_id: int) -> tuple[list[trash.Version], bool]:
    """Those of the last days by what each changed, compared by the database; and whether there
    were more than are looked through."""
    heads = list(
        session.execute(
            select(BizVersion.number, BizVersion.created_at, BizVersion.created_by)
            .where(BizVersion.business_project_id == bp_id, BizVersion.created_at >= _since())
            .order_by(BizVersion.number.desc())
            .limit(VERSIONS_MAX + 1)
        )
    )
    more = len(heads) > VERSIONS_MAX
    heads = heads[:VERSIONS_MAX][::-1]
    if not heads:
        return [], False
    out = {h.number: trash.Version(h.number, h.created_at, h.created_by, {}, set()) for h in heads}
    bounds = {"bp": bp_id, "first": heads[0].number - 1, "last": heads[-1].number}
    for row in session.execute(CHANGED, bounds):
        if row.what == "came":
            out[row.number].came.add(row.key)
        else:
            out[row.number].lost[row.key] = {
                "kind": row.kind,
                "code": row.code,
                "title": row.title,
            }
    return list(out.values()), more


def _deleted_docs(session: Session, bp_id: int) -> dict[int, tuple[datetime, int | None]]:
    """Document id -> when it was last deleted, and by whom."""
    out: dict[int, tuple[datetime, int | None]] = {}
    for target, at, by in session.execute(
        select(AuditLog.target, AuditLog.at, AuditLog.actor_user_id)
        .where(
            AuditLog.business_project_id == bp_id,
            AuditLog.action == "docstudio.doc.discard",
            AuditLog.at >= _since(),
        )
        .order_by(AuditLog.id)
    ):
        number = str(target or "").rpartition(":")[2]
        if number.isdigit():
            out[int(number)] = (at, by)
    return out


@router.get("/docstudio/{bp_id}/trash", response_model=TrashOut)
def get_trash(bp_id: int, principal: CurrentPrincipal, session: SessionDep) -> TrashOut:
    ds.project_for(session, principal, bp_id)
    versions, more = _versions(session, bp_id)
    moves: trash.Moves = [
        (row.applied_version, row.moved)
        for row in session.execute(
            select(BizChangeset.applied_version, BizChangeset.moved).where(
                BizChangeset.business_project_id == bp_id,
                BizChangeset.moved.is_not(None),
                BizChangeset.applied_version.is_not(None),
            )
        )
        if row.moved
    ]
    now = {i["key"] for i in kb.current_items(session, bp_id)} if versions else set()
    found = trash.gone(versions, now, moves)
    items = found[:SHOWN_MAX]
    when = _deleted_docs(session, bp_id)
    docs = list(
        session.execute(
            select(BizDoc.id, BizDoc.kind, BizDoc.title)
            .where(BizDoc.id.in_(when), BizDoc.status == "discarded")
            .order_by(BizDoc.id.desc())
            .limit(SHOWN_MAX)
        )
    )
    sources = list(
        session.scalars(
            select(BizSource)
            .where(BizSource.business_project_id == bp_id, BizSource.deleted_at >= _since())
            .order_by(BizSource.deleted_at.desc())
            .limit(SHOWN_MAX)
        )
    )
    dropped = {
        int(str(target).rpartition(":")[2]): by
        for target, by in session.execute(
            select(AuditLog.target, AuditLog.actor_user_id)
            .where(
                AuditLog.business_project_id == bp_id,
                AuditLog.action == "docstudio.source.delete",
                AuditLog.target.in_([f"biz_source:{s.id}" for s in sources]),
            )
            .order_by(AuditLog.id)
        )
    }
    names = _names(
        session,
        {g.by for g in items} | {when[d.id][1] for d in docs} | set(dropped.values()),
    )
    return TrashOut(
        days=trash.DAYS,
        more=more or max(len(found), len(docs), len(sources)) >= SHOWN_MAX,
        items=[
            TrashItem(
                key=g.key,
                kind=g.kind,
                code=g.code,
                title=g.title,
                version=g.version,
                inside=g.inside,
                at=g.at,
                by=names.get(g.by or 0),
            )
            for g in items
        ],
        docs=[
            TrashRow(
                id=d.id,
                kind=d.kind,
                title=d.title,
                at=when[d.id][0],
                by=names.get(when[d.id][1] or 0),
            )
            for d in docs
        ],
        sources=[
            TrashRow(
                id=s.id,
                kind=s.type,
                title=s.name,
                at=s.deleted_at,
                by=names.get(dropped.get(s.id) or 0),
            )
            for s in sources
            if s.deleted_at is not None
        ],
        can_items=ds.may(principal, "docstudio.use", bp_id),
        can_docs=ds.may(principal, "docstudio.doc_delete", bp_id),
        can_sources=ds.may(principal, "docstudio.source_delete", bp_id),
    )


def _one_of_its_file(session: Session, doc: BizDoc) -> None:
    """38 §11: an uploaded document has one current document per source and kind."""
    source = select(BizSourceVersion.source_id).where(BizSourceVersion.id == doc.source_version_id)
    other = session.execute(
        select(BizDoc.id)
        .join(BizSourceVersion, BizSourceVersion.id == BizDoc.source_version_id)
        .where(
            BizSourceVersion.source_id == source.scalar_subquery(),
            BizDoc.id != doc.id,
            BizDoc.kind == doc.kind,
            BizDoc.status.in_((*DOC_OPEN, "approved")),
            BizDoc.replaced_by.is_(None),
            BizDoc.id != (doc.revision_of or 0),
        )
        .limit(1)
    ).first()
    if other is not None:
        raise HTTPException(409, f"file này đã có tài liệu khác trong kho (#{other.id})")


def _bring_back(session: Session, doc: BizDoc) -> None:
    """A draft again whatever it was: what was approved then is approved anew. Refused while a
    revision of the same document is open: two would write the same cases in Testcase."""
    same = [BizDoc.revision_of == doc.id]
    if doc.revision_of is not None:
        same.append(BizDoc.revision_of == doc.revision_of)
    if doc.suite_id is not None:
        same.append(BizDoc.suite_id == doc.suite_id)
    rival = session.execute(
        select(BizDoc.id, BizDoc.title)
        .where(BizDoc.id != doc.id, BizDoc.status.in_(DOC_OPEN), or_(*same))
        .limit(1)
    ).first()
    if rival is not None:
        raise HTTPException(
            409,
            f"“{doc.title[:80]}” đang có một bản khác chưa duyệt (#{rival.id}): duyệt hoặc xoá bản "
            "đó trước rồi khôi phục",
        )
    if doc.imported and doc.source_version_id is not None:
        _one_of_its_file(session, doc)
    base = session.get(BizDoc, doc.revision_of) if doc.revision_of is not None else None
    if base is None or base.status != "approved" or base.replaced_by is not None:
        doc.revision_of = None  # on its own: what it was to replace holds no more
    # The cases it had in Testcase are its own unless an approved document holds them now.
    if doc.suite_id is not None and doc.revision_of is None:
        held = select(BizDoc.id).where(
            BizDoc.suite_id == doc.suite_id, BizDoc.id != doc.id, BizDoc.status == "approved"
        )
        if session.scalar(held.limit(1)) is not None:
            doc.suite_id, doc.case_ids = None, []
    doc.status = "draft" if doc.body or doc.result else "failed"
    if doc.status == "failed" and not doc.error:
        doc.error = "Tài liệu bị xoá trước khi có nội dung; hãy sinh lại."
    doc.replaced_by = None
    doc.approved_by = doc.approved_at = doc.override_note = None
    doc.submitted_by = doc.submitted_at = doc.approver_id = doc.reminded_at = None


def _waits_again(session: Session, bp_id: int, sources: list[BizSource]) -> None:
    """A source whose items went with it, or that lost its place, is to be put in again."""
    session.flush()
    items = kb.current_items(session, bp_id)
    for entry in library.entries_of(session, BizSource.id.in_([s.id for s in sources])):
        lost = entry.source.place == "inbox" or not library.items_from(
            session, items, [entry.source]
        )
        if entry.version.kb_version is not None and lost:
            entry.version.import_id = entry.version.kb_version = None


@router.post("/docstudio/{bp_id}/trash/restore", status_code=204)
def restore(bp_id: int, body: RestoreIn, principal: CurrentPrincipal, session: SessionDep) -> None:
    """All of them or none."""
    ds.project_for(session, principal, bp_id)
    ds.lock(session, bp_id)
    for need, asked in (
        ("docstudio.doc_delete", body.docs),
        ("docstudio.source_delete", body.sources),
    ):
        if asked and not ds.may(principal, need, bp_id):
            raise ds.denied(need)
    if not body.docs and not body.sources:
        raise HTTPException(422, "chọn mục cần khôi phục")
    deleted = _deleted_docs(session, bp_id)
    docs = list(
        session.scalars(
            select(BizDoc)
            .where(
                BizDoc.business_project_id == bp_id,
                BizDoc.id.in_(body.docs),
                BizDoc.status == "discarded",
            )
            .order_by(BizDoc.id)
            .with_for_update()
        )
    )
    sources = list(
        session.scalars(
            select(BizSource)
            .where(
                BizSource.business_project_id == bp_id,
                BizSource.id.in_(body.sources),
                BizSource.deleted_at >= _since(),
            )
            .order_by(BizSource.id)
            .with_for_update()
        )
    )
    found = {d.id for d in docs if d.id in deleted}, {s.id for s in sources}
    if found != (set(body.docs), set(body.sources)):
        raise HTTPException(409, "có mục không còn trong thùng rác: tải lại rồi chọn lại")
    for doc in docs:
        _bring_back(session, doc)
        session.flush()  # two that shared a suite: the first has it
        audit(
            session,
            principal.user_id,
            "docstudio.doc.restore",
            f"biz_doc:{doc.id}",
            business_project_id=bp_id,
        )
    for source in sources:
        source.deleted_at = None
        audit(
            session,
            principal.user_id,
            "docstudio.source.restore",
            f"biz_source:{source.id}",
            business_project_id=bp_id,
        )
    if sources:
        _waits_again(session, bp_id, sources)
    session.commit()
