"""Tài liệu dự án (docs/specs/29): who may read and edit, versions, the search index.

A document belongs to one dự án. Reading needs `docs.view` and the dự án in one's view (the
others do not exist for them, docs/specs/09); editing needs `docs.edit`: scope `project` covers
the dự án one manages, `all` every dự án one sees (admins hold it). Every save is a new version
(numbered from 1, never overwritten); the document points at its current one, whose sections are
indexed for search (accent-folded full text, the same folding as Stetho's knowledge base).
"""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import ColumnElement, case, delete, func, literal, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.security import Principal
from app.assistant.knowledge import exact_terms, fold, split, terms
from app.models import (
    BusinessProject,
    ProjectDocument,
    ProjectDocumentChunk,
    ProjectDocumentLink,
    ProjectDocumentVersion,
)
from app.permissions.catalog import BY_KEY

MAX_FILE_MB = 20
MAX_BODY_CHARS = 400_000
TITLE_MAX = 200
NOTE_MAX = 300
# Optional facts of a document (§19).
CODE_MAX = 40
CODE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
LABEL_MAX = 40
MAX_LABELS = 12
# Kinds offered before anyone has typed one; any other word is accepted.
DEFAULT_TYPES = (
    "SRS",
    "BRD",
    "Thiết kế",
    "Hướng dẫn sử dụng",
    "Quy trình",
    "Biên bản họp",
    "Báo cáo",
)
CHUNK_CHARS = 1_200
SEARCH_CANDIDATES = 60
SNIPPET_CHARS = 220
# A document not updated for this long is flagged "có thể đã cũ" on the screen.
STALE_DAYS = 180
# The categories a dự án is expected to cover (the completeness card); "other" is not one.
CORE_CATEGORIES = (
    "overview",
    "architecture",
    "setup",
    "api",
    "deploy",
    "runbook",
    "conventions",
)
CATEGORY_LABEL = {
    "overview": "Tổng quan",
    "architecture": "Kiến trúc",
    "setup": "Cài đặt & môi trường",
    "api": "API & tích hợp",
    "deploy": "Triển khai",
    "runbook": "Vận hành & sự cố",
    "conventions": "Quy ước & quy trình",
    "decision": "Quyết định kỹ thuật (ADR)",
    "other": "Khác",
}


# -- permissions -----------------------------------------------------------------------------------


def may_view(principal: Principal, bp_id: int | None) -> bool:
    return principal.can("docs.view") and principal.can_view_project(bp_id)


def may_edit(principal: Principal, bp_id: int | None) -> bool:
    """docs.edit over the whole dự án: "project" a dự án one manages, "all" every one one sees,
    or a set of that dự án (docs/specs/21 §13)."""
    return principal.covers_project("docs.edit", bp_id)


def may(principal: Principal, key: str, bp_id: int | None) -> bool:
    """docs/specs/21 §18: a right split off docs.edit (docs.create, docs.version, docs.ai) over
    dự án `bp_id`, read as docs.edit is."""
    return principal.can("docs.view") and principal.covers_project(key, bp_id)


def denied(key: str) -> HTTPException:
    perm = BY_KEY.get(key)
    what = perm.label[0].lower() + perm.label[1:] if perm else key
    return HTTPException(403, f"bạn không có quyền {what} ({key}) ở dự án này")


def may_archive(principal: Principal, bp_id: int | None) -> bool:
    """docs/specs/21 §14: archiving and bringing back, a right apart from editing."""
    return principal.can("docs.view") and principal.covers_project("docs.archive", bp_id)


def viewable_projects(session: Session, principal: Principal) -> list[BusinessProject]:
    if not principal.can("docs.view"):
        return []
    query = select(BusinessProject).order_by(BusinessProject.name)
    seen = principal.visible_projects()
    if seen is not None:
        query = query.where(BusinessProject.id.in_(seen))
    return list(session.scalars(query))


def project_for(
    session: Session,
    principal: Principal,
    bp_id: int,
    edit: bool = False,
    *,
    need: str | None = None,
) -> BusinessProject:
    """The dự án, 404 when unseen; 403 without docs.edit (`edit`) or `need` (§18) there."""
    bp = session.get(BusinessProject, bp_id)
    if bp is None or not may_view(principal, bp.id):
        raise HTTPException(404, "dự án not found")
    if edit and not may_edit(principal, bp.id):
        raise HTTPException(403, "bạn không có quyền sửa tài liệu của dự án này")
    if need is not None and not may(principal, need, bp.id):
        raise denied(need)
    return bp


