"""Reviews in progress (docs/specs/17 §Tiến trình): what the workers are reviewing right now,
what waits in the queue and what just ended, for the dashboard's live indicator.

Running and ended reviews come from the worker's Redis progress records (the review row itself
is not committed until the review ends); waiting ones from the RQ queue's job ids. Each person
sees the work they may review in the dự án they are granted (themself, people they lead; a
manager of the dự án or an admin everything; an unmapped author needs a lead, manager or admin)
and only a count of the rest. Work whose author is not known yet
(not synced) is shown to managers of the dự án and admins only.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select, tuple_
from sqlalchemy.orm import Session

from app.api.access import review_repo, sees_work
from app.api.deps import get_queue, get_session
from app.api.schemas import ActivityItem, ActivityOut, LiveReviewOut
from app.api.security import Principal, require
from app.collector.links import kind_of, repo_url, tagged, web_link
from app.db import get_redis
from app.models import Account, Commit, Connection, MergeRequest, Project, Review, User
from app.review.progress import ProgressReader, RedisProgress, queued_reviews
from app.workers.queues import review_queues

router = APIRouter(tags=["reviews"])
SessionDep = Annotated[Session, Depends(get_session)]
ViewPrincipal = Annotated[Principal, require("review.view")]
MAX_QUEUED_SHOWN = 20
RECENT_WINDOW = timedelta(minutes=15)

Backlog = Callable[[], list[dict[str, Any]]]
Key = tuple[str, int, str]  # (kind, project_id, ref)
ProjectRow = tuple[Project, str | None]


# Where a job that is not running yet waits (app/review/progress.py queued_reviews).
WAIT_LABEL = {
    "scheduled": "lỗi lần trước, chờ thử lại",
    "started": "worker đã nhận, đang chuẩn bị",
}


def get_progress() -> ProgressReader:
    return RedisProgress(get_redis())


def get_backlog() -> Backlog:
    """Reviews wait in the asked-for lanes (served first), the automatic ones, and knowledge
    builds on `default` (app/workers/queues.py), tier by tier."""
    queue = get_queue()

    def read() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for tier_queues in (review_queues(queue, asked=True), review_queues(queue, asked=False)):
            busy = nonempty(tier_queues)
            out += interleave([queued_reviews(q) for q in busy])
        return out + queued_reviews(queue)

    return read


def nonempty(queues: list[Any]) -> list[Any]:
    """The queues with a job waiting, retrying or taken: one pipelined round trip for all of
    them (LLEN + two ZCARD each) instead of three reads per empty lane. All of them when Redis
    cannot say."""
    try:
        pipe = queues[0].connection.pipeline(transaction=False)
        for q in queues:
            pipe.llen(q.key)
            pipe.zcard(q.scheduled_job_registry.key)
            pipe.zcard(q.started_job_registry.key)
        counts = pipe.execute()
    except Exception:
        return queues
    return [q for i, q in enumerate(queues) if any(counts[3 * i : 3 * i + 3])]


def interleave(lanes: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """One item of each lane in turn, the order workers take them (app/workers/queues.py)."""
    out: list[dict[str, Any]] = []
    for depth in range(max((len(lane) for lane in lanes), default=0)):
        out += [lane[depth] for lane in lanes if depth < len(lane)]
    return out


@router.get("/activity/reviews", response_model=ActivityOut)
def review_activity(
    principal: ViewPrincipal,
    session: SessionDep,
    progress: Annotated[ProgressReader, Depends(get_progress)],
    backlog: Annotated[Backlog, Depends(get_backlog)],
) -> ActivityOut:
    running_raw = progress.active()
    since = datetime.now(UTC) - RECENT_WINDOW
    recent_raw = [r for r in progress.recent() if _after(r.get("ended_at"), since)]
    queued_raw = _resolve_queued(session, backlog())
    projects = _projects(
        session,
        {int(i.get("project_id") or 0) for i in running_raw + recent_raw}
        | {i["project_id"] for i in queued_raw},
    )
    names = _names(
        session, {i["author_user_id"] for i in queued_raw if i["author_user_id"] is not None}
    )

    hidden = 0
    running: list[ActivityItem] = []
    for item in running_raw:
        project = projects.get(int(item.get("project_id") or 0))
        if project is None or not _may_see_record(principal, item, project[0]):
            hidden += 1
            continue
        running.append(_from_record("running", item, project))

    recent: list[ActivityItem] = []
    for item in recent_raw:
        project = projects.get(int(item.get("project_id") or 0))
        if project is not None and _may_see_record(principal, item, project[0]):
            recent.append(_from_record("ended", item, project))

    # A job a worker took shows as running once its review starts: not twice (hidden or not).
    started = [
        (str(r.get("kind")), int(r.get("project_id") or 0), str(r.get("sha") or ""))
        for r in running_raw
    ]
    queued: list[ActivityItem] = []
    visible_queued = 0
    for item in queued_raw:
        if item.get("wait") == "started" and any(
            kind == item["kind"] and pid == item["project_id"] and sha.startswith(item["sha"])
            for kind, pid, sha in started
        ):
            continue
        project = projects.get(item["project_id"])
        if project is None or not _may_see_queued(principal, item, project[0]):
            hidden += 1
            continue
        visible_queued += 1
        if len(queued) >= MAX_QUEUED_SHOWN:
            continue
        author_id = item["author_user_id"]
        queued.append(
            ActivityItem(
                state="queued",
                kind=item["kind"],
                project_id=item["project_id"],
                project=project[0].path_with_namespace,
                ref=item["ref"],
                sha=item["sha"],
                title=item["title"],
                author=names.get(author_id) if author_id else None,
                author_user_id=author_id,
                trigger=item["trigger"],
                detail=WAIT_LABEL.get(item.get("wait", ""), ""),
                web_url=_web_url(project, item["kind"], item["ref"]),
            )
        )
    return ActivityOut(
        running=running,
        queued=queued,
        queued_total=visible_queued,
        recent=recent,
        hidden=hidden,
    )


@router.get("/activity/reviews/{review_id}/live", response_model=LiveReviewOut)
def live_review(
    review_id: int,
    principal: ViewPrincipal,
    session: SessionDep,
    progress: Annotated[ProgressReader, Depends(get_progress)],
) -> LiveReviewOut:
    """What the deep pass did so far (tools, paths, patterns; never file contents). Kept an hour
    after the review; same visibility as the review itself."""
    record = next((r for r in progress.active() if r.get("review_id") == review_id), None) or next(
        (r for r in progress.recent() if r.get("review_id") == review_id), None
    )
    if record is not None:
        author, running = record.get("author_user_id"), "stage" in record
        repo = session.get(Project, int(record.get("project_id") or 0))
    else:
        review = session.get(Review, review_id)  # ended more than a few minutes ago
        if review is None:
            raise HTTPException(404, "review not found")
        author, running = review.author_user_id, False
        repo = review_repo(session, review)
    # Whoever may see the review may follow it (managers: unmapped authors too).
    bp_id = repo.business_project_id if repo else None
    if repo is None or not sees_work(principal, author, bp_id):
        raise HTTPException(404, "review not found")
    return LiveReviewOut(review_id=review_id, running=running, events=progress.live(review_id))


def _may_see_record(principal: Principal, item: dict[str, Any], project: Project) -> bool:
    """A knowledge build is about the repo, not a person: visible to everyone who sees the
    dự án, like the repo's knowledge page (docs/specs/19 §3.5). Reviews follow their author."""
    if item.get("kind") == "knowledge":
        return principal.can_view_project(project.business_project_id)
    return sees_work(principal, item.get("author_user_id"), project.business_project_id)


