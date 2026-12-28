"""DocStudio's source library (docs/specs/35 §10): the tree Module → Chức năng, the sources
under it with their versions, and 'Đưa vào kho', which makes one import of those waiting.

Reading needs DocStudio view in the dự án, any change `docstudio.use`. Every change takes the
dự án's lock: a push, a move and a new version of the same source never cross."""

import hashlib
import logging
import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, BeforeValidator, Field
from rq import Queue
from sqlalchemy import func, select
from sqlalchemy.orm import Session, undefer
from starlette.concurrency import run_in_threadpool

from app.api.audit import audit
from app.api.deps import get_queue, get_session
from app.api.routers.docstudio import _budget, _enqueue, _names
from app.api.routers.project_docs import MIME, _convert, _file_name, _looks_plain, _read_body
from app.api.security import CurrentPrincipal, Principal
from app.assistant import importers
from app.config import Settings, get_settings
from app.docs import synthesis
from app.docstudio import ai, figma, kb, library, originals, reading, split
from app.docstudio import service as ds
from app.models import (
    BizDoc,
    BizImport,
    BizNode,
    BizSource,
    BizSourceFile,
    BizSourceVersion,
    BizVersion,
    Project,
)
from app.workers.queues import review_queue

log = logging.getLogger(__name__)
router = APIRouter(tags=["docstudio"])
SessionDep = Annotated[Session, Depends(get_session)]
QueueDep = Annotated[Queue, Depends(get_queue)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
TEXT_CHARS = 200_000  # pasted
READS_ACTIVE = 20  # sources a person has being read at once
HTML = (".html", ".htm")
Text = Annotated[str, BeforeValidator(lambda v: v.replace("\x00", "") if isinstance(v, str) else v)]
Type = Literal["doc", "mockup", "ui", "code", "web", "image"]
PlaceName = Literal["inbox", "common", "node"]
Env = Literal["dev", "staging", "production"]


# -- shapes ---------------------------------------------------------------------------------------


class CountOut(BaseModel):
    total: int
    pending: int
    ready: int  # of those pending, what "Đưa vào kho" would send
    working: int
    review: int


class NodeOut(BaseModel):
    id: int
    parent_id: int | None
    kind: str
    name: str
    key: str
    in_kb: bool
    counts: CountOut


class TreeOut(BaseModel):
    inbox: CountOut
    common: CountOut
    nodes: list[NodeOut]
    figma: bool  # a Figma token is configured


class NodeIn(BaseModel):
    name: str = Field(min_length=1, max_length=kb.TITLE_MAX)
    parent_id: int | None = None


class NodePatch(BaseModel):
    name: str = Field(min_length=1, max_length=kb.TITLE_MAX)


class NodesDelete(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=library.MAX_NODES)
    # How many sources inside go too, as the user was shown (docstudio.source_delete).
    sources: int = Field(default=0, ge=0, le=library.MAX_SOURCES)


class NodesDeleted(BaseModel):
    nodes: int
    sources: int


class SourcesDelete(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=library.MAX_SOURCES)
    # §12.9: what these sources put in the knowledge goes with them.
    items: bool = False


class SourceDoc(BaseModel):
    """38 §11: a document of the library made from a version of the source."""

    id: int
    kind: str
    status: str
    number: int


class SourceOut(BaseModel):
    id: int
    place: str
    node_id: int | None
    type: str
    name: str
    note: str | None
    status: str  # new | working | review | in_kb | unreadable | split | kept
    error: str | None
    version_id: int
    number: int
    meta: dict[str, Any]
    chars: int
    import_id: int | None
    kb_version: int | None
    watch: bool
    changed_at: datetime | None
    suggestion: dict[str, Any] | None
    keep_only: bool
    documents: list[SourceDoc]
    # Uploaded before files were kept: only its text is here, upload it again for the rest.
    no_original: bool
    created_by: str | None
    created_at: datetime


class VersionBrief(BaseModel):
    id: int
    number: int
    state: str
    meta: dict[str, Any]
    chars: int
    error: str | None
    import_id: int | None
    kb_version: int | None
    created_by: str | None
    created_at: datetime


class SourceDetail(SourceOut):
    versions: list[VersionBrief]


class VersionText(VersionBrief):
    text: str | None


class Where(BaseModel):
    place: PlaceName = "inbox"
    node_id: int | None = None
    # §12: the model proposes a place for an unplaced source only when the person asks.
    suggest: bool = False


class Content(BaseModel):
    """What a source that is not a file holds: pasted text, a link, code of a repo."""

    text: str | None = Field(default=None, max_length=TEXT_CHARS)
    url: Text | None = Field(default=None, max_length=2000)
    project_id: int | None = None
    ref: Text | None = Field(default=None, max_length=255)
    path: Text | None = Field(default=None, max_length=500)


class SourceIn(Where, Content):
    type: Type
    name: str | None = Field(default=None, max_length=kb.TITLE_MAX)
    note: str | None = Field(default=None, max_length=500)
    watch: bool = False


class SourcePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=kb.TITLE_MAX)
    note: str | None = Field(default=None, max_length=500)
    watch: bool | None = None
    keep_only: bool | None = None


class MoveIn(BaseModel):
    """A place there is, or the names of a new module (and function of it)."""

    place: PlaceName = "node"
    node_id: int | None = None
    module: str | None = Field(default=None, max_length=kb.TITLE_MAX)
    function: str | None = Field(default=None, max_length=kb.TITLE_MAX)


class PartOut(BaseModel):
    n: int
    heading: str
    chars: int
    line: int
    node_id: int | None  # the function of that name, when the tree has one


class PartsOut(BaseModel):
    version_id: int  # the content these parts are of: sent back with the split
    parts: list[PartOut]
    module_id: int | None  # where the source is now, when that is a module or a function of one


class PartTo(BaseModel):
    n: int = Field(ge=1, le=split.MAX_PARTS + 1)  # the text before the first heading
    place: Literal["common", "node", "new"]
    node_id: int | None = None
    name: str | None = Field(default=None, max_length=kb.TITLE_MAX)  # of a new function


class SplitIn(BaseModel):
    """The module the parts go under (one there is, or the name of a new one), and each part
    kept with where it goes. A part not named is left out."""

    module_id: int | None = None
    module: str | None = Field(default=None, max_length=kb.TITLE_MAX)
    # The content the parts were shown of; refused when the source has a newer one since.
    version_id: int | None = None
    parts: list[PartTo] = Field(min_length=1, max_length=split.MAX_PARTS + 1)


class PushIn(BaseModel):
    place: Literal["common", "node"]
    node_id: int | None = None
    note: Text | None = Field(default=None, max_length=ai.INSTRUCTION_MAX)
    ai: bool = False  # §12: without it each source goes in whole, as one item


class PushOut(BaseModel):
    held: int = 0  # left where they are: a push without the model cannot read them (§12)
    import_id: int
    taken: int
    left: int  # still waiting: for the next push


# -- helpers --------------------------------------------------------------------------------------