# -- one document, several dự án (§17) ----------------------------------------------------------


def linked_ids(session: Session, doc_id: int) -> list[int]:
    """The dự án a document is shared with besides its home."""
    return list(
        session.scalars(
            select(ProjectDocumentLink.business_project_id)
            .where(ProjectDocumentLink.document_id == doc_id)
            .order_by(ProjectDocumentLink.created_at)
        )
    )


def projects_of(session: Session, doc: ProjectDocument) -> list[int]:
    """Its home first, then the dự án it is shared with."""
    return [doc.business_project_id, *linked_ids(session, doc.id)]


def in_project(bp_id: int) -> ColumnElement[bool]:
    """Documents of a dự án: made there, or shared with it."""
    return or_(
        ProjectDocument.business_project_id == bp_id,
        ProjectDocument.id.in_(
            select(ProjectDocumentLink.document_id).where(
                ProjectDocumentLink.business_project_id == bp_id
            )
        ),
    )


def in_projects(ids: set[int]) -> ColumnElement[bool]:
    return or_(
        ProjectDocument.business_project_id.in_(ids),
        ProjectDocument.id.in_(
            select(ProjectDocumentLink.document_id).where(
                ProjectDocumentLink.business_project_id.in_(ids)
            )
        ),
    )


def may_view_doc(session: Session, principal: Principal, doc: ProjectDocument) -> bool:
    return any(may_view(principal, bp) for bp in projects_of(session, doc))


def may_edit_doc(session: Session, principal: Principal, doc: ProjectDocument) -> bool:
    """Who may edit it in any of its dự án may edit it (it is one text everywhere)."""
    return any(may_edit(principal, bp) for bp in projects_of(session, doc))


def may_doc(session: Session, principal: Principal, key: str, doc: ProjectDocument) -> bool:
    """§18: `key` in any of the document's dự án (as `may_edit_doc` reads docs.edit)."""
    return any(may(principal, key, bp) for bp in projects_of(session, doc))


def may_archive_doc(session: Session, principal: Principal, doc: ProjectDocument) -> bool:
    return any(may_archive(principal, bp) for bp in projects_of(session, doc))


def may_delete_doc(principal: Principal, doc: ProjectDocument) -> bool:
    """Only its home deletes it; a dự án it is shared with drops the link instead. Deleting is
    more than archiving (it cannot be undone): docs.edit and docs.delete there, both."""
    bp_id = doc.business_project_id
    return may_edit(principal, bp_id) and may(principal, "docs.delete", bp_id)


def document_for(
    session: Session,
    principal: Principal,
    doc_id: int,
    edit: bool = False,
    *,
    need: str | None = None,
) -> ProjectDocument:
    doc = session.get(ProjectDocument, doc_id)
    if doc is None or not may_view_doc(session, principal, doc):
        raise HTTPException(404, "document not found")
    if edit and not may_edit_doc(session, principal, doc):
        raise HTTPException(403, "bạn không có quyền sửa tài liệu của dự án này")
    if need is not None and not may_doc(session, principal, need, doc):
        raise denied(need)
    return doc


# -- versions --------------------------------------------------------------------------------------


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clean_title(raw: str) -> str:
    title = " ".join("".join(ch for ch in raw if ch.isprintable()).split())
    if not title:
        raise HTTPException(422, "tiêu đề trống")
    return title[:TITLE_MAX]


def clean_code(raw: str | None) -> str | None:
    """A document's code as kept ("OMICX-SRS-001"), None for none. Letters, digits and . _ - /
    only: it is typed into search boxes, links and (later) tool calls."""
    code = (raw or "").strip()
    if not code:
        return None
    if len(code) > CODE_MAX or not CODE_RE.fullmatch(code):
        raise HTTPException(
            422, f"mã tài liệu: tối đa {CODE_MAX} ký tự, chỉ chữ không dấu, số và . _ - /"
        )
    return code


