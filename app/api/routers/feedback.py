"""Phản ánh & Đề xuất (docs/specs/32, user 2026-11-18).

`feedback.submit`: send a report, see and edit one's own (while it is still `new`).
`feedback.manage`: see every report on the tree, triage it (area, feature, priority, status,
note), re-run the analysis, delete, and export a batch as one Markdown file for a coding agent.
Every report shows its author. Its author may attach documents and pictures (§11); whoever sees
the report downloads them.
"""

import io
import re
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from rq import Queue
from sqlalchemy import case, delete, func, or_, select
from sqlalchemy.orm import Session, undefer
from starlette.concurrency import run_in_threadpool

from app.api.audit import audit
from app.api.deps import get_queue, get_session
from app.api.security import CurrentPrincipal, Principal, require
from app.avatars import avatar_url
from app.feedback import analysis
from app.feedback import files as fb_files
from app.feedback import links as fb_links
from app.feedback.areas import (
    AREAS,
    KIND_LABEL,
    NO_FEATURE,
    PRIORITY_LABEL,
    STATUS_LABEL,
    area_for_page,
    slug,
)
from app.feedback.export import (
    Author,
    area_of,
    build_export,
    item_markdown,
    kind_of,
    path_of,
    title_of,
)
from app.models import (
    AuditLog,
    FeedbackAttachment,
    FeedbackExport,
    FeedbackItem,
    FeedbackRelation,
    Team,
    TeamMember,
    User,
)
from app.notifications.inbox import notify
from app.workers.queues import review_queue

router = APIRouter(tags=["feedback"])
SessionDep = Annotated[Session, Depends(get_session)]
QueueDep = Annotated[Queue, Depends(get_queue)]
Submitter = Annotated[Principal, require("feedback.submit")]
Manager = Annotated[Principal, require("feedback.manage")]

Kind = Literal["bug", "feature", "improvement", "question"]
AreaKey = Literal[
    "overview",
    "review",
    "tasks",
    "testcases",
    "docs",
    "dpi",
    "reports",
    "insights",
    "stetho",
    "admin",
    "integrations",
    "general",
]
Status = Literal["new", "accepted", "planned", "done", "rejected"]
Priority = Literal["p1", "p2", "p3"]
LIST_MAX = 2_000
EXPORT_MAX = 200
STATUS_MAX = 500
TRIAGE_NOTE_MAX = 4_000
ANSWERS_MAX = 40


# -- shapes ----------------------------------------------------------------------------------------


class Person(BaseModel):
    id: int
    name: str
    avatar_url: str | None = None
    teams: list[str] = []


class Option(BaseModel):
    key: str
    label: str


class MetaOut(BaseModel):
    areas: list[Option]
    kinds: list[Option]
    statuses: list[Option]
    priorities: list[Option]
    suggested_area: str
    can_manage: bool
    per_day: int
    title_max: int
    body_max: int
    links_max: int
    files_max: int  # per report
    file_max_mb: int
    file_types: list[str]  # extensions taken, e.g. ".pdf"


class FileOut(BaseModel):
    id: int
    name: str
    size: int
    content_type: str
    image: bool  # shown in the page with ?inline=1
    url: str
    can_delete: bool = False


class AnswerOut(BaseModel):
    question: str
    answer: str
    by: str | None
    at: str


class RelationOut(BaseModel):
    """Seen from the report shown: `kind` with `reverse` False reads "this one is … of other"."""

    id: int
    kind: str
    reverse: bool
    other: int
    title: str
    status: str


class ItemRow(BaseModel):
    id: int
    title: str  # the analysed title, else the author's
    kind: str
    area: str
    feature: str
    priority: str | None
    status: str
    analysis_status: str
    summary: str | None
    duplicates: list[int]
    author: Person | None
    created_at: str
    exported: int  # how many export batches it went into
    path: str
    analysing: bool  # queued or running and not given up as stale
    files: int = 0  # attached documents and pictures


class ItemOut(ItemRow):
    raw_title: str
    ai_title: str | None = None  # the analysed title, or the one a manager gave
    body: str
    page_url: str | None
    author_kind: str
    author_area: str
    analysis_md: str | None
    result: dict[str, Any] | None
    triage_note: str | None
    error: str | None
    can_edit: bool  # the author, while new
    can_delete: bool = False  # the author, while new; feedback.delete, always
    can_manage: bool
    can_attach: bool = False  # the author, while new and under the cap
    can_answer: bool = False
    can_reopen: bool = False  # a finished one: its author, or a manager
    links: list[str] = []
    answers: list[AnswerOut] = []
    done_version: str | None = None
    accepted_by: str | None = None
    relations: list[RelationOut] = []  # managers only
    attachments: list[FileOut] = []
    triaged_by: Person | None
    triaged_at: str | None
    exported_at: str | None


class TreeFeature(BaseModel):
    name: str
    count: int
    open: int


class TreeArea(BaseModel):
    key: str
    label: str
    count: int
    open: int
    features: list[TreeFeature]


class BoardOut(BaseModel):
    items: list[ItemRow]
    tree: list[TreeArea]
    truncated: bool


class SubmitIn(BaseModel):
    kind: Kind
    area: AreaKey | None = None
    # Optional (user 2026-12-26): a report without one shows as "Không có tiêu đề".
    title: str = Field(default="", max_length=analysis.TITLE_MAX)
    body: str = Field(min_length=10, max_length=analysis.BODY_MAX)
    page_url: str | None = Field(default=None, max_length=500)
    links: list[str] = Field(default_factory=list, max_length=50)
    # Files follow this call: the analysis waits for POST /feedback/{id}/analyze after them.
    files_follow: bool = False