def _refused(exc: Exception, status: int = 409) -> HTTPException:
    return HTTPException(status, str(exc))


def _may_sources(principal: Principal, bp_id: int) -> bool:
    return any(
        ds.may(principal, k, bp_id)
        for k in ("docstudio.use", "docstudio.source_add", "docstudio.source_edit")
    )


def _meta(v: BizSourceVersion, full: bool) -> dict[str, Any]:
    """The whole link is for those who add sources: a query string may hold a token."""
    meta = dict(v.meta or {})
    if meta.get("url") and not full:
        meta["url"] = reading.shown_url(str(meta["url"]))
    return meta


def _brief(v: BizSourceVersion, names: dict[int, str], full: bool) -> dict[str, Any]:
    return {
        "id": v.id,
        "number": v.number,
        "state": v.state,
        "meta": _meta(v, full),
        "chars": v.chars,
        "error": v.error,
        "import_id": v.import_id,
        "kb_version": v.kb_version,
        "created_by": names.get(v.created_by or 0),
        "created_at": v.created_at,
    }


def _suggested(source: BizSource, now: datetime) -> dict[str, Any] | None:
    if source.place != "inbox":
        return None
    said = source.suggestion
    if said and said.get("status") == "queued" and _asked_at(source) < now - library.READ_STALE:
        return {"status": "skipped"}  # its worker died: the person chooses
    # Who asked and when is for the worker and the audit, not for the screen.
    return {k: v for k, v in said.items() if k not in ("by", "at")} if said else said


def _asked_at(source: BizSource) -> datetime:
    at = (source.suggestion or {}).get("at")
    return datetime.fromisoformat(at) if isinstance(at, str) else source.updated_at


def _outs(session: Session, principal: Principal, entries: list[library.Entry]) -> list[SourceOut]:
    now = datetime.now(UTC)
    names = _names(session, {e.version.created_by for e in entries})
    documents: dict[int, list[SourceDoc]] = {}
    for source_id, doc_id, kind, state, number in session.execute(
        select(
            BizSourceVersion.source_id,
            BizDoc.id,
            BizDoc.kind,
            BizDoc.status,
            BizSourceVersion.number,
        )
        .join(BizSourceVersion, BizSourceVersion.id == BizDoc.source_version_id)
        .where(
            BizSourceVersion.source_id.in_([e.source.id for e in entries]),
            BizDoc.status != "discarded",
        )
        .order_by(BizDoc.id.desc())
    ):
        made = SourceDoc(id=doc_id, kind=kind, status=state, number=number)
        documents.setdefault(source_id, []).append(made)
    out = []
    for e in entries:
        s, v, status = e.source, e.version, e.status
        meta = _meta(v, _may_sources(principal, s.business_project_id))
        error = v.error
        if status == library.UNREADABLE and v.state == "queued":
            error = library.FAILED_READ
        elif status == library.NEW and e.imported is not None:
            error = f"Lần đưa vào kho trước (import #{e.imported.id}) bị lỗi."
        out.append(
            SourceOut(
                id=s.id,
                place=s.place,
                node_id=s.node_id,
                type=s.type,
                name=s.name,
                note=s.note,
                status=status,
                error=error,
                version_id=v.id,
                number=v.number,
                meta={k: x for k, x in meta.items() if k not in ("files", "skipped")}
                | ({"file_count": len(meta["files"])} if meta.get("files") else {}),
                chars=v.chars,
                import_id=v.import_id,
                kb_version=v.kb_version,
                watch=s.watch,
                changed_at=s.changed_at,
                suggestion=_suggested(s, now),
                keep_only=s.keep_only,
                documents=documents.get(s.id, []),
                no_original=s.type == "doc"
                and bool(meta.get("file"))
                and not meta.get("original")
                and not meta.get("files_of"),
                created_by=names.get(v.created_by or 0),
                created_at=v.created_at,
            )
        )
    return out


def _one(session: Session, principal: Principal, source: BizSource) -> SourceOut:
    return _outs(session, principal, [library.entry(session, source)])[0]


def _source(
    session: Session, principal: Principal, source_id: int, *, need: str | None = None
) -> BizSource:
    row = session.get(BizSource, source_id)
    if (
        row is None
        or row.deleted_at is not None
        or not ds.may_view(principal, row.business_project_id)
    ):
        raise HTTPException(404, "nguồn không tồn tại")
    if need is not None:  # to change it
        ds.project_for(session, principal, row.business_project_id, need=need)
        ds.lock(session, row.business_project_id)
        session.refresh(row)
        if row.deleted_at is not None:
            raise HTTPException(404, "nguồn không tồn tại")
    return row


def _node(session: Session, principal: Principal, node_id: int, need: str) -> BizNode:
    row = session.get(BizNode, node_id)
    if row is None or not ds.may_view(principal, row.business_project_id):
        raise HTTPException(404, "module / chức năng không tồn tại")
    ds.project_for(session, principal, row.business_project_id, need=need)
    ds.lock(session, row.business_project_id)
    row = session.get(BizNode, node_id, populate_existing=True)
    if row is None:  # deleted by someone else while this one waited for the lock
        raise HTTPException(404, "module / chức năng không tồn tại")
    return row


def _place(session: Session, bp_id: int, place: str, node_id: int | None) -> BizNode | None:
    if place != "node":
        return None
    try:
        return library.node_of(session, bp_id, node_id)
    except library.Refused as exc:
        raise _refused(exc, 422) from None


def _log(
    session: Session, principal: Principal, what: str, source: BizSource, **details: Any
) -> None:
    audit(
        session,
        principal.user_id,
        f"docstudio.source.{what}",
        f"biz_source:{source.id}",
        business_project_id=source.business_project_id,
        **details,
    )


def _room(session: Session, principal: Principal, bp_id: int) -> None:
    kept = session.scalar(
        select(func.count())
        .select_from(BizSource)
        .where(BizSource.business_project_id == bp_id, BizSource.deleted_at.is_(None))
    )
    if int(kept or 0) >= library.MAX_SOURCES:
        raise HTTPException(409, f"tối đa {library.MAX_SOURCES} nguồn mỗi dự án: xoá bớt nguồn cũ")
    _reads(session, principal, bp_id)


def _reads(
    session: Session, principal: Principal, bp_id: int, source_id: int | None = None
) -> None:
    full = library.room_for(session, bp_id, principal.user_id, source_id)
    if full:
        raise HTTPException(429, full)
    waiting = session.scalar(
        select(func.count())
        .select_from(BizSourceVersion)
        .where(
            BizSourceVersion.created_by == principal.user_id,
            BizSourceVersion.state == "queued",
            BizSourceVersion.created_at >= datetime.now(UTC) - library.READ_STALE,
        )
    )
    if int(waiting or 0) >= READS_ACTIVE:
        raise HTTPException(429, f"đang đọc {READS_ACTIVE} nguồn: đợi đọc xong rồi thêm tiếp")


