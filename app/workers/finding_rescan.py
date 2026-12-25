"""The nightly re-scan of open critical/high findings (docs/specs/36 §4, task 11.10; user
2026-12-24: one job at 00:00 every day).

A finding stays open until its author asks to close it; many were fixed long ago and nobody
asked. Each night the findings not looked at for longest are compared with the default branch:

1. Free (GitLab only). The change that caused the finding must be on the default branch (a
   merged MR, a commit in its history): otherwise the default branch never held the problem and
   proves nothing. Then the finding's file is read there:
   - the file is gone: a proposal ("file không còn"); it may have moved, so a person confirms;
   - every flagged line of the stored excerpt is still there: still open, nothing to do;
   - some flagged lines are gone: the code changed, the model is asked.
2. Paid, at most RESCAN_MAX_AI a night and never past the month's LLM budget: the same check
   a close request gets (`resolve.check` on the current file), one plain call.

A confident "fixed" with its evidence in the file becomes a close request in the state
`proposed` (`via = system`, no requester, `closed_as = fixed`): it shows in "Chờ duyệt" and the
author's lead, a manager or an admin confirms or refuses it. Nothing is closed here. A finding a
decider refused such a proposal for is not proposed again.
"""

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, exists, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin_settings import monthly_budget_usd, with_overrides
from app.api.audit import audit
from app.collector.gitlab.client import GitLabError
from app.collector.gitlab.diffstat import is_ignored
from app.collector.sync import ClientFactory, client_factory
from app.config import Settings, get_settings
from app.crypto import secret_box
from app.db import get_sessionmaker
from app.models import Connection, FindingClosure, MergeRequest, Review, ReviewFinding
from app.models.review import CLOSURE_OPEN
from app.review.duplicates import settle as settle_duplicates
from app.review.prepare import redact
from app.review.providers import LLMProvider, build_provider
from app.review.resolve import check
from app.workers.closure_jobs import CHECK_COST, _on_default, _repo, gather_sources

log = logging.getLogger(__name__)

SEVERE = ("critical", "high")
MIN_LINE = 8  # a flagged line shorter than this ("}", "else:") says nothing about the code
SPACE = re.compile(r"\s+")
JOB_TIMEOUT = 60 * 60


def flagged_lines(excerpt: str | None) -> list[str]:
    """The added lines of a stored excerpt, whitespace-normalised, without the trivial ones."""
    out: list[str] = []
    for line in (excerpt or "").split("\n"):
        if not line.startswith("+"):
            continue
        text = SPACE.sub(" ", line[1:]).strip()
        if len(text) >= MIN_LINE:
            out.append(text)
    return out


def still_there(excerpt: str | None, text: str) -> bool | None:
    """Every flagged line is still in the file (True), some are gone (False), or the excerpt
    has no line to compare (None). The file is redacted like the excerpt was when stored."""
    wanted = flagged_lines(excerpt)
    if not wanted:
        return None
    have = {SPACE.sub(" ", line).strip() for line in redact(text).split("\n")}
    return all(line in have for line in wanted)


def _merged_mr(session: Session, review: Review, ref: str) -> bool | None:
    """An MR review: its MR was merged into the default branch (an unknown target branch is
    not one). None for a commit review: GitLab is asked (`_on_default`)."""
    if review.mr_id is None:
        return None
    mr = session.get(MergeRequest, review.mr_id)
    return mr is not None and mr.state == "merged" and mr.target_branch == ref


def _copy_refused(session: Session, review: Review, finding: ReviewFinding) -> bool:
    """A system proposal for the same finding in another review of the same MR / commit was
    refused (or confirmed, then opened again): the refusal is about the problem, so it holds
    for every copy of it, not only for the row it was made on."""
    if not finding.fingerprint:
        return False
    same_change = (
        Review.mr_id == review.mr_id
        if review.mr_id is not None
        else Review.commit_sha == review.commit_sha
        if review.commit_sha
        else None
    )
    if same_change is None:
        return False
    return bool(
        session.scalar(
            select(FindingClosure.id)
            .join(ReviewFinding, ReviewFinding.id == FindingClosure.finding_id)
            .join(Review, Review.id == ReviewFinding.review_id)
            .where(
                same_change,
                ReviewFinding.fingerprint == finding.fingerprint,
                ReviewFinding.id != finding.id,
                FindingClosure.via == "system",
                # `closed` is a refusal only where the finding was opened again after it; a
                # copy confirmed fixed and left so says nothing against this one.
                or_(
                    FindingClosure.status == "rejected",
                    and_(FindingClosure.status == "closed", ReviewFinding.status == "open"),
                ),
            )
            .limit(1)
        )
    )


