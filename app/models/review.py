from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    UniqueConstraint,
    case,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from app.models.base import Base, TimestampMixin

SEVERITIES = ("critical", "high", "medium", "low", "info")
# reviews.changed_at of a change whose time is not known: sorts last.
CHANGE_TIME_UNKNOWN = datetime(1970, 1, 1, tzinfo=UTC)


class Review(TimestampMixin, Base):
    __tablename__ = "reviews"
    __table_args__ = (
        CheckConstraint("target_type IN ('mr','commit')", name="target_type"),
        # NULLS NOT DISTINCT: one of mr_id / commit_sha is always NULL, so a plain UNIQUE
        # would never fire.
        UniqueConstraint(
            "target_type",
            "mr_id",
            "commit_sha",
            "reviewed_sha",
            "rubric_version",
            "round",
            name="uq_reviews_target",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_reviews_author_user_id_finished_at", "author_user_id", "finished_at"),
        Index("ix_reviews_llm_retry", "id", postgresql_where=text("llm_retry")),
        # Read backwards for "newest change first" and its (changed_at, id) cursor.
        Index("ix_reviews_changed_at_id", "changed_at", "id"),
        # Reviews in flight, for the orphan sweep (app/workers/orphan_jobs.py).
        Index(
            "ix_reviews_in_flight",
            "status",
            "updated_at",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    target_type: Mapped[str]
    mr_id: Mapped[int | None] = mapped_column(ForeignKey("merge_requests.id"), index=True)
    commit_sha: Mapped[str | None] = mapped_column(ForeignKey("commits.sha"), index=True)
    reviewed_sha: Mapped[str]
    author_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str]  # queued|running|done|failed|skipped|superseded
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    loc_reviewed: Mapped[int | None]
    summary: Mapped[str | None]
    model: Mapped[str | None]
    # Which Claude account answered (its label then, app/review/llm_accounts.py); null before
    # 2026-11-09 or with a single credential from the environment.
    llm_account: Mapped[str | None]
    rubric_version: Mapped[str | None]
    prompt_tokens: Mapped[int | None]
    completion_tokens: Mapped[int | None]
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    error: Mapped[str | None]
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the reviewed change was made: the commit's time, or when the MR was opened
    # (CHANGE_TIME_UNKNOWN when neither is known). Every period and report counts by it.
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("'1970-01-01 00:00:00+00'")
    )

    @hybrid_property
    def counted_at(self) -> datetime | None:
        """The moment that puts the review in a period for every score, card and report: when
        the change was made, the commit's time or the MR's opening (user, 2026-11-04: "time là
        time commit hoặc time MR; time review chỉ là thông tin"), however long before. The
        review's time is used only when that time is unknown, or lies after the review (a clock
        off or a forged date: a change cannot be reviewed before it exists)."""
        changed, finished = self.changed_at, self.finished_at
        if changed is None or changed == CHANGE_TIME_UNKNOWN:
            return finished
        if finished is None:
            return changed  # not finished yet: counts nowhere, only the list shows it
        return changed if changed <= finished else finished

    @counted_at.inplace.expression
    @classmethod
    def _counted_at_expression(cls) -> ColumnElement[datetime | None]:
        return case(
            (cls.changed_at == CHANGE_TIME_UNKNOWN, cls.finished_at),
            (cls.finished_at.is_(None), cls.changed_at),
            (cls.changed_at <= cls.finished_at, cls.changed_at),
            else_=cls.finished_at,
        )

    # Failed because the LLM was down, waiting to be reviewed again once it works (app/review/
    # llm_recovery.py); cleared when the resume job claims it.
    @property
    def waiting_since(self) -> datetime | None:
        """Since when the row has waited (`queued`: when it was last queued) or run (`running`:
        when the worker started it); None for any other status. Past ten minutes the list and
        the detail page offer "Review lại" (app/workers/orphan_jobs.py STUCK_AFTER)."""
        if self.status == "queued":
            return self.updated_at
        if self.status == "running":
            return self.started_at or self.updated_at
        return None

    llm_retry: Mapped[bool] = mapped_column(server_default="false", default=False)
    # docs/specs/17: merge verdict (approve|fix_required|block) and risk score from the
    # findings; the model's design & intent notes; what asked for the review and who.
    verdict: Mapped[str | None]
    risk_score: Mapped[int | None]
    intent: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    trigger: Mapped[str] = mapped_column(
        server_default="webhook"
    )  # webhook|dashboard|telegram|backfill|rerun|mcp
    requested_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # docs/specs/19 §4: agent = the main pass ran with the repository open; fast = the no-tool
    # pass (fallback, or below REVIEW_AGENT_MIN_LOC). Before spec 19: fast | deep.
    mode: Mapped[str] = mapped_column(server_default="fast")
    # Report of the agentic pass and of the verification step (key "verification"), or why
    # they did not run ("fallback", "error", "skipped").
    deep: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # docs/specs/17 §Căn cứ review: rubric, team rules (name/path + hash), repo instructions,
    # agents and skills the deep pass read. Names and hashes only, never the text.
    basis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # docs/specs/17 §Lịch sử: a deliberate "review lại" of the same sha is round N+1; the
    # earlier round stays (status superseded, superseded_by -> the new row).
    round: Mapped[int] = mapped_column(server_default="1")
    superseded_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("reviews.id", ondelete="SET NULL")
    )


