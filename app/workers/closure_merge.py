"""Close requests waiting for their commits to reach the default branch (docs/specs/36 §3, user
2026-12-24: "chờ hợp nhất", replacing "a fix on any branch closes").

`closure_jobs.run_close_request` leaves such a request `awaiting_merge` without asking the model.
Every TICK_MIN minutes this job asks GitLab, for the requests it looked at longest ago, whether
every commit named is now in the default branch's history. When it is, the check is started as
if a decider had pressed "Chạy review" (no actor, audited `auto`). A request still waiting after
GIVE_UP_DAYS is withdrawn with the reason: it holds the finding's one in-flight slot.

Nothing here calls a model; the check it starts counts toward the month's LLM budget, and is not
started once that budget is spent (tried again at the next tick).
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.admin_settings import monthly_budget_usd, with_overrides
from app.api.audit import audit
from app.collector.gitlab.client import GitLabError
from app.collector.sync import ClientFactory, client_factory
from app.config import Settings, get_settings
from app.crypto import secret_box
from app.db import get_sessionmaker
from app.models import Connection, FindingClosure, Review, ReviewFinding

log = logging.getLogger(__name__)

TICK_MIN = 10
BATCH = 40  # requests looked at per tick, the ones not looked at for longest first
GIVE_UP_DAYS = 30


def _budget_spent(session: Session, settings: Settings, now: datetime) -> bool:
    budget = monthly_budget_usd(session, settings)
    if budget <= 0:
        return False
    from app.workers.knowledge_jobs import month_spend_usd  # lazy: heavy module

    return month_spend_usd(session, now) >= budget


def watch_merges(
    session: Session,
    make_client: ClientFactory,
    queue: Any,
    settings: Settings,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, int]:
    """One tick; returns how many requests were started, given up, and still wait."""
    now = clock()
    rows = session.scalars(
        select(FindingClosure)
        .where(FindingClosure.status == "awaiting_merge")
        .order_by(FindingClosure.merge_checked_at.asc().nulls_first(), FindingClosure.id)
        .limit(BATCH)
    ).all()
    out = {"started": 0, "given_up": 0, "waiting": 0}
    spent: list[bool] = []

    def budget() -> bool:
        if not spent:
            spent.append(_budget_spent(session, settings, now))
        return spent[0]

    for closure in rows:
        closure_id = closure.id
        try:
            out[_look(session, closure, make_client, queue, now, budget)] += 1
        except Exception:  # one row never stops the others, nor keeps the head of the line
            log.exception("merge watch: row failed", extra={"closure_id": closure_id})
            session.rollback()
            _stamp(session, closure_id, now)
            out["waiting"] += 1
    return out


def _stamp(session: Session, closure_id: int, now: datetime) -> None:
    session.execute(
        update(FindingClosure)
        .where(FindingClosure.id == closure_id, FindingClosure.status == "awaiting_merge")
        .values(merge_checked_at=now)
        .execution_options(synchronize_session=False)
    )
    session.commit()


def _look(
    session: Session,
    closure: FindingClosure,
    make_client: ClientFactory,
    queue: Any,
    now: datetime,
    budget_spent: Callable[[], bool],
) -> str:
    """One waiting request: "started", "given_up" or "waiting"."""
    from app.api.routers.closures import start_check  # lazy: the router imports half the app
    from app.workers.closure_jobs import _on_default, _repo

    finding = session.get(ReviewFinding, closure.finding_id)
    review = session.get(Review, finding.review_id) if finding and finding.review_id else None
    project = _repo(session, review) if review else None
    connection = session.get(Connection, project.connection_id) if project else None
    closure_id, shas = closure.id, list(closure.shas)
    if finding is None or finding.status != "open" or project is None or connection is None:
        # Closed another way, or its repo is gone: nothing to wait for.
        _leave(session, closure_id, "cancelled", "Finding không còn mở hoặc repo không còn.")
        return "given_up"
    # From when it was sent: a re-run back into the wait does not restart the count.
    if now - closure.created_at > timedelta(days=GIVE_UP_DAYS):
        _leave(
            session,
            closure_id,
            "cancelled",
            f"Commit chưa vào nhánh mặc định sau {GIVE_UP_DAYS} ngày; gửi lại yêu cầu khi "
            "đã hợp nhất.",
        )
        return "given_up"
    external_id, ref = project.external_id, project.default_branch or "HEAD"
    session.commit()  # nothing open while GitLab answers
    try:
        with make_client(connection) as client:
            merged = bool(shas) and all(
                _on_default(client, external_id, sha, ref) is True for sha in shas
            )
    except GitLabError as exc:
        log.warning(
            "merge watch: gitlab", extra={"closure_id": closure_id, "error": str(exc)[:200]}
        )
        merged = False
    if merged and not budget_spent():
        try:
            # Only from the wait: a decider's run that ended meanwhile is left as it is.
            start_check(session, closure, queue, None, frm=("awaiting_merge",))
            return "started"
        except HTTPException as exc:  # left as it is: tried again at the next tick
            session.rollback()
            log.info(
                "merge watch: check not started",
                extra={"closure_id": closure_id, "error": str(exc.detail)[:200]},
            )
    _stamp(session, closure_id, now)
    return "waiting"


def _leave(session: Session, closure_id: int, status: str, reason: str) -> None:
    done = session.execute(
        update(FindingClosure)
        .where(FindingClosure.id == closure_id, FindingClosure.status == "awaiting_merge")
        .values(status=status, reason=reason, decided_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )
    if getattr(done, "rowcount", 0):
        audit(session, None, "finding.close_request.merge_wait_ended", f"closure:{closure_id}")
    session.commit()


def watch_merges_job() -> None:
    """Scheduler entry: runs in the scheduler process (a few GitLab reads, no model)."""
    from rq import Queue

    from app.db import get_redis

    settings = get_settings()
    with get_sessionmaker()() as session:
        tuned = with_overrides(session, settings)
        session.commit()
        try:
            queue = Queue("default", connection=get_redis())
            done = watch_merges(session, client_factory(secret_box()), queue, tuned)
            if done["started"] or done["given_up"]:
                log.info("merge watch", extra=done)
        except Exception:
            log.exception("merge watch failed")
            session.rollback()
