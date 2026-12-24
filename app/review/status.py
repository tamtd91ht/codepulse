"""Review status transitions shared by the webhook handler and the review worker."""

from collections.abc import Iterable

from sqlalchemy import ColumnElement, and_, exists, or_, select, update
from sqlalchemy.orm import Session

from app.models import FindingDispute, MergeRequest, Project, Review, ReviewFinding

ACTIVE_REVIEW_STATUSES = ("queued", "running", "done")


def supersede_mr_reviews(session: Session, project: Project, iid: int, head_sha: str) -> int:
    """New push to an MR: earlier reviews are kept for history but marked superseded."""
    mr_id = session.scalar(
        select(MergeRequest.id).where(
            MergeRequest.project_id == project.id, MergeRequest.iid == iid
        )
    )
    if mr_id is None:
        return 0
    result = session.execute(
        update(Review)
        .where(
            Review.target_type == "mr",
            Review.mr_id == mr_id,
            Review.reviewed_sha != head_sha,
            Review.status.in_(ACTIVE_REVIEW_STATUSES),
        )
        .values(status="superseded")
    )
    return int(getattr(result, "rowcount", 0) or 0)


SEVERE = ("critical", "high")


def reported_severity(session: Session, finding: ReviewFinding) -> str:
    """What the review reported, before any dispute decided `lowered`: the rules about how far
    a finding may be lowered look at this, however many steps it takes."""
    first = session.scalar(
        select(FindingDispute.severity_before)
        .where(
            FindingDispute.finding_id == finding.id,
            FindingDispute.decision == "lowered",
            FindingDispute.severity_before.is_not(None),
        )
        .order_by(FindingDispute.id)
        .limit(1)
    )
    return str(first or finding.severity)


def severe_or_lowered() -> ColumnElement[bool]:
    """SQL: the finding is critical / high now, or was reported so and lowered by a dispute."""
    return or_(
        ReviewFinding.severity.in_(SEVERE),
        exists().where(
            FindingDispute.finding_id == ReviewFinding.id,
            FindingDispute.decision == "lowered",
            FindingDispute.severity_before.in_(SEVERE),
        ),
    )


def lowered_from_severe(session: Session, finding_ids: Iterable[int]) -> set[int]:
    """Findings the review reported critical / high that a dispute decided `lowered`
    (docs/specs/36 §3): still open, still to fix, so their author may still ask to close them
    though they now stand below high."""
    ids = list(finding_ids)
    if not ids:
        return set()
    return set(
        session.scalars(
            select(FindingDispute.finding_id).where(
                FindingDispute.finding_id.in_(ids),
                FindingDispute.decision == "lowered",
                FindingDispute.severity_before.in_(SEVERE),
            )
        )
    )


def mark_fixed_findings(session: Session, mr_id: int, latest_review_id: int) -> list[int]:
    """docs/specs/08: a critical/high finding is fixed once a later review of the same MR no
    longer reports its fingerprint. Returns the ids it fixed (their authors are told)."""
    still_present = select(ReviewFinding.fingerprint).where(
        ReviewFinding.review_id == latest_review_id, ReviewFinding.fingerprint.is_not(None)
    )
    earlier = select(Review.id).where(
        Review.target_type == "mr", Review.mr_id == mr_id, Review.id != latest_review_id
    )
    result = session.execute(
        update(ReviewFinding)
        .where(
            ReviewFinding.review_id.in_(earlier),
            ReviewFinding.severity.in_(SEVERE),
            ReviewFinding.status == "open",
            ReviewFinding.fingerprint.not_in(still_present),
        )
        .values(status="fixed")
        .returning(ReviewFinding.id)
        .execution_options(synchronize_session=False)
    )
    fixed = [int(i) for i in result.scalars()]
    # Recorded like any other closing: "Đóng finding" and the review page must say it was
    # closed, not show only an older refused request (user report 2026-11-04).
    record_closings(
        session,
        fixed,
        closed_as="fixed",
        reason="Finding đã sửa: lần push mới của MR không còn báo lỗi này.",
        review_id=latest_review_id,
    )
    return fixed


# A decision on a finding that holds for the same finding (fingerprint: file, category, code,
# title) re-reported by another review of the same MR or commit: a new push or a rerun reports
# it again as a new row, and the decision must not have to be made twice (user report
# 2026-11-04: "khiếu nại đã duyệt nhưng finding chưa đóng"). `fixed` is not carried: a finding
# reported again was not fixed.
CARRIED = ("false_positive", "accepted_risk")


