"""What DocStudio's background work is really doing (docs/specs/35 §11).

A row says `queued` or `writing` from the database; the job itself lives in Redis. A worker
killed half-way (a deploy, the machine out of memory) leaves the row as it was, so a screen that
trusts the row alone shows "đang xử lý" for ever. Here each row is matched with its job: waiting
(and behind how many), working (its worker beats every 30 s), or lost. `sweep_job`, every minute,
ends the rows whose job is lost, so they can be run again."""

import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from redis import Redis
from rq import Queue
from rq.job import Job
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.docstudio import jobs, reading
from app.models import BizCaseRun, BizDoc, BizImport, BizSource, BizSourceVersion

log = logging.getLogger(__name__)

SWEEP_MIN = 1
GRACE = timedelta(minutes=2)  # a row is committed just before its job is queued
BEAT_LOST = timedelta(minutes=3)  # a worker beats every 30 s while its job runs
BATCH = 200
STRAY_PAUSE_S = 5.0
SERVED_KEPT_S = 10.0  # every open screen asks every 4 s
WAITING, WORKING, LOST, UNKNOWN = "waiting", "working", "lost", "unknown"
STOPPED = "Bị dừng giữa chừng (máy chủ khởi động lại, hết bộ nhớ hoặc quá thời gian)"


@dataclass(frozen=True)
class Look:
    state: str
    ahead: int | None = None  # jobs before it in its queue
    beat_at: datetime | None = None
    stray: bool = False  # "queued" but in no queue: being taken this instant, or lost


Looker = Callable[[Iterable[str]], dict[str, Look]]


