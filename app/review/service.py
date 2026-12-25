"""Review one MR or one direct commit end to end (docs/specs/06, task 3.5; docs/specs/19 §4).

fetch diff -> prepare -> checkout once -> [1] agentic pass (or [1'] the no-tool pass as
fallback / below REVIEW_AGENT_MIN_LOC) -> post-process -> [2] independent verification ->
score, verdict -> store. Diffs are never stored; findings keep a short excerpt.

Transactions (docs/specs/19 §4.6): with `short_transactions` the service commits three times,
after the claim (the FOR UPDATE lock on the review row is released at once), after the
preparation (nothing stays open while the model works, minutes long) and after the save; the
MR comment is posted after that last commit. Without it, the default, the caller owns one
transaction around the whole review, which is what the integration tests do with their
rolled-back session.
"""

import contextlib
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from rq.timeouts import JobTimeoutException
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.collector.gitlab.client import ArchiveTooLarge, GitLabClient, GitLabError
from app.collector.gitlab.diffstat import is_ignored
from app.models import (
    Account,
    BusinessProject,
    Commit,
    MergeRequest,
    Project,
    Review,
    ReviewFinding,
    ReviewStaticFinding,
    User,
)
from app.models.review import CHANGE_TIME_UNKNOWN
from app.notifications import inbox
from app.review import claude_kit, comment, inline, knowledge, llm_accounts, llm_recovery
from app.review.agent import (
    agent_findings,
    build_agent_prompt,
    context_reader,
    review_chunk_in_repo,
)
from app.review.checklists import select_checklists
from app.review.checkout import CheckoutError, checkout
from app.review.claude_repo import (
    include_globs,
    load_repo_claude,
    load_shared_config,
    pack_instructions,
)
from app.review.duplicates import apply as apply_duplicates
from app.review.duplicates import open_elsewhere
from app.review.exposure import enforce as enforce_exposure
from app.review.facts import render as render_facts
from app.review.live import LiveTracker, describe
from app.review.postprocess import Finding, postprocess
from app.review.prepare import (
    ContextFetcher,
    DiffFile,
    PreparedDiff,
    chunk,
    parse_diff,
    prepare,
    redact,
)
from app.review.profile import render_profile
from app.review.progress import NullProgress, ProgressSink
from app.review.prompt import (
    CriteriaPromptSet,
    ReviewParseError,
    ReviewTarget,
    build_prompt,
    languages,
    render_criteria,
    review_chunk,
    target_header,
)
from app.review.providers.base import AgenticProvider, LLMError, LLMProvider, ReviewResult
from app.review.resolve import check, close_finding, current_files, recent_open, repo_path
from app.review.risk_register import apply as apply_risks
from app.review.risk_register import in_force as risks_in_force
from app.review.risk_register import render as render_risks
from app.review.rubric import RUBRIC_LENS, RUBRIC_VERSION
from app.review.rules import collect_rules, rule_files
from app.review.schema import AgentFinding, Intent, LLMFinding
from app.review.severity_rules import enforce, project_rules
from app.review.signals import detect_signals
from app.review.status import decided_before, mark_fixed_findings, supersede_mr_reviews
from app.review.testing_hint import testing_hint
from app.review.verify import skipped_status, verify
from app.scoring.criteria_store import SetVersion, clean_criteria, project_sets, store_scores
from app.scoring.formula import ScoredFinding, review_score, weights_for
from app.scoring.verdict import assess
from app.static_analysis.runner import (
    StaticReport,
    ToolRun,
    render_hints,
    run_static,
)
from app.static_analysis.runner import available as static_available
from app.static_analysis.slots import static_slot

NOTHING_TO_REVIEW = "no reviewable files"
# Inline MR discussions (docs/specs/06, task 6.2) run after the save: at most this long.
INLINE_DEADLINE_S = 60
# The basis note of a review whose static step found every STATIC_MAX_PARALLEL slot taken.
STATIC_BUSY = "máy đang chạy đủ số lượt kiểm tra tĩnh, bỏ qua"
# Given the time.monotonic() to wait until, yields whether the static tools may run now.
StaticGate = Callable[[float], contextlib.AbstractContextManager[bool]]

log = logging.getLogger(__name__)

FINISHED = ("done", "skipped", "superseded")
# Added to the exception of a review that crashed after it started: its end is reported
# already (live view, row "failed"), so the job wrapper does not report it again.
REVIEW_REPORTED = "codepulse: the review reported its own end"


@dataclass(frozen=True)
class _Target:
    """What a run was asked for, to name it in the live view when it does not happen."""

    kind: str  # mr | commit
    ref: str
    title: str
    sha: str
    mr_id: int | None = None
    commit_sha: str | None = None


def _off(project: Project) -> str:
    # An untracked repo is refused by the API and left out of the live view: only "off" shows.
    return "repo đã tắt review"


# Runs a person asked for (dashboard, Telegram, re-run): when one does not happen, the live view
# says so. Webhook and backfill duplicates are routine and stay silent.
ASKED_TRIGGERS = frozenset({"dashboard", "telegram", "rerun", "mcp"})
VERIFY_TIMEOUT_S = 120.0  # docs/specs/19 §4.3: one verification call
# A "running" review older than this was left by a killed worker and may be taken over. It must
# exceed the RQ job timeout (app.workers.review_jobs.review_job_timeout: 3 x REVIEW_TIMEOUT_S +
# VERIFY_MAX_FINDINGS x 120 s + 10 min + 2 x STATIC_TIMEOUT_S, 62 min with the defaults) by
# 5 min; the worker derives `ReviewSettings.stale_running` from its settings, this is the
# default-settings value.
STALE_RUNNING = timedelta(minutes=67)
# The PROFILE block of a prompt when the compiled knowledge carries the domain already.
KNOWLEDGE_DOMAIN_NOTE = "(see the DOMAIN section of PROJECT KNOWLEDGE below)"


# The skip reason of a diff over MAX_REVIEW_LOC; a lead's rerun may go past it (rerun API).
TOO_LARGE = "MR quá lớn"
# Paths of the files the agentic pass opened, kept on the review (the rest only counted).
MAX_FILES_READ = 200


@dataclass
class ReviewSettings:
    ignore_paths: list[str]
    sensitive_paths: list[str]
    max_review_loc: int
    max_tokens_per_chunk: int
    min_confidence: float
    monthly_budget_usd: float = 0.0  # 0 = unlimited
    # A lead's rerun past "MR quá lớn": the size check is skipped for that one run.
    ignore_loc_limit: bool = False
    # .claude files quoted to the model: per file, first pass total, deep pass total.
    claude_file_chars: int = claude_kit.MAX_FILE_CHARS
    fast_guidance_chars: int = 120_000
    deep_instructions_chars: int = 300_000
    scoring_weights: Mapping[str, float] | None = None
    # docs/specs/19 §4.2, §8: [1] the agentic main pass (needs an AgenticProvider).
    agent_review: bool = True
    agent_min_loc: int = 20  # below: [1'] the no-tool pass, then [2]
    agent_max_turns: int = 40
    agent_timeout_s: float = 480.0
    agent_max_archive_bytes: int = 300 * 1024 * 1024
    chunk_tokens: int = 60_000  # [1] chunks only above this; [1'] uses max_tokens_per_chunk
    # docs/specs/19 §4.3: [2] independent verification.
    verify: bool = True
    verify_max_findings: int = 12
    verify_max_turns: int = 15
    verify_timeout_s: float = VERIFY_TIMEOUT_S
    verify_min_confidence_unverified: float = 0.7
    knowledge_tokens: int = 12_000  # docs/specs/19 §3.1: RK budget in the prompt
    # Open critical/high findings of the repo from the last N days a finished review checks its
    # change against, to close the fixed ones (app/review/resolve.py); 0 = off.
    auto_close_days: int = 0
    # docs/specs/37 §2: apply the exposure ladder to what the model declared.
    exposure_rules: bool = True
    stale_running: timedelta = STALE_RUNNING  # see STALE_RUNNING
    # Review again once the LLM works again (app/review/llm_recovery.py).
    llm_auto_resume: bool = False
    llm_probe_interval_min: int = 30
    # docs/specs/07: Gitleaks / Semgrep on the changed lines, as hints (when installed).
    static_analysis: bool = True
    semgrep_config: str = "p/default"
    static_timeout_s: float = 120.0
    # Runs at once over every worker (app/static_analysis/slots.py); 0: no limit.
    static_max_parallel: int = 0
    static_max_files: int = 60
    static_max_file_bytes: int = 1_000_000
    # docs/specs/30 §9: GỢI Ý KIỂM THỬ in the prompt when logic changes come without tests.
    test_hint: bool = True


