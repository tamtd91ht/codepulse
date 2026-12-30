"""Dispute flow (docs/specs/01 F11, 09; task 5.2): dispute -> lead decides -> recompute.
Feedback #5 (user 2026-12-18): while pending, the raiser edits or adds to the argument and may
withdraw it (the finding goes back to open); a rejection needs the decider's reason."""

import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.api.access import (
    covers_work,
    review_repo,
    reviews_in_projects,
    sees_work,
    team_reach,
    whole_projects,
    work_scope,
)
from app.api.audit import audit
from app.api.deps import get_queue, get_session
from app.api.schemas import ORM
from app.api.security import Principal, require
from app.collector.sync import Enqueuer
from app.config import Settings, get_settings
from app.models import (
    AuditLog,
    FindingClosure,
    FindingDispute,
    FindingDisputeEvent,
    Review,
    ReviewFinding,
    User,
)
from app.models.review import CLOSURE_OPEN
from app.notifications import inbox
from app.review.references import ASK as ASK_REFERENCE
from app.review.references import missing_reference
from app.review.status import (
    carry_decision,
    carry_severity,
    settle_open_requests,
    yield_system_proposal,
)
from app.scoring.rescore import rescore_copies, rescore_review
from app.scoring.verdict import assess
from app.workers.dispute_jobs import running as ai_running
from app.workers.queues import review_queue

router = APIRouter(tags=["disputes"])
SessionDep = Annotated[Session, Depends(get_session)]
RaisePrincipal = Annotated[Principal, require("dispute.raise")]
ViewPrincipal = Annotated[Principal, require("review.view")]
DecidePrincipal = Annotated[Principal, require("dispute.decide")]
AiCheckPrincipal = Annotated[Principal, require("dispute.ai_check")]


REASON_MAX = 2000  # an argument as first written, or one addition
REASON_TOTAL = 6000  # the argument with every addition (an edit may rewrite all of it)
MAX_EVENTS = 20  # edits and additions of one dispute
NOTIFY_EVERY = timedelta(minutes=10)  # one "updated" notice per dispute per decider at most
REJECT_NOTE_MIN = 10  # a rejection says why (feedback #5)
MAX_REJECTIONS = 3  # of one finding, after which it is not looked at again (docs/specs/37 §10)
AUTO_RERUNS = 5  # paid analyses of one dispute after which an edit starts no new one


RANK = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
Lower = Literal["high", "medium", "low"]


class DisputeIn(BaseModel):
    reason: str = Field(min_length=5, max_length=REASON_MAX)
    # docs/specs/36 §3: the finding is wrong, or only too severe (then `proposed_severity`).
    # "Already fixed" and "accepted risk" are close requests (POST /findings/{id}/close-requests).
    # None: a client from before the kinds; read as "the finding is wrong".
    kind: Literal["not_a_bug", "severity"] | None = None
    proposed_severity: Lower | None = None


class DisputeEditIn(BaseModel):
    """Exactly one: `reason` replaces the argument, `add` appends to it."""

    reason: str | None = Field(default=None, min_length=5, max_length=REASON_TOTAL)
    add: str | None = Field(default=None, min_length=5, max_length=REASON_MAX)


class EvidenceIn(BaseModel):
    add: str = Field(min_length=10, max_length=REASON_MAX)


class DecisionIn(BaseModel):
    # accepted: the finding is wrong, out of the score. lowered: the finding holds at a lower
    # `severity` and stays open. rejected: it stays as it is.
    decision: Literal["accepted", "rejected", "lowered"]
    severity: Lower | None = None
    # When the argument the decider read was last edited (its `reason_edited_at`): a later edit
    # refuses the decision, which would be about text they have not seen.
    seen_edited_at: datetime | None = None
    # The answer the developer reads on their Khiếu nại page and in the notification; required
    # (REJECT_NOTE_MIN characters) to reject.
    note: str | None = Field(default=None, max_length=2000)
    # With a rejection: the evidence that would change it, for the raiser to add.
    needed_evidence: str | None = Field(default=None, max_length=1000)


class DisputeEvent(BaseModel):
    """One step of a dispute's history, oldest first: raised, edited (`body`: the text it
    replaced), added (`body`: what was added), rejected and reopened (`body`: the evidence
    added) as often as it went back, then decided or withdrawn."""

    kind: Literal[
        "raised", "edited", "added", "reopened", "accepted", "rejected", "withdrawn", "lowered"
    ]
    at: datetime | None
    by: str | None
    body: str | None = None


class EarlierDispute(BaseModel):
    """An earlier dispute of the same finding (a new one after a rejection)."""

    id: int
    decision: str | None
    decision_note: str | None
    decided_at: datetime | None


class LastReview(BaseModel):
    """The latest look at a dispute, the AI's or a decider's."""

    at: datetime
    by: Literal["ai", "person"]
    name: str | None = None


class DisputeOut(ORM):
    id: int
    finding_id: int | None
    raised_by: int | None
    reason: str | None
    decision: str | None
    decided_by: int | None
    decided_at: datetime | None
    decision_note: str | None = None
    needed_evidence: str | None = None
    reason_edited_at: datetime | None = None
    kind: str | None = None
    proposed_severity: str | None = None
    severity_before: str | None = None
    severity_after: str | None = None