def _queue_read(session: Session, queue: Queue, source: BizSource, version_id: int) -> None:
    """The background reading, and for an unplaced source the suggestion. Without a queue a
    source that has its content is only without a suggestion."""
    try:
        review_queue(queue, asked=True, bp_id=source.business_project_id).enqueue(
            "app.docstudio.reading.source_job",
            version_id,
            job_id=reading.job_id(version_id),
            job_timeout=reading.JOB_TIMEOUT_S,
        )
    except Exception:
        log.warning("docstudio source not queued", exc_info=True)
        version = session.get(BizSourceVersion, version_id)
        if version is not None and version.state == "queued":
            version.state, version.error = "failed", "Không xếp hàng được; bấm Đọc lại."
        elif source.suggestion:
            source.suggestion = {"status": "skipped"}
        session.commit()


def _content(
    session: Session, settings: Settings, bp_id: int, source_type: str, body: Content
) -> tuple[dict[str, Any], str | None]:
    """(meta, text) of a source given as text, a link or code; text None: to be read later."""
    if source_type == "doc":
        text = (body.text or "").replace("\r\n", "\n").replace("\x00", "").strip()
        if not text:
            raise HTTPException(422, "dán nội dung hoặc tải file lên")
        return {"pasted": True, "plain": _looks_plain(text)}, text
    if source_type in ("web", "mockup"):
        try:
            url = synthesis.clean_urls([body.url or ""])[0]
        except synthesis.LinkError as exc:
            raise _refused(exc, 422) from None
        if source_type == "mockup":
            if figma.parse(url) is None:
                raise HTTPException(422, "chỉ đọc được link Figma; thiết kế khác: tải ảnh / HTML")
            if not settings.figma_token.get_secret_value():
                raise HTTPException(409, "chưa cấu hình FIGMA_TOKEN: tải ảnh hoặc file HTML")
        elif figma.parse(url) is not None:
            raise HTTPException(422, "link Figma: thêm bằng loại Mockup")
        elif reading.is_code_link(url):
            raise HTTPException(422, "đây là file code: thêm bằng loại Code")
        else:
            _public(session, bp_id, url)
        return {"url": url}, None
    if source_type == "code":
        try:
            reading.repo_of(session, bp_id, body.project_id)
            path = reading.clean_path(body.path or "")
            ref = reading.clean_ref(body.ref or "")
        except synthesis.LinkError as exc:
            raise _refused(exc, 422) from None
        repo = session.get(Project, body.project_id)
        return {
            "project_id": body.project_id,
            "repo": repo.path_with_namespace if repo else None,
            "ref": ref or (repo.default_branch if repo else None) or "HEAD",
            "path": path,
        }, None
    raise HTTPException(422, "loại nguồn này cần tải ảnh lên")


def _public(session: Session, bp_id: int, url: str) -> bool:
    """False for a page of a connected git host: read with its connection, not as anyone would
    (the daily look of a watched page is anonymous). A repo of another dự án is refused."""
    try:
        return synthesis.gitlab_target(session, bp_id, url) is None
    except synthesis.LinkError as exc:
        raise _refused(exc, 422) from None


def _watchable(session: Session, bp_id: int, meta: dict[str, Any]) -> None:
    if not _public(session, bp_id, str(meta.get("url") or "")):
        raise HTTPException(422, "chỉ theo dõi được trang công khai, không phải trang trên GitLab")


def _default_name(source_type: str, meta: dict[str, Any], text: str | None) -> str:
    if source_type == "code":
        return f"{meta.get('repo') or 'repo'}/{meta.get('path') or ''}".rstrip("/")[: kb.TITLE_MAX]
    if meta.get("url"):
        return reading.shown_url(str(meta["url"]))
    first = next((ln.strip("#*- \t") for ln in (text or "").splitlines() if ln.strip()), "")
    return kb.clean_text(first, 80) or "Văn bản dán"


def _new_source(
    session: Session,
    principal: Principal,
    bp_id: int,
    *,
    where: Where,
    source_type: str,
    name: str,
    note: str | None,
    watch: bool = False,
) -> BizSource:
    node = _place(session, bp_id, where.place, where.node_id)
    row = BizSource(
        business_project_id=bp_id,
        place=where.place,
        node_id=node.id if node else None,
        type=source_type,
        name=kb.clean_text(name, kb.TITLE_MAX) or "Nguồn",
        note=kb.clean_text(note, 500) or None,
        suggestion={"status": "queued"} if where.place == "inbox" and where.suggest else None,
        watch=watch and source_type == "web",
        watched_at=datetime.now(UTC) if watch else None,
        created_by=principal.user_id,
    )
    session.add(row)
    session.flush()
    return row


# -- the tree -------------------------------------------------------------------------------------


@router.get("/docstudio/{bp_id}/tree", response_model=TreeOut)
def get_tree(
    bp_id: int, principal: CurrentPrincipal, session: SessionDep, settings: SettingsDep
) -> TreeOut:
    ds.project_for(session, principal, bp_id)
    tree = library.tree(session, bp_id)
    known = {i["key"] for i in kb.current_hashes(session, bp_id)}

    def count(c: library.Count) -> CountOut:
        return CountOut(
            total=c.total, pending=c.pending, ready=c.ready, working=c.working, review=c.review
        )

    return TreeOut(
        inbox=count(tree.inbox),
        common=count(tree.common),
        nodes=[
            NodeOut(
                id=n.id,
                parent_id=n.parent_id,
                kind=n.kind,
                name=n.name,
                key=n.key,
                in_kb=n.key in known,
                counts=count(tree.counts[n.id]),
            )
            for n in tree.nodes
        ],
        figma=bool(settings.figma_token.get_secret_value()),
    )


class NodeRef(BaseModel):
    id: int
    parent_id: int | None
    kind: str
    name: str
    key: str


def _node_ref(node: BizNode) -> NodeRef:
    return NodeRef(
        id=node.id, parent_id=node.parent_id, kind=node.kind, name=node.name, key=node.key
    )


@router.post("/docstudio/{bp_id}/nodes", response_model=NodeRef, status_code=201)
def create_node(
    bp_id: int, body: NodeIn, principal: CurrentPrincipal, session: SessionDep
) -> NodeRef:
    ds.project_for(session, principal, bp_id, need="docstudio.node_add")
    ds.lock(session, bp_id)
    before = session.scalar(select(func.max(BizNode.id)))
    try:
        node = library.add_node(session, bp_id, body.name, body.parent_id, principal.user_id)
    except library.Refused as exc:
        raise _refused(exc) from None
    if before is not None and node.id <= before:
        raise HTTPException(409, f"đã có “{node.name}” trong cây")
    audit(
        session,
        principal.user_id,
        "docstudio.node.create",
        f"biz_node:{node.id}",
        business_project_id=bp_id,
        key=node.key,
    )
    session.commit()
    return _node_ref(node)


