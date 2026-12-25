"""In-app notifications (docs/specs/24): who hears about what, written with the event itself.

`notify` adds the rows to the event's own transaction and remembers them on the session; once
that transaction commits, they are published on Redis (CHANNEL), where every API process fans
them out to the browsers of their recipients (app/notifications/stream.py). A rolled-back event
publishes nothing. Redis being down loses the live push only: the rows stay, the bell's history
and unread count read them from the database.
"""

import json
import logging
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, event, func, inspect, or_, select, update
from sqlalchemy.orm import Session, SessionTransaction

from app.config import Settings
from app.models import (
    BusinessProject,
    Commit,
    FindingClosure,
    FindingDispute,
    MergeRequest,
    Project,
    ProjectGrant,
    Review,
    ReviewFinding,
    User,
    UserNotification,
)

log = logging.getLogger(__name__)

CHANNEL = "codepulse:notifications"
PENDING = "inbox_pending"
# Reviews queued in bulk: nobody is pinged per review (a backfill of a repo or a rescore that
# re-reviews thin results would send hundreds, to the author and to who started it).
QUIET_TRIGGERS = frozenset({"backfill", "criteria_rescore"})
SEVERITY_LABEL = {"critical": "critical", "high": "high", "medium": "medium", "low": "low"}
CLOSED_AS = {
    "fixed": "đã sửa",
    "accepted_risk": "chấp nhận rủi ro",
    "false_positive": "finding sai",
}


# The bell's filter (docs/specs/24 §5): every kind falls in one group, read from `kind` itself
# (no column: rows written before the filter existed are grouped too). A busy group, mostly the
# task updates, then no longer buries the others.
GROUPS = ("review", "dispute", "task", "auto", "other")
REVIEW_KINDS = frozenset({"review_done", "review_failed", "finding_closed", "finding_due"})
DISPUTE_KINDS = frozenset({"dispute_new", "dispute_decided", "dispute_update"})
# Reminders, urgent alerts and summaries: sent by a schedule or a rule about one's work as a
# whole. What happens on a task of one's own (unblocked, an MR to review, a testcase failed)
# stays with the task updates, though a tick finds it.
AUTO_KINDS = frozenset(
    {"task.remind", "task.alert", "task.incident", "task.digest", "task.summary"}
)


def group_of(kind: str) -> str:
    if kind in REVIEW_KINDS:
        return "review"
    if kind in DISPUTE_KINDS:
        return "dispute"
    if kind in AUTO_KINDS:
        return "auto"
    return "task" if kind.startswith("task.") else "other"


def in_group(group: str) -> Any:
    """The rows of one group, as a filter on `kind` (the same split as `group_of`)."""
    kind = UserNotification.kind
    if group == "review":
        return kind.in_(REVIEW_KINDS)
    if group == "dispute":
        return kind.in_(DISPUTE_KINDS)
    if group == "auto":
        return kind.in_(AUTO_KINDS)
    task = kind.like("task.%")
    if group == "task":
        return and_(task, kind.not_in(AUTO_KINDS))
    return and_(~task, kind.not_in(REVIEW_KINDS | DISPUTE_KINDS))


_client: Any = None


def _publish_redis(messages: list[dict[str, Any]]) -> None:
    """On a client of its own with short timeouts: the event has committed already, so a Redis
    that does not answer must not hold the request (and the shared pool is never closed)."""
    global _client
    if _client is None:
        from redis import Redis

        from app.config import get_settings

        _client = Redis.from_url(
            str(get_settings().redis_url), socket_connect_timeout=2, socket_timeout=2
        )
    for message in messages:
        _client.publish(CHANNEL, json.dumps(message, default=str))


# Swapped in tests; never raises into the caller (the event is already committed).
publisher: Callable[[list[dict[str, Any]]], None] = _publish_redis


def as_message(row: UserNotification) -> dict[str, Any]:
    """What the browser receives, live and in the history (one shape for both)."""
    return {
        "id": row.id,
        "user_id": row.user_id,
        "kind": row.kind,
        "group": group_of(row.kind),  # the bell's filter; the split lives here only
        "title": row.title,
        "body": row.body,
        "link": row.link,
        "tone": row.tone,
        "ref": row.ref,
        "actor_id": row.actor_id,
        "read_at": row.read_at.isoformat() if row.read_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        # A grouped task update (31 §20.5) comes again with the same id and a newer stamp.
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "snoozed_until": row.snoozed_until.isoformat() if row.snoozed_until else None,
    }