def clean_labels(raw: list[str] | None, what: str) -> list[str]:
    """Kinds or labels as kept: trimmed, a leading # dropped, the same word (whatever the letter
    case) once, in the order given."""
    out: list[str] = []
    seen: set[str] = set()
    for item in raw or []:
        label = " ".join("".join(ch for ch in item if ch.isprintable()).split()).lstrip("#").strip()
        if not label or label.casefold() in seen:
            continue
        if len(label) > LABEL_MAX:
            raise HTTPException(422, f"{what}: mỗi mục tối đa {LABEL_MAX} ký tự")
        seen.add(label.casefold())
        out.append(label)
    if len(out) > MAX_LABELS:
        raise HTTPException(422, f"{what}: tối đa {MAX_LABELS} mục")
    return out


def code_taken(session: Session, code: str, except_id: int | None = None) -> bool:
    query = select(ProjectDocument.id).where(func.lower(ProjectDocument.code) == code.lower())
    if except_id is not None:
        query = query.where(ProjectDocument.id != except_id)
    return session.scalar(query.limit(1)) is not None


def extra_projects(
    session: Session, principal: Principal, home: int, ids: list[int] | None
) -> list[int]:
    """The other dự án a new document is made for besides its home (§17, §19): each needs the
    right to edit documents there, like sharing it afterwards."""
    wanted = list(dict.fromkeys(i for i in ids or [] if i != home))
    for bp_id in wanted:
        project_for(session, principal, bp_id, edit=True)
    return wanted


def link_projects(
    session: Session, doc: ProjectDocument, ids: list[int], user_id: int | None
) -> None:
    for bp_id in ids:
        session.add(
            ProjectDocumentLink(document_id=doc.id, business_project_id=bp_id, linked_by=user_id)
        )


def facts(
    session: Session,
    code: str | None,
    doc_types: list[str] | None,
    tags: list[str] | None,
    except_id: int | None = None,
) -> tuple[str | None, list[str], list[str]]:
    """The optional facts of a document as kept (§19); 409 when the code is another's."""
    cleaned = clean_code(code)
    if cleaned is not None and code_taken(session, cleaned, except_id):
        raise HTTPException(409, f"mã tài liệu “{cleaned}” đã được dùng cho tài liệu khác")
    return cleaned, clean_labels(doc_types, "loại tài liệu"), clean_labels(tags, "nhãn")


def _taken(session: Session, exc: IntegrityError) -> None:
    session.rollback()
    if "uq_project_documents_code" in str(exc.orig):
        raise HTTPException(409, "mã tài liệu đã được dùng cho tài liệu khác") from None
    raise exc


def flush(session: Session) -> None:
    """Write the document now. Two documents given the same code at once both pass the check
    of `facts`; the unique index refuses the second here (409, not a server error)."""
    try:
        session.flush()
    except IntegrityError as exc:
        _taken(session, exc)


def commit(session: Session) -> None:
    try:
        session.commit()
    except IntegrityError as exc:
        _taken(session, exc)


def next_position(session: Session, bp_id: int) -> int:
    last = session.scalar(
        select(func.max(ProjectDocument.position)).where(
            ProjectDocument.business_project_id == bp_id
        )
    )
    return int(last if last is not None else -1) + 1


def title_from(file_name: str, body: str) -> str:
    """A title for an uploaded file: its first `#` heading; else its first line when that reads
    like a title (short, not a sentence, not a table or page marker: a .doc or a PDF has no
    heading styles); else its name without extension, first letter capitalised."""
    if m := re.search(r"^#\s+(.+)$", body, re.M):
        return clean_title(m.group(1).strip("# "))
    for line in body.split("\n"):
        text = line.strip().strip("*_ ")
        if not text or re.match(r"^-{3}\s*Trang \d+\s*-{3}$", text):
            continue
        if len(text) <= 100 and not text.endswith((".", ":", ",", ";")) and text[0] not in "|-`>":
            return clean_title(text)
        break
    stem = " ".join(file_name.rsplit(".", 1)[0].replace("_", " ").replace("-", " ").split())
    return clean_title(stem[:1].upper() + stem[1:] if stem else file_name)


@dataclass
class FileFacts:
    name: str
    kind: str
    size: int
    data: bytes