class EditIn(BaseModel):
    # The author's fields (while new): a change re-runs the analysis.
    kind: Kind | None = None
    area: AreaKey | None = None
    title: str | None = Field(default=None, max_length=analysis.TITLE_MAX)
    body: str | None = Field(default=None, min_length=10, max_length=analysis.BODY_MAX)
    links: list[str] | None = Field(default=None, max_length=50)
    # The manager's (triage).
    ai_kind: Kind | None = None
    ai_area: AreaKey | None = None
    feature: str | None = Field(default=None, max_length=60)
    priority: Priority | None = None
    status: Status | None = None
    triage_note: str | None = Field(default=None, max_length=TRIAGE_NOTE_MAX)
    # Empty or null clears it: the author's title (or "Không có tiêu đề") shows again.
    ai_title: str | None = Field(default=None, max_length=analysis.TITLE_MAX)
    # Said when a report is finished (§12); neither has to be.
    done_version: str | None = Field(default=None, max_length=200)
    accepted_by: str | None = Field(default=None, max_length=200)


class AnswerIn(BaseModel):
    question: str = Field(min_length=1, max_length=600)
    answer: str = Field(min_length=1, max_length=2_000)


class ReopenIn(BaseModel):
    reason: str = Field(min_length=10, max_length=1_000)


class RelationIn(BaseModel):
    other_id: int
    kind: Literal["related", "duplicate", "from"]


class ExportIn(BaseModel):
    item_ids: list[int] = Field(min_length=1, max_length=EXPORT_MAX)
    title: str = Field(min_length=1, max_length=200)
    note: str | None = Field(default=None, max_length=4_000)
    mark_planned: bool = True


class StatusIn(BaseModel):
    """Move several reports to one status (spec 32 §7.3): e.g. the batch handed to the coding
    agent is done. The note, when given, is added under each report's existing triage note."""

    item_ids: list[int] = Field(min_length=1, max_length=STATUS_MAX)
    status: Status
    note: str | None = Field(default=None, max_length=1_000)
    done_version: str | None = Field(default=None, max_length=200)
    accepted_by: str | None = Field(default=None, max_length=200)


class StatusOut(BaseModel):
    changed: list[int]  # moved to the status
    unchanged: list[int]  # already in it (a note, if any, was still added)


class ExportRow(BaseModel):
    id: int
    title: str
    note: str | None
    items: int
    item_ids: list[int]
    created_by: Person | None
    created_at: str
    files: int = 0  # attachments that go along: the download is a .zip then


# -- helpers ---------------------------------------------------------------------------------------


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


def _people(session: Session, ids: set[int]) -> dict[int, Person]:
    ids.discard(0)
    if not ids:
        return {}
    users = session.scalars(select(User).where(User.id.in_(ids))).all()
    today = datetime.now(UTC).date()
    teams: dict[int, list[str]] = {}
    for user_id, name in session.execute(
        select(TeamMember.user_id, Team.name)
        .join(Team, Team.id == TeamMember.team_id)
        .where(
            TeamMember.user_id.in_(ids),
            (TeamMember.left_at.is_(None)) | (TeamMember.left_at > today),
        )
        .order_by(Team.name)
    ):
        if name not in teams.setdefault(int(user_id), []):
            teams[int(user_id)].append(str(name))
    return {
        u.id: Person(
            id=u.id,
            name=u.full_name or u.primary_email or f"#{u.id}",
            avatar_url=avatar_url(u.id, u.avatar_file, u.updated_at),
            teams=teams.get(u.id, []),
        )
        for u in users
    }


def _row(
    item: FeedbackItem, people: dict[int, Person], manage: bool = True, files: int = 0
) -> ItemRow:
    return ItemRow(
        id=item.id,
        title=title_of(item),
        kind=kind_of(item),
        area=area_of(item),
        feature=item.feature or NO_FEATURE,
        priority=item.priority,
        status=item.status,
        analysis_status=item.analysis_status,
        summary=item.summary,
        duplicates=list((item.ai_result or {}).get("duplicates") or []) if manage else [],
        author=people.get(item.author_id or 0),
        created_at=item.created_at.isoformat(),
        exported=item.export_count,
        path=path_of(item),
        analysing=analysis.running(item),
        files=files,
    )


def _file_counts(session: Session, ids: list[int]) -> dict[int, int]:
    if not ids:
        return {}
    rows = session.execute(
        select(FeedbackAttachment.item_id, func.count())
        .where(FeedbackAttachment.item_id.in_(ids))
        .group_by(FeedbackAttachment.item_id)
    )
    return {int(item_id): int(n) for item_id, n in rows}


def _attachments(session: Session, item_id: int) -> list[FeedbackAttachment]:
    return list(
        session.scalars(
            select(FeedbackAttachment)
            .where(FeedbackAttachment.item_id == item_id)
            .order_by(FeedbackAttachment.id)
        )
    )


def _may_drop_file(principal: Principal, item: FeedbackItem) -> bool:
    """As the report itself: its author while new, or feedback.delete."""
    return _may_delete(principal, item)


def _file(row: FeedbackAttachment, can_delete: bool = False) -> FileOut:
    return FileOut(
        id=row.id,
        name=row.name,
        size=row.size,
        content_type=row.content_type,
        image=row.content_type in fb_files.INLINE_IMAGES,
        url=f"/api/v1/feedback/attachments/{row.id}",
        can_delete=can_delete,
    )


def _relations(session: Session, item_id: int) -> list[RelationOut]:
    rows = session.execute(
        select(FeedbackRelation, FeedbackItem)
        .join(
            FeedbackItem,
            FeedbackItem.id
            == case(
                (FeedbackRelation.item_id == item_id, FeedbackRelation.other_id),
                else_=FeedbackRelation.item_id,
            ),
        )
        .where(or_(FeedbackRelation.item_id == item_id, FeedbackRelation.other_id == item_id))
        .order_by(FeedbackRelation.id)
    )
    return [
        RelationOut(
            id=r.id,
            kind=r.kind,
            reverse=r.item_id != item_id,
            other=other.id,
            title=title_of(other),
            status=other.status,
        )
        for r, other in rows
    ]