def _candidates(session: Session, settings: Settings, now: datetime) -> list[int]:
    refused = exists().where(
        FindingClosure.finding_id == ReviewFinding.id,
        FindingClosure.via == "system",
        # Refused by a decider, or confirmed and then opened again by an admin: either way a
        # person said the finding is not fixed. (`cancelled`: nobody refused it.)
        FindingClosure.status.in_(("rejected", "closed")),
    )
    in_flight = exists().where(
        FindingClosure.finding_id == ReviewFinding.id, FindingClosure.status.in_(CLOSURE_OPEN)
    )
    return list(
        session.scalars(
            select(ReviewFinding.id)
            .join(Review, Review.id == ReviewFinding.review_id)
            .where(
                ReviewFinding.status == "open",
                ReviewFinding.severity.in_(SEVERE),
                ReviewFinding.file_path.is_not(None),
                Review.status == "done",  # the current round of its target only
                or_(
                    ReviewFinding.rescanned_at.is_(None),
                    ReviewFinding.rescanned_at < now - timedelta(days=settings.rescan_every_days),
                ),
                ~in_flight,
                ~refused,
            )
            .order_by(ReviewFinding.rescanned_at.asc().nulls_first(), ReviewFinding.id)
            .limit(settings.rescan_max_findings)
        )
    )


def _stamp(session: Session, finding_id: int, now: datetime) -> None:
    session.execute(
        update(ReviewFinding)
        .where(ReviewFinding.id == finding_id)
        .values(rescanned_at=now)
        .execution_options(synchronize_session=False)
    )
    session.commit()


def _propose(
    session: Session,
    finding_id: int,
    reason: str,
    evidence: str | None,
    cost: Decimal | None,
    now: datetime,
) -> bool:
    """A system proposal to close as fixed, unless the finding changed or got a request
    meanwhile (the one-in-flight index answers that)."""
    finding = session.get(ReviewFinding, finding_id)
    if finding is None:
        return False
    session.refresh(finding)  # disputed or closed while GitLab and the model answered
    if finding.status != "open":
        return False
    session.add(
        FindingClosure(
            finding_id=finding_id,
            kind="request",
            status="proposed",
            shas=[],
            closed_as="fixed",
            reason=reason[:1000],
            evidence=evidence,
            cost_usd=cost,
            via="system",
        )
    )
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        return False
    audit(session, None, "finding.rescan.propose", f"finding:{finding_id}", auto=True)
    session.commit()
    return True


def rescan_open(
    session: Session,
    make_client: ClientFactory,
    provider: LLMProvider,
    settings: Settings,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, int]:
    """One night; returns what became of the findings it looked at."""
    out = {"looked": 0, "still": 0, "not_on_branch": 0, "proposed": 0, "asked": 0, "skipped": 0}
    if not settings.rescan_enabled or settings.rescan_max_findings <= 0:
        return out
    out["later"] = 0
    now = clock()
    asked = 0
    seen: set[tuple[int | None, str | None, str]] = set()
    for finding_id in _candidates(session, settings, now):
        out["looked"] += 1
        try:
            what, tried = _look(
                session,
                finding_id,
                make_client,
                provider,
                settings,
                now,
                may_ask=asked < settings.rescan_max_ai,
                seen=seen,
            )
        except Exception:  # one finding never stops the night
            log.exception("rescan: finding failed", extra={"finding_id": finding_id})
            session.rollback()
            what, tried = "skipped", False
        # Every attempt counts, answered or not: a model that is down is not asked all night.
        asked += int(tried)
        out["asked"] += int(tried)
        out[what] = out.get(what, 0) + 1
        if what != "later":
            # Left for the night's cap or the budget: not stamped, so it is first in line
            # tomorrow instead of waiting a week behind the ones that were asked.
            _stamp(session, finding_id, now)
    log.info("finding rescan done", extra=out)
    return out


def _budget_spent(session: Session, settings: Settings, now: datetime) -> bool:
    budget = monthly_budget_usd(session, settings)
    if budget <= 0:
        return False
    from app.workers.knowledge_jobs import month_spend_usd  # lazy: heavy module

    return month_spend_usd(session, now) >= budget


