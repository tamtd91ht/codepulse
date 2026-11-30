"""Run the AI second look at a dispute (app/review/dispute_check.py), queued by a lead from
the dispute (POST /disputes/{id}/ai-check). The file comes from GitLab at the reviewed commit;
a commit the dispute names ("already fixed in <sha>") is read too: its diff, and where it stands
against the reviewed commit (GitLab's merge base: a fact, not the model's guess), with the other
files the finding or the dispute name. No transaction stays open while GitLab or the model work.
The call's cost is audited as `dispute.ai_check.cost` and counts toward the month's LLM budget."""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.admin_settings import monthly_budget_usd, with_overrides
from app.api.access import review_repo
from app.api.audit import audit
from app.collector.gitlab.client import GitLabError
from app.collector.gitlab.diffstat import is_ignored
from app.collector.sync import ClientFactory, client_factory
from app.config import Settings, get_settings
from app.crypto import secret_box
from app.db import get_sessionmaker
from app.models import Connection, FindingDispute, Review, ReviewFinding
from app.review.dispute_check import (
    MAX_CITED,
    MAX_DIFF_CHARS,
    analyse,
    build_prompt,
    cited_commits,
    numbered,
    numbered_window,
    type_names,
)
from app.review.masking import is_config, mask_code, mask_config
from app.review.prepare import prepare, redact
from app.review.providers import LLMProvider, build_provider
from app.review.resolve import repo_path
from app.workers.closure_jobs import TREE_LIMIT, _closeness, _committed, _matches, _named

log = logging.getLogger(__name__)

COST_ACTION = "dispute.ai_check.cost"
# A check that has not finished in this long (its job died) no longer blocks a new one.
STALE = timedelta(minutes=15)
ACTIVE = ("queued", "running")


def running(dispute: FindingDispute, now: datetime | None = None) -> bool:
    at = dispute.ai_requested_at
    return (
        dispute.ai_status in ACTIVE and at is not None and (now or datetime.now(UTC)) - at < STALE
    )


# Larger files (generated, minified) are not read: the model sees the finding only.
MAX_FILE_BYTES = 200_000


MAX_OTHERS = 3  # other files shown (those the finding or the dispute name)
MAX_NAMES = 8  # names looked up in the repo's tree
MAX_TITLE = 200
GITLAB_SECONDS = 120  # all GitLab reads of one check
REVIEW_STATUS = ("queued", "running", "done", "failed", "skipped", "superseded")

RELATION = {
    "same": "chính là commit được review",
    "inside": "đã nằm trong code được review (là tổ tiên của commit được review)",
    "after": "đến SAU commit được review (code được review chưa có nó)",
    "apart": "không nằm trong lịch sử của commit được review (nhánh khác, hoặc lúc đó chưa gộp)",
}


@dataclass
class Cited:
    """A commit the dispute names, as GitLab knows it."""

    sha: str  # as written (maybe short)
    full: str | None = None  # None: not in this repo
    title: str = ""
    when: datetime | None = None
    relation: str | None = None  # a key of RELATION; None: could not be established
    diff: list[Any] = field(default_factory=list)
    reviewed_at: datetime | None = None  # CodePulse's own review of this commit, if any
    reviewed_status: str | None = None

    @property
    def paths(self) -> list[str]:
        out: list[str] = []
        for entry in self.diff:
            if not isinstance(entry, dict):
                continue
            path = entry.get("new_path") or entry.get("old_path")
            if path and path not in out:
                out.append(str(path))
        return out


def _stamp(when: datetime | None) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC") if when else "không rõ lúc nào"