def add_version(
    session: Session,
    doc: ProjectDocument,
    body: str,
    *,
    source: str,
    user_id: int | None,
    note: str | None = None,
    file: FileFacts | None = None,
    meta: dict[str, Any] | None = None,
) -> ProjectDocumentVersion:
    """A new current version of `doc` and its search index. The caller commits."""
    text = body.replace("\r\n", "\n").strip()
    if not text:
        raise HTTPException(422, "tài liệu trống")
    if len(text) > MAX_BODY_CHARS:
        raise HTTPException(422, f"tài liệu dài hơn {MAX_BODY_CHARS:,} ký tự: chia nhỏ")
    number = doc.version_count + 1
    version = ProjectDocumentVersion(
        document_id=doc.id,
        number=number,
        body=text,
        chars=len(text),
        content_hash=content_hash(text),
        source=source,
        note=(note or "").strip()[:NOTE_MAX] or None,
        file_name=file.name if file else None,
        file_kind=file.kind if file else None,
        file_size=file.size if file else None,
        original=file.data if file else None,
        meta=meta,
        created_by=user_id,
        created_at=datetime.now(UTC),
    )
    session.add(version)
    session.flush()
    doc.current_version_id = version.id
    doc.version_count = number
    doc.updated_by = user_id
    doc.updated_at = datetime.now(UTC)
    index(session, doc, text)
    return version


def new_document(
    session: Session,
    principal: Principal,
    bp: BusinessProject,
    *,
    title: str,
    body: str,
    source: str,
    category: str = "other",
    summary: str | None = None,
    note: str | None = None,
    meta: dict[str, Any] | None = None,
    project_ids: list[int] | None = None,
    code: str | None = None,
    doc_types: list[str] | None = None,
    tags: list[str] | None = None,
) -> tuple[ProjectDocument, list[int]]:
    """A document written as text (the editor, an applied AI draft, an MCP tool), with its
    first version: for `bp` (its home, where the caller edits) and the other dự án of
    `project_ids`, with its optional facts. Returns it and those other dự án. The caller
    audits and commits (`commit`)."""
    others = extra_projects(session, principal, bp.id, project_ids)
    kept_code, kinds, labels = facts(session, code, doc_types, tags)
    doc = ProjectDocument(
        business_project_id=bp.id,
        title=clean_title(title),
        category=category,
        summary=(summary or "").strip() or None,
        code=kept_code,
        doc_types=kinds,
        tags=labels,
        position=next_position(session, bp.id),
        created_by=principal.user_id,
        updated_by=principal.user_id,
    )
    session.add(doc)
    flush(session)
    link_projects(session, doc, others, principal.user_id)
    add_version(session, doc, body, source=source, user_id=principal.user_id, note=note, meta=meta)
    return doc, others


def index(session: Session, doc: ProjectDocument, body: str) -> int:
    """Replace the sections of `doc` (its title, code, kinds and labels searchable with each)."""
    session.execute(delete(ProjectDocumentChunk).where(ProjectDocumentChunk.document_id == doc.id))
    pieces = split(body, CHUNK_CHARS)
    facts = " ".join([doc.code or "", *(doc.doc_types or []), *(doc.tags or [])])
    for i, piece in enumerate(pieces):
        searchable = fold(
            " ".join(x for x in (doc.title, facts, piece.heading or "", piece.body) if x)
        )
        session.add(
            ProjectDocumentChunk(
                document_id=doc.id,
                position=i,
                heading=piece.heading,
                body=piece.body,
                search=func.to_tsvector("simple", searchable),
            )
        )
    session.flush()
    return len(pieces)


def reindex_title(session: Session, doc: ProjectDocument) -> None:
    """After a rename or a change of code, kinds or labels: they are part of every section's
    vector."""
    version = (
        session.get(ProjectDocumentVersion, doc.current_version_id)
        if doc.current_version_id
        else None
    )
    if version is not None:
        index(session, doc, version.body)


# -- search ----------------------------------------------------------------------------------------


@dataclass
class Hit:
    document_id: int
    title: str
    category: str
    business_project_id: int
    business_project: str
    heading: str | None
    snippet: str
    score: float