@event.listens_for(Session, "after_commit")
def _after_commit(session: Session) -> None:
    rows: list[UserNotification] = session.info.pop(PENDING, [])
    # A row added in a SAVEPOINT that was rolled back is no longer persistent: not published.
    # A grouped row (31 §20.5) changed in a SAVEPOINT that rolled back is expired: skipped too
    # (reloading it here, after the commit, would fail the whole batch).
    kept = [row for row in rows if inspect(row).persistent and not inspect(row).expired_attributes]
    if not kept:
        return
    try:
        publisher([as_message(row) for row in kept])
    except Exception:
        log.warning("live notification not published", exc_info=True)


@event.listens_for(Session, "after_transaction_end")
def _after_transaction_end(session: Session, transaction: SessionTransaction) -> None:
    """The outermost transaction ended (committed: already published; rolled back: dropped)."""
    if transaction.parent is None:
        session.info.pop(PENDING, None)


def notify(
    session: Session,
    user_ids: Iterable[int | None],
    *,
    kind: str,
    title: str,
    body: str | None = None,
    link: str | None = None,
    tone: str = "info",
    actor_id: int | None = None,
    ref: str | None = None,
) -> list[UserNotification]:
    """One row per recipient (deduplicated; the actor never notifies themselves), in the
    caller's transaction; published live after it commits."""
    targets = sorted({u for u in user_ids if u is not None and u != actor_id})
    if not targets:
        return []
    now = datetime.now(UTC)
    active = set(
        session.scalars(select(User.id).where(User.id.in_(targets), User.active.is_not(False)))
    )
    channels: dict[int, str] = {}
    if kind.startswith("task."):  # per-person preferences: muted / held / channel (31 §19.7)
        from app.tasks.automation import deliver_now

        channels = deliver_now(
            session,
            [u for u in targets if u in active],
            kind=kind,
            title=title,
            body=body,
            link=link,
            tone=tone,
            ref=ref,
        )
        active = set(channels)
    grouped = _group(
        session, [u for u in targets if u in active], kind, title, link, tone, actor_id, ref, now
    )
    rows = [
        UserNotification(
            user_id=user_id,
            kind=kind,
            title=title[:200],
            body=body[:500] if body else None,
            link=link,
            tone=tone,
            actor_id=actor_id,
            ref=ref,
            created_at=now,
            updated_at=now,
        )
        for user_id in targets
        if user_id in active and user_id not in grouped
    ]
    if not rows and not grouped:
        return []
    session.add_all(rows)
    session.flush()
    session.info.setdefault(PENDING, []).extend([*rows, *grouped.values()])
    # Telegram only for a new row: updates folded into it within GROUP_WINDOW do not ping again.
    telegram = [row for row in rows if channels.get(row.user_id) == "telegram"]
    if telegram:
        from app.tasks.automation import queue_telegram

        queue_telegram(session, telegram)
    return [*rows, *grouped.values()]


# -- grouping of task updates, snooze (31 §20.5) -------------------------------------------------

# Updates on one task: a status change, a comment, an assignment. A mention, a reminder, an
# alert, a retest request stay rows of their own (they ask the person for something).
GROUP_KINDS = frozenset({"task.assigned", "task.status", "task.commented"})
GROUP_WINDOW = timedelta(minutes=10)
GROUPED_TITLE = re.compile(r"^(\d+) cập nhật trên ")
SNOOZE = timedelta(days=1)


def _group(
    session: Session,
    user_ids: list[int],
    kind: str,
    title: str,
    link: str | None,
    tone: str,
    actor_id: int | None,
    ref: str | None,
    now: datetime,
) -> dict[int, UserNotification]:
    """Several updates on the same task for one person within GROUP_WINDOW (from the first) are
    one unread row, "3 cập nhật trên OCX-2", the latest update as its body."""
    if kind not in GROUP_KINDS or not ref or not ref.startswith("task:") or not user_ids:
        return {}
    found: dict[int, UserNotification] = {}
    for row in session.scalars(
        select(UserNotification)
        .where(
            UserNotification.user_id.in_(user_ids),
            UserNotification.ref == ref,
            UserNotification.kind.in_(GROUP_KINDS),
            UserNotification.read_at.is_(None),
            UserNotification.created_at >= now - GROUP_WINDOW,
            unsnoozed(now),
        )
        .order_by(UserNotification.id)
    ):
        found[row.user_id] = row  # the newest one wins
    key = link.split("task=", 1)[1].split("&", 1)[0] if link and "task=" in link else "task"
    for row in found.values():
        match = GROUPED_TITLE.match(row.title or "")
        count = int(match.group(1)) + 1 if match else 2
        row.title = f"{count} cập nhật trên {key}"[:200]
        row.body = title[:500]
        row.kind = kind
        row.tone = tone
        row.link = link
        row.actor_id = actor_id
        row.updated_at = now  # set here: a server-side stamp would be expired for the push
    return found