@dataclass
class PassOutcome:
    """What the main pass ([1] agentic or [1'] no-tool) produced, before verification."""

    mode: str  # agent | fast
    findings: list[Finding] = field(default_factory=list)
    summary: str = ""
    intent: dict[str, Any] | None = None
    applied_rules: list[dict[str, Any]] = field(default_factory=list)
    project_fit: list[str] = field(default_factory=list)
    dropped: dict[str, int] = field(default_factory=dict)
    chunks: int = 0
    turns: int = 0
    cost_usd: float = 0.0
    failed: str | None = None  # the no-tool pass failed too: the review fails with this error


def _paths(entries: list[dict[str, Any]]) -> set[str]:
    return {str(e.get("new_path") or e.get("old_path") or "") for e in entries} - {""}


def merge_intents(intents: list[Intent]) -> dict[str, Any] | None:
    """One intent block per review: the first chunk's summary, the union of concerns; the
    verdicts (matches_intent, altitude) are the worst any chunk reported."""
    if not intents:
        return None
    concerns: list[str] = []
    for intent in intents:
        for concern in intent.concerns:
            if concern not in concerns:
                concerns.append(concern)
    matches = [i.matches_intent for i in intents if i.matches_intent is not None]
    altitudes = [i.altitude for i in intents if i.altitude is not None]
    altitude = next(
        (a for a in ("under", "over") if a in altitudes), altitudes[0] if altitudes else None
    )
    return {
        "summary": redact(next((i.summary for i in intents if i.summary), ""))[:1500],
        "matches_intent": (all(matches) if matches else None),
        "altitude": altitude,
        "concerns": [redact(c) for c in concerns[:5]],
    }


_SEVERITY_RANK = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


def _keeps(finding: Any, decided: tuple[str, str]) -> bool:
    """An earlier decision applies to a finding reported again. One that only lowered it (still
    open, a dispute decided `lowered`) never raises what the new review reports lower."""
    status, severity = decided
    if status != "open":
        return True
    return _SEVERITY_RANK.get(severity, 0) < _SEVERITY_RANK.get(str(finding.severity), 0)