class ReviewFinding(TimestampMixin, Base):
    __tablename__ = "review_findings"
    __table_args__ = (
        CheckConstraint("severity IN ('critical','high','medium','low','info')", name="severity"),
        Index("ix_review_findings_review_id_severity", "review_id", "severity"),
        Index(
            "ix_review_findings_duplicate_of",
            "duplicate_of",
            postgresql_where=text("duplicate_of IS NOT NULL"),
        ),
        # What app/review/duplicates.open_elsewhere reads on every review: the unresolved,
        # scored findings of the files a change touches.
        Index(
            "ix_review_findings_open_file",
            "file_path",
            postgresql_where=text(
                "status IN ('open','disputed') AND severity <> 'info' AND duplicate_of IS NULL"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    review_id: Mapped[int | None] = mapped_column(ForeignKey("reviews.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(server_default="ai")  # ai|semgrep|sonar
    severity: Mapped[str]
    category: Mapped[str]  # security|bug|performance|maintainability|testing|style|docs
    rule_id: Mapped[str | None]
    file_path: Mapped[str | None]
    line_start: Mapped[int | None]
    line_end: Mapped[int | None]
    title: Mapped[str | None]
    message: Mapped[str | None]
    suggestion: Mapped[str | None]
    code_excerpt: Mapped[str | None]
    # When the nightly re-scan last looked at it on the default branch (docs/specs/36 §4).
    rescanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The last reminder about its deadline (app/review/due.py): soon | overdue | escalated.
    due_notice: Mapped[str | None]
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    fingerprint: Mapped[str | None]
    # open|fixed|disputed|accepted_risk|false_positive|rejected (refuted by the verification)
    status: Mapped[str | None] = mapped_column(server_default="open")
    # docs/specs/19 §4.3: what the independent verification said and its evidence.
    verified: Mapped[str] = mapped_column(
        server_default="skipped"
    )  # confirmed|downgraded|rejected|unverified|skipped
    verification: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # docs/specs/22 §4: the component the model placed it in, per criteria set: {set_id: key}.
    criteria: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    # docs/specs/37 §2: where and how far the harm reaches, as the review declared it
    # ({environment, window, scope, precondition, why}); None: nothing declared, or before v5.
    exposure: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # docs/specs/37 §3: the finding another review of the repo already held open when this one
    # was reported (app/review/duplicates.py); this row is then a note, not scored.
    duplicate_of: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("review_findings.id", ondelete="SET NULL")
    )


DISPUTE_KINDS = ("not_a_bug", "severity")


class FindingDispute(TimestampMixin, Base):
    __tablename__ = "finding_disputes"
    __table_args__ = (CheckConstraint("kind IN ('not_a_bug','severity')", name="kind"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    finding_id: Mapped[int | None] = mapped_column(ForeignKey("review_findings.id"), index=True)
    raised_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str | None]
    # What it says (docs/specs/36 §3): the finding is wrong (`not_a_bug`) or only too severe
    # (`severity`, with `proposed_severity`). NULL: raised before 2026-12-26.
    kind: Mapped[str | None]
    proposed_severity: Mapped[str | None]
    # accepted (the finding is wrong: out of the score) | rejected | withdrawn | lowered (the
    # finding stays open at `severity_after`; it was `severity_before`).
    decision: Mapped[str | None]
    severity_before: Mapped[str | None]
    severity_after: Mapped[str | None]
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The decider's answer to the developer: why accepted (optional) or rejected (required
    # since 2026-12-18). `decision` is also "withdrawn": the raiser took it back (decided_by).
    decision_note: Mapped[str | None]
    # With a rejection: the evidence that would change it (docs/specs/37 §10).
    needed_evidence: Mapped[str | None]
    # When the raiser last edited or added to `reason` (feedback #5); its history in events.
    reason_edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # An AI second look the lead asked for before deciding (app/review/dispute_check.py).
    ai_status: Mapped[str | None]  # queued|running|done|failed
    ai_verdict: Mapped[str | None]  # finding_holds|dispute_holds|unclear
    ai_confidence: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    ai_reason: Mapped[str | None]
    ai_evidence: Mapped[str | None]  # "path:12-20"
    # The structured part (docs/specs/36 §3): mechanism, suggested severity, proposed action,
    # one row per claim of the raiser. None for an analysis from before 2026-12-24.
    ai_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ai_model: Mapped[str | None]
    ai_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    ai_requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    ai_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


DISPUTE_EVENT_KINDS = ("edited", "added", "rejected", "reopened")


class FindingDisputeEvent(Base):
    """A change the raiser made to a pending dispute's argument (feedback #5): `edited` keeps the
    text it replaced, `added` the text added. Raising, deciding and withdrawing are on the
    dispute itself; together they make its history. A rejection answered with more evidence
    (docs/specs/37 §10) moves here as `rejected` (the decider, their note), then `reopened`."""

    __tablename__ = "finding_dispute_events"
    __table_args__ = (
        CheckConstraint("kind IN ('edited', 'added', 'rejected', 'reopened')", name="kind"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    dispute_id: Mapped[int] = mapped_column(
        ForeignKey("finding_disputes.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str]
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


CLOSURE_KINDS = ("auto", "request", "admin", "reopen")
# A finding no longer to fix (its closing outcome).
FINDING_CLOSED = ("fixed", "accepted_risk", "false_positive")
# Why the check dropped a request: the finding was closed another way before it ran.
ALREADY_CLOSED = "Finding đã được đóng trước khi kiểm"


def shown_status(closure_status: str, finding_status: str | None) -> str:
    """What a row of "Đóng finding" shows (user 2026-11-06: the list and the finding's page
    must agree): a closed finding shows "closed" whatever became of this request; a request
    that closed it, the finding open again since, shows "reopened"; otherwise the request's
    own status."""
    if finding_status in FINDING_CLOSED:
        return "closed"
    if closure_status == "closed":
        return "reopened"
    return closure_status


CLOSURE_STATUSES = (
    "pending",
    "checking",
    "proposed",
    "unmet",
    "awaiting_merge",
    "closed",
    "rejected",
    "failed",
    "cancelled",
    "reopened",
)
# A request in flight: waiting for a manager/admin, being checked, its proposal waiting, the
# check found it not good enough and the manager/admin has not weighed that yet (`unmet`), or
# its commits are not on the default branch yet (`awaiting_merge`: no one's to decide; checked
# when they get there, docs/specs/36 §3).
CLOSURE_OPEN = ("pending", "checking", "proposed", "unmet", "awaiting_merge")
# Why a check left a request open (`reason_code`; NULL on rows from before 2026-12-26).
CLOSURE_REASON_CODES = (
    "partial",  # part of the problem is fixed
    "unsure",  # the model says fixed / argument holds, without the confidence or the evidence
    "not_fixed",  # the commits do not fix it
    "argument_unproven",  # the argument is not shown by the code
    "not_merged",  # the commits are not on the default branch yet
    "no_change",  # the commits change nothing that can be read
    "too_large",  # past MAX_REVIEW_LOC
    "bad_commit",  # a commit not in the repo, or older than the change
    "llm_refused",  # the repo does not allow an external LLM
)


class FindingClosure(TimestampMixin, Base):
    """A critical/high finding closed because a later change fixed it (outside the spec,
    requested by the user 2026-10-31; see PROGRESS.md and app/review/resolve.py).

    Closing only moves the finding to `fixed`: its severity stays and it still counts in the
    review's score and verdict (only false_positive and rejected do not). One row per attempt:
    - kind "auto": a later review's change, checked against the repo's open findings of the last
      AUTO_CLOSE_DAYS days, fixed it (only closings are stored; `review_id` is that review);
    - kind "request": the author named the commits that fix it (`pending`); a manager of their
      team or an admin either refuses it (`rejected`, note) or runs the check (`checking`, then
      `closed`, `failed`, or `unmet` with the reason: the manager/admin then closes it anyway
      with a note, runs it again, or confirms the refusal, `rejected`);
    - kind "admin": closed by hand, the note is mandatory; kind "reopen": opened again (note).
    """

    __tablename__ = "finding_closures"
    __table_args__ = (
        CheckConstraint("kind IN ('auto','request','admin','reopen')", name="kind"),
        CheckConstraint(
            "status IN ('pending','checking','proposed','unmet','awaiting_merge','closed',"
            "'rejected','failed','cancelled','reopened')",
            name="status",
        ),
        CheckConstraint(
            "closed_as IN ('fixed','accepted_risk','false_positive')", name="closed_as"
        ),
        CheckConstraint("via IN ('web','mcp','system')", name="via"),
        Index("ix_finding_closures_created_at", "created_at"),
        # One request in flight per finding: a double click must not pay twice.
        Index(
            "uq_finding_closures_pending",
            "finding_id",
            unique=True,
            postgresql_where=text(
                "status IN ('pending','checking','proposed','unmet','awaiting_merge')"
            ),
            sqlite_where=text(
                "status IN ('pending','checking','proposed','unmet','awaiting_merge')"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    finding_id: Mapped[int] = mapped_column(
        ForeignKey("review_findings.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str]
    status: Mapped[str]
    shas: Mapped[list[str]] = mapped_column(JSONB, default=list)
    review_id: Mapped[int | None] = mapped_column(ForeignKey("reviews.id", ondelete="SET NULL"))
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Who ran the check or refused the request (a manager of the author's team, or an admin).
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    note: Mapped[str | None]
    # The author's case that the finding does not hold (instead of, or with, the commits).
    argument: Mapped[str | None]
    # The finding's status this closing set: fixed (a change fixed it), accepted_risk (the
    # argument held: lowered to severity_after) or false_positive (the finding was wrong);
    # None while not closed.
    closed_as: Mapped[str | None]
    reason: Mapped[str | None]  # the checker's reason, or why the request was refused
    reason_code: Mapped[str | None]  # CLOSURE_REASON_CODES: why a check left it open
    # `awaiting_merge`: when the job last looked for the commits on the default branch.
    merge_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evidence: Mapped[str | None]  # file:lines of the fix in the change
    # Closing by an argument or a note (no commit) lowers the finding (user request
    # 2026-11-03): its severity before and after, and what the check suggested (medium|low).
    severity_before: Mapped[str | None]
    severity_after: Mapped[str | None]
    suggested_severity: Mapped[str | None]
    # Every check of this request (a re-run adds); billed by the `finding.close_request.cost`
    # audit rows, one per call, in the month it was made.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The "Chạy review" being run: only the worker carrying this token claims and decides it.
    run_token: Mapped[str | None]
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Where a request came from (docs/specs/26 §8): the dashboard form ("web") or Claude Code
    # through the MCP server ("mcp"); `meta` holds what the MCP client sent with it:
    # {files_changed, tests, token_id, token_name, client}. "system": a proposal of the nightly
    # re-scan (app/workers/finding_rescan.py), no requester, for a decider to confirm.
    via: Mapped[str] = mapped_column(server_default="web", default="web")
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class AcceptedRisk(TimestampMixin, Base):
    """A risk a dự án accepted (docs/specs/36 §4, task 11.8): a finding of a later review that
    matches an entry in force is kept as a note and not scored (app/review/risk_register.py).

    Scope: the dự án, optionally one repo; `paths` (globs, at least one), optionally a
    `category` and a `keyword` the finding's title or message must hold. In force until
    `review_at` (90 days by default, user 2026-12-24) unless revoked: an entry nobody looked at
    again stops applying. Added by the dự án's lead / manager or an admin, or by confirming a
    close request as an accepted risk (`closure_id`)."""

    __tablename__ = "accepted_risks"
    __table_args__ = (Index("ix_accepted_risks_business_project_id", "business_project_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE")
    )
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    paths: Mapped[list[str]] = mapped_column(JSONB)
    category: Mapped[str | None]
    keyword: Mapped[str | None]
    # The most severe finding the entry covers (None: any), and what a covered finding is
    # stored at (None: `info`, a note). An entry from a close request: before / after of it.
    max_severity: Mapped[str | None]
    lower_to: Mapped[str | None]
    reason: Mapped[str]
    # The decision behind it: an ADR code, a ticket or a link (docs/specs/37 §4). Required for
    # an entry with no `paths` (the whole dự án).
    reference: Mapped[str | None]
    exit_condition: Mapped[str | None]
    review_at: Mapped[date]
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    closure_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("finding_closures.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LlmHealth(TimestampMixin, Base):
    """One row (id 1): is the LLM working? ok | down | recovering (app/review/llm_recovery.py)."""

    __tablename__ = "llm_health"

    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(server_default="ok")
    down_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None]
    last_probe_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_probe_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    probes: Mapped[int] = mapped_column(server_default="0", default=0)
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requeued_last: Mapped[int | None]


class ReviewStaticFinding(Base):
    """What Gitleaks / Semgrep found on the lines a reviewed change adds (docs/specs/07, user
    2026-11-12). Kept apart from review_findings: shown on the review and given to the model as
    hints, not counted in scores, boards or reports while their false positives are measured."""

    __tablename__ = "review_static_findings"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    review_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("reviews.id", ondelete="CASCADE"), index=True
    )
    tool: Mapped[str]  # gitleaks | semgrep
    rule_id: Mapped[str]
    severity: Mapped[str]
    category: Mapped[str]
    file_path: Mapped[str]
    line_start: Mapped[int]
    line_end: Mapped[int]
    title: Mapped[str]
    message: Mapped[str | None]
    code_excerpt: Mapped[str | None]  # masked: no secret is stored
    fingerprint: Mapped[str]
    # An AI finding of the same review sits on the same lines (±3): the model agreed.
    confirmed_by_ai: Mapped[bool] = mapped_column(server_default="false", default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