class DisputeListItem(DisputeOut):
    created_at: datetime | None
    finding_title: str | None
    finding_severity: str | None
    finding_category: str | None
    finding_status: str | None
    finding_file_path: str | None
    finding_line_start: int | None
    review_id: int | None
    raised_by_name: str | None
    decided_by_name: str | None
    # Whether the viewer may decide it now (pending, not their own, `dispute.decide` over it).
    can_decide: bool = False
    # May lower a critical straight to low (`finding.lower_far`).
    can_lower_far: bool = False
    # The AI second look (POST /disputes/{id}/ai-check): for who may decide, and its raiser.
    ai_status: str | None = None
    ai_verdict: str | None = None
    ai_confidence: float | None = None
    ai_reason: str | None = None
    ai_evidence: str | None = None
    # Mechanism, suggested severity, proposed action, one row per claim (docs/specs/36 §3).
    ai_detail: dict[str, Any] | None = None
    ai_finished_at: datetime | None = None
    # The argument changed after the analysis: it looked at the earlier text.
    ai_stale: bool = False
    # The argument says an ADR / accepted risk exists and names none (docs/specs/37 §5).
    missing_reference: bool = False
    can_ai_check: bool = False
    # The raiser's own actions while it is pending (feedback #5).
    can_edit: bool = False
    can_withdraw: bool = False
    # Rejected: the raiser may add evidence and have it looked at again, this many times more.
    can_add_evidence: bool = False
    rounds_left: int = 0
    last_review: LastReview | None = None
    history: list[DisputeEvent] = Field(default_factory=list)
    earlier: list[EarlierDispute] = Field(default_factory=list)
    # Pending, for its raiser: who may decide it (names, a few).
    deciders: list[str] = Field(default_factory=list)


def _review_of(session: Session, finding: ReviewFinding) -> Review:
    review = session.get(Review, finding.review_id) if finding.review_id else None
    if review is None:
        raise HTTPException(404, "review not found")
    return review


def _bp_of(session: Session, dispute: FindingDispute) -> int | None:
    """The dự án of the disputed finding's repo (None: outside every dự án)."""
    finding = session.get(ReviewFinding, dispute.finding_id) if dispute.finding_id else None
    review = session.get(Review, finding.review_id) if finding and finding.review_id else None
    repo = review_repo(session, review) if review else None
    return repo.business_project_id if repo else None


def _sees(session: Session, principal: Principal, dispute: FindingDispute) -> bool:
    """`review.view` on the disputed work: a lead sees a member's dispute only in a dự án
    they are granted (docs/specs/09)."""
    if principal.is_admin or dispute.raised_by == principal.user_id:
        return True
    finding = session.get(ReviewFinding, dispute.finding_id) if dispute.finding_id else None
    review = session.get(Review, finding.review_id) if finding and finding.review_id else None
    repo = review_repo(session, review) if review else None
    return sees_work(principal, dispute.raised_by, repo.business_project_id if repo else None)