def read_cited(client: Any, project_id: int, shas: list[str], reviewed_sha: str) -> list[Cited]:
    """The cited commits and where each stands against the reviewed commit. A commit GitLab
    does not have stays in the list (`full` None): the model is told, never left to guess."""
    out: list[Cited] = []
    for sha in shas[:MAX_CITED]:
        cited = Cited(sha)
        try:
            info = client.commit(project_id, sha)
        except (GitLabError, ValueError):  # ValueError: a 200 that is not JSON (a proxy's page)
            out.append(cited)
            continue
        if not isinstance(info, dict) or not info.get("id"):
            out.append(cited)
            continue
        cited.full = str(info["id"])
        if any(c.full == cited.full for c in out):
            continue  # the same commit written twice
        out.append(cited)
        cited.title = str(info.get("title") or "")
        cited.when = _committed(info)
        try:
            cited.diff = [
                e for e in client.commit_diff(project_id, cited.full) if isinstance(e, dict)
            ]
        except (GitLabError, ValueError):
            cited.diff = []
        if cited.full == reviewed_sha:
            cited.relation = "same"
            continue
        try:
            base = client.merge_base(project_id, [cited.full, reviewed_sha])
        except GitLabError as exc:
            # No common ancestor is an answer; anything else leaves the order unknown.
            cited.relation = "apart" if exc.status_code == 404 else None
            continue
        except ValueError:
            continue
        base_sha = str(base.get("id") or "") if isinstance(base, dict) else ""
        if base_sha == cited.full:
            cited.relation = "inside"
        elif base_sha == reviewed_sha:
            cited.relation = "after"
        elif base_sha:
            cited.relation = "apart"
    return out


def cited_facts(
    cited: list[Cited],
    finding_path: str | None,
    review_created: datetime | None,
    unread: int = 0,
    elsewhere: int = 0,
) -> list[str]:
    """What the server established about the cited commits, one sentence each. Only the
    server's own words, shas, counts and times: no file path, commit title or link, which the
    author of the dispute controls and the prompt would present as trusted."""
    facts: list[str] = []
    for c in cited:
        if c.full is None:
            facts.append(f"Commit {c.sha[:12]} được dẫn: không tìm thấy trong repo này.")
            continue
        parts = [
            RELATION.get(c.relation or "", "không xác định được thứ tự với commit được review")
        ]
        paths = c.paths
        if finding_path and finding_path in paths:
            parts.append(f"có sửa file của finding (và {len(paths) - 1} file khác)")
        elif paths:
            parts.append(f"không chạm file của finding (sửa {len(paths)} file khác)")
        else:
            parts.append("không đọc được diff của nó")
        if c.reviewed_at is not None:
            gap = ""
            if review_created is not None:
                seconds = (c.reviewed_at - review_created).total_seconds()
                side = "sau" if seconds > 0 else "trước"
                gap = f", {side} review của finding {round(abs(seconds) / 60)} phút"
            status = c.reviewed_status if c.reviewed_status in REVIEW_STATUS else "?"
            parts.append(
                "CodePulse có review riêng cho commit này "
                f"(trạng thái {status}, tạo {_stamp(c.reviewed_at)}{gap})"
            )
        facts.append(
            f"Commit {c.full[:12]} được dẫn (commit lúc {_stamp(c.when)}): "
            + "; ".join(parts)
            + "."
        )
    if unread > 0:
        facts.append(f"Còn {unread} commit được dẫn không đọc (tối đa {MAX_CITED} commit một lần).")
    if elsewhere > 0:
        facts.append(f"Có {elsewhere} link commit ở repo khác: không đọc.")
    return facts


def _safe_diff(diff: list[Any], sensitive_paths: list[str]) -> tuple[list[Any], dict[str, str]]:
    """(entries that may be shown, path -> why not) of a cited commit's diff. A sensitive file
    is tested on both its names and on the bare file name (`.env*` must catch
    `config/.env-prod`, and a rename out of `.env`); a configuration file's diff is never
    shown, since a diff line cannot be masked the way the whole file is (app/review/masking)."""
    shown: list[Any] = []
    withheld: dict[str, str] = {}
    for entry in diff:
        if not isinstance(entry, dict):
            continue
        names = [str(p) for p in (entry.get("new_path"), entry.get("old_path")) if p]
        label = names[0] if names else "?"
        if any(
            is_ignored(p, sensitive_paths) or is_ignored(p.rsplit("/", 1)[-1], sensitive_paths)
            for p in names
        ):
            withheld[label] = "sensitive"
        elif any(is_config(p, sensitive_paths) for p in names):
            withheld[label] = "cấu hình"
        elif isinstance(entry.get("diff"), str | None):
            shown.append(entry)
    return shown, withheld