RELATION_TEXT = {
    ("related", False): "liên quan #{}",
    ("related", True): "liên quan #{}",
    ("duplicate", False): "trùng với #{}",
    ("duplicate", True): "được #{} báo trùng",
    ("from", False): "phát sinh từ #{}",
    ("from", True): "sinh ra #{}",
}


def _relation_lines(session: Session, item_id: int) -> list[str]:
    return [
        RELATION_TEXT[(r.kind, r.reverse)].format(r.other) for r in _relations(session, item_id)
    ]


def _links(raw: list[str]) -> list[str]:
    try:
        return fb_links.check_all(raw)
    except fb_links.BadLink as bad:
        raise HTTPException(422, str(bad)) from None


DONE_VERSION = "1.0"  # the release of a report finished without one being named (§12)


def _finish(item: FeedbackItem, version: str | None, accepted: str | None) -> dict[str, str]:
    """§12: a report is finished with the release that has it and who accepted it; neither has
    to be given: the release is then `DONE_VERSION` and nobody is named. One already finished
    may have them corrected. Returns what changed, for the audit."""
    version, accepted = (" ".join((v or "").split()) for v in (version, accepted))
    if item.status != "done" and not version:
        version = DONE_VERSION
    was = (item.done_version, item.accepted_by)
    item.done_version = version or item.done_version
    item.accepted_by = accepted or item.accepted_by
    if was == (item.done_version, item.accepted_by):
        return {}
    said = {"release": f"{item.done_version or '-'} / {item.accepted_by or '-'}"}
    if any(was):
        return {**said, "release_before": f"{was[0] or '-'} / {was[1] or '-'}"}
    return said


def _unfinish(item: FeedbackItem) -> None:
    item.done_version = item.accepted_by = None


def _public(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """The analysis as its author sees it: without the ids of other people's reports."""
    if result is None:
        return None
    return {k: v for k, v in result.items() if k != "duplicates"}


def _detail(session: Session, item: FeedbackItem, principal: Principal) -> ItemOut:
    people = _people(session, {item.author_id or 0, item.triaged_by or 0})
    manage = principal.can("feedback.manage")
    mine = item.author_id == principal.user_id
    attached = _attachments(session, item.id)
    drop = _may_drop_file(principal, item)
    return ItemOut(
        **_row(item, people, manage, len(attached)).model_dump(),
        raw_title=item.title,
        ai_title=item.ai_title,
        body=item.body,
        page_url=item.page_url,
        author_kind=item.kind,
        author_area=item.area,
        analysis_md=item.analysis_md,
        result=item.ai_result if manage else _public(item.ai_result),
        triage_note=item.triage_note,
        error=item.error,
        can_edit=mine and item.status == "new",
        can_delete=_may_delete(principal, item),
        can_manage=manage,
        can_answer=(mine and item.status not in ("done", "rejected")) or manage,
        can_reopen=item.status == "done" and (mine or manage),
        links=list(item.links or []),
        answers=[AnswerOut(**a) for a in item.answers or []],
        done_version=item.done_version,
        accepted_by=item.accepted_by,
        relations=_relations(session, item.id) if manage else [],
        can_attach=mine and item.status == "new" and len(attached) < fb_files.MAX_FILES,
        attachments=[_file(a, drop) for a in attached],
        triaged_by=people.get(item.triaged_by or 0),
        triaged_at=_iso(item.triaged_at),
        exported_at=_iso(item.exported_at),
    )


def _may_delete(principal: Principal, item: FeedbackItem) -> bool:
    """One's own while new; any one reads with feedback.delete (docs/specs/21 §18.3.8)."""
    mine = item.author_id is not None and item.author_id == principal.user_id
    return (mine and item.status == "new") or principal.can("feedback.delete")


def _get(session: Session, item_id: int, principal: Principal) -> FeedbackItem:
    """The report, when it is one's own or one manages feedback (else 404: not even its
    existence is told)."""
    item = session.get(FeedbackItem, item_id, options=[undefer(FeedbackItem.body)])
    if item is None:
        raise HTTPException(404, "không có phản ánh này")
    manage = principal.can("feedback.manage")
    if not manage and not principal.can("feedback.submit"):
        raise HTTPException(403, "thiếu quyền gửi phản ánh")
    if item.author_id != principal.user_id and not manage:
        raise HTTPException(404, "không có phản ánh này")
    return item


def _enqueue(session: Session, queue: Queue, item: FeedbackItem) -> None:
    try:
        review_queue(queue, asked=True).enqueue(
            "app.feedback.analysis.analyze_job",
            item.id,
            item.requested_at.isoformat(),
            job_id=f"feedback-{item.id}-{int(item.requested_at.timestamp() * 1000)}",
            job_timeout=analysis.JOB_TIMEOUT_S,
        )
    except Exception:
        item.analysis_status = "failed"
        item.error = "Không xếp hàng phân tích được; bấm Phân tích lại."
        item.finished_at = datetime.now(UTC)
        session.commit()


def _guard_analysis(session: Session, item: FeedbackItem, principal: Principal) -> None:
    """A run already going is not asked again; an author's re-runs count toward a daily cap
    (the LLM budget is shared with code review: docs/specs/32 §5)."""
    if analysis.running(item):
        raise HTTPException(409, "đang phân tích; đợi xong rồi thử lại")
    if principal.can("feedback.manage"):
        return
    since = datetime.now(UTC) - timedelta(days=1)
    runs = session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.actor_user_id == principal.user_id,
            AuditLog.action.in_(("feedback.submit", "feedback.reanalyze")),
            AuditLog.at >= since,
        )
    )
    if (runs or 0) >= analysis.RUNS_PER_DAY:
        raise HTTPException(
            429, f"tối đa {analysis.RUNS_PER_DAY} lần AI phân tích mỗi ngày; mai thử tiếp nhé"
        )


def _ask_analysis(session: Session, queue: Queue, item: FeedbackItem, principal: Principal) -> None:
    audit(session, principal.user_id, "feedback.reanalyze", f"feedback:{item.id}")
    item.analysis_status = "queued"
    item.requested_at = datetime.now(UTC)
    item.started_at = item.finished_at = None
    item.error = None
    session.commit()
    _enqueue(session, queue, item)


