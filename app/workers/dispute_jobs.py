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

from sqlalchemy import func, or_, select, update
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
from app.models import (
    Commit,
    Connection,
    FindingDispute,
    MergeRequest,
    Review,
    ReviewFinding,
)
from app.review.dispute_check import (
    MAX_CITED,
    MAX_DIFF_CHARS,
    MAX_OTHER_CHARS,
    analyse,
    build_prompt,
    cited_commits,
    numbered,
    numbered_window,
    type_names,
)
from app.review.masking import is_config, mask_code, mask_config
from app.review.open_source import InRepo, opened, siblings
from app.review.prepare import HUNK_HEADER, prepare, redact
from app.review.project_context import for_analysis
from app.review.providers import LLMProvider, build_provider
from app.review.references import missing_reference
from app.review.resolve import repo_path
from app.workers.closure_jobs import (
    TREE_LIMIT,
    _closeness,
    _committed,
    _matches,
    _named,
    _on_default,
)
from app.workers.finding_rescan import _merged_mr, still_there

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
MAX_DIFF_FILES = 300  # files of a cited commit read from GitLab (3 pages); more is said
MAX_TRIED = 8  # shas looked up in GitLab (hex words that are no commit use these up)
MAX_READS = 8  # files asked from GitLab for the other files (a wrong name costs one)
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
    unreadable: bool = False  # GitLab did not answer (an error, the deadline): not "absent"
    diff: list[Any] = field(default_factory=list)
    cut: bool = False  # the commit changes more files than MAX_DIFF_FILES: `diff` is its first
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

    @property
    def old_ranges(self) -> dict[str, tuple[int, int]]:
        """Per file, the largest block of lines this commit changes, as numbered BEFORE it:
        where to look in the file at the reviewed commit. One block, not the span of all of
        them: an import at the top and the fix at line 900 would show neither."""
        out: dict[str, tuple[int, int]] = {}
        for entry in self.diff:
            if not isinstance(entry, dict):
                continue
            path = entry.get("old_path") or entry.get("new_path")
            spans: list[tuple[int, int]] = []
            for line in str(entry.get("diff") or "").splitlines():
                header = HUNK_HEADER.match(line)
                if header is None or int(header[1]) <= 0:
                    continue  # a new file has no line before the commit
                count = int(header[2]) if header[2] is not None else 1
                spans.append((int(header[1]), int(header[1]) + max(count, 1) - 1))
            if path and spans:
                out[str(path)] = max(spans, key=lambda span: span[1] - span[0])
        return out


def _stamp(when: datetime | None) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC") if when else "không rõ lúc nào"


