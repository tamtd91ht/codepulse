"""Data retention (docs/specs/11): after RETENTION_DAYS, drop code excerpts and raw GitLab
payloads; reviews, findings and aggregated metrics stay (review history is never deleted).
Evidence packs (docs/specs/20 §11) keep their month and status, but their notes and items go
after EVIDENCE_RETENTION_MONTHS. In-app notifications (docs/specs/24) go after
INBOX_KEEP_DAYS, the MCP call log (docs/specs/26 §13.1) after MCP_CALLS_KEEP_DAYS, Stetho's
conversations (docs/specs/28 §9) after 30 days, presence stretches (docs/specs/33) after
app.presence.KEEP_DAYS, DocStudio's unsent screenshots after a day (docs/specs/35)."""

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.models import (
    EvidenceItem,
    EvidencePack,
    McpCall,
    RawGitlab,
    Review,
    ReviewFinding,
    UserNotification,
)

log = logging.getLogger(__name__)

INBOX_KEEP_DAYS = 180
MCP_CALLS_KEEP_DAYS = 180


@dataclass
class PurgeResult:
    excerpts_cleared: int
    raw_rows_deleted: int
    evidence_cleared: int = 0
    notifications_deleted: int = 0
    mcp_calls_deleted: int = 0
    stetho_conversations_deleted: int = 0
    presence_segments_deleted: int = 0
    docstudio_images_deleted: int = 0


def _months_before(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 - months
    return date(index // 12, index % 12 + 1, 1)


def purge(
    session: Session,
    retention_days: int,
    now: datetime | None = None,
    evidence_months: int | None = None,
) -> PurgeResult:
    cutoff = (now or datetime.now(UTC)) - timedelta(days=retention_days)
    old_reviews = select(Review.id).where(Review.finished_at < cutoff)
    excerpts = session.execute(
        update(ReviewFinding)
        .where(ReviewFinding.review_id.in_(old_reviews), ReviewFinding.code_excerpt.is_not(None))
        .values(code_excerpt=None)
    )
    raw = session.execute(delete(RawGitlab).where(RawGitlab.fetched_at < cutoff))
    evidence_cleared = 0
    if evidence_months is not None:
        oldest = _months_before((now or datetime.now(UTC)).date(), evidence_months)
        old_packs = select(EvidencePack.id).where(EvidencePack.period_start < oldest)
        session.execute(delete(EvidenceItem).where(EvidenceItem.pack_id.in_(old_packs)))
        cleared = session.execute(
            update(EvidencePack)
            .where(
                EvidencePack.period_start < oldest,
                (EvidencePack.self_notes.is_not(None))
                | (EvidencePack.lead_notes.is_not(None))
                | (EvidencePack.goals_next.is_not(None))
                | (EvidencePack.ai_draft.is_not(None)),
            )
            .values(self_notes=None, lead_notes=None, goals_next=None, ai_draft=None)
        )
        evidence_cleared = int(getattr(cleared, "rowcount", 0) or 0)
    notes = session.execute(
        delete(UserNotification).where(
            UserNotification.created_at
            < (now or datetime.now(UTC)) - timedelta(days=INBOX_KEEP_DAYS)
        )
    )
    calls = session.execute(
        delete(McpCall).where(
            McpCall.created_at < (now or datetime.now(UTC)) - timedelta(days=MCP_CALLS_KEEP_DAYS)
        )
    )
    from app.assistant import history  # lazy: keeps this module light

    conversations = history.purge(session, now)
    from app import presence  # docs/specs/33: stretches older than presence.KEEP_DAYS

    stretches = presence.cleanup(session, now)
    from app.docstudio import jobs as docstudio  # docs/specs/35: screenshots of imports

    images = docstudio.drop_images(session, now)
    result = PurgeResult(
        excerpts_cleared=int(getattr(excerpts, "rowcount", 0) or 0),
        raw_rows_deleted=int(getattr(raw, "rowcount", 0) or 0),
        evidence_cleared=evidence_cleared,
        notifications_deleted=int(getattr(notes, "rowcount", 0) or 0),
        mcp_calls_deleted=int(getattr(calls, "rowcount", 0) or 0),
        stetho_conversations_deleted=conversations,
        presence_segments_deleted=stretches,
        docstudio_images_deleted=images,
    )
    log.info("retention purge", extra={"cutoff": cutoff.isoformat(), **result.__dict__})
    return result


def purge_job() -> dict[str, int]:
    """Scheduler entry point (daily)."""
    from app.config import get_settings
    from app.db import get_sessionmaker

    with get_sessionmaker()() as session, session.begin():
        settings = get_settings()
        result = purge(
            session, settings.retention_days, evidence_months=settings.evidence_retention_months
        )
    return result.__dict__