def _clear_way(session: Session, finding: ReviewFinding, principal: Principal) -> None:
    """One flow at a time over a finding: a dispute enters only when nothing else is open."""
    # Their own request the check found not good enough gives way: disputing is their answer.
    session.execute(
        update(FindingClosure)
        .where(
            FindingClosure.finding_id == finding.id,
            FindingClosure.status == "unmet",
            FindingClosure.requested_by == principal.user_id,
        )
        .values(status="cancelled", decided_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )
    yield_system_proposal(session, finding.id)  # the re-scan's proposal is nobody's request
    # One flow at a time: a request to close it as fixed is waiting or being checked.
    pending_close = select(FindingClosure.id).where(
        FindingClosure.finding_id == finding.id, FindingClosure.status.in_(CLOSURE_OPEN)
    )
    if session.scalar(pending_close) is not None:
        raise HTTPException(
            409, "finding đang có yêu cầu đóng chờ duyệt hoặc đang kiểm; rút yêu cầu trước"
        )


def _rejections(session: Session, finding_ids: set[int]) -> dict[int, int]:
    """How often each finding's disputes were rejected, over all of them (docs/specs/37 §10)."""
    found: dict[int, int] = {}
    now = select(FindingDispute.finding_id, func.count()).where(
        FindingDispute.finding_id.in_(finding_ids), FindingDispute.decision == "rejected"
    )
    before = (
        select(FindingDispute.finding_id, func.count())
        .join(FindingDisputeEvent, FindingDisputeEvent.dispute_id == FindingDispute.id)
        .where(FindingDispute.finding_id.in_(finding_ids), FindingDisputeEvent.kind == "rejected")
    )
    for query in (now, before):
        for finding_id, n in session.execute(query.group_by(FindingDispute.finding_id)):
            if finding_id is not None:
                found[finding_id] = found.get(finding_id, 0) + int(n)
    return found


def _rounds_left_or_refuse(session: Session, finding_id: int) -> None:
    if _rejections(session, {finding_id}).get(finding_id, 0) >= MAX_REJECTIONS:
        raise HTTPException(
            409, f"finding này đã bị từ chối {MAX_REJECTIONS} lần; hãy trao đổi trực tiếp với lead"
        )


@router.post("/findings/{finding_id}/dispute", response_model=DisputeOut, status_code=201)
def raise_dispute(
    finding_id: int,
    body: DisputeIn,
    principal: RaisePrincipal,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> FindingDispute:
    finding = session.get(ReviewFinding, finding_id)
    if finding is None:
        raise HTTPException(404, "finding not found")
    if _review_of(session, finding).author_user_id != principal.user_id:
        raise HTTPException(403, "only the author of the change can dispute its findings")
    # Two sent at once, or one beside evidence added to the last: the second sees "disputed".
    session.refresh(finding, with_for_update=True)
    if finding.status != "open":
        raise HTTPException(409, f"finding is {finding.status}")
    _clear_way(session, finding, principal)
    _rounds_left_or_refuse(session, finding.id)
    reason = body.reason.strip()
    if len(reason) < 5:
        raise HTTPException(422, "lý do khiếu nại cần ít nhất 5 ký tự (không tính khoảng trắng)")
    if missing_reference(reason):
        raise HTTPException(422, ASK_REFERENCE)  # docs/specs/37 §5
    proposed = body.proposed_severity if body.kind == "severity" else None
    if body.proposed_severity is not None and body.kind != "severity":
        raise HTTPException(422, "mức đề xuất chỉ dùng với khiếu nại sai mức độ")
    if body.kind == "severity":
        if proposed is None:
            raise HTTPException(422, "khiếu nại sai mức độ cần nêu mức đề xuất")
        if RANK[proposed] >= RANK.get(finding.severity, 0):
            raise HTTPException(422, f"mức đề xuất phải thấp hơn mức hiện tại ({finding.severity})")
    dispute = FindingDispute(
        finding_id=finding.id,
        raised_by=principal.user_id,
        reason=reason,
        kind=body.kind,
        proposed_severity=proposed,
    )
    finding.status = "disputed"
    session.add(dispute)
    session.flush()
    audit(session, principal.user_id, "dispute.raise", f"finding:{finding.id}")
    inbox.dispute_raised(session, dispute, settings)
    session.commit()
    return dispute


@router.get("/disputes", response_model=list[DisputeListItem])
def list_disputes(
    principal: ViewPrincipal,
    session: SessionDep,
    # None (the assistant's context): no "who decides" lookup.
    settings: Annotated[Settings | None, Depends(get_settings)],
    pending: bool = True,
    user_id: int | None = None,
    mine: bool = False,
    review_id: int | None = None,
) -> list[dict[str, Any]]:
    """Your own disputes, plus those of the people you lead (all for admins). `user_id`: only
    the disputes that person raised (their member page's log), among those you may see.
    `mine`: only the ones you raised (a lead's own, apart from those they decide).
    `review_id`: only those of one review's findings (the outcome shown on its page)."""
    query = select(FindingDispute).order_by(FindingDispute.id.desc())
    if pending:
        query = query.where(FindingDispute.decision.is_(None))
    if user_id is not None:
        query = query.where(FindingDispute.raised_by == user_id)
    if mine:
        query = query.where(FindingDispute.raised_by == principal.user_id)
    if review_id is not None:
        query = query.where(
            FindingDispute.finding_id.in_(
                select(ReviewFinding.id).where(ReviewFinding.review_id == review_id)
            )
        )
    # In SQL, before the limit (`review.view`): your own; those of the people you lead on
    # reviews of dự án you see; every one in a dự án you manage.
    if (allowed := work_scope(principal, "review.view")) is not None:
        people = team_reach(principal, "review.view")
        managed = whole_projects(principal, "review.view") or set()
        seen: list[ColumnElement[bool]] = [
            FindingDispute.raised_by == principal.user_id,
            and_(FindingDispute.raised_by.in_(people), allowed),
        ]
        if managed:
            seen.append(reviews_in_projects(managed))
        query = (
            query.outerjoin(ReviewFinding, ReviewFinding.id == FindingDispute.finding_id)
            .outerjoin(Review, Review.id == ReviewFinding.review_id)
            .where(or_(*seen))
        )
    rows = list(session.scalars(query.limit(200)))
    batch = _Batch.load(session, rows)
    return [_item(session, principal, d, settings, batch) for d in rows]


def _recompute_for(session: Session, review: Review, settings: Settings) -> None:
    """Re-score the review and re-aggregate the week and month it belongs to."""
    rescore_review(session, review, settings)


class _Batch:
    """A page's histories and earlier disputes in two queries, and each (raiser, dự án)'s
    deciders once, instead of per row."""

    def __init__(self) -> None:
        self.events: dict[int, list[FindingDisputeEvent]] = {}
        self.by_finding: dict[int, list[FindingDispute]] = {}
        self.users: dict[int, User] = {}
        self.rejections: dict[int, int] = {}
        self.deciders: dict[tuple[int, int | None], list[str]] = {}
        self.loaded = False

    @classmethod
    def load(cls, session: Session, rows: list[FindingDispute]) -> "_Batch":
        batch = cls()
        batch.loaded = True
        ids = [d.id for d in rows]
        findings = {d.finding_id for d in rows if d.finding_id is not None}
        if ids:
            for e in session.scalars(
                select(FindingDisputeEvent)
                .where(FindingDisputeEvent.dispute_id.in_(ids))
                .order_by(FindingDisputeEvent.id)
            ):
                batch.events.setdefault(e.dispute_id, []).append(e)
        if findings:
            batch.rejections = _rejections(session, findings)
            for d in session.scalars(
                select(FindingDispute)
                .where(FindingDispute.finding_id.in_(findings))
                .order_by(FindingDispute.id.desc())
            ):
                batch.by_finding.setdefault(d.finding_id or 0, []).append(d)
        actors = {e.actor_id for es in batch.events.values() for e in es if e.actor_id}
        if actors:
            batch.users = {
                u.id: u for u in session.scalars(select(User).where(User.id.in_(actors)))
            }
        return batch


def _name(user: User | None) -> str | None:
    return (user.full_name or user.primary_email) if user else None


def _history(
    session: Session,
    dispute: FindingDispute,
    raiser: User | None,
    decider: User | None,
    batch: "_Batch",
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = [
        {"kind": "raised", "at": dispute.created_at, "by": _name(raiser)}
    ]
    if batch.loaded:
        rows = batch.events.get(dispute.id, [])
        actors = batch.users
    else:
        rows = list(
            session.scalars(
                select(FindingDisputeEvent)
                .where(FindingDisputeEvent.dispute_id == dispute.id)
                .order_by(FindingDisputeEvent.id)
            )
        )
        ids = {r.actor_id for r in rows if r.actor_id}
        actors = {u.id: u for u in session.scalars(select(User).where(User.id.in_(ids)))}
    events += [
        {
            "kind": r.kind,
            "at": r.created_at,
            "by": _name(actors.get(r.actor_id or 0)),
            "body": r.body,
        }
        for r in rows
    ]
    if dispute.decision in ("accepted", "rejected", "withdrawn", "lowered"):
        events.append(
            {
                "kind": dispute.decision,
                "at": dispute.decided_at,
                "by": _name(decider),
                "body": dispute.decision_note,
            }
        )
    return events


def _earlier(session: Session, dispute: FindingDispute, batch: "_Batch") -> list[dict[str, Any]]:
    if dispute.finding_id is None:
        return []
    if batch.loaded:
        same = batch.by_finding.get(dispute.finding_id, [])
        rows = [d for d in same if d.id < dispute.id][:5]
    else:
        rows = list(
            session.scalars(
                select(FindingDispute)
                .where(
                    FindingDispute.finding_id == dispute.finding_id,
                    FindingDispute.id < dispute.id,
                )
                .order_by(FindingDispute.id.desc())
                .limit(5)
            )
        )
    return [
        {
            "id": d.id,
            "decision": d.decision,
            "decision_note": d.decision_note,
            "decided_at": d.decided_at,
        }
        for d in rows
    ]


def _decider_names(
    session: Session, dispute: FindingDispute, settings: Settings, batch: "_Batch"
) -> list[str]:
    """Who may decide a pending dispute, for its raiser ("chờ ai?"); a few names, looked up
    once per (raiser, dự án) on a page."""
    if dispute.raised_by is None:
        return []
    key = (dispute.raised_by, _bp_of(session, dispute))
    if key not in batch.deciders:
        ids = inbox.dispute_deciders(session, key[0], key[1], settings)
        users = session.scalars(select(User).where(User.id.in_(ids[:20]))).all()
        batch.deciders[key] = sorted(n for u in users if (n := _name(u)))[:5]
    return batch.deciders[key]


def _item(
    session: Session,
    principal: Principal,
    dispute: FindingDispute,
    settings: Settings | None = None,
    batch: "_Batch | None" = None,
) -> dict[str, Any]:
    batch = batch or _Batch()
    finding = session.get(ReviewFinding, dispute.finding_id) if dispute.finding_id else None
    raiser = session.get(User, dispute.raised_by) if dispute.raised_by else None
    decider = session.get(User, dispute.decided_by) if dispute.decided_by else None
    own = dispute.raised_by is not None and dispute.raised_by == principal.user_id
    pending = dispute.decision is None
    history = _history(session, dispute, raiser, decider, batch)
    ai = _ai_view(session, principal, dispute, own=own)
    left = 0
    if own and dispute.decision == "rejected" and finding is not None and finding.status == "open":
        counts = batch.rejections if batch.loaded else _rejections(session, {finding.id})
        left = max(0, MAX_REJECTIONS - counts.get(finding.id, 0))
    return {
        **DisputeOut.model_validate(dispute).model_dump(),
        "created_at": dispute.created_at,
        "finding_title": finding.title if finding else None,
        "finding_severity": finding.severity if finding else None,
        "finding_category": finding.category if finding else None,
        "finding_status": finding.status if finding else None,
        "finding_file_path": finding.file_path if finding else None,
        "finding_line_start": finding.line_start if finding else None,
        "review_id": finding.review_id if finding else None,
        "raised_by_name": raiser.full_name if raiser else None,
        "decided_by_name": decider.full_name if decider else None,
        "can_decide": dispute.decision is None
        and _decider(session, principal, dispute, "dispute.decide")
        and _sees(session, principal, dispute),
        "can_lower_far": pending
        and (principal.is_admin or _decider(session, principal, dispute, "finding.lower_far")),
        **ai,
        "can_add_evidence": left > 0 and _latest(session, dispute, batch),
        "rounds_left": left,
        "last_review": _last_review(dispute, history, ai),
        # A check of the text the viewer already reads: for whoever is not its writer.
        "missing_reference": pending and not own and missing_reference(dispute.reason),
        "can_edit": own and pending,
        "can_withdraw": own and pending,
        "history": history,
        "earlier": _earlier(session, dispute, batch),
        "deciders": _decider_names(session, dispute, settings, batch)
        if own and pending and settings is not None
        else [],
    }


def _latest(session: Session, dispute: FindingDispute, batch: "_Batch") -> bool:
    """No newer dispute of the finding: only the last one goes back to the queue."""
    if batch.loaded:
        return all(d.id <= dispute.id for d in batch.by_finding.get(dispute.finding_id or 0, []))
    newer = select(FindingDispute.id).where(
        FindingDispute.finding_id == dispute.finding_id, FindingDispute.id > dispute.id
    )
    return session.scalar(newer.limit(1)) is None


def _last_review(
    dispute: FindingDispute, history: list[dict[str, Any]], ai: dict[str, Any]
) -> dict[str, Any] | None:
    """The latest look: a decision (also one since answered with evidence) or, for who sees it,
    the AI's analysis."""
    looks = [
        {"at": e["at"], "by": "person", "name": e["by"]}
        for e in history
        if e["kind"] in ("accepted", "rejected", "lowered") and e["at"] is not None
    ]
    if ai.get("ai_status") == "done" and dispute.ai_finished_at is not None:
        looks.append({"at": dispute.ai_finished_at, "by": "ai", "name": None})
    return max(looks, key=lambda x: x["at"], default=None)


def _decider(session: Session, principal: Principal, dispute: FindingDispute, key: str) -> bool:
    """Who holds `key` (`dispute.decide`, `dispute.ai_check`) over the developer's work in the
    finding's dự án: their lead (built-in), whoever a set gives it at a wider scope, or an
    admin; never the person who raised it (docs/specs/21 §3)."""
    return (
        dispute.raised_by is not None
        and dispute.raised_by != principal.user_id
        # covers_work: a repo outside every dự án (or a finding gone) is no one's but admins'.
        and covers_work(principal, key, dispute.raised_by, _bp_of(session, dispute))
    )


def _ai_view(
    session: Session, principal: Principal, dispute: FindingDispute, *, own: bool
) -> dict[str, Any]:
    """The AI second look, for who may ask for it and for the raiser (docs/specs/37 §10: they
    read why it is not accepted and what is missing, not what the lead is advised to do)."""
    may_ask = _decider(session, principal, dispute, "dispute.ai_check")
    if not may_ask and not own:
        return {}
    live = ai_running(dispute)
    stuck = dispute.ai_status in ("queued", "running") and not live
    return {
        "ai_status": "failed" if stuck else dispute.ai_status,
        "ai_verdict": dispute.ai_verdict,
        "ai_confidence": float(dispute.ai_confidence)
        if dispute.ai_confidence is not None
        else None,
        "ai_reason": "Phân tích dừng giữa chừng (worker khởi động lại?); thử lại."
        if stuck
        else dispute.ai_reason
        if may_ask
        else _own_words(dispute, dispute.ai_reason),
        "ai_evidence": dispute.ai_evidence,
        "ai_detail": None if stuck else dispute.ai_detail if may_ask else _for_raiser(dispute),
        "ai_finished_at": dispute.ai_finished_at,
        # Edited after the analysis was asked for: the job may have read the earlier text.
        "ai_stale": bool(
            dispute.ai_requested_at
            and dispute.reason_edited_at
            and dispute.reason_edited_at > dispute.ai_requested_at
        ),
        "can_ai_check": may_ask and dispute.decision is None and not live,
    }


def _for_raiser(dispute: FindingDispute) -> dict[str, Any] | None:
    """The analysis without the advice to the decider and without others' disputes."""
    if not isinstance(dispute.ai_detail, dict):
        return None
    kept = ("mechanism", "suggested_severity", "severity_reason", "claims", "opened_source")
    detail = {k: dispute.ai_detail[k] for k in kept if k in dispute.ai_detail}
    detail["severity_reason"] = _own_words(dispute, detail.get("severity_reason"))
    detail["claims"] = [
        {**c, **{k: _own_words(dispute, c.get(k)) or "" for k in ("note", "how")}}
        for c in detail.get("claims") or []
        if isinstance(c, dict)
    ]
    return detail


_OF_OTHERS = re.compile(r"#\d|khiếu nại (khác|trước)|phân tích trước|phan_tich_truoc", re.I)


def _own_words(dispute: FindingDispute, text: Any) -> str | None:
    """A text of the analysis for the raiser. The model is told to keep other people's disputes
    to `comparison`; a sentence that still speaks of them (only when it was given some) is left
    out."""
    if not isinstance(text, str) or not text:
        return None
    if not (dispute.ai_detail or {}).get("related"):
        return text
    said = re.split(r"(?<=[.!?;])\s+", text)
    return " ".join(s for s in said if not _OF_OTHERS.search(s)) or (
        "Kết luận dựa trên khiếu nại khác cùng lỗi; hỏi người duyệt để biết thêm."
    )


def _start_ai(
    session: Session,
    principal: Principal,
    dispute_id: int,
    settings: Settings,
    queue: Enqueuer,
) -> FindingDispute:
    """Queue one AI second look under the rules of "Nhờ AI phân tích"; HTTPException on every
    refusal. Commits."""
    from app.admin_settings import monthly_budget_usd
    from app.workers.knowledge_jobs import month_spend_usd  # lazy: heavy module

    dispute = session.scalars(
        select(FindingDispute).where(FindingDispute.id == dispute_id).with_for_update()
    ).first()
    if dispute is None:
        raise HTTPException(404, "dispute not found")
    if not _decider(session, principal, dispute, "dispute.ai_check") or not _sees(
        session, principal, dispute
    ):
        raise HTTPException(403, "only the developer's lead or an admin can ask for it")
    if dispute.decision is not None:
        raise HTTPException(409, "dispute already decided")
    if ai_running(dispute):
        raise HTTPException(409, "an analysis is already running")
    finding = session.get(ReviewFinding, dispute.finding_id) if dispute.finding_id else None
    review = session.get(Review, finding.review_id) if finding and finding.review_id else None
    repo = review_repo(session, review) if review else None
    if repo is None:
        raise HTTPException(404, "the finding's repo is gone")
    if repo.allow_external_llm is False:
        raise HTTPException(409, "this repo does not allow sending code to an external LLM")
    budget = monthly_budget_usd(session, settings)
    if budget > 0 and month_spend_usd(session) >= budget:
        raise HTTPException(409, "the month's LLM budget is used up")
    token = _mark_queued(dispute, principal.user_id)
    audit(session, principal.user_id, "dispute.ai_check", f"dispute:{dispute.id}")
    session.commit()
    if not _enqueue_ai(session, queue, dispute, token, repo.business_project_id):
        raise HTTPException(503, "could not queue the analysis")
    return dispute


@router.post("/disputes/{dispute_id}/ai-check", response_model=DisputeListItem, status_code=202)
def ai_check(
    dispute_id: int,
    principal: AiCheckPrincipal,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> dict[str, Any]:
    """Queue an AI second look at a pending dispute (app/review/dispute_check.py): the lead
    reads it, then decides as before; the AI never decides."""
    dispute = _start_ai(session, principal, dispute_id, settings, queue)
    return _item(session, principal, dispute)


class AiManyIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=100)


class AiFailure(BaseModel):
    id: int
    error: str


class AiManyOut(BaseModel):
    started: list[int]
    failed: list[AiFailure]


@router.post("/disputes/ai-check", response_model=AiManyOut, status_code=202)
def ai_check_many(
    body: AiManyIn,
    principal: AiCheckPrincipal,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> dict[str, Any]:
    """The AI second look for several disputes at once (docs/specs/36 §3, 11.6: the backlog
    analysed before the check could open the code is run again by whoever decides, when they
    choose to spend on it). Each under the rules of the single one; one that cannot start is
    reported with its reason and does not stop the others."""
    started: list[int] = []
    failed: list[dict[str, Any]] = []
    for dispute_id in dict.fromkeys(body.ids):
        try:
            _start_ai(session, principal, dispute_id, settings, queue)
        except HTTPException as exc:
            session.rollback()  # each started one is committed already
            failed.append({"id": dispute_id, "error": str(exc.detail)})
        else:
            started.append(dispute_id)
    return {"started": started, "failed": failed}


def _mark_queued(dispute: FindingDispute, by: int | None) -> datetime:
    """A new run of the AI second look, on the dispute's locked row (the caller commits): the
    new `ai_requested_at` is the run's token, so a job queued for an earlier one does nothing."""
    now = datetime.now(UTC)
    dispute.ai_status = "queued"
    dispute.ai_requested_by = by
    dispute.ai_requested_at = now
    dispute.ai_verdict = dispute.ai_reason = dispute.ai_evidence = dispute.ai_model = None
    dispute.ai_confidence = dispute.ai_cost_usd = None
    dispute.ai_detail = None
    dispute.ai_finished_at = None
    return now


def _enqueue_ai(
    session: Session, queue: Enqueuer, dispute: FindingDispute, token: datetime, bp_id: int | None
) -> bool:
    """Queue the job of the run `token` (already committed by `_mark_queued`'s caller)."""
    try:
        # A member's request: served before automatic reviews (app/workers/queues.py).
        review_queue(queue, asked=True, bp_id=bp_id).enqueue(
            "app.workers.dispute_jobs.dispute_check_job",
            dispute.id,
            token.isoformat(),
            job_id=f"dispute-check-{dispute.id}-{int(token.timestamp() * 1000)}",
            job_timeout=1200,
        )
    except Exception:
        session.rollback()
        # Only this run's row: a newer request, a decision or a withdrawal is left alone.
        session.execute(
            update(FindingDispute)
            .where(
                FindingDispute.id == dispute.id,
                FindingDispute.ai_requested_at == token,
                FindingDispute.ai_status == "queued",
            )
            .values(
                ai_status="failed",
                ai_reason="Không xếp hàng được; thử lại.",
                ai_finished_at=datetime.now(UTC),
            )
        )
        session.commit()
        session.refresh(dispute)
        return False
    return True


def _reanalyse_edited(
    session: Session, dispute: FindingDispute, settings: Settings
) -> tuple[datetime, int | None] | None:
    """An argument edited after a lead asked for the analysis: a new run on the new text, for
    the same lead (docs/specs/36 §2; 14 of 31 pending disputes showed an analysis of text since
    rewritten). Called on the locked row, before the edit commits; returns (token, dự án) to
    queue after it, or None. Nothing is started:
    - when no one ever asked (an edit does not start paying on its own);
    - while a run is being paid for (it ends, shown as stale; the lead may ask again): an edit
      never throws away a paid answer. A run only queued reads the argument when it starts;
    - past AUTO_RERUNS paid runs of this dispute (edits are the developer's, the cost is not);
    - where the lead could not ask now (repo closed to external LLMs, month's budget spent)."""
    from app.admin_settings import monthly_budget_usd
    from app.workers.dispute_jobs import COST_ACTION
    from app.workers.knowledge_jobs import month_spend_usd  # lazy: heavy module

    if dispute.ai_requested_at is None or (dispute.ai_status == "running" and ai_running(dispute)):
        return None
    paid = session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.action == COST_ACTION, AuditLog.target == f"dispute:{dispute.id}")
    )
    if int(paid or 0) >= AUTO_RERUNS:
        return None
    finding = session.get(ReviewFinding, dispute.finding_id) if dispute.finding_id else None
    review = session.get(Review, finding.review_id) if finding and finding.review_id else None
    repo = review_repo(session, review) if review else None
    if repo is None or repo.allow_external_llm is False:
        return None
    budget = monthly_budget_usd(session, settings)
    if budget > 0 and month_spend_usd(session) >= budget:
        return None
    audit(session, None, "dispute.ai_check", f"dispute:{dispute.id}", auto="edited")
    return _mark_queued(dispute, dispute.ai_requested_by), repo.business_project_id


@router.post("/disputes/{dispute_id}/decide", response_model=DisputeOut)
def decide(
    dispute_id: int,
    body: DecisionIn,
    principal: DecidePrincipal,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> FindingDispute:
    note = (body.note or "").strip()
    if body.decision == "rejected" and len(note) < REJECT_NOTE_MIN:
        raise HTTPException(
            422, f"ghi lý do từ chối (ít nhất {REJECT_NOTE_MIN} ký tự) để người khiếu nại biết"
        )
    # Locked: a withdrawal or an edit by the raiser at the same moment waits, then is refused.
    dispute = session.scalars(
        select(FindingDispute).where(FindingDispute.id == dispute_id).with_for_update()
    ).first()
    if dispute is None:
        raise HTTPException(404, "dispute not found")
    if dispute.decision is not None:
        raise HTTPException(409, "khiếu nại đã được duyệt hoặc đã rút")
    if dispute.raised_by == principal.user_id:
        raise HTTPException(403, "you cannot decide your own dispute")
    if (
        body.seen_edited_at is not None or dispute.reason_edited_at is not None
    ) and body.seen_edited_at != dispute.reason_edited_at:
        raise HTTPException(409, "phản biện vừa được sửa; tải lại và đọc bản mới trước khi duyệt")
    if not _decider(session, principal, dispute, "dispute.decide"):
        raise HTTPException(403, "only the developer's lead or an admin can decide")
    if not _sees(session, principal, dispute):
        raise HTTPException(403, "this dispute is in a dự án you are not granted")
    finding = session.get(ReviewFinding, dispute.finding_id) if dispute.finding_id else None
    if finding is None:
        raise HTTPException(404, "finding not found")

    if body.decision == "lowered":
        # The finding holds, at a lower severity (docs/specs/36 §3): it stays open and counts
        # at the new level. The rules of a close request's lowering (closures._check_settle).
        to = body.severity
        if to is None:
            raise HTTPException(422, "hạ mức cần chọn mức mới")
        if RANK[to] >= RANK.get(finding.severity, 0):
            raise HTTPException(422, f"mức mới phải thấp hơn mức hiện tại ({finding.severity})")
        # The far rule looks at what the review reported, not at what an earlier `lowered`
        # left: critical -> medium -> low in two disputes is still critical -> low.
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
        if (first or finding.severity) == "critical" and to == "low":
            if not (
                principal.is_admin or _decider(session, principal, dispute, "finding.lower_far")
            ):
                raise HTTPException(403, "chỉ manager hoặc admin được hạ critical xuống low")
            if len(note) < 5:
                raise HTTPException(422, "hạ critical xuống low cần ghi lý do")
        dispute.severity_before = finding.severity
        dispute.severity_after = to
        finding.severity = to
    dispute.decision = body.decision
    dispute.decision_note = note or None
    if body.decision == "rejected":
        dispute.needed_evidence = (body.needed_evidence or "").strip() or None
    dispute.decided_by = principal.user_id
    dispute.decided_at = datetime.now(UTC)
    finding.status = "false_positive" if body.decision == "accepted" else "open"
    # The verdict follows the findings that still count (docs/specs/17).
    review = session.get(Review, finding.review_id) if finding.review_id else None
    if review is not None:
        siblings = session.execute(
            select(ReviewFinding.severity, ReviewFinding.status, ReviewFinding.verified).where(
                ReviewFinding.review_id == review.id
            )
        ).all()
        review.verdict, review.risk_score = assess((str(s), st, v) for s, st, v in siblings)
    session.flush()
    _recompute_for(session, _review_of(session, finding), settings)
    if body.decision == "accepted":
        settle_open_requests(
            session,
            [finding.id],
            closed_as="false_positive",
            reason="Finding được duyệt là không phải lỗi (khiếu nại được chấp nhận).",
            decided_by=principal.user_id,
        )
        rescore_copies(session, carry_decision(session, finding), settings)
    elif body.decision == "lowered":
        # The same finding in the other reviews of the MR / commit is lowered with it.
        rescore_copies(session, carry_severity(session, finding), settings)
    audit(
        session,
        principal.user_id,
        "dispute.decide",
        f"dispute:{dispute.id}",
        decision=body.decision,
        finding_id=finding.id,
        **(
            {"severity_before": dispute.severity_before, "severity_after": dispute.severity_after}
            if body.decision == "lowered"
            else {}
        ),
    )
    inbox.dispute_decided(session, dispute)
    session.commit()
    return dispute


class DecideOne(BaseModel):
    id: int
    seen_edited_at: datetime | None = None  # as for one: an edit since refuses that one


class DecideManyIn(BaseModel):
    # Not `lowered`: a new severity is chosen finding by finding.
    decision: Literal["accepted", "rejected"]
    note: str | None = Field(default=None, max_length=2000)
    # With a rejection: the evidence that would change it, told to each raiser.
    needed_evidence: str | None = Field(default=None, max_length=1000)
    items: list[DecideOne] = Field(min_length=1, max_length=50)


class DecideManyOut(BaseModel):
    decided: list[int]
    failed: list[AiFailure]


@router.post("/disputes/decide", response_model=DecideManyOut)
def decide_many(
    body: DecideManyIn,
    principal: DecidePrincipal,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """One decision and one note for several disputes (docs/specs/36 §5, 11.12: the same
    argument sent on ten copies of a finding is answered once). Each under every rule of the
    single decision, committed on its own; one refused is reported and does not stop the rest."""
    if body.decision == "rejected" and len((body.note or "").strip()) < REJECT_NOTE_MIN:
        raise HTTPException(
            422, f"ghi lý do từ chối (ít nhất {REJECT_NOTE_MIN} ký tự) để người khiếu nại biết"
        )
    decided: list[int] = []
    failed: list[dict[str, Any]] = []
    for item in {i.id: i for i in body.items}.values():
        one = DecisionIn(
            decision=body.decision,
            note=body.note,
            needed_evidence=body.needed_evidence,
            seen_edited_at=item.seen_edited_at,
        )
        try:
            decide(item.id, one, principal, session, settings)
        except HTTPException as exc:
            session.rollback()  # each decided one is committed already
            failed.append({"id": item.id, "error": str(exc.detail)})
        else:
            decided.append(item.id)
    return {"decided": decided, "failed": failed}


def _own_pending(session: Session, principal: Principal, dispute_id: int) -> FindingDispute:
    """The raiser's own dispute, still pending, locked (a decision at the same moment waits)."""
    seen = session.get(FindingDispute, dispute_id)
    if seen is None or not _sees(session, principal, seen):
        raise HTTPException(404, "dispute not found")
    if seen.raised_by != principal.user_id:
        raise HTTPException(403, "chỉ người gửi khiếu nại sửa hoặc rút được")
    dispute = session.scalars(
        select(FindingDispute)
        .where(FindingDispute.id == dispute_id)
        .with_for_update()
        .execution_options(populate_existing=True)  # as it is once the lock is held
    ).first()
    if dispute is None or not _sees(session, principal, dispute):
        raise HTTPException(404, "dispute not found")
    if dispute.raised_by != principal.user_id:
        raise HTTPException(403, "chỉ người gửi khiếu nại sửa hoặc rút được")
    if dispute.decision is not None:
        raise HTTPException(409, "khiếu nại đã được duyệt hoặc đã rút; tải lại trang")
    return dispute


@router.patch("/disputes/{dispute_id}", response_model=DisputeListItem)
def edit_dispute(
    dispute_id: int,
    body: DisputeEditIn,
    principal: RaisePrincipal,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> dict[str, Any]:
    """The raiser rewrites (`reason`) or adds to (`add`) the argument of a pending dispute; the
    replaced text or the addition is kept in its history, the deciders are told, and an analysis
    a lead had asked for is run again on the new text."""
    if (body.reason is None) == (body.add is None):
        raise HTTPException(422, "gửi một trong hai: reason (sửa) hoặc add (thêm)")
    text = (body.reason if body.reason is not None else body.add or "").strip()
    if len(text) < 5:
        raise HTTPException(422, "phản biện cần ít nhất 5 ký tự (không tính khoảng trắng)")
    dispute = _own_pending(session, principal, dispute_id)
    done = session.scalar(
        select(func.count())
        .select_from(FindingDisputeEvent)
        .where(
            FindingDisputeEvent.dispute_id == dispute.id,
            FindingDisputeEvent.kind.in_(("edited", "added")),
        )
    )
    if int(done or 0) >= MAX_EVENTS:
        raise HTTPException(
            409, f"đã sửa / thêm {MAX_EVENTS} lần; chờ người duyệt hoặc rút rồi gửi lại"
        )
    now = datetime.now(UTC)
    old = dispute.reason or ""
    if body.reason is not None:
        new = text
        if new == old.strip():
            raise HTTPException(422, "phản biện không đổi")
        kind, kept = "edited", old
    else:
        added = text
        new = f"{old.rstrip()}\n\n[Bổ sung {now:%d/%m %H:%M} UTC] {added}".strip()
        kind, kept = "added", added
    if len(new) > REASON_TOTAL:
        raise HTTPException(422, f"phản biện dài quá {REASON_TOTAL} ký tự (kể cả phần bổ sung)")
    if missing_reference(new) and not missing_reference(old):
        # Only a text that newly makes the claim: one raised before this rule can still be
        # edited, and adding the reference is exactly what the edit is for.
        raise HTTPException(422, ASK_REFERENCE)
    dispute.reason = new
    dispute.reason_edited_at = now
    session.add(
        FindingDisputeEvent(
            dispute_id=dispute.id, kind=kind, actor_id=principal.user_id, body=kept, created_at=now
        )
    )
    audit(session, principal.user_id, f"dispute.{kind}", f"dispute:{dispute.id}")
    inbox.dispute_updated(session, dispute, settings, withdrawn=False, quiet_for=NOTIFY_EVERY)
    again = _reanalyse_edited(session, dispute, settings)
    session.commit()
    if again is not None:
        _enqueue_ai(session, queue, dispute, again[0], again[1])
    return _item(session, principal, dispute, settings)


@router.post("/disputes/{dispute_id}/evidence", response_model=DisputeListItem)
def add_evidence(
    dispute_id: int,
    body: EvidenceIn,
    principal: RaisePrincipal,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> dict[str, Any]:
    """docs/specs/37 §10: evidence added to a rejected dispute puts it back in the queue. The
    rejection stays in its history; the deciders read what was added."""
    added = body.add.strip()
    if len(added) < 10:
        raise HTTPException(422, "nêu dẫn chứng bổ sung (ít nhất 10 ký tự)")
    dispute = session.scalars(
        select(FindingDispute)
        .where(FindingDispute.id == dispute_id)
        .with_for_update()
        .execution_options(populate_existing=True)  # as it is once the lock is held
    ).first()
    if dispute is None or dispute.raised_by != principal.user_id:
        raise HTTPException(404, "dispute not found")
    if dispute.decision != "rejected":
        raise HTTPException(409, "chỉ bổ sung dẫn chứng cho khiếu nại đã bị từ chối")
    finding = (
        session.scalars(
            select(ReviewFinding)
            .where(ReviewFinding.id == dispute.finding_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()
        if dispute.finding_id
        else None
    )
    if finding is None:
        raise HTTPException(404, "finding not found")
    if finding.status != "open" or not _latest(session, dispute, _Batch()):
        raise HTTPException(409, "finding không còn mở hoặc đã có khiếu nại mới hơn")
    _rounds_left_or_refuse(session, finding.id)
    now = datetime.now(UTC)
    new = f"{(dispute.reason or '').rstrip()}\n\n[Bổ sung {now:%d/%m %H:%M} UTC] {added}".strip()
    if len(new) > REASON_TOTAL:
        raise HTTPException(
            422, f"phản biện dài quá {REASON_TOTAL} ký tự; gửi khiếu nại mới gọn hơn cho finding"
        )
    if missing_reference(new) and not missing_reference(dispute.reason):
        raise HTTPException(422, ASK_REFERENCE)
    _clear_way(session, finding, principal)
    told = dispute.decision_note or ""
    if dispute.needed_evidence:
        told += f"\nCần bổ sung: {dispute.needed_evidence}"
    session.add(
        FindingDisputeEvent(
            dispute_id=dispute.id,
            kind="rejected",
            actor_id=dispute.decided_by,
            body=told.strip(),
            created_at=dispute.decided_at or now,
        )
    )
    session.flush()  # the history reads them in this order
    session.add(
        FindingDisputeEvent(
            dispute_id=dispute.id,
            kind="reopened",
            actor_id=principal.user_id,
            body=added,
            created_at=now,
        )
    )
    dispute.decision = dispute.decision_note = dispute.needed_evidence = None
    dispute.decided_by = dispute.decided_at = None
    dispute.reason = new
    dispute.reason_edited_at = now
    finding.status = "disputed"
    audit(
        session,
        principal.user_id,
        "dispute.reopen",
        f"dispute:{dispute.id}",
        finding_id=finding.id,
    )
    inbox.dispute_updated(session, dispute, settings, withdrawn=False, evidence=added)
    again = _reanalyse_edited(session, dispute, settings)
    session.commit()
    if again is not None:
        _enqueue_ai(session, queue, dispute, again[0], again[1])
    return _item(session, principal, dispute, settings)


@router.post("/disputes/{dispute_id}/withdraw", response_model=DisputeListItem)
def withdraw_dispute(
    dispute_id: int,
    principal: ViewPrincipal,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """The raiser takes a pending dispute back: it leaves the deciders' queue and the finding is
    open again, counted as before (a disputed finding never stopped counting)."""
    dispute = _own_pending(session, principal, dispute_id)
    now = datetime.now(UTC)
    dispute.decision = "withdrawn"
    dispute.decided_by = principal.user_id
    dispute.decided_at = now
    finding = session.get(ReviewFinding, dispute.finding_id) if dispute.finding_id else None
    if finding is not None and finding.status == "disputed":
        finding.status = "open"
    audit(
        session,
        principal.user_id,
        "dispute.withdraw",
        f"dispute:{dispute.id}",
        finding_id=dispute.finding_id,
    )
    inbox.dispute_updated(session, dispute, settings, withdrawn=True)
    session.commit()
    return _item(session, principal, dispute, settings)