def unsnoozed(now: datetime) -> Any:
    """Rows that count as unread now: never snoozed, or snoozed until a time already past."""
    return or_(UserNotification.snoozed_until.is_(None), UserNotification.snoozed_until <= now)


def snooze(session: Session, user_id: int, ids: list[int], now: datetime | None = None) -> datetime:
    """Snooze ("Tạm ẩn 1 ngày"): the person's own unread rows leave the unread list until then."""
    until = (now or datetime.now(UTC)) + SNOOZE
    if ids:
        session.execute(
            update(UserNotification)
            .where(
                UserNotification.user_id == user_id,
                UserNotification.id.in_(ids[:500]),
                UserNotification.read_at.is_(None),
            )
            .values(snoozed_until=until)
            .execution_options(synchronize_session=False)
        )
    return until


# -- what each event says ------------------------------------------------------------------------


def _target(session: Session, review: Review) -> tuple[Project | None, str]:
    """The repo of a review and how the change is named ("gateway !12", "gateway a1b2c3d4")."""
    if review.mr_id is not None:
        mr = session.get(MergeRequest, review.mr_id)
        project = session.get(Project, mr.project_id) if mr and mr.project_id else None
        what = f"!{mr.iid}" if mr else "MR"
    else:
        commit = session.get(Commit, review.commit_sha) if review.commit_sha else None
        project = session.get(Project, commit.project_id) if commit and commit.project_id else None
        what = (review.commit_sha or "")[:8] or "commit"
    repo = (project.path_with_namespace or "").rsplit("/", 1)[-1] if project else ""
    return project, f"{repo} {what}".strip()


def _counts(session: Session, review_id: int) -> dict[str, int]:
    counts: dict[str, int] = {}
    for severity in session.scalars(
        select(ReviewFinding.severity).where(ReviewFinding.review_id == review_id)
    ):
        counts[str(severity)] = counts.get(str(severity), 0) + 1
    return counts


VERDICT = {"approve": "Có thể merge", "fix_required": "Cần sửa", "block": "Chặn merge"}


def review_recipient(review: Review) -> int | None:
    """Who hears about a review: the person who asked for it, and only them (an admin or a
    member reviewing someone's change, or their own, pings nobody else; user 2026-11-23). A
    review nobody asked for (a webhook) goes to the author of the change."""
    if review.requested_by_user_id is not None:
        return review.requested_by_user_id
    return review.author_user_id


def review_finished(session: Session, review: Review) -> list[UserNotification]:
    """A review ended: who asked for it hears (`review_recipient`; nobody for a backfill or a
    rescore); a failed one only the person who asked."""
    if review.status not in ("done", "failed", "skipped") or review.trigger in QUIET_TRIGGERS:
        return []
    _, name = _target(session, review)
    link = f"/reviews/{review.id}"
    asked = review.requested_by_user_id
    if review.status != "done":
        failed = review.status == "failed"
        return notify(
            session,
            [asked],
            kind="review_failed",
            title=f"{'Review lỗi' if failed else 'Review không chạy'}: {name}",
            body=(review.error or "Mở để xem lý do và chạy lại.")[:300],
            link=link,
            tone="bad" if failed else "warn",
            ref=f"review:{review.id}",
        )
    counts = _counts(session, review.id)
    parts = [f"Điểm {float(review.score):.0f}"] if review.score is not None else []
    severe = [f"{counts[s]} {s}" for s in ("critical", "high") if counts.get(s)]
    parts.append(", ".join(severe) if severe else f"{sum(counts.values())} finding")
    if review.verdict in VERDICT:
        parts.append(VERDICT[review.verdict])
    tone = "bad" if counts.get("critical") else "warn" if counts.get("high") else "good"
    return notify(
        session,
        [review_recipient(review)],
        kind="review_done",
        title=f"Review xong: {name}",
        body=" · ".join(parts),
        link=link,
        tone=tone,
        ref=f"review:{review.id}",
    )


def _finding_owner(session: Session, finding: ReviewFinding) -> Review | None:
    return session.get(Review, finding.review_id) if finding.review_id else None


