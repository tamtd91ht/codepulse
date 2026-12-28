"""Documents there are already, kept in the library beside the generated ones (docs/specs/38 §11):
an uploaded BRD goes through the same approval, at the module or function it is about."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.routers.docstudio import (
    DocOut,
    SettingsDep,
    _doc_for,
    _doc_out,
    _may_place,
    submit_doc,
)
from app.api.security import CurrentPrincipal
from app.docstudio import kb, library
from app.docstudio import service as ds
from app.models import BizDoc, BizNode, BizSource, BizSourceVersion
from app.models.docstudio import DOC_OPEN, DOC_WRITTEN

router = APIRouter(tags=["docstudio"])
SessionDep = Annotated[Session, Depends(get_session)]
Kind = Literal["brd", "srs", "testcases", "acceptance"]
READABLE = ("doc", "web")  # sources with a text of their own


class DocumentIn(BaseModel):
    kind: Kind
    title: str | None = Field(default=None, max_length=200)
    # Keys of modules and functions; None: where the source is.
    scope: list[str] | None = Field(default=None, max_length=200)
    keep_only: bool | None = None  # not to be cut into items of the knowledge; None: as it is
    submit: bool = False


class PlaceIn(BaseModel):
    scope: list[str] = Field(max_length=200)


class Approved(BaseModel):
    """A source that is in the knowledge and is no document yet."""

    id: int
    name: str
    key: str | None  # the module or function it is at
    kb_version: int | None
    created_at: datetime


def _places(session: Session, bp_id: int, scope: list[str]) -> list[str]:
    known = set(
        session.scalars(
            select(BizNode.key).where(BizNode.business_project_id == bp_id, BizNode.key.in_(scope))
        )
    )
    if missing := [k for k in scope if k not in known]:
        raise HTTPException(422, f"module / chức năng không còn trong cây: {missing[0][:80]}")
    return list(dict.fromkeys(scope))


@router.post("/docstudio/sources/{source_id}/document", response_model=DocOut, status_code=201)
def add_document(
    source_id: int,
    body: DocumentIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """The newest content of the source as a document: a draft, sent to the approver at once when
    asked. One made from a newer file takes the place of the approved one before it."""
    source = session.get(BizSource, source_id)
    if (
        source is None
        or source.deleted_at is not None
        or not ds.may_view(principal, source.business_project_id)
    ):
        raise HTTPException(404, "nguồn không tồn tại")
    bp = source.business_project_id
    ds.project_for(session, principal, bp, need="docstudio.draft")
    ds.lock(session, bp)
    session.refresh(source)
    if source.deleted_at is not None:
        raise HTTPException(404, "nguồn không tồn tại")
    if body.keep_only is not None and body.keep_only != source.keep_only:
        if not (
            source.created_by == principal.user_id and ds.may(principal, "docstudio.source_add", bp)
        ) and not ds.may(principal, "docstudio.source_edit", bp):
            raise ds.denied("docstudio.source_edit")
        source.keep_only = body.keep_only
    version = library.entry(session, source).version
    if source.type not in READABLE or version.state != "ready":
        raise HTTPException(422, "chỉ đưa được tài liệu đã đọc xong vào kho tài liệu")
    text = session.scalar(select(BizSourceVersion.text).where(BizSourceVersion.id == version.id))
    if not text:
        raise HTTPException(422, "nguồn này không có nội dung chữ")
    earlier = list(
        session.scalars(
            select(BizDoc)
            .join(BizSourceVersion, BizSourceVersion.id == BizDoc.source_version_id)
            .where(
                BizSourceVersion.source_id == source.id,
                BizDoc.kind == body.kind,
                BizDoc.status.in_(DOC_WRITTEN),
                BizDoc.replaced_by.is_(None),
            )
            .order_by(BizDoc.id.desc())
        )
    )
    for old in earlier:
        if old.status in DOC_OPEN:
            raise HTTPException(409, f"nguồn này đang có tài liệu chưa duyệt (#{old.id})")
        if old.source_version_id == version.id:
            raise HTTPException(409, f"bản này đã có trong kho tài liệu (#{old.id})")
    base = earlier[0] if earlier else None
    if body.scope is not None:
        scope = _places(session, bp, body.scope)
    elif base is not None:
        scope = list(base.scope or [])
    else:
        node = session.get(BizNode, source.node_id) if source.node_id else None
        scope = [node.key] if node else []
    ds.check_plain(session, principal.user_id)
    now = datetime.now(UTC)
    name = source.name.rsplit(".", 1)[0] if (version.meta or {}).get("file") else source.name
    doc = BizDoc(
        business_project_id=bp,
        kind=body.kind,
        title=kb.clean_text(" ".join((body.title or (base.title if base else name)).split()), 200)
        or source.name[:200],
        status="draft",
        by_ai=False,
        imported=True,
        source_version_id=version.id,
        scope=scope,
        body=text,
        base_version=version.kb_version,
        revision_of=base.id if base else None,
        requested_by=principal.user_id,
        # Whoever uploaded the file does not approve it either (§5).
        writers=[version.created_by] if version.created_by else [],
        requested_at=now,
        started_at=now,
        finished_at=now,
    )
    session.add(doc)
    session.flush()
    audit(
        session,
        principal.user_id,
        ds.PLAIN_ACTION,
        f"biz_doc:{doc.id}",
        business_project_id=bp,
        kind=doc.kind,
        source=source.id,
    )
    if body.submit:
        return submit_doc(doc.id, principal, session, settings)
    session.commit()
    return _doc_out(session, settings, principal, doc)


@router.patch("/docstudio/docs/{doc_id}/place", response_model=DocOut)
def place_document(
    doc_id: int,
    body: PlaceIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """Where an uploaded document hangs in the library; also of an approved one, whose content
    does not change."""
    doc = _doc_for(session, principal, doc_id)
    bp = doc.business_project_id
    if not _may_place(principal, bp):
        raise ds.denied("docstudio.draft")
    ds.lock(session, bp)
    session.refresh(doc, with_for_update=True)
    session.refresh(doc, ["body", "result", "case_review"])  # deferred: the refresh drops them
    if not doc.imported or doc.status not in DOC_WRITTEN:
        raise HTTPException(409, "chỉ gán lại được tài liệu tải lên")
    before, doc.scope = list(doc.scope or []), _places(session, bp, body.scope)
    if before != doc.scope:
        audit(
            session,
            principal.user_id,
            "docstudio.doc.place",
            f"biz_doc:{doc.id}",
            business_project_id=bp,
            before=before,
            after=doc.scope,
        )
    session.commit()
    return _doc_out(session, settings, principal, doc)


@router.get("/docstudio/{bp_id}/library/sources", response_model=list[Approved])
def approved_sources(
    bp_id: int, principal: CurrentPrincipal, session: SessionDep
) -> list[Approved]:
    """The uploaded documents whose items were approved into the knowledge and that are not in the
    library: they are shown there, to be given a kind and approved as documents. A newer file
    still waiting to go in (uploaded again for its pictures, say) does not take one off the list,
    nor does moving the source, which only makes it wait again where it is now."""
    ds.project_for(session, principal, bp_id)
    approved: dict[int, int] = {}
    versions: dict[int, set[int]] = {}
    for source_id, version_id, number in session.execute(
        select(BizSourceVersion.source_id, BizSourceVersion.id, BizSourceVersion.approved_version)
        .join(BizSource, BizSource.id == BizSourceVersion.source_id)
        .where(
            BizSource.business_project_id == bp_id,
            BizSource.type == "doc",
            BizSource.deleted_at.is_(None),
            BizSourceVersion.approved_version.is_not(None),
        )
    ):
        approved[source_id] = max(approved.get(source_id, 0), int(number or 0))
        versions.setdefault(source_id, set()).add(version_id)
    # Approved once is not enough: something of it has to be in the knowledge still, wherever
    # the source was moved to since (what it put there may have been taken out or rolled back).
    said = [i.get("source") or {} for i in kb.current_items(session, bp_id)]
    names = {s.get("name") for s in said}
    read = {s.get("version") for s in said}

    def held(source: BizSource) -> bool:
        return source.id in approved and (
            kb.clean_text(source.name, kb.SOURCE_MAX) in names
            or not versions[source.id].isdisjoint(read)
        )

    listed = set(
        session.scalars(
            select(BizSourceVersion.source_id)
            .join(BizDoc, BizDoc.source_version_id == BizSourceVersion.id)
            .where(BizDoc.business_project_id == bp_id, BizDoc.status != "discarded")
        )
    )
    keys = {n.id: n.key for n in library.nodes(session, bp_id)}
    return [
        Approved(
            id=e.source.id,
            name=e.source.name,
            key=keys.get(e.source.node_id or 0),
            kb_version=e.version.kb_version or approved.get(e.source.id),
            created_at=e.version.created_at,
        )
        for e in library.entries_of(
            session, BizSource.business_project_id == bp_id, BizSource.type == "doc"
        )
        if e.source.id not in listed
        and (e.status in (library.IN_KB, library.SPLIT) or held(e.source))
        and not (e.version.meta or {}).get("split_of")  # the whole stands for its parts
    ]


class TextOnly(BaseModel):
    id: int
    name: str


@router.get("/docstudio/{bp_id}/library/text-only", response_model=list[TextOnly])
def text_only_sources(
    bp_id: int, principal: CurrentPrincipal, session: SessionDep
) -> list[TextOnly]:
    """Files uploaded before they were kept (docs/specs/35 §12.12): only their text is here, so
    they are listed to be uploaded again."""
    ds.project_for(session, principal, bp_id)
    return [
        TextOnly(id=e.source.id, name=e.source.name)
        for e in library.entries_of(
            session, BizSource.business_project_id == bp_id, BizSource.type == "doc"
        )
        if (meta := e.version.meta or {}).get("file")
        and not meta.get("original")
        and not meta.get("files_of")
    ]