def read_cited(
    client: Any,
    project_id: int,
    shas: list[str],
    reviewed_sha: str,
    sure: set[str] | None = None,
) -> tuple[list[Cited], int]:
    """(the cited commits and where each stands against the reviewed commit, how many plainly
    cited ones were not read). `sure`: the shas the author plainly calls a commit (None: all);
    they are tried first. One of those GitLab does not have, or did not answer for, stays in the
    list (`full` None, `unreadable`): the model is told which, never left to guess. Any other
    hex word that gives no commit is dropped: it was no commit."""
    out: list[Cited] = []
    tried = unread = 0
    for sha in sorted(shas, key=lambda s: sure is not None and s not in sure):
        plainly = sure is None or sha in sure
        if len(out) >= MAX_CITED or tried >= MAX_TRIED:
            unread += plainly
            continue
        tried += 1
        cited = Cited(sha)
        info: Any = None
        try:
            info = client.commit(project_id, sha)
        except GitLabError as exc:
            cited.unreadable = exc.status_code != 404  # 404 alone means "no such commit"
        except ValueError:  # a 200 that is not JSON (a proxy's page)
            cited.unreadable = True
        if not isinstance(info, dict) or not info.get("id"):
            if plainly:
                out.append(cited)
            continue
        cited.full = str(info["id"])
        if any(c.full == cited.full for c in out):
            continue  # the same commit written twice
        out.append(cited)
        cited.title = str(info.get("title") or "")
        cited.when = _committed(info)
        try:
            entries = client.commit_diff(project_id, cited.full, MAX_DIFF_FILES + 1)
            cited.cut = len(entries) > MAX_DIFF_FILES
            cited.diff = [e for e in entries[:MAX_DIFF_FILES] if isinstance(e, dict)]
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
    return out, unread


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
            why = (
                "không đọc được từ GitLab (lỗi hoặc quá thời gian): chưa biết gì về nó"
                if c.unreadable
                else "không tìm thấy trong repo này"
            )
            facts.append(f"Commit {c.sha[:12]} được dẫn: {why}.")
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
        if c.cut:
            parts.append(
                f"commit sửa hơn {MAX_DIFF_FILES} file, chỉ đọc {MAX_DIFF_FILES} file đầu "
                "(file không thấy ở đây chưa chắc là không được sửa)"
            )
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
    around: dict[str, tuple[int, int]] | None = None,
) -> dict[str, str]:
    """Other files at the reviewed commit that the dispute or the finding name (a path, a file
    name, a class name; `text` in the order to honour, the dispute's reason first), numbered and
    masked: a finding reported on a caller often has its cause in another file. Files a cited
    commit touches come first, then the nearest ones; class names before looser words. The tree
    is walked only for a name no cited commit's file answers. A long file is shown around the
    lines a cited commit changes (`around`), else from its top, and says what part it is. At
    most MAX_READS files are asked from GitLab. Never raises."""
    paths, loose = _named(text)
    types = type_names(text)
    names = (types + [n for n in loose if n not in types])[:MAX_NAMES]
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
    # What the repo is known to hold goes first: a wrong name must not use up the reads.
    ordered = sorted(dict.fromkeys(wanted), key=lambda p: p not in pool)
    shown: dict[str, str] = {}
    reads = 0
    for path in ordered:
        if len(shown) >= MAX_OTHERS or reads >= MAX_READS:
            break
        if path == finding_path or is_ignored(path, sensitive_paths):
            continue
        if is_ignored(path.rsplit("/", 1)[-1], sensitive_paths):
            continue
        reads += 1
        try:
            raw = client.file_raw(project_id, path, ref)
        except GitLabError:
            continue  # not there at the reviewed commit (a file the fix adds, a wrong name)
        if len(raw) > MAX_FILE_BYTES or "\x00" in raw:
            continue
        # Masked whole, every line kept as a line, then cut: the part shown has the file's
        # own line numbers.
        masked = (
            mask_config(raw, max_lines=None, keep_lines=True)
            if is_config(path, sensitive_paths)
            else mask_code(raw, max_lines=None, keep_lines=True)
        )
        total = len(masked.splitlines())
        span = (around or {}).get(path)
        fits = len(masked) + 8 * total <= MAX_OTHER_CHARS  # 8: the number before each line
        if span is None or fits or span[0] > total:  # past the end: the file was shorter then
            shown[path] = numbered(masked)
            continue
        part, first = numbered_window(masked, span[0], min(span[1], total), MAX_OTHER_CHARS)
        shown[path] = (
            f"(chỉ hiện dòng {first}-{first + len(part.splitlines()) - 1}/{total}, quanh chỗ "
            f"commit được dẫn sửa)\n{part}"
        )
    return shown


MAX_RELATED = 3
NOT_MERGED = (
    "Thay đổi được review CHƯA nằm trên nhánh mặc định (MR chưa merge, hoặc commit ở nhánh "
    "khác): không so được với code hiện tại của nhánh mặc định, và việc nhánh mặc định không "
    "có các dòng này không nói gì về lỗi đã sửa hay chưa."
)
LINES_NOW = {
    "unchanged": "còn nguyên",
    "changed": "đã thay đổi hoặc bị xoá",
    "file_gone": "không còn (file đã bị xoá hoặc đổi tên)",
}