def finding_closed(
    session: Session, finding: ReviewFinding, closure: FindingClosure, actor_id: int | None
) -> list[UserNotification]:
    """A finding was closed (a close request checked or confirmed, an admin's close): the
    author of the change, and who asked for the close when that is someone else."""
    review = _finding_owner(session, finding)
    how = CLOSED_AS.get(closure.closed_as or "fixed", "đã đóng")
    if closure.severity_after and closure.severity_before != closure.severity_after:
        how += f", hạ {closure.severity_before} → {closure.severity_after}"
    return notify(
        session,
        [review.author_user_id if review else None, closure.requested_by],
        kind="finding_closed",
        title=f"Finding đã đóng ({how})",
        body=finding.title,
        link=f"/reviews/{finding.review_id}#finding-{finding.id}" if finding.review_id else None,
        tone="good",
        actor_id=actor_id,
        ref=f"finding:{finding.id}",
    )


def findings_closed_by_review(
    session: Session, review: Review, finding_ids: list[int]
) -> list[UserNotification]:
    """Findings a later change fixed, closed by its review on its own (auto-close, or an MR's
    new push no longer reporting them): one note per review of theirs, linked to that review
    (the fixing one may be someone else's, out of their sight). A review someone asked for
    pings nobody else: only the asker hears, about their own findings; one nobody asked for (a
    webhook) tells each author whose findings it closed."""
    asked = review.requested_by_user_id
    if not finding_ids:
        return []
    rows = session.execute(
        select(
            Review.author_user_id, ReviewFinding.id, ReviewFinding.title, ReviewFinding.review_id
        )
        .join(Review, Review.id == ReviewFinding.review_id)
        .where(ReviewFinding.id.in_(finding_ids))
    ).all()
    groups: dict[tuple[int, int], list[tuple[int, str]]] = {}
    for author, fid, title, rid in rows:
        if author is None or rid is None or (asked is not None and int(author) != asked):
            continue
        groups.setdefault((int(author), int(rid)), []).append((int(fid), str(title)))
    _, name = _target(session, review)
    out: list[UserNotification] = []
    for (author, rid), items in groups.items():
        one = len(items) == 1
        out += notify(
            session,
            [author],
            kind="finding_closed",
            title=(
                f"Finding đã tự đóng nhờ {name}"
                if one
                else f"{len(items)} finding đã tự đóng nhờ {name}"
            ),
            body="; ".join(t for _, t in items[:3]) + ("…" if len(items) > 3 else ""),
            link=f"/reviews/{rid}#finding-{items[0][0]}" if one else f"/reviews/{rid}",
            tone="good",
            ref=f"finding:{items[0][0]}" if one else f"review:{rid}",
        )
    return out


def _dispute_finding(session: Session, dispute: FindingDispute) -> ReviewFinding | None:
    return session.get(ReviewFinding, dispute.finding_id) if dispute.finding_id else None


def _bp_of_review(session: Session, review: Review | None) -> int | None:
    if review is None:
        return None
    project, _ = _target(session, review)
    return project.business_project_id if project else None


def dispute_deciders(
    session: Session, raiser: int, bp_id: int | None, settings: Settings
) -> list[int]:
    """Who may decide this person's dispute in dự án `bp_id` (`dispute.decide` covering their
    work, never themselves), as on the dispute page. Only someone who sees the dự án can
    (`covers_work`: a grant on it, manage_all, or an admin; a repo outside every dự án is the
    admins'), so the candidates are those few, then each one's rights are checked."""
    from fastapi import HTTPException

    from app.api.access import covers_work  # lazy: API layer
    from app.api.security import load_principal

    admins = {e.lower() for e in settings.admin_emails}
    sees: list[Any] = []
    if bp_id is not None:
        sees.append(User.manage_all.is_(True))
        sees.append(
            User.id.in_(
                select(ProjectGrant.user_id).where(ProjectGrant.business_project_id == bp_id)
            )
        )
    if admins:
        sees.append(func.lower(User.primary_email).in_(admins))
    if not sees:
        return []
    candidates = session.scalars(
        select(User.id).where(User.active.is_not(False), User.id != raiser, or_(*sees))
    )
    deciders: list[int] = []
    for uid in sorted(set(candidates)):
        try:
            principal = load_principal(session, uid, settings)
        except HTTPException:  # made inactive meanwhile
            log.info("dispute decider skipped", extra={"user_id": uid})
            continue
        if covers_work(principal, "dispute.decide", raiser, bp_id):
            deciders.append(uid)
    return deciders