def _same_target(review: Review) -> ColumnElement[bool]:
    if review.mr_id is not None:
        return and_(Review.target_type == "mr", Review.mr_id == review.mr_id)
    return and_(Review.target_type == "commit", Review.commit_sha == review.commit_sha)


def carry_decision(session: Session, finding: ReviewFinding) -> list[int]:
    """The finding was decided wrong (an accepted dispute, closed as "finding sai") or an
    accepted risk (lowered): its copies still open in the other reviews of the same MR / commit
    get the same status (and lowered severity). Returns the ids of the reviews changed, for the
    caller to re-score."""
    if finding.status not in CARRIED or not finding.fingerprint or finding.review_id is None:
        return []
    review = session.get(Review, finding.review_id)
    if review is None:
        return []
    values: dict[str, str] = {"status": finding.status}
    if finding.status == "accepted_risk":
        values["severity"] = finding.severity
    result = session.execute(
        update(ReviewFinding)
        .where(
            ReviewFinding.fingerprint == finding.fingerprint,
            ReviewFinding.status == "open",
            ReviewFinding.id != finding.id,
            ReviewFinding.review_id.in_(select(Review.id).where(_same_target(review))),
        )
        .values(**values)
        .returning(ReviewFinding.id, ReviewFinding.review_id)
        # "fetch": copies already loaded in this session see the new status, or the re-score
        # that follows would read them as still open.
        .execution_options(synchronize_session="fetch")
    )
    rows = result.all()
    record_closings(
        session,
        [int(fid) for fid, _rid in rows],
        closed_as=finding.status,
        reason=f"Finding {DECIDED_AS[finding.status]} (quyết định ở finding #{finding.id}, "
        "cùng lỗi ở review khác của thay đổi này).",
    )
    return sorted({int(rid) for _fid, rid in rows if rid is not None})


# A close request still waiting is moot once its finding was decided another way: it is closed
# with that decision, so the page never shows "chưa đủ điều kiện đóng" next to "không phải lỗi"
# (user report 2026-11-04). `checking` belongs to its worker (run token), never swept.
WAITING = ("pending", "proposed", "unmet", "failed", "awaiting_merge")
DECIDED_AS = {
    "false_positive": "được duyệt là không phải lỗi",
    "accepted_risk": "được chấp nhận rủi ro",
    "fixed": "đã được sửa",
}


def record_closings(
    session: Session,
    finding_ids: Iterable[int],
    *,
    closed_as: str,
    reason: str,
    review_id: int | None = None,
    decided_by: int | None = None,
) -> None:
    """Findings closed by the system (a new push no longer reports them, a decision carried
    from the same finding elsewhere): a waiting request of theirs is closed with it, the others
    get a closing row of their own (kind "auto"), so every closing leaves a record."""
    ids = list(finding_ids)
    if not ids:
        return
    from datetime import UTC, datetime

    from app.models import FindingClosure

    waiting = set(
        session.scalars(
            select(FindingClosure.finding_id).where(
                FindingClosure.finding_id.in_(ids), FindingClosure.status.in_(WAITING)
            )
        )
    )
    settle_open_requests(
        session, sorted(waiting), closed_as=closed_as, reason=reason, decided_by=decided_by
    )
    now = datetime.now(UTC)
    session.add_all(
        FindingClosure(
            finding_id=fid,
            kind="auto",
            status="closed",
            closed_as=closed_as,
            review_id=review_id,
            reason=reason[:1000],
            decided_by=decided_by,
            decided_at=now,
        )
        for fid in ids
        if fid not in waiting
    )
    session.flush()


def settle_open_requests(
    session: Session,
    finding_ids: Iterable[int],
    *,
    closed_as: str,
    reason: str,
    decided_by: int | None = None,
) -> int:
    """Close the waiting requests of these findings as `closed_as`; returns how many."""
    ids = list(finding_ids)
    if not ids or closed_as not in DECIDED_AS:
        return 0
    from datetime import UTC, datetime

    from app.models import FindingClosure

    result = session.execute(
        update(FindingClosure)
        .where(FindingClosure.finding_id.in_(ids), FindingClosure.status.in_(WAITING))
        .values(
            status="closed",
            closed_as=closed_as,
            reason=reason[:1000],
            decided_by=decided_by,
            decided_at=datetime.now(UTC),
        )
        .execution_options(synchronize_session="fetch")
    )
    return int(getattr(result, "rowcount", 0) or 0)