STATUS_TONE = {"done": "good", "rejected": "bad", "planned": "info", "accepted": "info"}


def _tell_authors(
    session: Session,
    moved: list[FeedbackItem],
    status: str,
    actor_id: int,
    note: str | None = None,
) -> None:
    """The bell of each author whose reports changed status (spec 32 §7.3, user 2026-11-19):
    one notification per author per change, naming the report (or how many, when a bulk move
    took several of theirs). The manager does not notify themselves (`notify` skips the actor)."""
    label = STATUS_LABEL.get(status, status)
    mine: dict[int, list[FeedbackItem]] = {}
    for item in moved:
        if item.author_id is not None:
            mine.setdefault(item.author_id, []).append(item)
    for author_id, items in mine.items():
        items.sort(key=lambda i: i.id)
        if len(items) == 1:
            title = f"Phản ánh #{items[0].id} chuyển sang “{label}”"
            lines = [title_of(items[0])]
        else:
            title = f"{len(items)} phản ánh của bạn chuyển sang “{label}”"
            lines = [f"#{i.id} {title_of(i)}" for i in items[:5]]
            if len(items) > 5:
                lines.append(f"… và {len(items) - 5} phản ánh khác")
        if note:
            lines.append(f"Ghi chú: {note}")
        notify(
            session,
            [author_id],
            kind="feedback.status",
            title=title,
            body="\n".join(lines),
            link=f"/feedback?item={items[0].id}",
            tone=STATUS_TONE.get(status, "info"),
            actor_id=actor_id,
            ref=f"feedback:{items[0].id}",
        )


def _filename(text: str) -> str:

    return slug(text, 60)


def _md_response(body: str, name: str) -> Response:
    return Response(
        body.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}.md"; '
            f"filename*=UTF-8''{quote(name)}.md"
        },
    )


# -- endpoints -------------------------------------------------------------------------------------


@router.get("/feedback/meta", response_model=MetaOut)
def feedback_meta(
    principal: CurrentPrincipal, page: Annotated[str | None, Query(max_length=500)] = None
) -> MetaOut:
    if not (principal.can("feedback.submit") or principal.can("feedback.manage")):
        raise HTTPException(403, "thiếu quyền gửi phản ánh")
    return MetaOut(
        areas=[Option(key=a.key, label=a.label) for a in AREAS],
        kinds=[Option(key=k, label=v) for k, v in KIND_LABEL.items()],
        statuses=[Option(key=k, label=v) for k, v in STATUS_LABEL.items()],
        priorities=[Option(key=k, label=v) for k, v in PRIORITY_LABEL.items()],
        suggested_area=area_for_page(page),
        can_manage=principal.can("feedback.manage"),
        per_day=analysis.PER_DAY,
        title_max=analysis.TITLE_MAX,
        body_max=analysis.BODY_MAX,
        links_max=fb_links.MAX_LINKS,
        files_max=fb_files.MAX_FILES,
        file_max_mb=fb_files.MAX_FILE_BYTES // 1024 // 1024,
        file_types=list(fb_files.TYPES),
    )


@router.post("/feedback", response_model=ItemOut, status_code=201)
def submit_feedback(
    body: SubmitIn, principal: Submitter, session: SessionDep, queue: QueueDep
) -> ItemOut:
    since = datetime.now(UTC) - timedelta(days=1)
    sent = session.scalar(
        select(func.count())
        .select_from(FeedbackItem)
        .where(FeedbackItem.author_id == principal.user_id, FeedbackItem.created_at >= since)
    )
    if (sent or 0) >= analysis.PER_DAY:
        raise HTTPException(429, f"tối đa {analysis.PER_DAY} phản ánh mỗi ngày; mai gửi tiếp nhé")
    page = (body.page_url or "").strip() or None
    item = FeedbackItem(
        author_id=principal.user_id,
        kind=body.kind,
        area=body.area or area_for_page(page),
        title=" ".join(body.title.split()),
        body=body.body.strip(),
        page_url=page,
        links=_links(body.links),
        requested_at=datetime.now(UTC),
    )
    if body.files_follow:
        # Not queued: the form asks for the analysis once the files are here. Should it never
        # come, the report says so and can be analysed from its own page.
        item.analysis_status = "failed"
        item.error = "Chưa phân tích: đang chờ file đính kèm. Bấm Phân tích lại nếu đã gửi xong."
    session.add(item)
    session.flush()
    audit(session, principal.user_id, "feedback.submit", f"feedback:{item.id}", kind=item.kind)
    session.commit()
    if not body.files_follow:
        _enqueue(session, queue, item)
    session.refresh(item)
    return _detail(session, item, principal)


@router.get("/feedback/mine", response_model=list[ItemRow])
def my_feedback(principal: Submitter, session: SessionDep) -> list[ItemRow]:
    items = session.scalars(
        select(FeedbackItem)
        .where(FeedbackItem.author_id == principal.user_id)
        .order_by(FeedbackItem.id.desc())
        .limit(500)
    ).all()
    people = _people(session, {principal.user_id})
    manage = principal.can("feedback.manage")
    counts = _file_counts(session, [i.id for i in items])
    return [_row(i, people, manage, counts.get(i.id, 0)) for i in items]


@router.get("/feedback", response_model=BoardOut)
def feedback_board(principal: Manager, session: SessionDep) -> BoardOut:
    items = session.scalars(
        select(FeedbackItem).order_by(FeedbackItem.id.desc()).limit(LIST_MAX + 1)
    ).all()
    truncated = len(items) > LIST_MAX
    items = items[:LIST_MAX]
    people = _people(session, {i.author_id or 0 for i in items})
    counts = _file_counts(session, [i.id for i in items])
    rows = [_row(i, people, files=counts.get(i.id, 0)) for i in items]
    tree: list[TreeArea] = []
    for area in AREAS:
        mine = [r for r in rows if r.area == area.key]
        if not mine:
            continue
        features: dict[str, list[ItemRow]] = {}
        for r in mine:
            features.setdefault(r.feature, []).append(r)
        tree.append(
            TreeArea(
                key=area.key,
                label=area.label,
                count=len(mine),
                open=sum(r.status not in ("done", "rejected") for r in mine),
                features=[
                    TreeFeature(
                        name=name,
                        count=len(rs),
                        open=sum(r.status not in ("done", "rejected") for r in rs),
                    )
                    for name, rs in sorted(features.items(), key=lambda kv: (-len(kv[1]), kv[0]))
                ],
            )
        )
    return BoardOut(items=rows, tree=tree, truncated=truncated)