def snippet(body: str, words: list[str]) -> str:
    """About SNIPPET_CHARS of the section around the first word found, on one line."""
    # Markdown syntax is noise in a one-line extract: callout markers, quote/heading/list marks,
    # code ticks, emphasis, table rules.
    plain = re.sub(r"> ?\[!(?:NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]", " ", body, flags=re.I)
    plain = re.sub(r"(?m)^\s*(?:#{1,6}\s+|>\s?|[-*+]\s+(?:\[[ xX]\]\s+)?)", "", plain)
    plain = re.sub(r"(?m)^\s*\|?[\s:|-]{3,}\|?\s*$", " ", plain)
    plain = plain.replace("`", "").replace("**", "").replace("|", " · ")
    flat = " ".join(plain.split())
    folded = fold(flat)
    at = min((i for w in words if (i := folded.find(w)) >= 0), default=0)
    start = max(0, at - SNIPPET_CHARS // 3)
    if start:
        space = flat.find(" ", start)
        start = space + 1 if 0 <= space < at else start
    text = flat[start : start + SNIPPET_CHARS]
    return ("…" if start else "") + text + ("…" if start + SNIPPET_CHARS < len(flat) else "")


def search(
    session: Session,
    principal: Principal,
    q: str,
    *,
    bp_id: int | None = None,
    limit: int = 20,
    where: Sequence[ColumnElement[bool]] = (),
) -> list[Hit]:
    """Sections that best match `q` in the documents one may read (archived ones left out),
    most of the query's words first, then rank; one hit per document (its best section)."""
    words = terms(q)
    if not words:
        return []
    exact = [w for w in exact_terms(q) if fold(w) in words]
    query = func.to_tsquery("simple", literal(" | ".join(words)))
    covered = sum(
        (
            case(
                (ProjectDocumentChunk.search.op("@@")(func.to_tsquery("simple", literal(w))), 1),
                else_=0,
            )
            for w in words
        ),
        start=literal(0),
    )
    rank = func.ts_rank_cd(ProjectDocumentChunk.search, query, 32)
    stmt = (
        select(
            ProjectDocumentChunk.document_id,
            ProjectDocumentChunk.heading,
            ProjectDocumentChunk.body,
            ProjectDocument.title,
            ProjectDocument.category,
            ProjectDocument.business_project_id,
            BusinessProject.name,
            covered.label("covered"),
            rank.label("rank"),
        )
        .join(ProjectDocument, ProjectDocument.id == ProjectDocumentChunk.document_id)
        .join(BusinessProject, BusinessProject.id == ProjectDocument.business_project_id)
        .where(ProjectDocument.archived_at.is_(None), ProjectDocumentChunk.search.op("@@")(query))
        .order_by(covered.desc(), rank.desc(), ProjectDocumentChunk.id)
        .limit(SEARCH_CANDIDATES)
    )
    if bp_id is not None:
        stmt = stmt.where(in_project(bp_id))
    # Narrowed by facts of the document (its group, kinds, labels): the MCP tools' filters.
    for clause in where:
        stmt = stmt.where(clause)
    seen = principal.visible_projects()
    if seen is not None:
        stmt = stmt.where(in_projects(seen))
    best: dict[int, Hit] = {}
    for r in session.execute(stmt):
        # Accented words of the query found as written count a little more ("thưởng" ≠ "thường").
        bonus = 0.5 * sum(1 for w in exact if w in (r.body or "").casefold())
        # Words of the query in the title (or the section heading) say more than in the body.
        named = re.findall(r"[a-z0-9]+", fold(f"{r.title} {r.heading or ''}"))
        bonus += sum(1.0 for w in words if w in named)
        score = int(r.covered) + float(r.rank) + bonus
        if r.document_id in best and best[r.document_id].score >= score:
            continue
        best[r.document_id] = Hit(
            document_id=r.document_id,
            title=r.title,
            category=r.category,
            business_project_id=r.business_project_id,
            business_project=r.name,
            heading=r.heading,
            snippet=snippet(r.body, words),
            score=score,
        )
    hits = sorted(best.values(), key=lambda h: -h.score)[:limit]
    # Open a shared document in a dự án the reader sees: the one searched in, else its home
    # when visible, else the first visible one it is shared with.
    for h in hits:
        if bp_id is not None:
            target = bp_id
        elif may_view(principal, h.business_project_id):
            continue
        else:
            target = next(
                (b for b in linked_ids(session, h.document_id) if may_view(principal, b)),
                h.business_project_id,
            )
        if target != h.business_project_id:
            bp = session.get(BusinessProject, target)
            h.business_project_id, h.business_project = target, bp.name if bp else ""
    return hits