def current_state(
    client: Any,
    project_id: int,
    branch: str,
    path: str | None,
    excerpt: str | None,
    ref: str,
    merged: bool | None = None,
) -> dict[str, Any]:
    """Where the default branch stands now against the reviewed commit (docs/specs/37 §6): its
    head, and whether the lines the review flagged are still in the finding's file there (the
    free comparison of the nightly re-scan, with its condition: the reviewed change is on that
    branch). `merged`: the review's MR was merged into `branch` (False: it was not; None: a
    commit review, GitLab is asked). `lines` is "not_on_branch" for a change that is not
    there, whose lines the branch never had. Anything GitLab does not answer stays None."""
    out: dict[str, Any] = {"reviewed_sha": ref, "head_sha": None, "lines": None}
    try:
        info = client.commit(project_id, branch)
        if isinstance(info, dict) and info.get("id"):
            out["head_sha"] = str(info["id"])
    except (GitLabError, ValueError):
        return out
    if not out["head_sha"]:
        return out
    if out["head_sha"] == ref:
        out["lines"] = "unchanged"
        return out
    if merged is None:
        try:
            merged = _on_default(client, project_id, ref, branch)
        except (GitLabError, ValueError):
            return out
        if merged is None:
            return out  # a host that cannot say: unknown, never a guess
    if not merged:
        out["lines"] = "not_on_branch"
        return out
    if not path:
        return out
    try:
        text = client.file_raw(project_id, path, branch)
    except GitLabError as exc:
        if exc.status_code == 404:
            out["lines"] = "file_gone"
        return out
    if len(text) > MAX_FILE_BYTES or "\x00" in text:
        return out
    there = still_there(excerpt, text)
    if there is not None:
        out["lines"] = "unchanged" if there else "changed"
    return out


def state_fact(state: dict[str, Any]) -> str | None:
    """One sentence of the server's own about `current_state` (shas and its own words only)."""
    head, lines = state.get("head_sha"), state.get("lines")
    if head and lines == "not_on_branch":
        return NOT_MERGED
    if not head or lines not in LINES_NOW:
        return None
    if head == state.get("reviewed_sha"):
        return "Đầu nhánh mặc định hiện tại chính là commit được review: code chưa đổi từ đó."
    return (
        f"Trên nhánh mặc định hiện tại (đầu nhánh {head[:12]}), các dòng review gắn cờ trong "
        f"file của finding: {LINES_NOW[lines]}."
    )


def related_analyses(
    session: Session, project_id: int, finding: ReviewFinding, dispute_id: int
) -> list[dict[str, Any]]:
    """Finished analyses of other disputes about the same problem (docs/specs/37 §6): same
    repo and file, and the same fingerprint, the same title or overlapping lines. Newest
    first, at most MAX_RELATED: the new analysis is shown them, so two disputes of one problem
    do not end at two severities for no reason."""
    if not finding.file_path:
        return []
    same = [func.lower(ReviewFinding.title) == (finding.title or "").strip().lower()]
    if finding.fingerprint:
        same.append(ReviewFinding.fingerprint == finding.fingerprint)
    if finding.line_start is not None:
        same.append(
            (ReviewFinding.category == finding.category)
            & (ReviewFinding.line_start <= (finding.line_end or finding.line_start))
            & (
                func.coalesce(ReviewFinding.line_end, ReviewFinding.line_start)
                >= finding.line_start
            )
        )
    rows = session.execute(
        select(FindingDispute, ReviewFinding)
        .join(ReviewFinding, ReviewFinding.id == FindingDispute.finding_id)
        .join(Review, Review.id == ReviewFinding.review_id)
        .outerjoin(MergeRequest, MergeRequest.id == Review.mr_id)
        .outerjoin(Commit, Commit.sha == Review.commit_sha)
        .where(
            func.coalesce(MergeRequest.project_id, Commit.project_id) == project_id,
            FindingDispute.id != dispute_id,
            FindingDispute.finding_id != finding.id,
            FindingDispute.ai_status == "done",
            FindingDispute.ai_detail.is_not(None),
            ReviewFinding.file_path == finding.file_path,
            or_(*same),
        )
        .order_by(FindingDispute.ai_finished_at.desc().nulls_last(), FindingDispute.id.desc())
        .limit(MAX_RELATED)
    ).all()
    out: list[dict[str, Any]] = []
    for other, theirs in rows:
        detail = other.ai_detail if isinstance(other.ai_detail, dict) else {}
        out.append(
            {
                "id": other.id,
                "lines": f"{theirs.line_start}-{theirs.line_end or theirs.line_start}",
                "reported": other.severity_before or theirs.severity,
                "suggested_severity": detail.get("suggested_severity"),
                "action": detail.get("action"),
                "mechanism": detail.get("mechanism"),
                "severity_reason": str(detail.get("severity_reason") or "")[:400],
                "decision": other.decision,
            }
        )
    return out


