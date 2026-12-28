"""Who approves a document of a dự án, and telling them (docs/specs/38 §5)."""

import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.security import load_principal
from app.config import Settings
from app.docstudio import service as ds
from app.models import BizDoc, BizSettings, ProjectGrant, User
from app.notifications.inbox import notify

log = logging.getLogger(__name__)

REMIND_DAYS = 2  # working days a document may wait before its approver is asked again
KIND = {
    "brd": "BRD",
    "srs": "SRS",
    "testcases": "Bộ test case",
    "automation": "Script automation",
    "acceptance": "Biên bản nghiệm thu",
}


def settings_of(session: Session, bp_id: int) -> tuple[bool, int]:
    """(one may approve one's own document, working days before a reminder; 0 = none)."""
    row = session.get(BizSettings, bp_id)
    return (row.self_approve, row.remind_days) if row else (False, REMIND_DAYS)


def holders(
    session: Session, settings: Settings, bp_id: int, right: str
) -> list[tuple[User, bool]]:
    """The active people holding `right` over the dự án, by name, each with whether they were
    given a place in it (an admin has every right, and is not asked first)."""
    admins = [e.lower() for e in settings.admin_emails]
    granted = set(
        session.scalars(
            select(ProjectGrant.user_id).where(ProjectGrant.business_project_id == bp_id)
        )
    )
    people = session.scalars(
        select(User)
        .where(
            User.active.is_not(False),
            or_(
                User.id.in_(granted),
                User.manage_all.is_(True),
                func.lower(User.primary_email).in_(admins),
            ),
        )
        .order_by(User.full_name, User.id)
    )
    return [
        (u, u.id in granted)
        for u in people
        if ds.may(load_principal(session, u.id, settings), right, bp_id)
    ]


def asked(session: Session, settings: Settings, bp_id: int, right: str) -> list[int]:
    """Whom to tell when nobody was named: those of the dự án, else whoever may."""
    return first(holders(session, settings, bp_id, right))


def first(found: list[tuple[User, bool]]) -> list[int]:
    return [u.id for u, inside in found if inside] or [u.id for u, _ in found]


def link(doc: BizDoc) -> str:
    return f"/docstudio?project={doc.business_project_id}&tab=docs&doc={doc.id}"


def own(doc: BizDoc, user_id: int) -> bool:
    """Made, changed or sent by them, however long ago."""
    return user_id in (doc.requested_by, doc.submitted_by, doc.edited_by, *(doc.writers or []))


def wrote(doc: BizDoc, user_id: int) -> None:
    if user_id not in (doc.writers or []):
        doc.writers = [*(doc.writers or []), user_id]


def waits(
    session: Session,
    settings: Settings,
    doc: BizDoc,
    *,
    actor_id: int | None,
    again: bool = False,
    may: list[tuple[User, bool]] | None = None,
) -> None:
    """The approver hears that a document waits for them. `may`: who holds the right, when the
    caller tells about several documents and has asked once."""
    found = may
    if found is None:
        found = holders(session, settings, doc.business_project_id, "docstudio.doc_approve")
    if not settings_of(session, doc.business_project_id)[0]:
        found = [(u, inside) for u, inside in found if not own(doc, u.id)]
    people = first(found)
    if doc.approver_id in {u.id for u, _ in found}:  # may have left, or lost the right, since
        people = [int(doc.approver_id or 0)]
    since = doc.submitted_at.strftime("%d/%m/%Y") if doc.submitted_at else ""
    notify(
        session,
        people,
        kind="docstudio.review",
        title=f"{'Nhắc: ' if again else ''}{KIND[doc.kind]} chờ bạn duyệt: {doc.title}",
        body=f"Đã chờ từ {since}." if again else None,
        link=link(doc),
        tone="warn" if again else "info",
        actor_id=actor_id,
        ref=f"biz_doc:{doc.id}",
    )


def decided(session: Session, doc: BizDoc, *, actor_id: int, note: str | None = None) -> None:
    """Its writers hear what the approver decided."""
    ok = doc.status == "approved"
    notify(
        session,
        [doc.submitted_by, doc.requested_by],
        kind="docstudio.decided",
        title=f"{KIND[doc.kind]} {'đã được duyệt' if ok else 'bị trả lại'}: {doc.title}",
        body=note,
        link=link(doc),
        tone="good" if ok else "warn",
        actor_id=actor_id,
        ref=f"biz_doc:{doc.id}",
    )


def workdays_after(start: datetime, days: int, tz: str) -> datetime:
    """The same hour, that many working days (Monday to Friday) later."""
    at = start.astimezone(ZoneInfo(tz))
    while days > 0:
        at += timedelta(days=1)
        if at.weekday() < 5:
            days -= 1
    return at


def remind(session: Session, settings: Settings, now: datetime) -> int:
    """Asks again about what has waited too long, and again after as long."""
    limits = {r.business_project_id: r.remind_days for r in session.scalars(select(BizSettings))}
    waiting = session.execute(
        select(BizDoc.id, BizDoc.business_project_id, BizDoc.reminded_at, BizDoc.submitted_at)
        .where(BizDoc.status == "review", BizDoc.submitted_at.is_not(None))
        .order_by(BizDoc.id)
    ).all()
    sent = 0
    for doc_id, bp_id, reminded, submitted in waiting:
        days = limits.get(bp_id, REMIND_DAYS)
        since = reminded or submitted
        if not days or since is None:
            continue
        if workdays_after(since, days, settings.report_tz) > now:
            continue
        doc = session.scalar(
            select(BizDoc)
            .where(BizDoc.id == doc_id, BizDoc.status == "review")
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        if doc is not None and doc.reminded_at == reminded:
            waits(session, settings, doc, actor_id=None, again=True)
            doc.reminded_at = now
            sent += 1
        session.commit()  # one at a time: nobody waits on the others
    return sent


def remind_job() -> int:
    """Scheduler entry (hourly, working hours)."""
    from app.admin_settings import with_overrides
    from app.config import get_settings
    from app.db import get_sessionmaker

    with get_sessionmaker()() as session:
        sent = remind(session, with_overrides(session, get_settings()), datetime.now(UTC))
    if sent:
        log.info("docstudio approvals reminded", extra={"count": sent})
    return sent
