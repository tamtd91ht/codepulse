"""The trash of DocStudio (docs/specs/38 §9): what was deleted in the last 30 days. Items of the
knowledge come back through a change set (`op: restore`), documents and sources here."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.routers.docstudio import _names
from app.api.security import CurrentPrincipal
from app.docstudio import service as ds
from app.docstudio import trash
from app.models import AuditLog, BizChangeset, BizDoc, BizSource, BizVersion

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


def _versions(session: Session, bp_id: int) -> list[trash.Version]:
    """Those of the last days and the one before them, without the texts of their items."""
    heads = {
        v.number: v
        for v in session.execute(
            select(BizVersion.number, BizVersion.created_at, BizVersion.created_by)
            .where(BizVersion.business_project_id == bp_id)
            .order_by(BizVersion.number.desc())
            .limit(VERSIONS_MAX)
        )
    }
    since = _since()
    recent = [n for n, v in heads.items() if v.created_at >= since]
    if not recent:
        return []
    wanted = sorted(n for n in heads if n >= min(recent) - 1)
    out = {n: trash.Version(n, heads[n].created_at, heads[n].created_by, {}) for n in wanted}
    for row in session.execute(
        text(
            "SELECT v.number, i.item ->> 'key' AS key, i.item ->> 'kind' AS kind, "
            "i.item ->> 'code' AS code, i.item ->> 'title' AS title "
            "FROM biz_versions v, jsonb_array_elements(v.items) AS i(item) "
            "WHERE v.business_project_id = :bp AND v.number >= :first"
        ),
        {"bp": bp_id, "first": wanted[0]},
    ):
        out[row.number].items[row.key] = {"kind": row.kind, "code": row.code, "title": row.title}
    return [out[n] for n in wanted]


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
    versions = _versions(session, bp_id)
    moved = [
        pair
        for row in session.scalars(
            select(BizChangeset.moved).where(
                BizChangeset.business_project_id == bp_id, BizChangeset.moved.is_not(None)
            )
        )
        for pair in (row or {}).items()
    ]
    items = trash.gone(versions, moved)[:SHOWN_MAX]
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


def _bring_back(session: Session, doc: BizDoc) -> None:
    """A draft again whatever it was: what was approved then is approved anew. The cases it had
    in Testcase are its own only when no other document took them over."""
    doc.status = "draft" if doc.body or doc.result else "failed"
    if doc.status == "failed" and not doc.error:
        doc.error = "Tài liệu bị xoá trước khi có nội dung; hãy sinh lại."
    doc.replaced_by = None
    doc.approved_by = doc.approved_at = doc.override_note = None
    doc.submitted_by = doc.submitted_at = doc.approver_id = doc.reminded_at = None
    if doc.suite_id is not None and session.scalar(
        select(func.count())
        .select_from(BizDoc)
        .where(BizDoc.suite_id == doc.suite_id, BizDoc.id != doc.id, BizDoc.status != "discarded")
    ):
        doc.suite_id, doc.case_ids = None, []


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
    session.commit()