class ReviewService:
    def __init__(
        self,
        session: Session,
        client: GitLabClient,
        provider: LLMProvider,
        settings: ReviewSettings,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        agent: AgenticProvider | None = None,
        progress: ProgressSink | None = None,
        short_transactions: bool = False,
        static_runner: Callable[..., StaticReport] | None = None,
        static_tools: Callable[[], dict[str, str | None]] | None = None,
        static_gate: StaticGate | None = None,
    ) -> None:
        """`short_transactions` (docs/specs/19 §4.6, the workers): the service commits after
        the claim, the preparation and the save, so no lock or transaction outlives a step
        while the model works. Off by default: the caller then owns one transaction around
        the review (the integration tests pass a session whose work is rolled back)."""
        self._session = session
        self._progress: ProgressSink = progress or NullProgress()
        self._unclaimed: str | None = None  # why the last _claim took nothing (None: running)
        self._pending_basis: dict[int, dict[str, Any]] = {}
        # The reviewed diff per review, for the auto-close check after the save.
        self._reviewed_files: dict[int, list[DiffFile]] = {}
        # Files a reviewed change deletes whole: a finding in one is fixed (auto-close).
        self._reviewed_deleted: dict[int, list[str]] = {}
        # docs/specs/22 §4: the criteria sets of the review's dự án, read before the passes.
        self._criteria: dict[int, list[SetVersion]] = {}
        self._client = client
        self._provider = provider
        self._settings = settings
        self._clock = clock
        self._agent = agent  # tools in a checkout ([1], [2]); None = no-tool reviews only
        self._short = short_transactions
        # docs/specs/07: the static tools (tests pass fakes) and each review's report.
        self._static_runner = static_runner or run_static
        self._static_tools = static_tools or static_available
        self._static_gate = static_gate  # None: the Redis slots of STATIC_MAX_PARALLEL
        self._static: dict[int, StaticReport] = {}

    # -- entry points --------------------------------------------------------------------------

    def review_mr(
        self,
        project: Project,
        mr: MergeRequest,
        head_sha: str,
        *,
        trigger: str = "webhook",
        requested_by: int | None = None,
        force: bool = False,
        expected_round: int | None = None,
    ) -> Review | None:
        target = _Target("mr", str(mr.iid), mr.title or "", head_sha, mr_id=mr.id)
        if not (project.review_enabled and project.tracked):
            self._not_run(project, trigger, requested_by, _off(project), target)
            return None
        if force and (mr.state != "opened" or mr.head_sha != head_sha):
            # Checked again at run time: the MR may have been merged or pushed since the
            # request, and an old head is history (docs/specs/17 §Lịch sử).
            log.info("forced review dropped: mr not open at this head", extra={"mr_id": mr.id})
            reason = "MR không còn mở ở head này (đã merge, đóng hoặc có push mới)"
            self._not_run(project, trigger, requested_by, reason, target)
            return None
        review = self._claim(
            "mr",
            head_sha,
            mr_id=mr.id,
            changed_at=mr.created_at_src,
            author=self._user_of(mr.author_account_id),
            trigger=trigger,
            requested_by=requested_by,
            force=force,
            expected_round=expected_round,
        )
        if review is None:
            self._commit_step("claim")  # nothing claimed: release the row (and the sync's rows)
            if self._unclaimed:
                self._not_run(project, trigger, requested_by, self._unclaimed, target)
            return None
        self._begin(review, project, "mr", str(mr.iid), mr.title or "", head_sha)
        self._commit_step("claim")
        return self._tracked(review, lambda: self._mr_claimed(review, project, mr, head_sha))

    def _mr_claimed(
        self, review: Review, project: Project, mr: MergeRequest, head_sha: str
    ) -> Review:
        self._step(review.id, "diff")
        description = ""
        info: dict[str, Any] = {}
        try:
            info = self._client.merge_request(project.external_id, mr.iid)
            description = info.get("description") or ""
            entries = self._client.mr_diffs(project.external_id, mr.iid)
        except GitLabError as exc:
            self._fail(review, f"gitlab: {exc}")
            self._commit_step("save")
            return review
        target = ReviewTarget(
            project.path_with_namespace,
            mr.title or "",
            description,
            conventions=self._rules(review, project, _paths(entries)),
        )
        result = self._run(review, project, target, entries, head_sha)
        post = result.status == "done" and bool(project.post_mr_comment)
        post_inline = result.status == "done" and bool(project.post_mr_inline)
        findings: list[ReviewFinding] = []
        if result.status == "done":
            supersede_mr_reviews(self._session, project, mr.iid, head_sha)
            # A re-judgment of the same head is not a fix: only a new push can fix findings.
            if review.round == 1:
                fixed = mark_fixed_findings(self._session, mr.id, result.id)
                inbox.findings_closed_by_review(self._session, result, fixed)
            if post or post_inline:
                findings = list(
                    self._session.scalars(
                        select(ReviewFinding).where(ReviewFinding.review_id == result.id)
                    )
                )
        self._commit_step("save")
        if post:
            # After the save: the comment points at a review that is already there.
            body = comment.render(result, findings)
            comment.post_or_update(self._client, project.external_id, mr.iid, body)
        if post_inline:
            # Optional and after the save: bounded in time, and nothing it raises may turn the
            # saved review into a failed one.
            refs = info.get("diff_refs") if isinstance(info, dict) else None
            try:
                with self._client.deadline(INLINE_DEADLINE_S), self._client.retries(1):
                    inline.post(
                        self._client,
                        project.external_id,
                        mr.iid,
                        result,
                        findings,
                        entries,
                        refs if isinstance(refs, dict) else None,
                        head_sha,
                        self._settings.verify_min_confidence_unverified,
                    )
            except Exception:
                log.exception("inline MR discussions failed", extra={"review_id": result.id})
        if self._closes_after(result) and review.round == 1:
            self._auto_close(result, project, f"MR !{mr.iid} (head {head_sha[:12]})", mr.id)
        self._reviewed_files.pop(review.id, None)
        self._reviewed_deleted.pop(review.id, None)
        return result

    def review_commit(
        self,
        project: Project,
        commit: Commit,
        *,
        trigger: str = "webhook",
        requested_by: int | None = None,
        force: bool = False,
        expected_round: int | None = None,
    ) -> Review | None:
        first_line = (commit.message or "").strip().splitlines()[:1]
        title = first_line[0] if first_line else commit.sha
        target = _Target("commit", commit.sha, title, commit.sha, commit_sha=commit.sha)
        if not (project.review_enabled and project.tracked):
            self._not_run(project, trigger, requested_by, _off(project), target)
            return None
        review = self._claim(
            "commit",
            commit.sha,
            commit_sha=commit.sha,
            changed_at=commit.authored_at,
            author=self._user_of(commit.author_account_id),
            trigger=trigger,
            requested_by=requested_by,
            force=force,
            expected_round=expected_round,
        )
        if review is None:
            self._commit_step("claim")
            if self._unclaimed:
                reason = self._unclaimed
                self._not_run(project, trigger, requested_by, reason, target)
            return None
        self._begin(review, project, "commit", commit.sha, title, commit.sha)
        self._commit_step("claim")
        return self._tracked(review, lambda: self._commit_claimed(review, project, commit, title))

    def _commit_claimed(
        self, review: Review, project: Project, commit: Commit, title: str
    ) -> Review:
        self._step(review.id, "diff")
        try:
            entries = self._client.commit_diff(project.external_id, commit.sha)
        except GitLabError as exc:
            self._fail(review, f"gitlab: {exc}")
            self._commit_step("save")
            return review
        target = ReviewTarget(
            project.path_with_namespace,
            title,
            kind="Commit",
            conventions=self._rules(review, project, _paths(entries)),
        )
        result = self._run(review, project, target, entries, commit.sha)
        self._commit_step("save")
        if self._closes_after(result) and review.round == 1:
            self._auto_close(result, project, f"commit {commit.sha[:12]} {title[:120]}")
        self._reviewed_files.pop(review.id, None)
        self._reviewed_deleted.pop(review.id, None)
        return result

    def _closes_after(self, review: Review) -> bool:
        """Auto-close follows a finished review, and a change skipped for having nothing to
        review that deletes files (a finding in a deleted file is fixed, user 2026-11-06)."""
        if review.status == "done":
            return True
        return (
            review.status == "skipped"
            and review.error == NOTHING_TO_REVIEW
            and bool(self._reviewed_deleted.get(review.id))
        )

    def _auto_close(
        self, review: Review, project: Project, change: str, mr_id: int | None = None
    ) -> None:
        """AUTO_CLOSE_FINDINGS: are open critical/high findings the repo got in the last
        AUTO_CLOSE_DAYS days fixed? Their stored text is checked against this diff and the
        code of their files at the reviewed commit (user 2026-11-06: one fixed by another
        commit closes too, its lines in no diff any more) in one no-tool call
        (app/review/resolve.py); nothing is reviewed again. A re-judgment of the same change
        (round > 1) fixes nothing. Never fails the review: it is already saved."""
        days = self._settings.auto_close_days
        files = self._reviewed_files.get(review.id) or []
        deleted = self._reviewed_deleted.get(review.id) or []
        if days <= 0 or not (files or deleted):
            return
        if not files and self._settings.llm_auto_resume and llm_recovery.is_down(self._session):
            return  # a skipped review never asked the model: do not start now
        try:
            until = review.changed_at if review.changed_at > CHANGE_TIME_UNKNOWN else self._clock()
            # A savepoint: a database error here never aborts the caller's transaction (single-
            # transaction mode), which still holds the review.
            with self._session.begin_nested():
                candidates = recent_open(
                    self._session,
                    project.id,
                    since=until - timedelta(days=days),
                    until=until,
                    touched=[f.path for f in files] + deleted,
                    exclude_review=review.id,
                    exclude_mr=mr_id,
                )
                if not files:
                    # Only deletions: only the findings of a deleted file can be fixed; the
                    # others are not worth a paid call (and a deleted image costs nothing).
                    gone = {repo_path(p) for p in deleted}
                    candidates = [f for f in candidates if repo_path(f.file_path) in gone]
                over_budget = self._over_budget(review, project) if candidates else None
            if not candidates or over_budget is not None:
                return
            self._step(review.id, "close", f"{len(candidates)} finding")
            self._commit_step("close-prepare")  # no transaction open while GitLab / the model work
            # The code as the reviewed commit leaves it, on whatever branch (user 2026-12-18):
            # a branch's files may not exist on the default branch yet.
            ref = review.reviewed_sha or project.default_branch or "HEAD"
            sources, not_shown = current_files(
                lambda path: self._client.file_raw(project.external_id, path, ref),
                [f.file_path or "" for f in candidates],  # the touched files' findings first
                self._settings.sensitive_paths,
            )
            checked = check(
                self._provider,
                project.path_with_namespace,
                change,
                files,
                candidates,
                sources=sources,
                not_shown=not_shown,
                deleted=deleted,
                code_at=f"commit {ref[:12]}" if ref == review.reviewed_sha else f"nhánh {ref}",
                code_has_change=ref == review.reviewed_sha,  # the reviewed commit holds its diff
            )
        except Exception:
            log.exception("auto-close check failed", extra={"review_id": review.id})
            if self._short:  # the review is saved; only this step's reads are dropped
                self._session.rollback()
            return
        # The call is paid whatever comes next: its cost is on the review (the budget) first.
        if checked.call is not None:
            self._record_usage(review, [checked.call])
            self._commit_step("close-usage")
        closed: list[int] = []
        try:
            # A savepoint: a failure here never aborts the caller's transaction (single-
            # transaction mode) nor drops the cost recorded above.
            with self._session.begin_nested():
                for outcome in checked.outcomes:
                    finding = self._session.get(ReviewFinding, outcome.finding_id)
                    # close_finding re-checks "still open" in the UPDATE itself: the finding may
                    # have been disputed or closed while the model worked.
                    if (
                        outcome.closes
                        and finding is not None
                        and close_finding(
                            self._session,
                            finding,
                            kind="auto",
                            now=self._clock(),
                            review_id=review.id,
                            shas=[review.reviewed_sha],
                            reason=outcome.reason,
                            evidence=outcome.evidence,
                        )
                    ):
                        closed.append(finding.id)
                inbox.findings_closed_by_review(self._session, review, closed)
                review.basis = {
                    **(review.basis or {}),
                    "auto_close": {
                        "days": days,
                        "checked": [f.id for f in candidates],
                        "closed": closed,
                        **({"error": checked.error} if checked.error else {}),
                    },
                }
            self._commit_step("close")
        except Exception:
            log.exception("auto-close write failed", extra={"review_id": review.id})
            if self._short:
                self._session.rollback()

    # -- steps ---------------------------------------------------------------------------------

    def _commit_step(self, step: str) -> None:
        """docs/specs/19 §4.6: end one of the three short transactions (claim, prepare, save).
        Without `short_transactions` the caller owns the single transaction: no-op."""
        if not self._short:
            return
        self._session.commit()
        log.debug("review transaction committed", extra={"step": step})

    def _tracked(self, review: Review, work: Callable[[], Review]) -> Review:
        """Run a claimed review and tell the live view how it ended (None: it crashed)."""
        try:
            result = work()
        except BaseException as exc:
            self._progress.end(review.id, None)
            self._crashed(review, exc)
            exc.add_note(REVIEW_REPORTED)
            raise
        self._progress.end(review.id, result.status, result.error)
        return result

    def _crashed(self, review: Review, exc: BaseException) -> None:
        """With short transactions the claim is committed already, so an unexpected error (or
        RQ's job timeout, a BaseException) would leave the row `running` until
        `stale_running` frees it: mark it failed in a short transaction of its own, so it can
        be rerun at once. A worker killed outright still relies on the takeover. In
        single-transaction mode the caller's rollback undoes the claim: nothing to do."""
        if not self._short:
            return
        try:
            self._session.rollback()
            self._fail(review, f"crash: {exc.__class__.__name__}: {str(exc)[:200]}")
            self._session.commit()
        except Exception:
            log.exception("crashed review not marked failed", extra={"review_id": review.id})

    def _step(self, review_id: int, stage: str, detail: str = "", **extra: Any) -> None:
        """A stage of a running review: a log line (so `docker compose logs worker` shows a
        long review is alive) and the live view on the dashboard."""
        log.info("review stage", extra={"review_id": review_id, "stage": stage, "detail": detail})
        self._progress.stage(review_id, stage, detail, **extra)

    def _live(self, review_id: int, tracker: LiveTracker, event: dict[str, Any]) -> None:
        """One stream-json event of the agentic pass: into the live view, and the latest action
        into the running review's stage line."""
        entries = tracker.entries(event)
        if not entries:
            return
        self._progress.event(review_id, entries)
        last = entries[-1]
        self._progress.stage(
            review_id,
            "agent",
            f"lượt {tracker.turns}/{self._settings.agent_max_turns} · {describe(last)}",
            turns=tracker.turns,
            files_read=len(tracker.reads),
        )

    def _begin(
        self, review: Review, project: Project, kind: str, ref: str, title: str, sha: str
    ) -> None:
        """Announce a claimed review to the live progress view (target and people only)."""
        author = self._session.get(User, review.author_user_id) if review.author_user_id else None
        requester = (
            self._session.get(User, review.requested_by_user_id)
            if review.requested_by_user_id
            else None
        )
        log.info(
            "review started",
            extra={
                "review_id": review.id,
                "project_id": project.id,
                "kind": kind,
                "ref": ref[:12],
                "trigger": review.trigger,
                "round": review.round,
            },
        )
        self._progress.start(
            review.id,
            {
                "kind": kind,
                "project_id": project.id,
                "project": project.path_with_namespace,
                "ref": ref,
                "sha": sha,
                "title": title[:120],
                "author_user_id": review.author_user_id,
                "author": (author.full_name if author else None),
                "requested_by": (requester.full_name if requester else None),
                "trigger": review.trigger,
                "round": review.round,
                "started_at": self._clock().isoformat(),
            },
        )

    def _not_run(
        self,
        project: Project,
        trigger: str,
        requested_by: int | None,
        reason: str,
        target: "_Target",
    ) -> None:
        """A run someone asked for that does not happen: shown in the live view as skipped, with
        why, under the latest review of the target, so the page that asked does not wait for
        nothing. A review running elsewhere already shows there and is left alone."""
        if trigger not in ASKED_TRIGGERS:
            return
        review = self._session.scalars(
            select(Review)
            .where(
                Review.target_type == target.kind,
                Review.mr_id.is_not_distinct_from(target.mr_id),
                Review.commit_sha.is_not_distinct_from(target.commit_sha),
                Review.reviewed_sha == target.sha,
            )
            .order_by(Review.id.desc())
            .limit(1)
        ).first()
        if review is None or review.status == "running":
            return  # no row to name it by (accepted), or the live view shows that run
        log.info("asked review not run", extra={"review_id": review.id, "reason": reason})
        author = self._session.get(User, review.author_user_id) if review.author_user_id else None
        requester = self._session.get(User, requested_by) if requested_by else None
        self._progress.note_ended(
            review.id,
            {
                "kind": target.kind,
                "project_id": project.id,
                "project": project.path_with_namespace,
                "ref": target.ref,
                "sha": target.sha,
                "title": target.title[:120],
                "author_user_id": review.author_user_id,
                "author": (author.full_name if author else None),
                "requested_by": (requester.full_name if requester else None),
                "trigger": trigger,
                "round": review.round,
                "started_at": self._clock().isoformat(),
            },
            "skipped",
            reason,
        )

    def _business(self, project: Project) -> BusinessProject | None:
        if project.business_project_id is None:
            return None
        return self._session.get(BusinessProject, project.business_project_id)

    def _rules(self, review: Review, project: Project, changed: set[str]) -> str:
        """Team rules for the prompt (docs/specs/17): dự án + repo text, plus files read from the
        repo's default branch, never from the change under review (its author could rewrite
        them in the same commit); a rules file touched by the diff is left out."""
        business = self._business(project)
        ref = project.default_branch or "HEAD"

        def fetch(path: str) -> str | None:
            try:
                return self._client.file_raw(project.external_id, path, ref)
            except GitLabError:
                return None

        files = rule_files(self._session, business.id) if business else []
        text, sources = collect_rules(business, project, fetch, skip=changed, files=files)
        # Kept aside: it becomes the review's basis only if the LLM pass actually starts
        # (a skipped or budget-blocked review was not checked against anything).
        self._pending_basis[review.id] = {
            "rubric": {"version": RUBRIC_VERSION, "lens": list(RUBRIC_LENS)},
            "rules": sources,
            "rules_ref": ref,
        }
        return text

    def _user_of(self, account_id: int | None) -> int | None:
        if account_id is None:
            return None
        account = self._session.get(Account, account_id)
        return account.user_id if account else None

    def _claim(
        self,
        target_type: str,
        sha: str,
        author: int | None,
        trigger: str = "webhook",
        requested_by: int | None = None,
        force: bool = False,
        expected_round: int | None = None,
        **target: Any,
    ) -> Review | None:
        """Get-or-create the review row; a finished or running review of the same sha is final
        unless `force`: then round N+1 starts, and round N is marked superseded once N+1 is
        done (docs/specs/17 §Lịch sử). History is never deleted. `expected_round` is the round
        the requester saw: a duplicate or concurrent forced job finds a newer one and stops.
        When it returns None, `_unclaimed` says why (None: running elsewhere)."""
        self._unclaimed = None
        if requested_by is not None and self._session.get(User, requested_by) is None:
            requested_by = None  # the requester left between enqueue and run
        values = {
            "target_type": target_type,
            "mr_id": target.get("mr_id"),
            "commit_sha": target.get("commit_sha"),
            "reviewed_sha": sha,
            "changed_at": target.get("changed_at") or CHANGE_TIME_UNKNOWN,
            "rubric_version": RUBRIC_VERSION,
            "author_user_id": author,
            "status": "queued",
            "trigger": trigger,
            "requested_by_user_id": requested_by,
        }
        self._session.execute(
            insert(Review).values(**values).on_conflict_do_nothing(constraint="uq_reviews_target")
        )
        review = self._session.scalars(
            select(Review)
            .where(
                Review.target_type == target_type,
                Review.mr_id.is_not_distinct_from(values["mr_id"]),
                Review.commit_sha.is_not_distinct_from(values["commit_sha"]),
                Review.reviewed_sha == sha,
                Review.rubric_version == RUBRIC_VERSION,
            )
            .order_by(Review.round.desc())
            .with_for_update()
        ).first()
        assert review is not None  # noqa: S101 - the insert above guarantees a row
        stale = (
            review.status == "running"
            and review.started_at is not None
            and review.started_at < self._clock() - self._settings.stale_running
        )
        if force and review.status == "done":
            if review.superseded_by is not None or (
                expected_round is not None and review.round != expected_round
            ):
                # Another forced run took this round already (FOR UPDATE re-reads the row but
                # cannot see the newer one): one paid rerun per request.
                log.info("forced review already taken", extra={"review_id": review.id})
                self._unclaimed = "đã có lần review mới hơn cho thay đổi này"
                return None
            previous = review
            review = Review(**{**values, "round": previous.round + 1})
            self._session.add(review)
            self._session.flush()
            # A pointer now; previous stays "done" (and counted) until the new round succeeds.
            previous.superseded_by = review.id
            log.info(
                "review round started",
                extra={"review_id": review.id, "round": review.round, "previous": previous.id},
            )
        elif review.status in FINISHED or (review.status == "running" and not stale):
            log.info(
                "review already handled", extra={"review_id": review.id, "status": review.status}
            )
            self._unclaimed = (
                None  # running elsewhere: the live view shows that run
                if review.status == "running"
                else f"đã có kết quả ({review.status}, lần {review.round}); "
                "dùng ↻ Review lại để chạy lần mới"
            )
            return None
        review.status, review.error = "running", None
        # A failed/skipped/stale row taken over: its old end time is not this run's (the list
        # showed "Đang chạy" beside a "Review xong" time, user 2026-11-13).
        review.finished_at = None
        review.basis = None  # a failed/skipped row taken over: its old basis is not this run's
        review.deep, review.mode = None, "fast"
        review.prompt_tokens, review.completion_tokens, review.cost_usd = 0, 0, Decimal(0)
        review.started_at = self._clock()
        # A failed/skipped/stale row taken over records what asked for this run.
        review.trigger, review.requested_by_user_id = trigger, requested_by
        self._session.flush()
        return review

    def _finish(self, review: Review, status: str, error: str | None = None) -> Review:
        review.status, review.error = status, error
        review.finished_at = self._clock()
        if status == "done":
            # The same change at the same sha, reviewed under an older rubric, lives in a row
            # of its own (uq_reviews_target has the rubric): once this one is done the older
            # one is history, or the change would count twice (docs/specs/37 §2).
            self._session.execute(
                update(Review)
                .where(
                    Review.target_type == review.target_type,
                    Review.mr_id.is_not_distinct_from(review.mr_id),
                    Review.commit_sha.is_not_distinct_from(review.commit_sha),
                    Review.reviewed_sha == review.reviewed_sha,
                    Review.rubric_version != review.rubric_version,
                    Review.status == "done",
                    Review.id != review.id,
                )
                .values(status="superseded", superseded_by=review.id)
            )
        # `deep` and `basis` are filled in place while the review runs (and the profile step
        # flushes in between): tell the session they changed, or the last keys are lost.
        for column in ("deep", "basis"):
            if getattr(review, column) is not None:
                flag_modified(review, column)
        if status == "done" and review.round > 1:
            # The new round replaces the one it was forced from, only now that it has a result.
            self._session.execute(
                update(Review)
                .where(Review.superseded_by == review.id, Review.status == "done")
                .values(status="superseded")
            )
        self._session.flush()
        log.info(
            "review finished", extra={"review_id": review.id, "status": status, "error": error}
        )
        return review

    def _member_may_try(self, review: Review) -> bool:
        """While the LLM is marked down, a member's own request (app/workers/queues.py) does not
        wait for the next probe when a Claude account is usable again (a backup, or one whose
        retry time has come): it runs now, and the probe is brought forward so the reviews
        waiting for the LLM follow soon (user 2026-11-09)."""
        from app.workers.queues import ASKED_TRIGGERS  # lazy: the queue module pulls in rq

        if review.trigger not in ASKED_TRIGGERS:
            return False
        if not llm_accounts.stored_account_ready(self._session):
            return False
        llm_recovery.probe_soon(self._session)
        log.info("llm down, a member's review tries an account", extra={"review_id": review.id})
        return True

    def _fail(self, review: Review, error: str) -> Review:
        settings = self._settings
        # Only the LLM's own errors ("llm: ..."); a GitLab connection error is not an outage.
        outage = error.startswith("llm:") and llm_recovery.is_llm_outage(error)
        if settings.llm_auto_resume and outage:
            # The LLM is down: this review waits for it, and the outage is opened (once).
            review.llm_retry = True
            llm_recovery.mark_down(self._session, error, settings.llm_probe_interval_min)
        return self._finish(review, "failed", error[:1000])

    def _run(
        self,
        review: Review,
        project: Project,
        target: ReviewTarget,
        entries: list[dict[str, Any]],
        sha: str,
    ) -> Review:
        settings = self._settings
        if project.allow_external_llm is False:
            # Phase 0: no local provider in v1, so these projects are not reviewed.
            return self._finish(review, "skipped", "project does not allow external LLM")

        prepared = prepare(entries, settings.ignore_paths, settings.sensitive_paths)
        self._reviewed_files[review.id] = prepared.files
        self._reviewed_deleted[review.id] = prepared.deleted
        review.loc_reviewed = prepared.loc
        if not prepared.files:
            return self._finish(review, "skipped", NOTHING_TO_REVIEW)
        over_limit = prepared.loc > settings.max_review_loc
        if over_limit and not settings.ignore_loc_limit:
            return self._finish(review, "skipped", f"{TOO_LARGE}: {prepared.loc} LOC")
        if (
            settings.llm_auto_resume
            and llm_recovery.is_down(self._session)
            and not self._member_may_try(review)
        ):
            # The LLM is known down: do not call it; this review waits for the resume.
            review.llm_retry = True
            return self._finish(review, "failed", llm_recovery.WAITING_ERROR)
        over_budget = self._over_budget(review, project)
        if over_budget is not None:
            # "failed", not "skipped": the review can be re-run once the budget allows it.
            # The detail after ":" stays in CodePulse (public_error keeps the kind only).
            return self._fail(review, f"monthly LLM budget reached: {over_budget}")

        # What the project is and how its team reviews: the compiled review knowledge
        # (docs/specs/19; its DOMAIN is the profile) or, while a project has none, the cached
        # profile and the .claude files this change needs (docs/specs/17/18, kept as the
        # fallback of lộ trình step 1).
        target.knowledge, knowledge_info, has_domain = self._knowledge_block(project, prepared)
        target.profile, profile_source = self._profile_block(project, has_domain)
        guidance: list[dict[str, Any]] = []
        if not target.knowledge:
            target.guidance, guidance = self._guidance(review, project, target, prepared, sha)
        sets = project_sets(self._session, project.business_project_id)
        self._criteria[review.id] = sets
        target.criteria = render_criteria(
            [
                CriteriaPromptSet(
                    s.set_id, s.name, [(c.key, c.name, c.description) for c in s.components]
                )
                for s in sets
            ]
        )
        # docs/specs/37 §4: the model sees the register, so a known gap is one note citing its
        # entry instead of a finding per route (the code still decides what an entry covers).
        known = risks_in_force(self._session, project, self._clock().date())
        target.risks = render_risks(known)
        review.basis = self._pending_basis.pop(review.id, None)
        bp = self._business(project)
        target.facts = render_facts(bp.review_facts if bp else None)  # docs/specs/37 §6
        if review.basis is not None and target.risks:
            review.basis["risk_register"] = {"shown": target.risks.count("\n") + 1}
        if review.basis is not None and target.facts:
            review.basis["facts"] = target.facts.count("\n") + 1
        if review.basis is not None and sets:
            review.basis["criteria"] = [
                {"set_id": s.set_id, "name": s.name, "version": s.version} for s in sets
            ]
        if review.basis is not None and over_limit:
            # Reviewed past MAX_REVIEW_LOC on a lead's request: say so where the run is described.
            review.basis["loc_limit"] = {"loc": prepared.loc, "max": settings.max_review_loc}
        if review.basis is not None:
            review.basis["checklists"] = select_checklists(
                [f.path for f in prepared.files], self._languages(prepared)
            )
            review.basis["fast_guidance"] = guidance[:40]
            review.basis["fast_profile"] = bool(target.profile)
            review.basis["profile_source"] = profile_source
            if profile_source == "cached" and project.profile is not None:
                review.basis["profile"] = {
                    "sha": (project.profile_sha or "")[:12],
                    "built_at": project.profile_at.isoformat() if project.profile_at else None,
                    "confidence": project.profile.get("confidence"),
                }
            if knowledge_info:
                review.basis["knowledge"] = knowledge_info

        review.deep = {}
        agent_on = self._agent is not None and settings.agent_review and project.deep_review
        agent_pass = agent_on and prepared.loc >= settings.agent_min_loc
        if agent_on and not agent_pass:
            review.deep["skipped"] = f"diff dưới {settings.agent_min_loc} LOC"
        # Everything the passes need from the database is loaded: end the transaction so none
        # stays open while the model works (docs/specs/19 §4.6).
        self._commit_step("prepare")
        self._static_pass(review, project, entries, sha, target)
        if self._settings.test_hint:
            target.tests, tests_seen = testing_hint(entries)
            if review.basis is not None:
                review.basis["tests"] = tests_seen
        outcome: PassOutcome | None = None
        if self._agent is not None and (agent_pass or self._verify_on()):
            # One checkout for the whole review: the agentic pass, the ±30 lines of context and
            # the verification all read from it (docs/specs/19 §4.1).
            self._step(review.id, "checkout", "tải mã nguồn")
            try:
                with checkout(
                    self._client,
                    project.external_id,
                    sha,
                    max_archive_bytes=settings.agent_max_archive_bytes,
                    sensitive_paths=settings.sensitive_paths,
                ) as (root, stats):
                    review.deep["files_seen"] = stats.files
                    outcome = self._passes(review, project, target, prepared, sha, root, agent_pass)
            except (ArchiveTooLarge, CheckoutError) as exc:
                review.deep["error"] = "checkout"
                review.deep["detail"] = str(exc)[:200]
                log.warning("checkout failed; no-tool review", extra={"review_id": review.id})
        if outcome is None:
            outcome = self._passes(review, project, target, prepared, sha, None, False)
        if outcome.failed is not None:
            return self._fail(review, outcome.failed)
        return self._store(review, prepared, outcome)

    def _house_rules(self, review: Review, project: Project, outcome: PassOutcome) -> None:
        """docs/specs/36 §4, on what the model returned and before the verification picks the
        most severe findings to check: the severity rules applied by code, then the risks the
        dự án accepted. What was applied goes into the review's basis."""
        bp = self._business(project)
        enforced = enforce(outcome.findings, project_rules(bp.severity_rules if bp else None))
        # docs/specs/37 §2: then the ladder on the reach the model declared.
        reach: list[dict[str, Any]] = []
        if self._settings.exposure_rules:
            enforced.findings, reach = enforce_exposure(enforced.findings)
        # A finding a dispute or a close already settled keeps that decision (_store).
        decided = frozenset(decided_before(self._session, review))
        # docs/specs/37 §3: what another review of the repo already holds open is not charged
        # again (nor verified again); a decision made in this MR / commit comes first.
        held = open_elsewhere(
            self._session,
            review,
            project,
            {
                f.file_path
                for f in enforced.findings
                if f.status == "open" and f.severity != "info" and f.fingerprint not in decided
            },
        )
        enforced.findings, repeated = apply_duplicates(enforced.findings, held, decided)
        outcome.findings, accepted = apply_risks(
            enforced.findings,
            risks_in_force(self._session, project, self._clock().date()),
            decided,
        )
        if review.basis is not None:
            if enforced.applied:
                review.basis["severity_enforced"] = enforced.applied[:50]
            if reach:
                review.basis["exposure_enforced"] = reach[:50]
            if repeated:
                review.basis["duplicates"] = repeated[:50]
            if accepted:
                review.basis["accepted_risks"] = accepted[:50]
        # Read from the database between two model calls: end the transaction (19 §4.6).
        self._commit_step("rules")

    def _static_pass(
        self,
        review: Review,
        project: Project,
        entries: list[dict[str, Any]],
        sha: str,
        target: ReviewTarget,
    ) -> None:
        """Gitleaks / Semgrep on the files the change touches, read at `sha`; what lies on its
        added lines becomes hints in the prompt and rows kept with the review (docs/specs/07).
        Never fails the review: a missing tool or an error is noted in the basis."""
        s = self._settings
        if not s.static_analysis or not project.static_analysis:
            return
        tools = self._static_tools()
        if not any(tools.values()):
            self._static[review.id] = StaticReport(
                tools={name: ToolRun(error="chưa cài trên worker") for name in tools}
            )
            return
        self._step(review.id, "static", "kiểm tra tĩnh")
        # One budget for the whole step (reading the files and both tools): the review job's
        # timeout counts 2 x STATIC_TIMEOUT_S for it (app/workers/review_jobs.py).
        started = time.monotonic()
        deadline = started + 2 * s.static_timeout_s
        files: dict[str, str] = {}
        added: dict[str, set[int]] = {}
        sensitive: set[str] = set()
        for entry in entries:
            if time.monotonic() - started > s.static_timeout_s / 2:
                break  # GitLab is slow: check what was read
            path = entry.get("new_path") or ""
            if (
                not path
                or entry.get("deleted_file")
                or not entry.get("diff")
                or is_ignored(path, s.ignore_paths)
            ):
                continue
            lines = set(parse_diff(path, entry["diff"]).added_lines)
            if not lines:
                continue
            if len(files) >= s.static_max_files:
                break
            try:
                text = self._client.file_raw(project.external_id, path, sha)
            except GitLabError:
                continue
            if len(text.encode("utf-8")) > s.static_max_file_bytes or "\x00" in text:
                continue
            files[path] = text
            added[path] = lines
            if is_ignored(path, s.sensitive_paths):
                sensitive.add(path)  # scanned for secrets; no line of it is kept
        try:
            # A slot is waited for while the tools still keep one whole STATIC_TIMEOUT_S; a
            # review that gets none goes on without hints (docs/specs/07, the 2026-12-01 OOM).
            with self._static_slot(deadline - s.static_timeout_s) as free:
                if free:
                    report = self._static_runner(
                        files,
                        added,
                        semgrep_config=s.semgrep_config,
                        timeout_s=s.static_timeout_s,
                        tools=tools,
                        deadline=deadline,
                        sensitive=sensitive,
                    )
                else:
                    log.info("static analysis skipped: no slot", extra={"review_id": review.id})
                    report = StaticReport(
                        tools={name: ToolRun(error=STATIC_BUSY) for name in tools}
                    )
        except JobTimeoutException:
            raise  # the job is over: not a tool error to carry on from
        except Exception:
            log.exception("static analysis failed", extra={"review_id": review.id})
            return
        self._static[review.id] = report
        target.static = render_hints(report.findings)

    def _static_slot(self, wait_until: float) -> contextlib.AbstractContextManager[bool]:
        """The right to run the static tools now (app/static_analysis/slots.py)."""
        s = self._settings
        if self._static_gate is not None:
            return self._static_gate(wait_until)
        if s.static_max_parallel <= 0:
            return contextlib.nullcontext(True)
        from app.db import get_redis  # lazy: only a worker with a limit needs Redis here

        return static_slot(
            get_redis(),
            s.static_max_parallel,
            # The step's whole budget, and a margin for the tools' version probes (20 s each)
            # and the kill of a timed-out process group.
            ttl_s=2 * s.static_timeout_s + 90,
            wait_until=wait_until,
        )

    def _store_static(self, review: Review, ai: list[Any]) -> None:
        """The static findings of this review, each marked when an AI finding sits on the same
        lines (±3): the model agreed. Not counted anywhere yet (docs/specs/07, shadow mode)."""
        report = self._static.pop(review.id, None)
        if report is None:
            return
        spans = [(f.file_path, f.line_start or 0, f.line_end or f.line_start or 0) for f in ai]
        for sf in report.findings:
            agreed = any(
                path == sf.file_path and start - 3 <= sf.line_end and sf.line_start <= end + 3
                for path, start, end in spans
            )
            self._session.add(
                ReviewStaticFinding(
                    review_id=review.id,
                    tool=sf.tool,
                    rule_id=sf.rule_id,
                    severity=sf.severity,
                    category=sf.category,
                    file_path=sf.file_path,
                    line_start=sf.line_start,
                    line_end=sf.line_end,
                    title=sf.title[:300],
                    message=sf.message,
                    code_excerpt=sf.excerpt,
                    fingerprint=sf.fingerprint,
                    confirmed_by_ai=agreed,
                )
            )
        review.basis = {**(review.basis or {}), "static": report.basis()}

    @staticmethod
    def _languages(prepared: PreparedDiff) -> set[str]:
        return {lang for piece in chunk(prepared, 10**9) for lang in languages(piece).split(", ")}

    def _profile_block(self, project: Project, has_domain: bool) -> tuple[str, str]:
        """The PROFILE block of the prompt and where it came from (`knowledge`, `cached`,
        `none`). The knowledge's DOMAIN section is the profile of a review; the cached
        `project.profile` is the fallback while a repo has no knowledge or its knowledge has
        no domain. The review path never builds a profile: `refresh_profile_job` (the Admin
        button, from the default branch) is its only writer, because the reviewed sha is the
        author's and must not become the premise it is judged by."""
        if has_domain:
            return KNOWLEDGE_DOMAIN_NOTE, "knowledge"
        if project.profile:
            return render_profile(project.profile), "cached"
        return "", "none"

    def _knowledge_block(
        self, project: Project, prepared: PreparedDiff
    ) -> tuple[str, dict[str, Any], bool]:
        """The compiled review knowledge for the prompt (docs/specs/19 §3), the basis entry
        describing it, and whether it carries a DOMAIN section (then it is the profile too).
        Empty when the repo has no RK yet: then the .claude guidance path of docs/specs/17/18
        is used (the review job builds the first RK before the review)."""
        ref = project.default_branch or "HEAD"
        try:
            claude_sha = knowledge.claude_tree_sha(self._client, project.external_id, ref)
        except Exception:  # staleness is informational; never block a review on it
            claude_sha = None
        loaded = knowledge.load_for_review(
            self._session,
            project,
            claude_sha,
            None,  # shared sha: unknown here, so the shared part never counts as stale
            max_tokens=self._settings.knowledge_tokens,
        )
        if loaded is None:
            return "", {}, False
        signals = detect_signals(prepared.files)
        diff_text = "\n".join(f.render() for f in prepared.files)[:200_000]
        checks = knowledge.select_checks(
            loaded.knowledge, [f.path for f in prepared.files], signals, diff_text
        )
        text = knowledge.render_for_review(loaded.knowledge, checks)
        info = knowledge.basis_for(loaded.knowledge, checks, loaded.stale, loaded.approved)
        info["signals"] = sorted(signals)
        if loaded.orphans:
            info["orphan_edits"] = loaded.orphans[:20]
        return text, info, bool(text) and not loaded.knowledge.domain.empty

    def _api_context(self, project: Project, sha: str) -> ContextFetcher:
        """Without a checkout the ±30 lines of context come from GitLab, one file at a time."""

        def fetch(path: str) -> str | None:
            try:
                return self._client.file_raw(project.external_id, path, sha)
            except GitLabError:
                return None  # context is a bonus; the diff alone is reviewable

        return fetch

    def _passes(
        self,
        review: Review,
        project: Project,
        target: ReviewTarget,
        prepared: PreparedDiff,
        sha: str,
        root: Path | None,
        agent_pass: bool,
    ) -> PassOutcome:
        """[1] with the repository open when asked and possible, else (or on its failure) [1']
        the no-tool pass; then [2] the verification when there is a checkout to verify in."""
        settings = self._settings
        fetch_context = (
            context_reader(root) if root is not None else self._api_context(project, sha)
        )
        outcome: PassOutcome | None = None
        assert review.deep is not None  # noqa: S101 - _run() set it
        if agent_pass and root is not None and self._agent is not None:
            try:
                outcome = self._agent_pass(
                    review, project, target, prepared, sha, root, fetch_context
                )
            except (LLMError, ReviewParseError, GitLabError) as exc:
                review.deep["fallback"] = {
                    "from": "agentic",
                    "error": f"{exc.__class__.__name__}: {str(exc)[:200]}",
                }
                log.warning(
                    "agentic pass failed; no-tool pass instead",
                    extra={"review_id": review.id, "error": exc.__class__.__name__},
                )
            except Exception as exc:  # the no-tool pass always survives the agentic one
                review.deep["fallback"] = {"from": "agentic", "error": exc.__class__.__name__}
                log.exception(
                    "agentic pass crashed; no-tool pass instead", extra={"review_id": review.id}
                )
        if outcome is None:
            outcome = self._fast_pass(review, target, prepared, fetch_context)
            if outcome.failed is not None:
                return outcome
        review.mode = outcome.mode
        self._house_rules(review, project, outcome)
        if root is not None and self._agent is not None and self._verify_on():
            self._step(review.id, "verify", "kiểm chứng finding")
            verified, report = verify(
                outcome.findings,
                agent=self._agent,
                root=root,
                diff_files={f.path: f for f in prepared.files},
                project=target.project,
                target=target_header(target),
                knowledge=target.knowledge,
                max_findings=settings.verify_max_findings,
                max_turns=settings.verify_max_turns,
                timeout_s=settings.verify_timeout_s,
                on_result=lambda result: self._add_usage(review, result),
                on_batch=lambda n, total: self._step(review.id, "verify", f"lời gọi {n}/{total}"),
            )
            outcome.findings = verified
            review.deep["verification"] = report.as_dict()
        else:
            # Not a failure of [2]: it was not configured to run, so the findings stand as
            # reported (`skipped`, pre-v4 semantics) instead of waiting for a person.
            outcome.findings = skipped_status(outcome.findings)
            review.deep["verification"] = {"skipped": self._verify_skip_reason()}
        return outcome

    def _verify_on(self) -> bool:
        return self._settings.verify and self._settings.verify_max_findings > 0

    def _verify_skip_reason(self) -> str:
        """Why [2] did not run, when it did not (the checkout is the only run-time reason)."""
        settings = self._settings
        if not settings.verify:
            return "tắt"
        if self._agent is None:
            return "không có provider có tool"
        if settings.verify_max_findings <= 0:
            return "VERIFY_MAX_FINDINGS=0"
        return "không có bản sao mã nguồn"

    def _agent_pass(
        self,
        review: Review,
        project: Project,
        target: ReviewTarget,
        prepared: PreparedDiff,
        sha: str,
        root: Path,
        fetch_context: ContextFetcher,
    ) -> PassOutcome:
        """[1] docs/specs/19 §4.2: the lean prompt over the whole diff (chunked only above
        REVIEW_CHUNK_TOKENS), Read/Grep/Glob in the checkout. Raises on CLI, timeout or an
        answer that does not validate after one repair; the caller falls back to [1']."""
        settings, agent = self._settings, self._agent
        assert agent is not None  # noqa: S101 - checked by the caller
        pieces = chunk(prepared, settings.chunk_tokens, fetch_context)
        self._step(review.id, "agent", f"{len(pieces)} phần, agent đang đọc code", loc=prepared.loc)
        outcome = PassOutcome("agent", chunks=len(pieces))
        raw: list[AgentFinding] = []
        summaries: list[str] = []
        intents: list[Intent] = []
        files_read: set[str] = set()
        tool_calls: dict[str, int] = {}
        for number, piece in enumerate(pieces, 1):
            if len(pieces) > 1:
                self._step(review.id, "agent", f"phần {number}/{len(pieces)}")
            tracker = LiveTracker(str(root))
            result = review_chunk_in_repo(
                agent,
                self._provider,
                build_agent_prompt(target, piece),
                str(root),
                max_turns=settings.agent_max_turns,
                timeout_s=settings.agent_timeout_s,
                on_event=lambda event, t=tracker: self._live(review.id, t, event),
            )
            for call in result.calls:
                self._add_usage(review, call)
                outcome.cost_usd += call.cost_usd
            review.model = result.calls[0].model
            review.llm_account = (result.calls[0].raw or {}).get("llm_account")
            outcome.turns += int((result.calls[0].raw or {}).get("num_turns") or tracker.turns)
            files_read |= tracker.reads
            for name, n in tracker.tools.items():
                tool_calls[name] = tool_calls.get(name, 0) + n
            raw += result.review.findings
            summaries.append(result.review.summary.strip())
            if result.review.intent is not None:
                intents.append(result.review.intent)
            outcome.applied_rules += [r.model_dump() for r in result.review.applied_rules]
            outcome.project_fit += [
                n for n in result.review.project_fit if n not in outcome.project_fit
            ]
        processed = agent_findings(
            raw, {f.path: f for f in prepared.files}, root, settings.min_confidence
        )
        outcome.findings = processed.findings
        outcome.dropped = dict(processed.dropped)
        outcome.summary = "\n\n".join(s for s in summaries if s)
        outcome.intent = merge_intents(intents)
        outcome.project_fit = outcome.project_fit[:6]
        # What the agent did in the repository, kept past the hour-long live view: paths and
        # counts only, never file contents. Set only once the pass succeeded.
        assert review.deep is not None  # noqa: S101 - _run() set it
        review.deep["tool_calls"] = tool_calls
        review.deep["files_read"] = sorted(files_read)[:MAX_FILES_READ]
        review.deep["files_read_total"] = len(files_read)
        return outcome

    def _fast_pass(
        self,
        review: Review,
        target: ReviewTarget,
        prepared: PreparedDiff,
        fetch_context: ContextFetcher,
    ) -> PassOutcome:
        """[1'] the no-tool pass of docs/specs/06: the same prompt (minus the repository), the
        diff in chunks of MAX_TOKENS_PER_CHUNK. Never raises: `failed` carries the error."""
        settings = self._settings
        pieces = chunk(prepared, settings.max_tokens_per_chunk, fetch_context)
        self._step(
            review.id, "llm", f"{len(pieces)} phần", loc=prepared.loc, files=len(prepared.files)
        )
        outcome = PassOutcome("fast", chunks=len(pieces))
        calls: list[ReviewResult] = []
        raw: list[LLMFinding] = []
        summaries: list[str] = []
        intents: list[Intent] = []
        try:
            for number, piece in enumerate(pieces, 1):
                if len(pieces) > 1:
                    self._step(review.id, "llm", f"phần {number}/{len(pieces)}")
                result = review_chunk(self._provider, build_prompt(target, piece))
                calls += result.calls
                raw += result.review.findings
                summaries.append(result.review.summary.strip())
                if result.review.intent is not None:
                    intents.append(result.review.intent)
        except (LLMError, ReviewParseError) as exc:
            self._record_usage(review, calls)
            outcome.failed = f"llm: {exc}"
            return outcome
        self._record_usage(review, calls)
        outcome.cost_usd = sum(c.cost_usd for c in calls)
        processed = postprocess(raw, {f.path: f for f in prepared.files}, settings.min_confidence)
        outcome.findings = processed.findings
        outcome.dropped = dict(processed.dropped)
        outcome.summary = "\n\n".join(s for s in summaries if s)
        outcome.intent = merge_intents(intents)
        return outcome

    def _store(self, review: Review, prepared: PreparedDiff, outcome: PassOutcome) -> Review:
        settings = self._settings
        self._step(review.id, "save")
        # A finding already decided wrong / accepted in another review of this MR or commit
        # (dispute, close) keeps that decision when reported again (app/review/status.py).
        decided = decided_before(self._session, review)
        final = [
            replace(f, status=decided[f.fingerprint][0], severity=decided[f.fingerprint][1])
            if f.status == "open" and f.fingerprint in decided and _keeps(f, decided[f.fingerprint])
            else f
            for f in outcome.findings
        ]
        sets = self._criteria.pop(review.id, [])
        stored: list[ReviewFinding] = []
        for f in final:
            stored.append(
                ReviewFinding(
                    criteria=clean_criteria(f.criteria, sets),
                    review_id=review.id,
                    source="ai",
                    severity=f.severity,
                    category=f.category,
                    file_path=f.file_path,
                    line_start=f.line_start,
                    line_end=f.line_end,
                    title=f.title,
                    message=f.message,
                    suggestion=f.suggestion,
                    code_excerpt=f.code_excerpt,
                    confidence=Decimal(str(f.confidence)),
                    fingerprint=f.fingerprint,
                    rule_id=f.rule_id,
                    status=f.status,
                    verified=f.verified,
                    verification=f.verification,
                    exposure=f.exposure,
                    duplicate_of=f.duplicate_of,
                )
            )
        self._session.add_all(stored)
        self._store_static(review, final)
        review.verdict, review.risk_score = assess(
            (f.severity, f.status, f.verified) for f in final
        )
        review.intent = outcome.intent
        review.score = Decimal(
            str(
                review_score(
                    [ScoredFinding(f.severity, f.confidence, f.status, f.verified) for f in final],
                    prepared.loc,
                    weights_for(RUBRIC_VERSION, settings.scoring_weights),
                    RUBRIC_VERSION,
                    settings.verify_min_confidence_unverified,
                )
            )
        )
        review.summary = redact(outcome.summary)[:4000]
        if sets:
            self._store_criteria(review, sets, stored)
        review.deep = {
            **(review.deep or {}),
            "mode": outcome.mode,
            "chunks": outcome.chunks,
            "turns": outcome.turns,
            "cost_usd": round(outcome.cost_usd, 4),
            "dropped": outcome.dropped,
            "applied_rules": outcome.applied_rules[:100],
            "project_fit": outcome.project_fit,
        }
        if review.basis is not None:
            # docs/specs/19 §4.6: which rules the agent said apply, for the basis card.
            review.basis["applied_rules"] = [
                {"rule_id": r["rule_id"], "applies": r["applies"], "where": r["where"]}
                for r in outcome.applied_rules[:60]
            ]
        log.info(
            "review postprocessed",
            extra={
                "review_id": review.id,
                "kept": len(final),
                "dropped": outcome.dropped,
                "mode": review.mode,
                "verdict": review.verdict,
            },
        )
        return self._finish(review, "done")

    def _store_criteria(
        self, review: Review, sets: list[SetVersion], findings: list[ReviewFinding]
    ) -> None:
        """docs/specs/22 §4: the review's score under every set of its dự án, at the set's
        current version. In a savepoint: a failure here costs the criteria scores (the job
        recomputes them), never the review."""
        # Outside the savepoint: the review and its findings (their ids, for the breakdown) must
        # not fail under a "criteria scores not stored" log.
        self._session.flush()
        try:
            with self._session.begin_nested():
                store_scores(
                    self._session,
                    review,
                    sets,
                    self._settings.scoring_weights,
                    self._settings.verify_min_confidence_unverified,
                    findings=findings,
                )
        except Exception:
            log.exception("criteria scores not stored", extra={"review_id": review.id})

    def _guidance(
        self,
        review: Review,
        project: Project,
        target: ReviewTarget,
        prepared: PreparedDiff,
        sha: str,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Fallback while a project has no compiled knowledge (docs/specs/19 lộ trình step 1):
        the .claude files for the prompt, from the dự án's shared repo and the reviewed repo's
        own `.claude`, chosen by what the change touches (review procedure first, then
        CLAUDE.md, rules and skills that match), and a record per file for the basis. Empty
        when neither exists or can be read."""
        business = self._business(project)
        shared_files: list[claude_kit.KitFile] = []
        if business is not None and business.claude_repo_path:
            self._step(review.id, "llm", f"đọc repo .claude {business.claude_repo_path}")
            shared = load_shared_config(
                self._client,
                business,
                project.connection_id,
                sensitive_paths=self._settings.sensitive_paths,
                file_chars=self._settings.claude_file_chars,
            )
            shared_files = shared.files if shared else []
        in_diff = {f.path for f in prepared.files} | set(prepared.excluded)
        repo_files, _ = load_repo_claude(
            self._client,
            project,
            sha,
            changed=in_diff,
            sensitive_paths=self._settings.sensitive_paths,
            file_chars=self._settings.claude_file_chars,
        )
        if not shared_files and not repo_files:
            return "", []
        # Of two equal files select() keeps the first: the repo's own copy.
        chosen = claude_kit.select(
            [*repo_files, *shared_files],
            prepared.files,
            target.title,
            target.description,
            include_globs(business.claude_repo_include if business else None),
        )
        picked = [*chosen.procedure, *chosen.ranked]
        shared_name = business.claude_repo_path if business else ""
        packed = pack_instructions(
            [
                (
                    "shared",
                    f"repo {shared_name}",
                    "",
                    [f.doc() for f in picked if f.source == "shared"],
                ),
                (
                    "repo",
                    f"của repo {project.path_with_namespace}",
                    "",
                    [f.doc() for f in picked if f.source == "repo"],
                ),
            ],
            self._settings.fast_guidance_chars,
        )
        why = {f.path: f.why for f in picked}
        for record in packed.records:
            record["why"] = why.get(record["path"], [])
        return packed.text, packed.records

    def _add_usage(self, review: Review, call: ReviewResult) -> None:
        review.prompt_tokens = (review.prompt_tokens or 0) + call.prompt_tokens
        review.completion_tokens = (review.completion_tokens or 0) + call.completion_tokens
        review.cost_usd = Decimal(str(round(float(review.cost_usd or 0) + call.cost_usd, 4)))

    def month_spend_usd(self) -> float:
        """Reviews plus knowledge builds this month (docs/specs/19 §6: one budget)."""
        from app.workers.knowledge_jobs import month_spend_usd  # lazy: the worker imports us

        return month_spend_usd(self._session, self._clock())

    def _over_budget(self, review: Review, project: Project) -> str | None:
        """docs/specs/06: pause over MONTHLY_LLM_BUDGET_USD; 13: alert from 80%. None while
        within budget, else "<spent> / <budget> USD" for the review's error."""
        budget = self._settings.monthly_budget_usd
        if budget <= 0:
            return None
        from app.workers.knowledge_jobs import month_spend_breakdown  # lazy: worker imports us

        spend = month_spend_breakdown(self._session, self._clock())
        spent = spend["total_usd"]
        context = {
            **spend,
            "spent_usd": spent,
            "budget_usd": budget,
            "review_id": review.id,
            "project_id": project.id,
        }
        if spent >= budget:
            log.error(
                "monthly LLM budget reached, reviews paused: %.2f / %.2f USD "
                "(reviews %.2f, knowledge %.2f, commands %.2f since %s); "
                "raise MONTHLY_LLM_BUDGET_USD or wait for next month",
                spent,
                budget,
                spend["reviews_usd"],
                spend["knowledge_usd"],
                spend["commands_usd"],
                spend["month_start"],
                extra=context,
            )
            return f"{spent:.2f} / {budget:.2f} USD"
        if spent >= 0.8 * budget:
            log.warning(
                "monthly LLM budget above 80%%: %.2f / %.2f USD", spent, budget, extra=context
            )
        return None

    def _record_usage(self, review: Review, calls: list[ReviewResult]) -> None:
        if not calls:
            return
        review.model = calls[-1].model
        review.llm_account = (calls[-1].raw or {}).get("llm_account")
        for call in calls:
            self._add_usage(review, call)