def _may_see_queued(principal: Principal, item: dict[str, Any], project: Project) -> bool:
    if item["kind"] == "knowledge":
        return _may_see_record(principal, item, project)
    if not item["found"]:  # not synced yet: its author is unknown, not "unmapped"
        # Who sees every review of the dự án (`review.view` at "project": its managers).
        return sees_work(principal, None, project.business_project_id)
    return sees_work(principal, item["author_user_id"], project.business_project_id)


def _from_record(
    state: Literal["running", "ended"], item: dict[str, Any], project: ProjectRow
) -> ActivityItem:
    ref = str(item.get("ref") or "")
    live = state == "running"
    return ActivityItem(
        state=state,
        review_id=item.get("review_id"),
        kind=item["kind"],
        project_id=project[0].id,
        project=project[0].path_with_namespace,
        ref=ref,
        sha=str(item.get("sha") or ""),
        title=item.get("title") or "",
        author=item.get("author"),
        author_user_id=item.get("author_user_id"),
        requested_by=item.get("requested_by"),
        trigger=item.get("trigger") or "",
        round=int(item.get("round") or 1),
        started_at=item.get("started_at"),
        stage=item.get("stage") if live else None,
        detail=(item.get("detail") or "") if live else "",
        stage_at=item.get("stage_at") if live else None,
        loc=item.get("loc"),
        files=item.get("files"),
        status=None if live else item.get("status"),
        error=None if live else item.get("error"),
        ended_at=None if live else item.get("ended_at"),
        web_url=_web_url(project, item["kind"], ref),
    )