@router.get("/feedback/exports", response_model=list[ExportRow])
def list_exports(principal: Manager, session: SessionDep) -> list[ExportRow]:
    rows = session.scalars(
        select(FeedbackExport).order_by(FeedbackExport.id.desc()).limit(100)
    ).all()
    people = _people(session, {r.created_by or 0 for r in rows})
    counts = _file_counts(session, list({i for r in rows for i in r.item_ids}))
    return [
        ExportRow(
            files=sum(counts.get(i, 0) for i in r.item_ids),
            id=r.id,
            title=r.title,
            note=r.note,
            items=len(r.item_ids),
            item_ids=list(r.item_ids),
            created_by=people.get(r.created_by or 0),
            created_at=r.created_at.isoformat(),
        )
        for r in rows
    ]


@router.post("/feedback/exports", response_model=ExportRow, status_code=201)
def create_export(body: ExportIn, principal: Manager, session: SessionDep) -> ExportRow:
    ids = list(dict.fromkeys(body.item_ids))
    items = session.scalars(
        select(FeedbackItem)
        .where(FeedbackItem.id.in_(ids))
        .order_by(FeedbackItem.id)
        .with_for_update()  # a report finished at this moment is not put back to planned
        .options(undefer(FeedbackItem.body), undefer(FeedbackItem.analysis_md))
    ).all()
    if len(items) != len(ids):
        raise HTTPException(404, "có phản ánh không còn; tải lại danh sách")
    people = _people(session, {i.author_id or 0 for i in items} | {principal.user_id})
    authors = {pid: Author(p.name, tuple(p.teams)) for pid, p in people.items()}
    me = people.get(principal.user_id)
    now = datetime.now(UTC)
    title = " ".join(body.title.split())
    attached: dict[int, list[str]] = {}
    for item_id, file_name in session.execute(
        select(FeedbackAttachment.item_id, FeedbackAttachment.name)
        .where(FeedbackAttachment.item_id.in_(ids))
        .order_by(FeedbackAttachment.id)
    ):
        attached.setdefault(int(item_id), []).append(str(file_name))
    text = build_export(
        list(items),
        authors,
        files=attached,
        relations={i: _relation_lines(session, i) for i in ids},
        title=title,
        note=body.note,
        by=me.name if me else f"#{principal.user_id}",
        at=now,
    )
    row = FeedbackExport(
        title=title,
        note=(body.note or "").strip() or None,
        item_ids=ids,
        body=text,
        created_by=principal.user_id,
    )
    session.add(row)
    planned: list[FeedbackItem] = []
    for item in items:
        item.exported_at = now
        item.export_count = FeedbackItem.export_count + 1
        if body.mark_planned and item.status in ("new", "accepted"):
            item.status = "planned"
            item.triaged_by, item.triaged_at = principal.user_id, now
            planned.append(item)
    session.flush()
    _tell_authors(session, planned, "planned", principal.user_id)
    audit(session, principal.user_id, "feedback.export", f"feedback_export:{row.id}", items=ids)
    session.commit()
    return ExportRow(
        id=row.id,
        title=row.title,
        note=row.note,
        items=len(ids),
        item_ids=ids,
        files=sum(len(names) for names in attached.values()),
        created_by=me,
        created_at=row.created_at.isoformat(),
    )


@router.post("/feedback/status", response_model=StatusOut)
def set_status(body: StatusIn, principal: Manager, session: SessionDep) -> StatusOut:
    """One or many reports to one status at once (all or nothing: an unknown id refuses the
    whole call, so a stale list never half-applies)."""
    ids = list(dict.fromkeys(body.item_ids))
    # Rows locked in id order: an author's edit (which checks `new`) or another triage of the
    # same report waits instead of racing this move or losing the appended note.
    items = session.scalars(
        select(FeedbackItem)
        .where(FeedbackItem.id.in_(ids))
        .order_by(FeedbackItem.id)
        .with_for_update()
    ).all()
    if len(items) != len(ids):
        raise HTTPException(404, "có phản ánh không còn; tải lại danh sách")
    note = (body.note or "").strip()
    if note:
        full = [i.id for i in items if len(i.triage_note or "") + len(note) + 1 > TRIAGE_NOTE_MAX]
        if full:
            listed = ", ".join(f"#{i}" for i in full[:10])
            raise HTTPException(422, f"ghi chú của {listed} sẽ quá {TRIAGE_NOTE_MAX} ký tự")
    now = datetime.now(UTC)
    changed: list[int] = []
    unchanged: list[int] = []
    for item in items:
        # A finished report may have its release or acceptor corrected; the same ones say nothing.
        given = ((body.done_version, item.done_version), (body.accepted_by, item.accepted_by))
        corrected = body.status == "done" and any(
            new and " ".join(new.split()) not in ("", old) for new, old in given
        )
        if item.status == body.status and not note and not corrected:
            unchanged.append(item.id)
            continue
        before = item.status
        release: dict[str, str] = {}
        if body.status == "done":
            release = _finish(item, body.done_version, body.accepted_by)
        elif before == "done":
            _unfinish(item)
        (changed if before != body.status else unchanged).append(item.id)
        item.status = body.status
        if note:
            item.triage_note = f"{item.triage_note}\n{note}" if item.triage_note else note
        item.triaged_by, item.triaged_at = principal.user_id, now
        # One row per report, on the target its other triage rows use: its history shows it.
        audit(
            session,
            principal.user_id,
            "feedback.status",
            f"feedback:{item.id}",
            status=body.status,
            before=before,
            batch=len(ids),
            note=note[:200] or None,
            **release,
        )
    moved = [i for i in items if i.id in set(changed)]
    _tell_authors(session, moved, body.status, principal.user_id, note or None)
    session.commit()
    return StatusOut(changed=changed, unchanged=unchanged)


