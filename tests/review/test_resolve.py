"""Closing critical/high findings a later change fixed (app/review/resolve.py)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector.gitlab.client import GitLabClient
from app.models import Commit, FindingClosure, Project, Review, ReviewFinding
from app.review.prepare import parse_diff
from app.review.providers import FakeLLMProvider, ReviewPrompt
from app.review.providers.fake import no_findings
from app.review.resolve import check, recent_open
from app.review.rubric import RUBRIC_VERSION
from app.review.service import ReviewService, ReviewSettings
from tests.collector.fake_gitlab import BASE, mount
from tests.collector.test_collect import make_project

HEAD = "d" * 40
MADE = datetime(2026, 10, 2, 9, tzinfo=UTC)
SETTINGS = ReviewSettings(
    ignore_paths=["*.lock"],
    sensitive_paths=[".env*"],
    max_review_loc=1500,
    max_tokens_per_chunk=12000,
    min_confidence=0.5,
)
DIFF = [parse_diff("app/review/parser.py", "@@ -1,2 +1,2 @@\n-q = 'x' + v\n+q = bind(v)\n")]


def answers(*items: dict[str, Any]) -> Any:
    """A responder: the review itself finds nothing, the resolve check answers `items`."""

    def respond(prompt: ReviewPrompt) -> Any:
        if "EARLIER FINDINGS" in prompt.user:
            return {"answers": list(items)}
        return no_findings(prompt)

    return respond


FIXED = {
    "index": 0,
    "verdict": "fixed",
    "reason": "Đã tham số hoá câu SQL.",
    "evidence_file": "app/review/parser.py",
    "evidence_lines": "1-2",
    "confidence": 0.9,
}


def finding(**kw: Any) -> ReviewFinding:
    return ReviewFinding(
        **{
            "severity": "critical",
            "category": "security",
            "file_path": "app/review/parser.py",
            "line_start": 1,
            "title": "SQL injection",
            "message": "Input concatenated into SQL.",
            "code_excerpt": "+q = 'x' + v",
            **kw,
        }
    )


def earlier(
    session: Session, project: Project, sha: str, when: datetime, *findings: ReviewFinding
) -> Review:
    session.add(Commit(sha=sha, project_id=project.id, authored_at=when))
    review = Review(
        target_type="commit",
        commit_sha=sha,
        reviewed_sha=sha,
        status="done",
        changed_at=when,
        finished_at=when,
        rubric_version=RUBRIC_VERSION,
    )
    session.add(review)
    session.flush()
    for f in findings:
        f.review_id = review.id
        session.add(f)
    session.flush()
    return review


def review_head(
    session: Session,
    project: Project,
    provider: Any,
    diff: list[dict[str, Any]] | None = None,
    **kw: Any,
) -> Review:
    commit = Commit(sha=HEAD, project_id=project.id, message="fix: bind\n", authored_at=MADE)
    session.add(commit)
    session.flush()
    with respx.mock(assert_all_called=False) as router, GitLabClient(BASE, "t") as client:
        # The files exist at the reviewed commit only (a branch's code, user 2026-12-18): read
        # anywhere else (the default branch), they are not there.
        router.get(url__regex=rf".*/repository/files/.*ref={HEAD}.*").mock(
            return_value=httpx.Response(200, text="def parse():\n    pass\n")
        )
        router.get(url__regex=r".*/repository/files/.*").mock(return_value=httpx.Response(404))
        if diff is not None:  # before mount: the first matching route answers
            router.get(url__regex=rf".*/repository/commits/{HEAD}/diff.*").mock(
                return_value=httpx.Response(200, json=diff)
            )
        mount(router)
        settings = ReviewSettings(**{**SETTINGS.__dict__, **kw})
        review = ReviewService(session, client, provider, settings).review_commit(project, commit)
    assert review is not None
    return review


# -- the check -----------------------------------------------------------------------------------


def test_only_a_confident_fix_with_evidence_in_the_diff_closes() -> None:
    findings = [finding(id=1), finding(id=2), finding(id=3), finding(id=4)]
    provider = FakeLLMProvider(
        lambda p: {
            "answers": [
                FIXED,
                {**FIXED, "index": 1, "confidence": 0.5},  # not sure enough
                {**FIXED, "index": 2, "evidence_file": "other.py"},  # fix not in this diff
                {"index": 3, "verdict": "partial", "reason": "Còn một chỗ."},
                {**FIXED, "index": 9},  # no such finding
            ]
        }
    )
    result = check(provider, "demo/p", "commit d", DIFF, findings)
    assert [(o.finding_id, o.verdict, o.closes) for o in result.outcomes] == [
        (1, "fixed", True),
        (2, "fixed", False),
        (3, "fixed", False),
        (4, "partial", False),
    ]
    assert result.outcomes[0].evidence == "app/review/parser.py:1-2"
    assert "+q = bind(v)" in provider.prompts[0].user  # the diff
    assert "+q = 'x' + v" in provider.prompts[0].user  # the stored excerpt, not the old file


def test_evidence_the_model_opened_in_the_repository_closes_only_when_it_is_there() -> None:
    # docs/specs/36 §3: the check had the code open; "the fix is in other.py" counts when that
    # file and those lines exist in the copy, and for a fix only in the finding's repository.
    provider = FakeLLMProvider(lambda p: {"answers": [{**FIXED, "evidence_file": "other.py"}]})
    asked: list[tuple[str | None, str | None, bool]] = []

    def there(file: str | None, lines: str | None, own_only: bool) -> bool:
        asked.append((file, lines, own_only))
        return True

    result = check(provider, "demo/p", "commit d", DIFF, [finding(id=1)], in_repo=there)
    assert result.outcomes[0].closes and asked == [("other.py", "1-2", True)]
    result = check(
        provider, "demo/p", "commit d", DIFF, [finding(id=1)], in_repo=lambda f, n, own: False
    )
    assert not result.outcomes[0].closes


def test_an_unreadable_answer_closes_nothing() -> None:
    result = check(FakeLLMProvider(lambda p: "no json here"), "r", "c", DIFF, [finding(id=1)])
    assert result.outcomes == []
    assert result.call is not None  # paid for all the same
    assert result.error is not None


# -- after a review --------------------------------------------------------------------------------


@pytest.mark.integration
def test_a_later_commit_closes_what_it_fixed(db_session: Session) -> None:
    project = make_project(db_session)
    recent = finding()
    earlier(db_session, project, "e" * 40, MADE - timedelta(hours=20), recent)
    old = finding(title="Old")
    earlier(db_session, project, "f" * 40, MADE - timedelta(days=5), old)  # outside N days
    medium = finding(severity="medium", title="Medium")
    earlier(db_session, project, "1" * 40, MADE - timedelta(hours=2), medium)  # not severe
    provider = FakeLLMProvider(answers(FIXED))

    review = review_head(db_session, project, provider, auto_close_days=2)

    assert review.status == "done"
    assert (recent.status, old.status, medium.status) == ("fixed", "open", "open")
    assert recent.severity == "critical"  # closed, not downgraded
    closure = db_session.scalars(select(FindingClosure)).one()
    assert (closure.kind, closure.status, closure.review_id) == ("auto", "closed", review.id)
    assert closure.shas == [HEAD]
    assert closure.evidence == "app/review/parser.py:1-2"
    assert review.basis is not None
    assert review.basis["auto_close"] == {"days": 2, "checked": [recent.id], "closed": [recent.id]}
    asked = provider.prompts[-1].user
    assert "SQL injection" in asked and "Old" not in asked and "Medium" not in asked
    # The check is paid by the review that ran it: in the month's budget with it.
    assert review.cost_usd == Decimal("0.0200")


@pytest.mark.integration
def test_switched_off_nothing_is_checked(db_session: Session) -> None:
    project = make_project(db_session)
    recent = finding()
    earlier(db_session, project, "e" * 40, MADE - timedelta(hours=20), recent)
    provider = FakeLLMProvider(answers(FIXED))

    review_head(db_session, project, provider, auto_close_days=0)

    assert recent.status == "open"
    assert not any("EARLIER FINDINGS" in p.user for p in provider.prompts)


@pytest.mark.integration
def test_a_partial_fix_leaves_it_open(db_session: Session) -> None:
    project = make_project(db_session)
    recent = finding()
    earlier(db_session, project, "e" * 40, MADE - timedelta(hours=20), recent)
    partial = {"index": 0, "verdict": "partial", "reason": "Còn chỗ khác.", "confidence": 0.9}

    review = review_head(db_session, project, FakeLLMProvider(answers(partial)), auto_close_days=2)

    assert recent.status == "open"
    assert db_session.scalars(select(FindingClosure)).first() is None
    assert review.basis is not None and review.basis["auto_close"]["closed"] == []


@pytest.mark.integration
def test_candidates_are_the_repos_recent_open_severe_ones(db_session: Session) -> None:
    project = make_project(db_session)
    touched = finding(file_path="a.py", title="touched")
    elsewhere = finding(file_path="b.py", title="elsewhere")
    earlier(db_session, project, "e" * 40, MADE - timedelta(hours=5), elsewhere)
    earlier(db_session, project, "f" * 40, MADE - timedelta(hours=10), touched)
    closed = finding(status="fixed", title="closed")
    later = finding(title="later")  # a change after this one cannot be fixed by it
    earlier(db_session, project, "1" * 40, MADE - timedelta(hours=1), closed)
    earlier(db_session, project, "2" * 40, MADE + timedelta(hours=1), later)
    found = recent_open(
        db_session,
        project.id,
        since=MADE - timedelta(days=1),
        until=MADE,
        touched=["a.py"],
        exclude_review=0,
    )
    assert [f.title for f in found] == ["touched", "elsewhere"]


def test_current_code_alone_can_prove_a_fix() -> None:
    """User 2026-11-06: a close request shows the finding's file as it is now even without an
    argument; "fixed" with evidence in its lines closes, lines not shown do not."""
    from app.review.providers import FakeLLMProvider
    from app.review.resolve import check

    finding = ReviewFinding(id=7, severity="critical", category="security", file_path="app/a.py")
    sources = {"app/a.py": "def run(v):\n    return bind(v)\n"}

    def ask(lines: str) -> str | None:
        answer = {
            "index": 0,
            "verdict": "fixed",
            "reason": "Code hiện tại đã tham số hoá.",
            "evidence_file": "app/a.py",
            "evidence_lines": lines,
            "confidence": 0.9,
        }
        provider = FakeLLMProvider(lambda p: {"answers": [answer]})
        result = check(
            provider, "demo/p", "commit abc", [], [finding], sources=sources, code_at="commit abc"
        )
        assert "CURRENT CODE (commit abc; THIS change MAY NOT BE IN IT" in provider.prompts[0].user
        assert "AUTHOR'S ARGUMENT" not in provider.prompts[0].user
        return result.outcomes[0].closes_as

    assert ask("2") == "fixed"
    assert ask("9") is None  # past the two lines shown


@pytest.mark.integration
def test_after_a_review_the_current_code_closes_a_fix_no_diff_shows(db_session: Session) -> None:
    """User 2026-11-06: a finding in a file this change does not touch, fixed by another commit
    (its lines in no diff any more), closes on the current code of its file."""
    project = make_project(db_session)
    elsewhere = finding(file_path="app/db/query.py", title="Raw SQL in query.py")
    earlier(db_session, project, "e" * 40, MADE - timedelta(hours=20), elsewhere)
    current = {**FIXED, "evidence_file": "app/db/query.py", "evidence_lines": "2"}
    provider = FakeLLMProvider(answers(current))

    review = review_head(db_session, project, provider, auto_close_days=2)

    asked = provider.prompts[-1].user
    assert f"CURRENT CODE (commit {HEAD[:12]}; it CONTAINS THIS CHANGE" in asked
    assert "### File: app/db/query.py" in asked
    assert "def parse():" in asked  # what the reviewed commit holds
    assert review.basis is not None and review.basis["auto_close"]["closed"] == [elsewhere.id]
    assert elsewhere.status == "fixed"
    closure = db_session.scalars(select(FindingClosure)).one()
    assert closure.evidence == "app/db/query.py:2"


@pytest.mark.integration
def test_after_a_review_current_code_evidence_must_exist(db_session: Session) -> None:
    project = make_project(db_session)
    elsewhere = finding(file_path="app/db/query.py")
    earlier(db_session, project, "e" * 40, MADE - timedelta(hours=20), elsewhere)
    past_the_end = {**FIXED, "evidence_file": "app/db/query.py", "evidence_lines": "40"}
    review_head(db_session, project, FakeLLMProvider(answers(past_the_end)), auto_close_days=2)
    assert elsewhere.status == "open"


@pytest.mark.integration
def test_a_commit_only_deleting_a_file_closes_its_findings(db_session: Session) -> None:
    """User 2026-11-06: a commit that deletes a dead file has nothing to review (skipped), yet
    the findings of that file are fixed with it: auto-close still runs."""
    project = make_project(db_session)
    dead = finding(file_path="app/legacy/repo.py", title="Query without maxTime")
    earlier(db_session, project, "e" * 40, MADE - timedelta(hours=20), dead)
    deleted = [
        {
            "old_path": "app/legacy/repo.py",
            "new_path": "app/legacy/repo.py",
            "new_file": False,
            "renamed_file": False,
            "deleted_file": True,
            "diff": "",
        }
    ]
    gone = {**FIXED, "evidence_file": "app/legacy/repo.py", "evidence_lines": None}
    provider = FakeLLMProvider(answers(gone))

    review = review_head(db_session, project, provider, diff=deleted, auto_close_days=2)

    assert review.status == "skipped"
    asked = provider.prompts[-1].user
    assert "FILES DELETED" in asked and "- app/legacy/repo.py" in asked
    assert dead.status == "fixed"
    closure = db_session.scalars(select(FindingClosure)).one()
    assert (closure.kind, closure.status, closure.evidence) == (
        "auto",
        "closed",
        "app/legacy/repo.py",
    )


def test_deleted_file_evidence_needs_the_findings_own_file_deleted() -> None:
    other = finding(id=5, file_path="app/kept.py")
    gone = {**FIXED, "evidence_file": "app/old.py", "evidence_lines": None}
    provider = FakeLLMProvider(lambda p: {"answers": [gone]})
    result = check(provider, "demo/p", "commit d", [], [other], deleted=["app/old.py"])
    assert result.outcomes[0].closes is False  # another file's deletion fixes nothing here
    own = finding(id=6, file_path="app/old.py")
    result = check(provider, "demo/p", "commit d", [], [own], deleted=["app/old.py"])
    assert result.outcomes[0].closes is True


def test_deleted_file_evidence_matches_the_exact_path() -> None:
    gone = {**FIXED, "evidence_file": "src/utils.py", "evidence_lines": None}
    provider = FakeLLMProvider(lambda p: {"answers": [gone]})
    kept = finding(id=8, file_path="src/utils.py")  # still there: another utils.py went
    result = check(provider, "demo/p", "commit d", [], [kept], deleted=["legacy/src/utils.py"])
    assert result.outcomes[0].closes is False
    own = finding(id=9, file_path="./src/utils.py")  # the same file, written another way
    result = check(provider, "demo/p", "commit d", [], [own], deleted=["src/utils.py"])
    assert result.outcomes[0].closes is True


def test_a_renamed_file_is_not_deleted() -> None:
    from app.review.prepare import prepare

    entries = [
        {"old_path": "a.py", "new_path": "b.py", "renamed_file": True, "diff": ""},
        {"old_path": "c.py", "new_path": "c.py", "deleted_file": True, "diff": ""},
    ]
    assert prepare(entries, [], []).deleted == ["c.py"]


@pytest.mark.integration
def test_a_commit_deleting_an_unrelated_file_asks_nothing(db_session: Session) -> None:
    """A skipped commit that only deletes files checks only the findings of those files."""
    project = make_project(db_session)
    other = finding(file_path="app/kept.py", title="Elsewhere")
    earlier(db_session, project, "e" * 40, MADE - timedelta(hours=20), other)
    deleted = [
        {
            "old_path": "docs/old.md",
            "new_path": "docs/old.md",
            "new_file": False,
            "renamed_file": False,
            "deleted_file": True,
            "diff": "",
        }
    ]
    provider = FakeLLMProvider(answers(FIXED))

    review = review_head(db_session, project, provider, diff=deleted, auto_close_days=2)

    assert review.status == "skipped"
    assert not any("EARLIER FINDINGS" in p.user for p in provider.prompts)
    assert other.status == "open"