def render_cited(
    cited: list[Cited], finding_path: str | None, settings: Settings, limit: int = MAX_DIFF_CHARS
) -> str | None:
    """The cited commits' diffs (secrets redacted, sensitive and ignored files left out), the
    finding's file first; what does not fit is named, not silently dropped."""
    blocks: list[str] = []
    left = limit
    for c in cited:
        if c.full is None or not c.diff:
            continue
        safe, withheld = _safe_diff(c.diff, list(settings.sensitive_paths))
        part = prepare(safe, list(settings.ignore_paths), list(settings.sensitive_paths))
        part.excluded.update(withheld)
        title = redact(" ".join(c.title.split()))[:MAX_TITLE]
        lines = [f"## Commit {c.full[:12]}: {title}"]
        cut: list[str] = []
        for file in sorted(part.files, key=lambda f: f.path != finding_path):
            text = file.render()
            if len(text) > left:
                cut.append(file.path)
                continue
            lines.append(text)
            left -= len(text)
        if cut:
            lines.append("(không gửi vì quá dài: " + ", ".join(cut[:10]) + ")")
        if part.excluded:
            lines.append(
                "(không gửi: "
                + ", ".join(f"{p} ({why})" for p, why in list(part.excluded.items())[:10])
                + ")"
            )
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) or None


def other_files(
    client: Any,
    project_id: int,
    ref: str,
    finding_path: str | None,
    text: str,
    cited_paths: list[str],
    sensitive_paths: list[str],
) -> dict[str, str]:
    """Other files at the reviewed commit that the finding or the dispute name (a path, a file
    name, a class name), numbered and masked: a finding reported on a caller often has its cause
    in another file. Files a cited commit touches come first, then the nearest ones. The tree is
    walked only for a name no cited commit's file answers. Never raises."""
    paths, names = _named(text)
    names = (names + [n for n in type_names(text) if n not in names])[:MAX_NAMES]
    wanted = [p for p in map(repo_path, paths) if p]
    pool = list(cited_paths)
    if any(not any(_matches(n, p) for p in pool) for n in names):
        try:
            pool += [p for p in client.tree_paths(project_id, ref, TREE_LIMIT) if p not in pool]
        except GitLabError as exc:
            pool += [p for p in (getattr(exc, "partial", None) or []) if p not in pool]
        except ValueError:
            pass
    for name in names:
        found = sorted(
            (p for p in pool if _matches(name, p)),
            key=lambda p: (p not in cited_paths, -_closeness(p, finding_path), p),
        )
        wanted += found[:1]
    shown: dict[str, str] = {}
    for path in dict.fromkeys(wanted):
        if len(shown) >= MAX_OTHERS:
            break
        if path == finding_path or is_ignored(path, sensitive_paths):
            continue
        if is_ignored(path.rsplit("/", 1)[-1], sensitive_paths):
            continue
        try:
            raw = client.file_raw(project_id, path, ref)
        except GitLabError:
            continue  # not there at the reviewed commit (a file the fix adds, a wrong name)
        if len(raw) > MAX_FILE_BYTES or "\x00" in raw:
            continue
        shown[path] = numbered(
            mask_config(raw) if is_config(path, sensitive_paths) else mask_code(raw)
        )
    return shown


def _finish(session: Session, dispute_id: int, token: datetime, status: str, **values: Any) -> str:
    """Write this run's result only while the run is still the dispute's current one (a lead
    may have asked again after it was given up as stale)."""
    session.rollback()
    moved = session.execute(
        update(FindingDispute)
        .where(
            FindingDispute.id == dispute_id,
            FindingDispute.ai_requested_at == token,
            FindingDispute.ai_status.in_(ACTIVE),
        )
        .values(ai_status=status, ai_finished_at=datetime.now(UTC), **values)
    ).rowcount  # type: ignore[attr-defined]
    session.commit()
    return status if moved else "superseded"