@router.patch("/docstudio/nodes/{node_id}", response_model=NodeRef)
def rename_node(
    node_id: int, body: NodePatch, principal: CurrentPrincipal, session: SessionDep
) -> NodeRef:
    node = _node(session, principal, node_id, "docstudio.node_edit")
    try:
        library.rename_node(session, node, body.name)
    except library.Refused as exc:
        raise _refused(exc) from None
    audit(
        session,
        principal.user_id,
        "docstudio.node.rename",
        f"biz_node:{node.id}",
        business_project_id=node.business_project_id,
        key=node.key,
    )
    session.commit()
    return _node_ref(node)


def _log_nodes(session: Session, principal: Principal, gone: list[BizNode]) -> None:
    for node in gone:
        audit(
            session,
            principal.user_id,
            "docstudio.node.delete",
            f"biz_node:{node.id}",
            business_project_id=node.business_project_id,
            key=node.key,
        )


@router.delete("/docstudio/nodes/{node_id}", status_code=204, dependencies=ds.CONFIRMED)
def delete_node(node_id: int, principal: CurrentPrincipal, session: SessionDep) -> None:
    node = _node(session, principal, node_id, "docstudio.node_delete")
    try:
        gone = library.delete_node(session, node)
    except library.Refused as exc:
        raise _refused(exc) from None
    _log_nodes(session, principal, gone)
    session.commit()


@router.post(
    "/docstudio/{bp_id}/nodes/delete", response_model=NodesDeleted, dependencies=ds.CONFIRMED
)
def delete_nodes(
    bp_id: int, body: NodesDelete, principal: CurrentPrincipal, session: SessionDep
) -> NodesDeleted:
    """Several modules / functions at once: all of them or none."""
    ds.project_for(session, principal, bp_id, need="docstudio.node_delete")
    if body.sources and not ds.may(principal, "docstudio.source_delete", bp_id):
        raise ds.denied("docstudio.source_delete")
    ds.lock(session, bp_id)
    try:
        gone, taken = library.delete_nodes(session, bp_id, body.ids, sources=body.sources)
    except library.Refused as exc:
        raise _refused(exc) from None
    for source, key in taken:
        _log(session, principal, "delete", source, node=key)
    _log_nodes(session, principal, gone)
    session.commit()
    return NodesDeleted(nodes=len(gone), sources=len(taken))


# -- sources --------------------------------------------------------------------------------------


@router.get("/docstudio/{bp_id}/sources", response_model=list[SourceOut])
def list_sources(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    place: PlaceName,
    node_id: int | None = None,
) -> list[SourceOut]:
    """The sources of one place; a module's include those of its functions."""
    ds.project_for(session, principal, bp_id)
    where: list[Any] = [BizSource.business_project_id == bp_id, BizSource.place == place]
    node = _place(session, bp_id, place, node_id)
    if node is not None:
        ids = [node.id, *(c.id for c in library.under(session, node))]
        where.append(BizSource.node_id.in_(ids))
    return _outs(session, principal, library.entries_of(session, *where))


@router.post("/docstudio/{bp_id}/sources", response_model=SourceOut, status_code=201)
def add_source(
    bp_id: int,
    body: SourceIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
) -> SourceOut:
    ds.project_for(session, principal, bp_id, need="docstudio.source_add")
    ds.lock(session, bp_id)
    _room(session, principal, bp_id)
    meta, text = _content(session, settings, bp_id, body.type, body)
    if body.watch and body.type == "web":
        _watchable(session, bp_id, meta)
    row = _new_source(
        session,
        principal,
        bp_id,
        where=body,
        source_type=body.type,
        name=body.name or _default_name(body.type, meta, text),
        note=body.note,
        watch=body.watch,
    )
    return _saved(session, principal, queue, row, meta=meta, text=text, what="add")


def _saved(
    session: Session,
    principal: Principal,
    queue: Queue,
    row: BizSource,
    *,
    meta: dict[str, Any],
    text: str | None = None,
    data: bytes | None = None,
    files: list[originals.Kept] | None = None,
    what: str,
) -> SourceOut:
    """A version with its content, or queued to be read; committed, then handed to the worker."""
    given = data if data is not None else text
    digest = reading.digest(given) if given is not None else None
    if meta.get("images"):  # another picture is another content
        digest = reading.digest(" ".join([digest or "", *meta["images"].values()]))
    version = library.add_version(
        session,
        row,
        principal.user_id,
        meta=meta,
        text=text,
        data=data,
        digest=digest,
        state="ready" if given is not None else "queued",
        files=files,
    )
    row.changed_at = None
    _log(session, principal, what, row, type=row.type, version=version.number)
    session.commit()
    if given is None or (what == "add" and (row.suggestion or {}).get("status") == "queued"):
        _queue_read(session, queue, row, version.id)
    return _one(session, principal, row)


def _word(name: str, data: bytes) -> tuple[str, dict[str, Any], list[originals.Kept]]:
    """A Word file with the pictures in it, each named in the text where it stands."""
    try:
        text, pictures = importers.word_with_pictures(data)
    except importers.ImportError_ as exc:
        raise HTTPException(422, f"Không đọc được {name}: {exc}") from None
    meta: dict[str, Any] = {}
    if pictures.kept:
        meta["images"] = {str(p.n): reading.digest(p.data)[:16] for p in pictures.kept}
    for what in ("missed", "notes"):
        if count := getattr(pictures, what):
            meta[what] = count
    return text, meta, [originals.Kept(p.n, p.name, p.mime, p.data) for p in pictures.kept]


DOC_MAX_BYTES = importers.MAX_FILE_BYTES  # of an uploaded document (35 §12)