@router.get("/feedback/exports/{export_id}/download")
def download_export(export_id: int, principal: Manager, session: SessionDep) -> Response:
    row = session.get(FeedbackExport, export_id, options=[undefer(FeedbackExport.body)])
    if row is None:
        raise HTTPException(404, "không có gói export này")
    stamp = row.created_at.strftime("%Y%m%d")
    name = f"codepulse-feedback-{stamp}-{_filename(row.title)}"
    pack = _with_files(session, row, name)
    if pack is None:
        return _md_response(row.body, name)
    return Response(
        pack,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}.zip"; '
            f"filename*=UTF-8''{quote(name)}.zip",
            "X-Content-Type-Options": "nosniff",
        },
    )


EXPORT_FILES_MAX = 60 * 1024 * 1024  # built in memory; what does not fit is named in the pack


def _with_files(session: Session, row: FeedbackExport, name: str) -> bytes | None:
    """§12: the batch's .md and its attachments, `files/<report>/<n>-<name>`; None when no
    report of the batch has any (left)."""
    files = session.execute(
        select(
            FeedbackAttachment.id,
            FeedbackAttachment.item_id,
            FeedbackAttachment.name,
            FeedbackAttachment.size,
        )
        .where(FeedbackAttachment.item_id.in_(list(row.item_ids)))
        .order_by(FeedbackAttachment.item_id, FeedbackAttachment.id)
    ).all()
    if not files:
        return None
    buffer = io.BytesIO()
    room, missed = EXPORT_FILES_MAX, []
    number: dict[int, int] = {}
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as pack:
        pack.writestr(f"{name}.md", row.body)
        for file_id, item_id, file_name, size in files:
            number[item_id] = number.get(item_id, 0) + 1
            # The name was cleaned when attached; no separator may lead out of the folder.
            safe = re.sub(r'[\\/:*?"<>|]+', "_", file_name)
            path = f"files/{item_id}/{number[item_id]}-{safe}"
            if size > room:
                missed.append(f"{path} (tải ở /feedback?item={item_id})")
                continue
            data = session.scalar(
                select(FeedbackAttachment.data).where(FeedbackAttachment.id == file_id)
            )
            if data is None:
                continue
            room -= size
            pack.writestr(path, data)
        if missed:
            pack.writestr("files/KHONG-KEM-DUOC.txt", "\n".join(missed))
    return buffer.getvalue()


# -- attachments (§11) -----------------------------------------------------------------------------


def _attachment(
    session: Session, attachment_id: int, principal: Principal
) -> tuple[FeedbackAttachment, FeedbackItem]:
    row = session.get(FeedbackAttachment, attachment_id)
    if row is None:
        raise HTTPException(404, "không thấy file")
    return row, _get(session, row.item_id, principal)  # 404 unless one may see the report


@router.get("/feedback/attachments/{attachment_id}")
def download_attachment(
    attachment_id: int, principal: CurrentPrincipal, session: SessionDep, inline: bool = False
) -> Response:
    row, _item = _attachment(session, attachment_id, principal)
    # Only plain pictures open in the page; a document always downloads, sniffing off.
    show = inline and row.content_type in fb_files.INLINE_IMAGES
    ascii_name = row.name.encode("ascii", "replace").decode().replace('"', "'").replace("\\", "_")
    return Response(
        row.data,
        media_type=row.content_type if show else "application/octet-stream",
        headers={
            "Content-Disposition": f"{'inline' if show else 'attachment'}; "
            f"filename=\"{ascii_name}\"; filename*=UTF-8''{quote(row.name)}",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.delete("/feedback/attachments/{attachment_id}", status_code=204)
def delete_attachment(
    attachment_id: int, principal: CurrentPrincipal, session: SessionDep
) -> Response:
    row, item = _attachment(session, attachment_id, principal)
    session.refresh(item, with_for_update=True)
    if not _may_drop_file(principal, item):
        if item.author_id != principal.user_id:
            raise HTTPException(403, "thiếu quyền xoá file của phản ánh (feedback.delete)")
        raise HTTPException(409, "phản ánh đã được xử lý; không gỡ file được nữa")
    audit(
        session,
        principal.user_id,
        "feedback.attachment.delete",
        f"feedback:{item.id}",
        name=row.name,
    )
    session.delete(row)
    session.commit()
    return Response(status_code=204)


@router.post("/feedback/{item_id}/attachments", response_model=FileOut, status_code=201)
async def attach_file(
    item_id: int,
    request: Request,
    principal: Submitter,
    session: SessionDep,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
) -> FileOut:
    """A document or picture of one's own report while it is still new: the file's bytes are the
    body. Refused unless the name and the content are of a listed kind (app/feedback/files.py)."""
    too_big = f"file lớn hơn {fb_files.MAX_FILE_BYTES // 1024 // 1024} MB"
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > fb_files.MAX_FILE_BYTES:
        raise HTTPException(413, too_big)
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > fb_files.MAX_FILE_BYTES:
            raise HTTPException(413, too_big)

    def store() -> FileOut:
        item = _get(session, item_id, principal)
        blob = bytes(data)
        refusal = ""
        try:
            name, content_type = fb_files.check(filename, blob)  # reading it holds no lock
        except fb_files.Refused as refused:
            refusal = str(refused)
        session.refresh(item, with_for_update=True)  # the cap below holds under two uploads
        if item.author_id != principal.user_id:
            raise HTTPException(403, "chỉ tác giả đính kèm được file vào phản ánh")
        if item.status != "new":
            raise HTTPException(409, "phản ánh đã được xử lý; không đính kèm được nữa")
        if refusal:
            raise HTTPException(415, refusal)
        # Attach-and-remove in a loop would still write every file: capped a day.
        since = datetime.now(UTC) - timedelta(days=1)
        today = session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.actor_user_id == principal.user_id,
                AuditLog.action == "feedback.attachment",
                AuditLog.at >= since,
            )
        )
        if (today or 0) >= fb_files.UPLOADS_PER_DAY:
            raise HTTPException(
                429, f"tối đa {fb_files.UPLOADS_PER_DAY} file đính kèm mỗi ngày; mai gửi tiếp nhé"
            )
        have = session.scalar(
            select(func.count())
            .select_from(FeedbackAttachment)
            .where(FeedbackAttachment.item_id == item.id)
        )
        if (have or 0) >= fb_files.MAX_FILES:
            raise HTTPException(409, f"mỗi phản ánh tối đa {fb_files.MAX_FILES} file")
        row = FeedbackAttachment(
            item_id=item.id,
            name=name,
            content_type=content_type,
            size=len(blob),
            data=blob,
            uploaded_by=principal.user_id,
        )
        session.add(row)
        session.flush()
        audit(
            session,
            principal.user_id,
            "feedback.attachment",
            f"feedback:{item.id}",
            name=name,
            size=len(blob),
        )
        session.commit()
        return _file(row, can_delete=True)

    return await run_in_threadpool(store)