def _look(
    session: Session,
    finding_id: int,
    make_client: ClientFactory,
    provider: LLMProvider,
    settings: Settings,
    now: datetime,
    *,
    may_ask: bool,
    seen: set[tuple[int | None, str | None, str]],
) -> tuple[str, bool]:
    """(what became of one finding, whether the model was asked for it)."""
    finding = session.get(ReviewFinding, finding_id)
    review = session.get(Review, finding.review_id) if finding and finding.review_id else None
    project = _repo(session, review) if review else None
    connection = session.get(Connection, project.connection_id) if project else None
    if finding is None or review is None or project is None or connection is None:
        return "skipped", False
    path = finding.file_path or ""
    sensitive = list(settings.sensitive_paths)
    if is_ignored(path, sensitive) or is_ignored(path.rsplit("/", 1)[-1], sensitive):
        return "skipped", False  # never read, so never judged
    if not project.default_branch:
        return "skipped", False  # no branch known to compare with
    ref = project.default_branch
    # The same finding in another review of the same change: looked at once a night.
    copy = (review.mr_id, review.commit_sha, finding.fingerprint or f"#{finding.id}")
    if copy in seen:
        return "skipped", False
    seen.add(copy)
    if _copy_refused(session, review, finding):
        return "skipped", False  # a person already said this one is not fixed
    external_id, repo_path = project.external_id, project.path_with_namespace
    excerpt, commit_sha = finding.code_excerpt, review.commit_sha
    allowed = project.allow_external_llm is not False
    merged = _merged_mr(session, review, ref)
    # Read before the calls below: no transaction is open across GitLab and the model.
    spent = not may_ask or (allowed and _budget_spent(session, settings, now))
    session.commit()
    if merged is False:
        return "not_on_branch", False
    with make_client(connection) as client:
        if merged is None and not (
            commit_sha and _on_default(client, external_id, commit_sha, ref) is True
        ):
            return "not_on_branch", False
        try:
            text: str | None = client.file_raw(external_id, path, ref)
        except GitLabError as exc:
            if getattr(exc, "status_code", None) != 404:
                raise
            text = None
        if text is None:
            # GitLab answers 404 for a missing file, a missing branch and a repo the token no
            # longer sees alike: the file is gone only if the branch still lists files.
            try:
                listed = bool(client.tree_paths(external_id, ref, limit=1))
            except GitLabError:
                listed = False
            if not listed:
                return "skipped", False
            made = _propose(
                session,
                finding_id,
                f"Quét lại định kỳ: file {path} không còn trên nhánh {ref}. File có thể đã "
                "được chuyển chỗ hoặc đổi tên: kiểm lại trước khi xác nhận.",
                None,
                None,
                now,
            )
            return ("proposed" if made else "skipped"), False
        if still_there(excerpt, text) is True:
            return "still", False
        if not allowed:
            return "skipped", False
        if spent:  # the night's cap or the month's budget: tomorrow
            return "later", False
        sources = gather_sources(
            client, external_id, ref, path, "", sensitive, where=f"nhánh {ref}"
        )
    if any(name.endswith("(phần sau)") for name in sources.not_shown):
        # The file was cut: flagged code below the cut would read as "gone". Not judged.
        return "skipped", False
    finding = session.get(ReviewFinding, finding_id)
    if finding is None:
        return "skipped", False
    session.refresh(finding)
    if finding.status != "open":
        return "skipped", False
    session.commit()
    result = check(
        provider,
        repo_path,
        "không có commit: quét lại định kỳ trên nhánh mặc định",
        [],
        [finding],
        sources=sources.shown,
        not_shown=sources.not_shown,
        code_at=f"nhánh {ref}",
    )
    cost: Decimal | None = None
    if result.call is not None:
        paid = round(result.call.cost_usd, 4)
        cost = Decimal(str(paid))
        # Paid whatever comes next: it counts toward the month's budget.
        audit(session, None, CHECK_COST, f"finding:{finding_id}", cost_usd=paid, rescan=True)
        session.commit()
    outcome = result.outcomes[0] if result.outcomes else None
    if outcome is None or outcome.closes_as != "fixed":
        return "still", True
    made = _propose(
        session,
        finding_id,
        f"Quét lại định kỳ trên nhánh {ref}: {outcome.reason}",
        outcome.evidence,
        cost,
        now,
    )
    return ("proposed" if made else "skipped"), True


def rescan_open_job() -> dict[str, int]:
    settings = get_settings()
    with get_sessionmaker()() as session:
        tuned = with_overrides(session, settings)
        session.commit()
        try:
            # docs/specs/37 §3: notes whose open finding is no longer held.
            log.info("duplicate notes settled", extra=settle_duplicates(session, tuned))
        except Exception:  # never the night's scan
            log.exception("duplicate notes: settle failed")
            session.rollback()
        return rescan_open(session, client_factory(secret_box()), build_provider(tuned), tuned)


def enqueue_rescan_job() -> None:
    """From the scheduler: the night's scan runs on a worker (GitLab reads and model calls)."""
    from rq import Queue

    from app.db import get_redis

    Queue("default", connection=get_redis()).enqueue(
        "app.workers.finding_rescan.rescan_open_job", job_timeout=JOB_TIMEOUT
    )