def _file_content(
    source_type: str, filename: str, data: bytes
) -> tuple[str, dict[str, Any], Any, list[originals.Kept]]:
    """(name, meta, text or picture, files kept with it) of an uploaded file, by the kind of
    source it is for. A document is kept as it was given, beside its text (§12.12)."""
    base = filename.replace("\\", "/").rsplit("/", 1)[-1]
    name = " ".join("".join(c for c in base if c.isprintable()).split())[:200]
    mime = synthesis.image_mime(data[:16])
    if mime is not None:
        if source_type not in ("ui", "image", "mockup"):
            raise HTTPException(422, "đây là ảnh: chọn loại Ảnh, Trang UI hoặc Mockup")
        if len(data) > synthesis.IMAGE_MAX_BYTES:
            raise HTTPException(413, f"ảnh lớn hơn {synthesis.IMAGE_MAX_BYTES // (1024 * 1024)} MB")
        return (
            name or f"Ảnh chụp {datetime.now(UTC):%H%M%S}",
            {"mime": mime, "size": len(data)},
            data,
            [],
        )
    if source_type in ("ui", "image"):
        raise HTTPException(422, "chỉ nhận ảnh PNG, JPEG, WebP, GIF")
    kept: list[originals.Kept] = []
    file_mime = "text/html"
    if source_type == "mockup":
        if not name.lower().endswith(HTML):
            raise HTTPException(422, "mockup: chỉ nhận ảnh hoặc file HTML")
        try:
            _title, text = importers.from_html(data)
        except importers.ImportError_ as exc:
            raise HTTPException(422, f"Không đọc được {name}: {exc}") from None
        meta: dict[str, Any] = {}
    elif source_type == "doc":
        name, kind = _file_name(name)
        if len(data) > DOC_MAX_BYTES:  # said here, by name, and not as a file that cannot be read
            raise HTTPException(
                413,
                f"{name}: file {len(data) / 1_048_576:.1f} MB, lớn hơn giới hạn "
                f"{DOC_MAX_BYTES // 1_048_576} MB của một tài liệu",
            )
        file_mime = MIME.get(kind, "application/octet-stream")
        if kind == ".docx":
            text, meta, kept = _word(name, data)
        else:
            text, meta = _convert(name, kind, data)
            if partial := importers.left_out(name, data):
                meta["partial"] = partial
    else:
        raise HTTPException(422, "loại nguồn này thêm bằng link, không bằng file")
    text = text.replace("\r\n", "\n").replace("\x00", "").strip()
    if not text:
        raise HTTPException(422, f"{name} không có nội dung chữ")
    # 38 §12: the digest of the file as it was given, to tell the download is the same file.
    meta |= {
        "file": name,
        "size": len(data),
        "original": True,
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    meta = reading.clipped(meta, text)
    kept.append(originals.Kept(0, name, file_mime, data))
    return name, meta, text[: reading.TEXT_MAX], kept


def _ui_meta(source_type: str, url: str | None, env: str | None) -> dict[str, Any]:
    """§10.1: a screen of a running page says which page and which environment."""
    if source_type != "ui":
        return {}
    if not url or not env:
        raise HTTPException(422, "Trang UI cần link trang và môi trường")
    try:
        return {"url": synthesis.clean_urls([url])[0], "env": env}
    except synthesis.LinkError as exc:
        raise _refused(exc, 422) from None


@router.post("/docstudio/{bp_id}/sources/upload", response_model=SourceOut, status_code=201)
async def upload_source(
    bp_id: int,
    request: Request,
    principal: CurrentPrincipal,
    session: SessionDep,
    queue: QueueDep,
    type: Annotated[Type, Query()],
    filename: Annotated[str, Query(max_length=255)] = "",
    place: PlaceName = "inbox",
    node_id: int | None = None,
    suggest: bool = False,
    url: Annotated[str | None, Query(max_length=2000)] = None,
    env: Env | None = None,
    note: Annotated[str | None, Query(max_length=500)] = None,
) -> SourceOut:
    """A file or a picture as a source (raw bytes as the body)."""
    extra = _ui_meta(type, url, env)

    def allowed() -> None:
        ds.project_for(session, principal, bp_id, need="docstudio.source_add")
        _place(session, bp_id, place, node_id)
        _room(session, principal, bp_id)

    await run_in_threadpool(allowed)
    data = await _read_body(request, session)

    def store() -> SourceOut:
        name, meta, content, files = _file_content(type, filename, data)
        ds.project_for(session, principal, bp_id, need="docstudio.source_add")
        ds.lock(session, bp_id)
        _room(session, principal, bp_id)
        row = _new_source(
            session,
            principal,
            bp_id,
            where=Where(place=place, node_id=node_id, suggest=suggest),
            source_type=type,
            name=name,
            note=note,
        )
        picture = isinstance(content, bytes)
        return _saved(
            session,
            principal,
            queue,
            row,
            meta={**extra, **meta},
            text=None if picture else content,
            data=content if picture else None,
            files=files,
            what="add",
        )

    return await run_in_threadpool(store)


@router.get("/docstudio/sources/{source_id}", response_model=SourceDetail)
def get_source(source_id: int, principal: CurrentPrincipal, session: SessionDep) -> SourceDetail:
    row = _source(session, principal, source_id)
    versions = list(
        session.scalars(
            select(BizSourceVersion)
            .where(BizSourceVersion.source_id == row.id)
            .order_by(BizSourceVersion.number.desc())
            .limit(100)
        )
    )
    names = _names(session, {v.created_by for v in versions})
    full = _may_sources(principal, row.business_project_id)
    return SourceDetail(
        **_one(session, principal, row).model_dump(),
        versions=[VersionBrief(**_brief(v, names, full)) for v in versions],
    )


@router.patch("/docstudio/sources/{source_id}", response_model=SourceOut)
def edit_source(
    source_id: int, body: SourcePatch, principal: CurrentPrincipal, session: SessionDep
) -> SourceOut:
    row = _source(session, principal, source_id, need="docstudio.source_edit")
    given = body.model_fields_set
    if "name" in given and body.name:
        row.name = kb.clean_text(body.name, kb.TITLE_MAX) or row.name
    if "note" in given:
        row.note = kb.clean_text(body.note, 500) or None
    if "watch" in given and body.watch is not None:
        if body.watch and row.type != "web":
            raise HTTPException(422, "chỉ theo dõi được trang web")
        if body.watch:
            entry = library.entry(session, row)
            _watchable(session, row.business_project_id, dict(entry.version.meta or {}))
        row.watch = body.watch
        if not body.watch:
            row.changed_at = None
    if "keep_only" in given and body.keep_only is not None:
        row.keep_only = body.keep_only
    _log(session, principal, "edit", row, fields=sorted(given))
    session.commit()
    return _one(session, principal, row)


@router.delete("/docstudio/sources/{source_id}", status_code=204, dependencies=ds.CONFIRMED)
def delete_source(
    source_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    items: Annotated[bool, Query()] = False,
) -> None:
    """Hidden, not erased (§10.1). What it put in the knowledge stays there, unless `items`
    (§12.9): then that goes too, as a new version."""
    row = _source(session, principal, source_id, need="docstudio.source_delete")
    try:
        library.busy(library.entry(session, row))
    except library.Refused as exc:
        raise _refused(exc) from None
    if items:
        _forget(session, principal, row.business_project_id, [row])
    row.deleted_at, row.watch = datetime.now(UTC), False
    _log(session, principal, "delete", row)
    session.commit()


def _forget(session: Session, principal: Principal, bp_id: int, rows: list[BizSource]) -> int:
    """§12.9: the items these sources put in the knowledge leave it as one new version; the
    dự án is locked. An item is a source's when it names the source and sits where the source
    is. How many went."""
    if not ds.may(principal, "docstudio.kb_delete", bp_id):
        raise ds.denied("docstudio.kb_delete")
    current = kb.current_items(session, bp_id)
    left, gone = kb.without(current, library.items_from(session, current, rows))
    if not gone:
        return 0
    named = f"“{rows[0].name[:80]}”" if len(rows) == 1 else f"{len(rows)} nguồn"
    version = kb.save_version(
        session,
        bp_id,
        left,
        user_id=principal.user_id,
        note=f"Xoá nguồn {named}: gỡ {len(gone)} mục của nó",
    )
    audit(
        session,
        principal.user_id,
        "docstudio.kb.delete",
        f"business_project:{bp_id}",
        business_project_id=bp_id,
        version=version.number,
        removed=len(gone),
        sources=[row.id for row in rows][:50],
    )
    return len(gone)


@router.post("/docstudio/{bp_id}/sources/delete", status_code=204, dependencies=ds.CONFIRMED)
def delete_sources(
    bp_id: int, body: SourcesDelete, principal: CurrentPrincipal, session: SessionDep
) -> None:
    """Several sources hidden at once, as `delete_source` does one: all of them or none."""
    ds.project_for(session, principal, bp_id, need="docstudio.source_delete")
    ds.lock(session, bp_id)
    ids = set(body.ids)
    entries = library.entries_of(
        session, BizSource.business_project_id == bp_id, BizSource.id.in_(ids)
    )
    if len(entries) != len(ids):
        raise HTTPException(409, "có nguồn không còn ở đây: tải lại rồi chọn lại")
    try:
        for item in entries:
            library.busy(item)
    except library.Refused as exc:
        raise _refused(exc) from None
    if body.items:
        _forget(session, principal, bp_id, [item.source for item in entries])
    now = datetime.now(UTC)
    for item in entries:
        item.source.deleted_at, item.source.watch = now, False
        _log(session, principal, "delete", item.source)
    session.commit()


@router.post("/docstudio/sources/{source_id}/move", response_model=SourceOut)
def move_source(
    source_id: int, body: MoveIn, principal: CurrentPrincipal, session: SessionDep
) -> SourceOut:
    """Puts a source elsewhere, making the module / function named when it is not there yet.
    A source already in the knowledge waits again: its rules stay where they are until its new
    place takes it in."""
    row = _source(session, principal, source_id, need="docstudio.source_edit")
    entry = library.entry(session, row)
    try:
        if not (entry.version.state == "queued" and row.place == "inbox"):
            library.busy(entry)  # an unplaced source may be placed while it is being read
        node = None
        if body.place == "node":
            if body.module:
                if not library.has_node(
                    session, row.business_project_id, body.module, body.function
                ) and not ds.may(principal, "docstudio.node_add", row.business_project_id):
                    raise ds.denied("docstudio.node_add")
                node = library.add_node(
                    session, row.business_project_id, body.module, None, principal.user_id
                )
                if body.function:
                    node = library.add_node(
                        session,
                        row.business_project_id,
                        body.function,
                        node.id,
                        principal.user_id,
                    )
            else:
                node = library.node_of(session, row.business_project_id, body.node_id)
    except library.Refused as exc:
        raise _refused(exc) from None
    if (row.place, row.node_id) != (body.place, node.id if node else None):
        row.place, row.node_id = body.place, node.id if node else None
        entry.version.import_id = entry.version.kb_version = None
        if row.place == "inbox":
            row.suggestion = None
        if node is not None:
            # Its documents that hang nowhere yet follow it (38 §11).
            its = select(BizSourceVersion.id).where(BizSourceVersion.source_id == row.id)
            for doc in session.scalars(
                select(BizDoc).where(
                    BizDoc.source_version_id.in_(its), BizDoc.status != "discarded"
                )
            ):
                doc.scope = doc.scope or [node.key]
        _log(session, principal, "move", row, place=row.place, node=row.node_id)
    session.commit()
    return _one(session, principal, row)


def _splittable(session: Session, row: BizSource) -> tuple[library.Entry, list[split.Part]]:
    entry = library.entry(session, row)
    try:
        library.busy(entry)
    except library.Refused as exc:
        raise _refused(exc) from None
    if row.type not in ("doc", "web") or entry.version.state != "ready":
        raise HTTPException(422, "chỉ chia nhỏ được tài liệu hoặc trang web đã đọc xong")
    if entry.status == library.SPLIT:
        raise HTTPException(409, "nguồn này đã được chia nhỏ")
    text = session.scalar(
        select(BizSourceVersion.text).where(BizSourceVersion.id == entry.version.id)
    )
    return entry, split.parts(text or "")


@router.get("/docstudio/sources/{source_id}/parts", response_model=PartsOut)
def source_parts(source_id: int, principal: CurrentPrincipal, session: SessionDep) -> PartsOut:
    """§12.6: the parts a document's own headings cut it into. No model is asked."""
    row = _source(session, principal, source_id, need="docstudio.source_edit")
    shown, found = _splittable(session, row)
    nodes = library.nodes(session, row.business_project_id)
    here = next((n for n in nodes if n.id == row.node_id), None)
    module_id = (here.parent_id or here.id) if here else None
    # A function of the same name: of the source's own module first.
    by_name: dict[str, int] = {}
    for node in sorted(nodes, key=lambda n: n.parent_id != module_id):
        if node.kind == "function":
            by_name.setdefault(kb.slug(node.name), node.id)
    return PartsOut(
        version_id=shown.version.id,
        module_id=module_id,
        parts=[
            PartOut(
                n=n,
                heading=p.heading,
                chars=len(p.text),
                line=p.line,
                node_id=by_name.get(kb.slug(p.heading)),
            )
            for n, p in enumerate(found, start=1)
        ],
    )


@router.post("/docstudio/sources/{source_id}/split", response_model=list[SourceOut])
def split_source(
    source_id: int, body: SplitIn, principal: CurrentPrincipal, session: SessionDep
) -> list[SourceOut]:
    """§12.6: each part kept becomes a source of its own at its function; the whole stays at
    the module, marked as cut, and is not pushed again."""
    row = _source(session, principal, source_id, need="docstudio.source_edit")
    bp = row.business_project_id
    if not ds.may(principal, "docstudio.source_add", bp):
        raise ds.denied("docstudio.source_add")
    ds.lock(session, bp)
    entry, found = _splittable(session, row)
    if body.version_id is not None and body.version_id != entry.version.id:
        raise HTTPException(409, "nguồn vừa có bản mới: mở lại để xem các phần của bản đó")
    _reads(session, principal, bp)  # the parts are content kept again: the same limits
    if len({p.n for p in body.parts}) != len(body.parts) or any(
        p.n > len(found) for p in body.parts
    ):
        raise HTTPException(422, "phần không có trong tài liệu, hoặc bị nêu hai lần")
    kept = session.scalar(
        select(func.count())
        .select_from(BizSource)
        .where(BizSource.business_project_id == bp, BizSource.deleted_at.is_(None))
    )
    if int(kept or 0) + len(body.parts) > library.MAX_SOURCES:
        raise HTTPException(409, f"tối đa {library.MAX_SOURCES} nguồn mỗi dự án: xoá bớt nguồn cũ")
    may_add = ds.may(principal, "docstudio.node_add", bp)
    try:
        module: BizNode | None = None
        if body.module_id is not None:
            module = library.node_of(session, bp, body.module_id)
            if module.kind != "module":
                raise library.Refused("chọn một module để chứa các phần")
        elif body.module:
            if not library.has_node(session, bp, body.module, None) and not may_add:
                raise ds.denied("docstudio.node_add")
            module = library.add_node(session, bp, body.module, None, principal.user_id)
        made: list[BizSource] = []
        total = len(body.parts)
        for j, to in enumerate(sorted(body.parts, key=lambda p: p.n), start=1):
            part = found[to.n - 1]
            node: BizNode | None = None
            if to.place == "node":
                node = library.node_of(session, bp, to.node_id)
            elif to.place == "new":
                name = to.name or part.heading
                if module is None:
                    raise library.Refused("chức năng mới cần một module chứa nó")
                if not library.has_node(session, bp, module.name, name) and not may_add:
                    raise ds.denied("docstudio.node_add")
                node = library.add_node(session, bp, name, module.id, principal.user_id)
            source = BizSource(
                business_project_id=bp,
                place="common" if to.place == "common" else "node",
                node_id=node.id if node else None,
                type="doc",
                name=kb.clean_text(f"{row.name} · Phần {j}/{total}: {part.heading}", kb.TITLE_MAX),
                note=row.note,
                created_by=principal.user_id,
            )
            session.add(source)
            session.flush()
            whole = entry.version.meta or {}
            meta: dict[str, Any] = {"split_of": row.id, "part": to.n, "line": part.line}
            meta |= {"plain": whole.get("plain", whole.get("pasted", False))}
            shas = whole.get("images") or {}
            inside = {
                str(n): shas[str(n)] for n in originals.pictures_in(part.text) if str(n) in shas
            }
            digest = reading.digest(part.text)
            if inside:  # its pictures stay with the whole, however often it is cut
                meta |= {"images": inside, "files_of": whole.get("files_of") or entry.version.id}
                digest = reading.digest(" ".join([digest, *inside.values()]))
            if missed := part.text.count(importers.MISSED):
                meta["missed"] = missed
            if whole.get("cut") and to.n == len(found):
                meta["cut"] = whole["cut"]
            library.add_version(
                session, source, principal.user_id, meta=meta, text=part.text, digest=digest
            )
            made.append(source)
    except library.Refused as exc:
        raise _refused(exc) from None
    # The whole: at the module, to be looked up; this content of it is not pushed again.
    if module is None:
        # No module named: that of the first function a part went to.
        first = next((session.get(BizNode, s.node_id) for s in made if s.node_id), None)
        if first is not None:
            module = session.get(BizNode, first.parent_id) if first.parent_id else first
    if module is not None:
        row.place, row.node_id = "node", module.id
    row.suggestion = None
    entry.version.import_id = entry.version.kb_version = None
    entry.version.meta = {**(entry.version.meta or {}), "split": total}
    _log(session, principal, "split", row, parts=total)
    session.commit()
    return _outs(session, principal, [library.entry(session, s) for s in made])


@router.post("/docstudio/sources/{source_id}/versions", response_model=SourceOut, status_code=201)
def new_version(
    source_id: int,
    body: Content,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
) -> SourceOut:
    """'Thay bản mới' with text, another link, another branch or path."""
    row = _source(session, principal, source_id, need="docstudio.source_edit")
    _not_busy(session, principal, row)
    meta, text = _content(session, settings, row.business_project_id, row.type, body)
    return _saved(session, principal, queue, row, meta=meta, text=text, what="version")


def _not_busy(session: Session, principal: Principal, row: BizSource) -> library.Entry:
    entry = library.entry(session, row)
    try:
        library.busy(entry)
    except library.Refused as exc:
        raise _refused(exc) from None
    _reads(session, principal, row.business_project_id, row.id)
    return entry


@router.post(
    "/docstudio/sources/{source_id}/versions/upload", response_model=SourceOut, status_code=201
)
async def upload_version(
    source_id: int,
    request: Request,
    principal: CurrentPrincipal,
    session: SessionDep,
    queue: QueueDep,
    filename: Annotated[str, Query(max_length=255)] = "",
) -> SourceOut:
    def allowed() -> None:
        row = _source(session, principal, source_id, need="docstudio.source_edit")
        _not_busy(session, principal, row)

    await run_in_threadpool(allowed)
    data = await _read_body(request, session)

    def store() -> SourceOut:
        row = _source(session, principal, source_id, need="docstudio.source_edit")
        old = _not_busy(session, principal, row).version.meta or {}
        _name, meta, content, files = _file_content(row.type, filename, data)
        kept = {k: old[k] for k in ("url", "env") if row.type == "ui" and old.get(k)}
        picture = isinstance(content, bytes)
        return _saved(
            session,
            principal,
            queue,
            row,
            meta={**kept, **meta},
            text=None if picture else content,
            data=content if picture else None,
            files=files,
            what="version",
        )

    return await run_in_threadpool(store)


@router.post("/docstudio/sources/{source_id}/reread", response_model=SourceOut, status_code=201)
def reread(
    source_id: int, principal: CurrentPrincipal, session: SessionDep, queue: QueueDep
) -> SourceOut:
    """The same link or code as it is now: a new version."""
    row = _source(session, principal, source_id, need="docstudio.source_edit")
    entry = _not_busy(session, principal, row)
    meta = {
        k: v for k, v in (entry.version.meta or {}).items() if k not in ("commit", "files", "split")
    }
    if row.type not in ("web", "code", "mockup") or not (meta.get("url") or meta.get("project_id")):
        raise HTTPException(422, "nguồn này là file: dùng Thay bản mới")
    return _saved(session, principal, queue, row, meta=meta, what="reread")


@router.post("/docstudio/sources/{source_id}/suggest", response_model=SourceOut, status_code=202)
def suggest_source(
    source_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
) -> SourceOut:
    """§12: "Nhờ AI đề xuất" on an unplaced source: one small model call, asked for by hand."""
    row = _source(session, principal, source_id, need="docstudio.source_edit")
    if row.place != "inbox":
        raise HTTPException(409, "nguồn đã được gắn vào một chỗ")
    entry = library.entry(session, row)
    if entry.version.state != "ready":
        raise HTTPException(409, "nguồn chưa đọc xong hoặc không đọc được")
    if (_suggested(row, datetime.now(UTC)) or {}).get("status") == "queued":
        raise HTTPException(409, "AI đang đề xuất cho nguồn này")
    ds.llm_allowed(session, row.business_project_id)
    _budget(session, settings)
    if reading.suggestions_today(session, principal.user_id) >= reading.SUGGEST_PER_DAY:
        raise HTTPException(429, f"tối đa {reading.SUGGEST_PER_DAY} lần nhờ AI đề xuất mỗi ngày")
    # The one who asks is the one it is counted and paid for, whoever added the source.
    now = datetime.now(UTC).isoformat()
    row.suggestion = {"status": "queued", "by": principal.user_id, "at": now}
    session.commit()
    _queue_read(session, queue, row, entry.version.id)
    session.refresh(row)
    if (row.suggestion or {}).get("status") != "queued":
        raise HTTPException(503, "không xếp hàng được; thử lại sau")
    return _one(session, principal, row)


def _version(session: Session, principal: Principal, version_id: int) -> BizSourceVersion:
    row = session.get(BizSourceVersion, version_id)
    source = session.get(BizSource, row.source_id) if row is not None else None
    if row is None or source is None or not ds.may_view(principal, source.business_project_id):
        raise HTTPException(404, "phiên bản không tồn tại")
    if source.deleted_at is not None and not (
        _in_knowledge(session, source, row.id) or _in_library(session, row.id)
    ):
        raise HTTPException(404, "phiên bản không tồn tại")
    return row


def _in_knowledge(session: Session, source: BizSource, version_id: int) -> bool:
    """§12.12: an item of the knowledge, in any version of it, is this content word for word: it
    is read there even when the source has been deleted."""
    held = [{"original": {"version": version_id}}]
    found = session.scalar(
        select(BizVersion.id)
        .where(
            BizVersion.business_project_id == source.business_project_id,
            BizVersion.items.contains(held),
        )
        .limit(1)
    )
    return found is not None


def _in_library(session: Session, version_id: int) -> bool:
    """38 §11: a document of the library is this content."""
    found = select(BizDoc.id).where(
        BizDoc.source_version_id == version_id, BizDoc.status != "discarded"
    )
    return session.scalar(found.limit(1)) is not None


def _kept_file(session: Session, row: BizSourceVersion, n: int) -> BizSourceFile:
    """A file kept with a version; the pictures of a part (§12.6) are with the whole."""
    at = row.id if n == 0 else int((row.meta or {}).get("files_of") or row.id)
    found = session.scalar(
        select(BizSourceFile)
        .where(BizSourceFile.version_id == at, BizSourceFile.n == n)
        .options(undefer(BizSourceFile.data))
    )
    if found is None:
        raise HTTPException(404, "phiên bản này không có file đó")
    return found


@router.get("/docstudio/source-versions/{version_id}", response_model=VersionText)
def get_version(version_id: int, principal: CurrentPrincipal, session: SessionDep) -> VersionText:
    row = _version(session, principal, version_id)
    text = session.scalar(select(BizSourceVersion.text).where(BizSourceVersion.id == row.id))
    names = _names(session, {row.created_by})
    source = session.get_one(BizSource, row.source_id)
    full = _may_sources(principal, source.business_project_id)
    return VersionText(**_brief(row, names, full), text=text)


@router.get("/docstudio/source-versions/{version_id}/image")
def get_version_image(
    version_id: int, principal: CurrentPrincipal, session: SessionDep
) -> Response:
    row = _version(session, principal, version_id)
    mime = str((row.meta or {}).get("mime") or "")
    data = session.scalar(select(BizSourceVersion.data).where(BizSourceVersion.id == row.id))
    if not data or not mime:
        raise HTTPException(404, "phiên bản này không có ảnh")
    return _picture(data, mime)


def _picture(data: bytes, mime: str) -> Response:
    return Response(
        content=data,
        media_type=mime,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.get("/docstudio/source-versions/{version_id}/assets/{n}")
def get_version_asset(
    version_id: int,
    n: Annotated[int, Path(ge=1)],
    principal: CurrentPrincipal,
    session: SessionDep,
) -> Response:
    """§12.12: a picture of a document, named `asset:n` in its text."""
    found = _kept_file(session, _version(session, principal, version_id), n)
    return _picture(found.data, found.mime)


@router.get("/docstudio/source-versions/{version_id}/original")
def get_version_original(
    version_id: int, principal: CurrentPrincipal, session: SessionDep, view: bool = False
) -> Response:
    """§12.12: the uploaded file as it was given; a download, never run as a page. `view`: a PDF
    opens in the browser's own reader, with its pictures and layout (38 §11)."""
    found = _kept_file(session, _version(session, principal, version_id), 0)
    if view and found.mime == "application/pdf" and found.data[:1024].lstrip()[:5] == b"%PDF-":
        # No sandbox: the browser's reader does not open in one. It is no page of this site.
        return Response(
            content=found.data,
            media_type=found.mime,
            headers={
                "Content-Disposition": f"inline; filename*=UTF-8''{quote(found.name, safe='')}",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
                "Cache-Control": "private, max-age=300",
            },
        )
    ascii_name = re.sub(r"[^A-Za-z0-9._-]+", "_", found.name) or "document"
    return Response(
        content=found.data,
        media_type=found.mime,
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_name}"; '
                f"filename*=UTF-8''{quote(found.name, safe='')}"
            ),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, max-age=300",
        },
    )