@router.get("/feedback/{item_id}", response_model=ItemOut)
def get_feedback(item_id: int, principal: CurrentPrincipal, session: SessionDep) -> ItemOut:
    item = _get(session, item_id, principal)
    return _detail(session, item, principal)


@router.get("/feedback/{item_id}/markdown")
def feedback_markdown(item_id: int, principal: CurrentPrincipal, session: SessionDep) -> Response:
    item = _get(session, item_id, principal)
    people = _people(session, {item.author_id or 0})
    who = people.get(item.author_id or 0)
    author = Author(who.name, tuple(who.teams)) if who else Author("(không rõ)")
    name = re.sub(r"[/]", "-", path_of(item).rsplit("/", 1)[-1].removesuffix(".md"))
    names = [f"{a.name} ({a.size:,} B)" for a in _attachments(session, item.id)]
    return _md_response(
        item_markdown(
            item,
            author,
            names,
            _relation_lines(session, item.id) if principal.can("feedback.manage") else None,
            duplicates=principal.can("feedback.manage"),
        ),
        name,
    )


@router.patch("/feedback/{item_id}", response_model=ItemOut)
def edit_feedback(
    item_id: int,
    body: EditIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    queue: QueueDep,
) -> ItemOut:
    item = _get(session, item_id, principal)
    session.refresh(item, with_for_update=True)
    given = body.model_dump(exclude_unset=True)
    authored: dict[str, Any] = {
        k: given[k] for k in ("kind", "area", "title", "body", "links") if k in given
    }
    triage = {k: v for k, v in given.items() if k not in authored}
    if authored:
        if item.author_id != principal.user_id:
            raise HTTPException(403, "chỉ tác giả sửa được nội dung phản ánh")
        if item.status != "new":
            raise HTTPException(409, "phản ánh đã được xử lý; không sửa được nữa")
        _guard_analysis(session, item, principal)
        for key, value in authored.items():
            if value is None:
                continue
            if key == "title":
                value = " ".join(str(value).split())
            elif key == "body":
                value = str(value).strip()
            elif key == "links":
                value = _links(value)
            setattr(item, key, value)
    if triage:
        if not principal.can("feedback.manage"):
            raise HTTPException(403, "thiếu quyền phân loại phản ánh")
        was = item.status
        finished = triage.get("status") or was
        release: dict[str, str] = {}
        if finished == "done":
            release = _finish(
                item, triage.pop("done_version", None), triage.pop("accepted_by", None)
            )
        else:
            triage.pop("done_version", None)
            triage.pop("accepted_by", None)
            if was == "done":
                _unfinish(item)
        for name, value in triage.items():
            if name in ("feature", "ai_title"):
                value = " ".join(str(value or "").split()) or None
            elif name == "triage_note":
                value = (value or "").strip() or None
            elif value is None:
                continue
            setattr(item, name, value)
        item.triaged_by, item.triaged_at = principal.user_id, datetime.now(UTC)
        audit(
            session,
            principal.user_id,
            "feedback.triage",
            f"feedback:{item.id}",
            **{k: str(v)[:200] for k, v in triage.items()},
            **release,
        )
        if item.status != was:
            _tell_authors(session, [item], item.status, principal.user_id, item.triage_note)
    session.commit()
    if authored:
        _ask_analysis(session, queue, item, principal)
    session.refresh(item)
    return _detail(session, item, principal)


@router.post("/feedback/{item_id}/answers", response_model=ItemOut)
def answer_feedback(
    item_id: int, body: AnswerIn, principal: CurrentPrincipal, session: SessionDep
) -> ItemOut:
    """§12: the author or a manager answers a question the analysis asked. The answers stay when
    the analysis runs again (which then reads them) and go into the export."""
    item = _get(session, item_id, principal)
    session.refresh(item, with_for_update=True)
    mine = item.author_id == principal.user_id
    manage = principal.can("feedback.manage")
    if not manage and (not mine or item.status in ("done", "rejected")):
        raise HTTPException(409, "phản ánh đã được xử lý; không trả lời được nữa")
    question, answer = " ".join(body.question.split()), body.answer.strip()
    kept = [dict(a) for a in item.answers or []]
    asked = [" ".join(str(q).split()) for q in (item.ai_result or {}).get("questions") or []]
    if question not in asked and question not in [a["question"] for a in kept]:
        raise HTTPException(409, "câu hỏi này không còn trong bản phân tích; tải lại")
    if not answer:
        raise HTTPException(422, "cần câu trả lời")
    me = _people(session, {principal.user_id}).get(principal.user_id)
    new = {
        "question": question,
        "answer": answer,
        "by": me.name if me else None,
        "at": datetime.now(UTC).isoformat(),
    }
    item.answers = [*(a for a in kept if a["question"] != question), new][-ANSWERS_MAX:]
    audit(session, principal.user_id, "feedback.answer", f"feedback:{item.id}")
    other = item.triaged_by if mine else item.author_id
    if other is not None:
        notify(
            session,
            [other],
            kind="feedback.status",
            title=f"Phản ánh #{item.id}: một câu hỏi đã được trả lời",
            body=f"{question}\n{answer[:300]}",
            link=f"/feedback?item={item.id}",
            tone="info",
            actor_id=principal.user_id,
            ref=f"feedback:{item.id}",
        )
    session.commit()
    session.refresh(item)
    return _detail(session, item, principal)