def carry_severity(session: Session, finding: ReviewFinding) -> list[int]:
    """The finding was lowered and stays open (a dispute decided `lowered`, docs/specs/36 §3):
    its copies still open in the other reviews of the same MR / commit take the lower severity,
    never a higher one. Returns the ids of the reviews changed, for the caller to re-score."""
    if finding.status != "open" or not finding.fingerprint or finding.review_id is None:
        return []
    review = session.get(Review, finding.review_id)
    if review is None:
        return []
    rank = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
    above = [s for s, n in rank.items() if n > rank.get(finding.severity, 4)]
    if not above:
        return []
    result = session.execute(
        update(ReviewFinding)
        .where(
            ReviewFinding.fingerprint == finding.fingerprint,
            ReviewFinding.status == "open",
            ReviewFinding.severity.in_(above),
            ReviewFinding.id != finding.id,
            ReviewFinding.review_id.in_(select(Review.id).where(_same_target(review))),
        )
        .values(severity=finding.severity)
        .returning(ReviewFinding.review_id)
        .execution_options(synchronize_session="fetch")
    )
    return sorted({int(rid) for rid in result.scalars() if rid is not None})


def yield_system_proposal(session: Session, finding_id: int) -> int:
    """A proposal of the nightly re-scan (docs/specs/36 §4) gives way to what the author does
    with the finding themselves (their own close request, a dispute): it has no requester to
    withdraw it, and it holds the finding's one in-flight slot. `cancelled`, not `rejected`:
    nobody refused it."""
    from datetime import UTC, datetime

    from app.models import FindingClosure

    result = session.execute(
        update(FindingClosure)
        .where(
            FindingClosure.finding_id == finding_id,
            FindingClosure.via == "system",
            FindingClosure.status == "proposed",
        )
        .values(
            status="cancelled",
            decided_at=datetime.now(UTC),
            reason="Tác giả đã tự gửi yêu cầu đóng hoặc khiếu nại cho finding này.",
        )
        .execution_options(synchronize_session="fetch")
    )
    return int(getattr(result, "rowcount", 0) or 0)


def decided_before(session: Session, review: Review) -> dict[str, tuple[str, str]]:
    """fingerprint -> (status, severity) of the findings already decided wrong / accepted in
    the other reviews of this MR / commit: a new review applies them to what it reports again.
    The newest decision wins."""
    rows = session.execute(
        select(ReviewFinding.fingerprint, ReviewFinding.status, ReviewFinding.severity)
        .join(Review, Review.id == ReviewFinding.review_id)
        .where(
            _same_target(review),
            Review.id != review.id,
            ReviewFinding.status.in_(CARRIED),
            ReviewFinding.fingerprint.is_not(None),
        )
        .order_by(ReviewFinding.id)
    ).all()
    out = {str(fp): (str(status), str(severity)) for fp, status, severity in rows}
    # A dispute answered by lowering the finding (it stays open): reported again by a new push,
    # it keeps the lower severity instead of having to be disputed again.
    from app.models import FindingDispute

    lowered = session.execute(
        select(ReviewFinding.fingerprint, FindingDispute.severity_after)
        .join(FindingDispute, FindingDispute.finding_id == ReviewFinding.id)
        .join(Review, Review.id == ReviewFinding.review_id)
        .where(
            _same_target(review),
            Review.id != review.id,
            FindingDispute.decision == "lowered",
            FindingDispute.severity_after.is_not(None),
            ReviewFinding.fingerprint.is_not(None),
        )
        .order_by(FindingDispute.id)
    ).all()
    for fp, severity in lowered:
        out.setdefault(str(fp), ("open", str(severity)))
    return out


def carry_all(session: Session, findings: Iterable[ReviewFinding]) -> set[int]:
    """`carry_decision` for many decided findings (the one-off repair of the data from before
    this rule, `python -m app.cli findings carry-decisions`)."""
    changed: set[int] = set()
    for finding in findings:
        changed.update(carry_decision(session, finding))
    return changed