# -- into the knowledge ---------------------------------------------------------------------------


@router.post("/docstudio/{bp_id}/push", response_model=PushOut, status_code=201)
def push(
    bp_id: int,
    body: PushIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
) -> PushOut:
    """§10.3: the sources waiting here become one import; what does not fit waits for the next."""
    ds.project_for(session, principal, bp_id, use=True)
    if body.ai:
        ds.llm_allowed(session, bp_id)
        ds.check_quota(session, principal.user_id)
        _budget(session, settings)
    else:
        ds.check_plain(session, principal.user_id)
    ds.lock(session, bp_id)
    node = _place(session, bp_id, body.place, body.node_id)
    waiting = library.waiting(session, bp_id, body.place, node)
    if not waiting:
        raise HTTPException(422, "không có nguồn nào chờ đưa vào kho ở đây")
    held = 0
    if not body.ai:
        # What needs a model (code, nothing to read) stays where it is: it would
        # only take the place of a text, push after push.
        able = [e for e in waiting if library.plain_ok(e)]
        held = len(waiting) - len(able)
        if not able:
            raise HTTPException(
                422,
                f"{held} nguồn ở đây là code hoặc không có chữ: tick Dùng AI tách mục, "
                "hoặc nhập quy tắc bằng tay ở Kho nghiệp vụ",
            )
        waiting = able
    taken, batches = library.choose(waiting)
    row = BizImport(
        business_project_id=bp_id,
        status="queued",
        place=body.place,
        node_id=node.id if node else None,
        input={
            "source_versions": [e.version.id for e in taken],
            "batches": batches,
            "instruction": (body.note or "").strip() or None,
            "ai": body.ai,
        },
        sources=[
            {
                "name": e.source.name,
                "url": reading.shown_url(str((e.version.meta or {}).get("url") or "")) or None,
                "via": e.source.type,
            }
            for e in taken
        ],
        requested_by=principal.user_id,
        requested_at=datetime.now(UTC),
    )
    session.add(row)
    session.flush()
    for e in taken:
        e.version.import_id = row.id
    audit(
        session,
        principal.user_id,
        "docstudio.run" if body.ai else ds.PLAIN_ACTION,
        f"biz_import:{row.id}",
        business_project_id=bp_id,
        sources=len(taken),
    )
    session.commit()
    _enqueue(session, queue, row, "app.docstudio.jobs.import_job", "biz-import")
    return PushOut(import_id=row.id, taken=len(taken), left=len(waiting) - len(taken), held=held)