@router.post("/feedback/{item_id}/reopen", response_model=ItemOut)
def reopen_feedback(
    item_id: int, body: ReopenIn, principal: CurrentPrincipal, session: SessionDep
) -> ItemOut:
    """§12: a finished report whose acceptance criteria do not hold goes back to "Đã nhận", by
    its author or a manager; the reason and what it had shipped in stay in its note."""
    item = _get(session, item_id, principal)
    session.refresh(item, with_for_update=True)
    if item.status != "done":
        raise HTTPException(409, "chỉ mở lại phản ánh Đã xong")
    if item.author_id != principal.user_id and not principal.can("feedback.manage"):
        raise HTTPException(403, "không mở lại được phản ánh này")
    reason = body.reason.strip()
    if len(reason) < 10:
        raise HTTPException(422, "nêu tiêu chí nào chưa đạt (ít nhất 10 ký tự)")
    me = _people(session, {principal.user_id}).get(principal.user_id)
    said = f"[Mở lại {datetime.now(UTC):%d/%m/%Y}, {me.name if me else '?'}] {reason}"
    if item.done_version:
        said += f" (trước đó: bản {item.done_version}, nghiệm thu {item.accepted_by or '-'})"
    note = f"{item.triage_note}\n{said}" if item.triage_note else said
    if len(note) > TRIAGE_NOTE_MAX:
        raise HTTPException(422, f"ghi chú sẽ quá {TRIAGE_NOTE_MAX} ký tự; gửi phản ánh mới")
    last = item.triaged_by
    item.triage_note, item.status = note, "accepted"
    _unfinish(item)
    audit(session, principal.user_id, "feedback.reopen", f"feedback:{item.id}")
    notify(
        session,
        [u for u in {last, item.author_id} if u is not None],
        kind="feedback.status",
        title=f"Phản ánh #{item.id} được mở lại",
        body=reason[:500],
        link=f"/feedback?item={item.id}",
        tone="warn",
        actor_id=principal.user_id,
        ref=f"feedback:{item.id}",
    )
    session.commit()
    session.refresh(item)
    return _detail(session, item, principal)


@router.post("/feedback/{item_id}/relations", response_model=ItemOut, status_code=201)
def relate_feedback(
    item_id: int, body: RelationIn, principal: Manager, session: SessionDep
) -> ItemOut:
    """§12: ties two reports; asked again for the same two, the kind is replaced."""
    if body.other_id == item_id:
        raise HTTPException(422, "chọn một phản ánh khác")
    pair = sorted((item_id, body.other_id))
    found = session.scalars(
        select(FeedbackItem)
        .where(FeedbackItem.id.in_(pair))
        .order_by(FeedbackItem.id)
        .with_for_update()
    ).all()
    if len(found) != 2:
        raise HTTPException(404, f"không có phản ánh #{body.other_id}")
    session.execute(
        delete(FeedbackRelation).where(
            FeedbackRelation.item_id.in_(pair), FeedbackRelation.other_id.in_(pair)
        )
    )
    session.add(
        FeedbackRelation(
            item_id=item_id,
            other_id=body.other_id,
            kind=body.kind,
            created_by=principal.user_id,
        )
    )
    audit(
        session,
        principal.user_id,
        "feedback.relate",
        f"feedback:{item_id}",
        other=body.other_id,
        kind=body.kind,
    )
    session.commit()
    item = _get(session, item_id, principal)
    return _detail(session, item, principal)


@router.delete("/feedback/relations/{relation_id}", status_code=204)
def unrelate_feedback(relation_id: int, principal: Manager, session: SessionDep) -> Response:
    row = session.get(FeedbackRelation, relation_id)
    if row is None:
        raise HTTPException(404, "liên kết không còn")
    audit(
        session,
        principal.user_id,
        "feedback.unrelate",
        f"feedback:{row.item_id}",
        other=row.other_id,
    )
    session.delete(row)
    session.commit()
    return Response(status_code=204)


@router.post("/feedback/{item_id}/analyze", response_model=ItemOut)
def reanalyze_feedback(
    item_id: int, principal: CurrentPrincipal, session: SessionDep, queue: QueueDep
) -> ItemOut:
    item = _get(session, item_id, principal)
    if not principal.can("feedback.manage") and not (
        item.author_id == principal.user_id and item.status == "new"
    ):
        raise HTTPException(403, "không phân tích lại được phản ánh này")
    _guard_analysis(session, item, principal)
    _ask_analysis(session, queue, item, principal)
    session.refresh(item)
    return _detail(session, item, principal)


@router.delete("/feedback/{item_id}", status_code=204)
def delete_feedback(item_id: int, principal: CurrentPrincipal, session: SessionDep) -> Response:
    item = _get(session, item_id, principal)
    if not _may_delete(principal, item):
        if item.author_id != principal.user_id:
            raise HTTPException(403, "thiếu quyền xoá phản ánh (feedback.delete)")
        raise HTTPException(409, "phản ánh đã được xử lý; không xoá được nữa")
    audit(session, principal.user_id, "feedback.delete", f"feedback:{item.id}", title=item.title)
    session.delete(item)
    session.commit()
    return Response(status_code=204)