def _aware(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def _look(job: Job | None, now: datetime) -> Look:
    if job is None:
        return Look(LOST)
    state = str(getattr(job.get_status(refresh=False), "value", ""))
    if state == "started":
        beat = _aware(job.last_heartbeat) or _aware(job.started_at)
        lost = beat is not None and now - beat > BEAT_LOST
        return Look(LOST if lost else WORKING, beat_at=beat)
    if state == "queued":
        ahead = job.get_position()
        return Look(WAITING, ahead=ahead, stray=ahead is None)
    if state in ("deferred", "scheduled"):
        return Look(WAITING)
    return Look(LOST)  # finished, failed, stopped, cancelled: nothing will move the row


def look(redis: Redis, job_ids: Iterable[str], now: datetime | None = None) -> dict[str, Look]:
    """The jobs as Redis knows them. Raises when Redis cannot be read: nothing is lost then."""
    ids = list(dict.fromkeys(job_ids))
    if not ids:
        return {}
    now = now or datetime.now(UTC)
    found = Job.fetch_many(ids, connection=redis)
    return {i: _look(job, now) for i, job in zip(ids, found, strict=True)}


def looker(queue: Any) -> Looker:
    """For a request: never fails, an unreadable queue is `unknown`."""

    def one(job_ids: Iterable[str]) -> dict[str, Look]:
        ids = list(job_ids)
        if isinstance(queue, Queue):
            try:
                return look(queue.connection, ids)
            except Exception:
                log.warning("docstudio queue not readable", exc_info=True)
        return {i: Look(UNKNOWN) for i in ids}

    return one


def together(looks: Iterable[Look]) -> Look:
    """Several jobs that may each do the work: lost only when all of them are."""
    seen = list(looks)
    return next((s for s in seen if s.state != LOST), seen[0] if seen else Look(LOST))


_served: dict[str, tuple[float, bool]] = {}


def served(queue: Any, tier_name: str) -> bool | None:
    """Whether a live worker takes jobs of this tier; None when that cannot be known."""
    from app.health import live_workers
    from app.workers.queues import tier

    if not isinstance(queue, Queue):
        return None
    kept = _served.get(tier_name)
    if kept is not None and time.monotonic() - kept[0] < SERVED_KEPT_S:
        return kept[1]
    try:
        workers = live_workers(queue.connection)
    except Exception:
        return None
    up = any(tier(name) == tier_name for w in workers for name in w.queue_names())
    _served[tier_name] = (time.monotonic(), up)
    return up


def stopped_at(progress: dict[str, Any] | None) -> str:
    """Where it stopped, for the message: " khi mới xong 1/4 phần"."""
    said = progress or {}
    total = int(said.get("total") or 0)
    if said.get("step") != "ai" or total < 2:
        return ""
    return f" khi mới xong {min(int(said.get('done') or 0), total)}/{total} phần"


def sweep(
    session: Session,
    looks: Looker,
    now: datetime | None = None,
    pause: Callable[[float], None] = time.sleep,
) -> dict[str, int]:
    """End what lost its job. The rows are read before Redis and each is changed only while it is
    still that run (`requested_at`, an active status), so one that finished meanwhile is left."""
    now = now or datetime.now(UTC)
    cutoff = now - GRACE
    imports = session.execute(
        select(BizImport.id, BizImport.requested_at, BizImport.progress)
        .where(BizImport.status.in_(jobs.IMPORT_ACTIVE), BizImport.requested_at < cutoff)
        .order_by(BizImport.id)
        .limit(BATCH)
    ).all()
    docs = session.execute(
        select(BizDoc.id, BizDoc.requested_at)
        .where(BizDoc.status.in_(jobs.DOC_ACTIVE), BizDoc.requested_at < cutoff)
        .order_by(BizDoc.id)
        .limit(BATCH)
    ).all()
    helps = session.execute(
        select(BizCaseRun.id, BizCaseRun.requested_at)
        .where(BizCaseRun.status.in_(jobs.DOC_ACTIVE), BizCaseRun.requested_at < cutoff)
        .order_by(BizCaseRun.id)
        .limit(BATCH)
    ).all()
    reads = list(
        session.scalars(
            select(BizSourceVersion.id)
            .where(BizSourceVersion.state == "queued", BizSourceVersion.created_at < cutoff)
            .order_by(BizSourceVersion.id)
            .limit(BATCH)
        )
    )
    asked = session.execute(
        # A new text given while the first is looked at has no job of its own: any version counts.
        select(BizSource.id, func.array_agg(BizSourceVersion.id))
        .join(BizSourceVersion, BizSourceVersion.source_id == BizSource.id)
        .where(BizSource.suggestion["status"].astext == "queued", BizSource.updated_at < cutoff)
        .group_by(BizSource.id)
        .order_by(BizSource.id)
        .limit(BATCH)
    ).all()
    session.commit()  # no transaction held while Redis is read
    done = {"imports": 0, "docs": 0, "sources": 0, "suggestions": 0}
    wanted = [
        *(jobs.job_id("biz-import", i, at) for i, at, _ in imports),
        *(jobs.job_id("biz-doc", i, at) for i, at in docs),
        *(jobs.job_id("biz-assist", i, at) for i, at in helps),
        *(reading.job_id(v) for v in [*reads, *(v for _, ids in asked for v in ids)]),
    ]
    if not wanted:
        return done
    try:
        found = looks(wanted)
        stray = [i for i, seen in found.items() if seen.stray]
        if stray:  # a worker takes a job in an instant: still in no queue later, nobody has it
            pause(STRAY_PAUSE_S)
            found |= {i: Look(LOST) if s.stray else s for i, s in looks(stray).items()}
    except Exception as exc:
        log.warning("docstudio sweep skipped: queue not readable", extra={"error": repr(exc)})
        return done

    def lost(job_id: str) -> bool:
        return found[job_id].state == LOST

    for import_id, at, progress in imports:
        if lost(jobs.job_id("biz-import", import_id, at)):
            done["imports"] += jobs.move(
                session,
                BizImport,
                import_id,
                at,
                "failed",
                jobs.IMPORT_ACTIVE,
                error=f"{STOPPED}{stopped_at(progress)}. Nguồn vẫn còn; bấm Chạy lại.",
                finished_at=now,
            )
    for doc_id, at in docs:
        if lost(jobs.job_id("biz-doc", doc_id, at)):
            done["docs"] += jobs.move(
                session,
                BizDoc,
                doc_id,
                at,
                "failed",
                jobs.DOC_ACTIVE,
                error=f"{STOPPED}. Bấm Sinh lại.",
                finished_at=now,
            )
    for run_id, at in helps:
        if lost(jobs.job_id("biz-assist", run_id, at)):
            done["docs"] += jobs.move(
                session,
                BizCaseRun,
                run_id,
                at,
                "failed",
                jobs.DOC_ACTIVE,
                error=f"{STOPPED}. Hãy nhờ AI lại.",
                finished_at=now,
            )
    for version_id in reads:
        if lost(reading.job_id(version_id)):
            done["sources"] += reading.settle(
                session, version_id, state="failed", error=f"{STOPPED}; bấm Đọc lại."
            )
    for source_id, version_ids in asked:
        if all(lost(reading.job_id(v)) for v in version_ids):
            reading.no_suggestion(session, source_id)
            done["suggestions"] += 1
    return done


def sweep_job() -> dict[str, int]:
    """Scheduler entry (every SWEEP_MIN minutes)."""
    from app.db import get_redis, get_sessionmaker

    redis = get_redis()
    with get_sessionmaker()() as session:
        done = sweep(session, lambda ids: look(redis, ids))
    if any(done.values()):
        log.warning("docstudio work lost its worker", extra=done)
    return done