def dispute_raised(
    session: Session, dispute: FindingDispute, settings: Settings
) -> list[UserNotification]:
    finding = _dispute_finding(session, dispute)
    review = _finding_owner(session, finding) if finding else None
    if dispute.raised_by is None or finding is None:
        return []
    raiser = session.get(User, dispute.raised_by)
    who = (raiser.full_name or raiser.primary_email) if raiser else "Một thành viên"
    bp_id = _bp_of_review(session, review)
    bp = session.get(BusinessProject, bp_id) if bp_id is not None else None
    return notify(
        session,
        dispute_deciders(session, dispute.raised_by, bp_id, settings),
        kind="dispute_new",
        title=f"Khiếu nại mới từ {who}",
        body=f"{finding.severity} · {finding.title}"
        + (f" ({bp.name})" if bp is not None else "")
        + (f" — {dispute.reason}" if dispute.reason else ""),
        link="/disputes",
        tone="warn",
        actor_id=dispute.raised_by,
        ref=f"dispute:{dispute.id}",
    )


def dispute_updated(
    session: Session,
    dispute: FindingDispute,
    settings: Settings,
    *,
    withdrawn: bool,
    quiet_for: timedelta | None = None,
    evidence: str | None = None,
) -> list[UserNotification]:
    """The raiser added to, edited or withdrew a pending dispute: its deciders hear of it. With
    `quiet_for`, a decider told of this dispute that recently is not told again (a run of small
    edits is one notice; the dispute page shows the latest text anyway). `evidence`: what was
    added to a rejected one, which is in their queue again (docs/specs/37 §10)."""
    finding = _dispute_finding(session, dispute)
    if dispute.raised_by is None or finding is None:
        return []
    raiser = session.get(User, dispute.raised_by)
    who = (raiser.full_name or raiser.primary_email) if raiser else "Một thành viên"
    review = _finding_owner(session, finding)
    to = dispute_deciders(session, dispute.raised_by, _bp_of_review(session, review), settings)
    if quiet_for is not None and to:
        told = set(
            session.scalars(
                select(UserNotification.user_id).where(
                    UserNotification.user_id.in_(to),
                    UserNotification.kind == "dispute_update",
                    UserNotification.ref == f"dispute:{dispute.id}",
                    UserNotification.created_at > datetime.now(UTC) - quiet_for,
                )
            )
        )
        to = [u for u in to if u not in told]
    return notify(
        session,
        to,
        kind="dispute_update",
        title=f"{who} đã rút khiếu nại"
        if withdrawn
        else f"{who} bổ sung dẫn chứng, xin xét lại khiếu nại"
        if evidence
        else f"{who} cập nhật phản biện khiếu nại",
        body=f"{finding.severity} · {finding.title}"
        + (f" — {evidence[:300]}" if evidence else "")
        + (" — finding trở lại trạng thái mở." if withdrawn else ""),
        link="/disputes",
        tone="info",
        actor_id=dispute.raised_by,
        ref=f"dispute:{dispute.id}",
    )


def dispute_decided(session: Session, dispute: FindingDispute) -> list[UserNotification]:
    finding = _dispute_finding(session, dispute)
    accepted = dispute.decision == "accepted"
    lowered = dispute.decision == "lowered"
    outcome = (
        "finding được tính là sai, điểm đã tính lại."
        if accepted
        else f"finding được hạ từ {dispute.severity_before} xuống {dispute.severity_after} và "
        "vẫn mở; điểm đã tính lại."
        if lowered
        else "finding vẫn mở."
    )
    if note := dispute.decision_note:
        outcome += f" Phản hồi: {note[:300]}…" if len(note) > 300 else f" Phản hồi: {note}"
    if dispute.decision == "rejected" and (needed := dispute.needed_evidence):
        outcome += f" Cần bổ sung: {needed[:300]}"
    return notify(
        session,
        [dispute.raised_by],
        kind="dispute_decided",
        title="Khiếu nại được chấp nhận"
        if accepted
        else "Khiếu nại: finding được hạ mức"
        if lowered
        else "Khiếu nại bị từ chối",
        body=f"{finding.title} — {outcome}" if finding else outcome,
        link=f"/reviews/{finding.review_id}#finding-{finding.id}"
        if finding and finding.review_id
        else "/disputes",
        tone="good" if accepted or lowered else "warn",
        actor_id=dispute.decided_by,
        ref=f"dispute:{dispute.id}",
    )