def _after(value: Any, since: datetime) -> bool:
    try:
        return datetime.fromisoformat(str(value)) >= since
    except ValueError:
        return False


def _projects(session: Session, ids: set[int]) -> dict[int, ProjectRow]:
    """Tracked projects by id with their connection's base URL."""
    ids.discard(0)
    if not ids:
        return {}
    rows = session.execute(
        select(Project, Connection.base_url, Connection.kind)
        .outerjoin(Connection, Connection.id == Project.connection_id)
        .where(Project.id.in_(ids), Project.tracked)
    ).all()
    return {p.id: (p, tagged(base, kind) if base else None) for p, base, kind in rows}


def _web_url(project: ProjectRow, kind: str, ref: str) -> str | None:
    base = project[1]
    if not base:
        return None
    repo = repo_url(base, project[0].path_with_namespace, kind_of(base))
    if kind == "knowledge":
        return web_link(repo, "tree", ref) if ref else repo
    return web_link(repo, "mr" if kind == "mr" else "commit", ref)


def _resolve_queued(session: Session, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill project, title and author of queued jobs from the synced MRs and commits. A commit
    job id carries a sha prefix only; its project comes from the commit row. A commit that is
    not synced yet has no known project and is left out (it cannot be scoped)."""
    mrs: dict[Key, tuple[str, int | None]] = {}
    wanted = {(i["project_id"], int(i["ref"])) for i in items if i["kind"] == "mr"}
    if wanted:
        for project_id, iid, title, user_id in session.execute(
            select(MergeRequest.project_id, MergeRequest.iid, MergeRequest.title, Account.user_id)
            .outerjoin(Account, Account.id == MergeRequest.author_account_id)
            .where(tuple_(MergeRequest.project_id, MergeRequest.iid).in_(wanted))
        ).all():
            if project_id is not None:
                mrs[("mr", project_id, str(iid))] = ((title or "")[:120], user_id)
    commits: dict[str, tuple[str, int, str, int | None]] = {}
    prefixes = {i["ref"] for i in items if i["kind"] == "commit"}
    if prefixes:
        # Hex-only prefixes (checked by the job id pattern): nothing to escape in LIKE.
        for sha, project_id, message, user_id in session.execute(
            select(Commit.sha, Commit.project_id, Commit.message, Account.user_id)
            .outerjoin(Account, Account.id == Commit.author_account_id)
            .where(or_(*(Commit.sha.startswith(p) for p in prefixes)))
            .limit(len(prefixes) * 2)
        ).all():
            if project_id is None:
                continue
            first = (message or "").strip().splitlines()[:1]
            title = (first[0] if first else sha[:8])[:120]
            for prefix in prefixes:
                if sha.startswith(prefix):
                    commits[prefix] = (sha, project_id, title, user_id)
    out: list[dict[str, Any]] = []
    for item in items:
        if item["kind"] == "knowledge":
            out.append(
                {**item, "title": "Rà soát lại dự án", "author_user_id": None, "found": True}
            )
        elif item["kind"] == "mr":
            found_mr = mrs.get(("mr", item["project_id"], item["ref"]))
            title, author = found_mr if found_mr else ("", None)
            out.append({**item, "title": title, "author_user_id": author, "found": bool(found_mr)})
        elif (found := commits.get(item["ref"])) is not None:
            sha, project_id, title, author = found
            out.append(
                {
                    **item,
                    "project_id": project_id,
                    "ref": sha,
                    "sha": sha,
                    "title": title,
                    "author_user_id": author,
                    "found": True,
                }
            )
    return out


def _names(session: Session, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    rows = session.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all()
    return {uid: name or f"#{uid}" for uid, name in rows}