def render_related(related: list[dict[str, Any]]) -> str | None:
    if not related:
        return None
    return "\n".join(
        f"- Khiếu nại #{r['id']} (cùng file, dòng {r['lines']}, mức review báo {r['reported']}): "
        f"cơ chế {r['mechanism'] or '?'}, mức AI đề xuất {r['suggested_severity'] or 'không nêu'}, "
        f"hướng xử lý {r['action'] or '?'}"
        + (f", lead đã quyết: {r['decision']}" if r["decision"] else "")
        + (f". Lý do về mức: {r['severity_reason']}" if r["severity_reason"] else ".")
        for r in related
    )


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
            FindingDispute.decision.is_(None),  # withdrawn or decided meanwhile: not paid for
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
        "exposure": finding.exposure,
    }
    reason, project_path, external_id = (
        dispute.reason or "",
        project.path_with_namespace,
        project.external_id,
    )
    ref = review.reviewed_sha
    review_created, target_type = review.created_at, review.target_type
    shas, elsewhere, sure = cited_commits(reason, project_path)
    named_in = " ".join(
        str(v) for v in (reason, finding.title, finding.message, finding.suggestion) if v
    )
    line_start, line_end = finding.line_start, finding.line_end
    sensitive_paths = list(settings.sensitive_paths)
    deep_allowed = bool(project.deep_review)  # the repo's own switch for reading it whole
    # What the raiser chose in the form (docs/specs/36 §3): a fact of the server's.
    said = (
        [
            "Người khiếu nại chọn: lỗi có thật nhưng mức quá nặng"
            + (f", đề xuất mức {dispute.proposed_severity}." if dispute.proposed_severity else ".")
        ]
        if dispute.kind == "severity"
        else ["Người khiếu nại chọn: finding sai, không phải lỗi."]
        if dispute.kind == "not_a_bug"
        else []
    )
    if missing_reference(reason):
        said.append(
            "Lý do khiếu nại nói đã có ADR / quyết định chấp nhận rủi ro nhưng KHÔNG dẫn mã "
            "ADR, ticket, link hay file tài liệu nào."
        )
    # Other repositories of the dự án that the dispute names: opened next to this one.
    others_named = siblings(session, project, reason)
    docs_only = [o for o in others_named if o.docs]
    # What the dự án's leads declared (docs/specs/37 §4, §6): accepted risks, system facts.
    declared = for_analysis(session, project, clock().date())
    # Earlier analyses of the same problem, and what to compare the default branch with.
    related = related_analyses(session, project.id, finding, dispute_id)
    branch, excerpt = project.default_branch, finding.code_excerpt
    merged = _merged_mr(session, review, branch) if branch else None
    # A sensitive file (SENSITIVE_PATHS) is never read for this: the model sees the finding only.
    sensitive = path is not None and (
        is_ignored(path, sensitive_paths) or is_ignored(path.rsplit("/", 1)[-1], sensitive_paths)
    )
    session.commit()  # nothing open while GitLab and the model work

    source: str | None = None
    state: dict[str, Any] = {"reviewed_sha": ref, "head_sha": None, "lines": None}
    cited: list[Cited] = []
    unread = 0
    others: dict[str, str] = {}
    if connection is not None:
        # Bounded: a GitLab brown-out must not eat the job's time on retries; what could not
        # be read in time is simply not shown, and the check answers from the rest.
        with make_client(connection) as client, client.deadline(GITLAB_SECONDS), client.retries(1):
            if path and not sensitive:
                try:
                    text = client.file_raw(external_id, path, ref)
                    if len(text) <= MAX_FILE_BYTES and "\x00" not in text:
                        # Masked whole: a finding far down a long file still has its lines.
                        text = (
                            mask_config(text, max_lines=None, keep_lines=True)
                            if is_config(path, sensitive_paths)
                            else mask_code(text, max_lines=None, keep_lines=True)
                        )
                        source, _first = numbered_window(text, line_start, line_end)
                except GitLabError as exc:
                    log.info(
                        "dispute check: file not read",
                        extra={"dispute_id": dispute_id, "status": exc.status_code},
                    )
            if branch:
                state = current_state(
                    client, external_id, branch, None if sensitive else path, excerpt, ref, merged
                )
            cited, unread = read_cited(client, external_id, shas, ref, sure)
            others = other_files(
                client,
                external_id,
                ref,
                path,
                named_in,
                [p for c in cited for p in c.paths],
                sensitive_paths,
                {p: span for c in reversed(cited) for p, span in c.old_ranges.items()},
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
    about = cited_facts(cited, path, review_created, unread, len(elsewhere))
    if sure and connection is None:
        about.append(
            f"Có {len(sure)} commit được dẫn nhưng repo chưa có kết nối GitLab: không đọc."
        )
    prompt = build_prompt(
        project=project_path,
        path=path,
        finding=facts,
        reason=reason,
        source=source,
        facts=[
            f"Review chấm {'head của MR' if target_type == 'mr' else 'commit'} {ref[:12]} "
            f"(review tạo {_stamp(review_created)}).",
            *said,
            *([now] if (now := state_fact(state)) else []),
            *about,
        ],
        commits=render_cited(cited, path, settings),
        others=others,
        context=declared,
        earlier=render_related(related),
    )
    # The repository open at the reviewed commit (docs/specs/36 §3): what the dispute cites
    # elsewhere is opened and checked, not answered with "not in the data I was given".
    with opened(
        provider,
        make_client,
        connection,
        external_id,
        ref,
        f"commit {ref[:12]} (cái review đã chấm)",
        # A repo closed to whole-repo reading still has the dự án's documents opened for the
        # ADR its dispute names (docs/specs/37 §5): they alone, in an otherwise empty copy.
        others_named if deep_allowed else docs_only,
        enabled=settings.review_agent and (deep_allowed or bool(docs_only)),
        max_archive_mb=settings.deep_review_max_archive_mb,
        sensitive_paths=sensitive_paths,
        own=deep_allowed,
    ) as asker:
        outcome = analyse(asker, prompt)
        opened_source = isinstance(asker, InRepo) and asker.used
        wasted = asker.wasted_usd if isinstance(asker, InRepo) else 0.0
        if opened_source:
            about.append(
                "AI đã mở mã nguồn của repo để kiểm"
                + (
                    " (cùng " + ", ".join(asker.space.others.values()) + ")"
                    if asker.space.others
                    else ""
                )
                + "."
            )
    # With what a failed pass in the copy cost before the plain call answered.
    cost = (
        round((outcome.call.cost_usd if outcome.call is not None else 0.0) + wasted, 4)
        if outcome.call is not None or wasted > 0
        else None
    )
    if cost is not None:
        # Paid whatever happens next: it counts toward the month's budget.
        audit(
            session,
            requested_by,
            COST_ACTION,
            f"dispute:{dispute_id}",
            cost_usd=cost,
            model=outcome.call.model if outcome.call is not None else None,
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
    detail = a.detail()
    if detail is None and (state.get("head_sha") or related):
        detail = {}  # the anchors and the related analyses are the server's, answer or not
    if detail is not None:
        # Whether the model read the code itself: the lead weighs "verified" by it.
        detail["opened_source"] = opened_source
        # docs/specs/37 §6: the two anchors, and the analyses of the same problem it was shown.
        detail["anchors"] = state
        detail["related"] = [
            {k: r[k] for k in ("id", "suggested_severity", "action", "decision")} for r in related
        ]
        if a.suggested_severity == facts["severity"] and a.action == "lower":
            detail["action"] = "keep"  # "lower" to the level it already has is no lowering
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
        ai_detail=detail,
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