def run_dispute_check(
    session: Session,
    dispute_id: int,
    make_client: ClientFactory,
    provider: LLMProvider,
    settings: Settings,
    requested_at: datetime | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> str:
    """`requested_at` is the run's token (the dispute's `ai_requested_at` when it was queued);
    None takes the current one."""
    dispute = session.get(FindingDispute, dispute_id)
    if dispute is None or dispute.ai_requested_at is None:
        return "not mine"
    token = requested_at or dispute.ai_requested_at
    claimed = session.execute(
        update(FindingDispute)
        .where(
            FindingDispute.id == dispute_id,
            FindingDispute.ai_status == "queued",
            FindingDispute.ai_requested_at == token,
        )
        .values(ai_status="running")
    ).rowcount  # type: ignore[attr-defined]
    session.commit()
    if not claimed:
        return "not mine"
    session.refresh(dispute)
    requested_by = dispute.ai_requested_by
    finding = session.get(ReviewFinding, dispute.finding_id) if dispute.finding_id else None
    review = session.get(Review, finding.review_id) if finding and finding.review_id else None
    project = review_repo(session, review) if review else None
    if finding is None or review is None or project is None:
        return _finish(
            session,
            dispute_id,
            token,
            "failed",
            ai_reason="Không tìm thấy finding, review hoặc repo.",
        )
    if project.allow_external_llm is False:
        return _finish(
            session, dispute_id, token, "failed", ai_reason="Repo này không cho dùng LLM bên ngoài."
        )
    budget = monthly_budget_usd(session, settings)
    if budget > 0:
        from app.workers.knowledge_jobs import month_spend_usd  # lazy: heavy module

        if month_spend_usd(session, clock()) >= budget:
            return _finish(
                session,
                dispute_id,
                token,
                "failed",
                ai_reason="Đã dùng hết ngân sách LLM tháng này.",
            )
    connection = session.get(Connection, project.connection_id)
    path = finding.file_path
    facts = {
        "severity": finding.severity,
        "category": finding.category,
        "title": finding.title,
        "message": finding.message,
        "suggestion": finding.suggestion,
        "code_excerpt": finding.code_excerpt,
        "line_start": finding.line_start,
        "line_end": finding.line_end,
    }
    reason, project_path, external_id = (
        dispute.reason or "",
        project.path_with_namespace,
        project.external_id,
    )
    ref = review.reviewed_sha
    review_created, target_type = review.created_at, review.target_type
    shas, elsewhere = cited_commits(reason, project_path)
    named_in = " ".join(
        str(v) for v in (finding.title, finding.message, finding.suggestion, reason) if v
    )
    line_start, line_end = finding.line_start, finding.line_end
    sensitive_paths = list(settings.sensitive_paths)
    # A sensitive file (SENSITIVE_PATHS) is never read for this: the model sees the finding only.
    sensitive = path is not None and (
        is_ignored(path, sensitive_paths) or is_ignored(path.rsplit("/", 1)[-1], sensitive_paths)
    )
    session.commit()  # nothing open while GitLab and the model work

    source: str | None = None
    cited: list[Cited] = []
    others: dict[str, str] = {}
    if connection is not None:
        # Bounded: a GitLab brown-out must not eat the job's time on retries; what could not
        # be read in time is simply not shown, and the check answers from the rest.
        with make_client(connection) as client, client.deadline(GITLAB_SECONDS), client.retries(1):
            if path and not sensitive:
                try:
                    text = client.file_raw(external_id, path, ref)
                    if len(text) <= MAX_FILE_BYTES and "\x00" not in text:
                        text = (
                            mask_config(text)
                            if is_config(path, sensitive_paths)
                            else mask_code(text)
                        )
                        source, _first = numbered_window(text, line_start, line_end)
                except GitLabError as exc:
                    log.info(
                        "dispute check: file not read",
                        extra={"dispute_id": dispute_id, "status": exc.status_code},
                    )
            cited = read_cited(client, external_id, shas, ref)
            others = other_files(
                client,
                external_id,
                ref,
                path,
                named_in,
                [p for c in cited for p in c.paths],
                sensitive_paths,
            )
    known = [c.full for c in cited if c.full]
    if known:
        # CodePulse's own review of a cited commit: "asked for review at the same time".
        own: dict[str | None, tuple[datetime, str]] = {}
        for sha, created, status in session.execute(
            select(Review.commit_sha, Review.created_at, Review.status)
            .where(Review.target_type == "commit", Review.commit_sha.in_(known))
            .order_by(Review.id)
        ).tuples():
            own.setdefault(sha, (created, status))
        for c in cited:
            c.reviewed_at, c.reviewed_status = own.get(c.full, (None, None))
        session.commit()  # nothing open while the model works
    about = cited_facts(cited, path, review_created, max(0, len(shas) - MAX_CITED), len(elsewhere))
    if shas and connection is None:
        about.append(
            f"Có {len(shas)} commit được dẫn nhưng repo chưa có kết nối GitLab: không đọc."
        )
    outcome = analyse(
        provider,
        build_prompt(
            project=project_path,
            path=path,
            finding=facts,
            reason=reason,
            source=source,
            facts=[
                f"Review chấm {'head của MR' if target_type == 'mr' else 'commit'} {ref[:12]} "
                f"(review tạo {_stamp(review_created)}).",
                *about,
            ],
            commits=render_cited(cited, path, settings),
            others=others,
        ),
    )
    cost = round(outcome.call.cost_usd, 4) if outcome.call is not None else None
    if outcome.call is not None:
        # Paid whatever happens next: it counts toward the month's budget.
        audit(
            session,
            requested_by,
            COST_ACTION,
            f"dispute:{dispute_id}",
            cost_usd=cost,
            model=outcome.call.model,
        )
        session.commit()
    paid = Decimal(str(cost)) if cost is not None else None
    if outcome.analysis is None:
        return _finish(
            session,
            dispute_id,
            token,
            "failed",
            ai_reason="Không phân tích được (lỗi khi hỏi model); thử lại sau."
            + (f" Chi tiết: {outcome.error[:200]}" if outcome.error else ""),
            ai_cost_usd=paid,
        )
    a = outcome.analysis
    return _finish(
        session,
        dispute_id,
        token,
        "done",
        ai_verdict=a.verdict,
        ai_confidence=Decimal(str(round(a.confidence, 2))),
        # The facts about the cited commits follow the model's reason: they are the server's,
        # true whatever the model made of them.
        ai_reason=(
            a.reason[:3000]
            + ("" if source else " (Không đọc được file ở commit đã review: chỉ dựa trên finding.)")
            + (" Hệ thống đã kiểm: " + " ".join(about) if about else "")
        )[:4000],
        ai_evidence=f"{path}:{a.evidence_lines}" if path and a.evidence_lines else None,
        ai_model=outcome.call.model if outcome.call else None,
        ai_cost_usd=paid,
    )


def dispute_check_job(dispute_id: int, requested_at: str) -> str:
    settings = get_settings()
    token = datetime.fromisoformat(requested_at)
    with get_sessionmaker()() as session:
        tuned = with_overrides(session, settings)
        session.commit()
        try:
            return run_dispute_check(
                session,
                dispute_id,
                client_factory(secret_box()),
                build_provider(tuned),
                tuned,
                requested_at=token,
            )
        except Exception:
            log.exception("dispute check failed", extra={"dispute_id": dispute_id})
            _finish(
                session, dispute_id, token, "failed", ai_reason="Lỗi khi phân tích; thử lại sau."
            )
            raise
