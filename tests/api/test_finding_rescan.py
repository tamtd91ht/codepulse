"""The nightly re-scan of open critical/high findings (docs/specs/36 §4, 11.10)."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector.gitlab.client import GitLabError
from app.config import Settings
from app.models import FindingClosure, MergeRequest, Review, ReviewFinding
from app.review.providers import FakeLLMProvider
from app.workers.finding_rescan import flagged_lines, rescan_open, still_there
from tests.api.conftest import World

pytestmark = pytest.mark.integration

FLAGGED = 'q = "SELECT * FROM users WHERE name = \'" + name + "\'"'
EXCERPT = f" conn = db()\n+{FLAGGED}\n+}}\n"
OLD = f"conn = db()\n{FLAGGED}\nrows = conn.execute(q)\n"
NEW = 'conn = db()\nq = "SELECT * FROM users WHERE name = %s"\nrows = conn.execute(q, [name])\n'
FIXED = {
    "index": 0,
    "verdict": "fixed",
    "reason": "Đã tham số hoá câu truy vấn.",
    "evidence_file": "app/a.py",
    "evidence_lines": "2-3",
    "confidence": 0.9,
}
NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)


class Repo:
    def __init__(self, text: str | None) -> None:
        self.text = text

    def file_raw(self, project_id: int, path: str, ref: str) -> str:
        if self.text is None or path != "app/a.py":
            raise GitLabError("404", status_code=404)
        return self.text

    def tree_paths(self, project_id: int, ref: str, limit: int = 5000) -> list[str]:
        return ["app/a.py"] if self.text is not None else ["README.md"]


def factory(client: Repo) -> Any:
    @contextmanager
    def make(connection: Any) -> Iterator[Repo]:
        yield client

    return make


def scan(
    db_session: Session, settings: Settings, repo: Repo, answer: Any = FIXED, at: datetime = NOW
) -> tuple[dict[str, int], FakeLLMProvider]:
    provider = FakeLLMProvider(lambda p: {"answers": [answer]})
    return rescan_open(db_session, factory(repo), provider, settings, clock=lambda: at), provider


def merged(db_session: Session, world: World) -> None:
    mr = db_session.scalars(select(MergeRequest)).one()
    mr.state = "merged"
    world.project.default_branch = "main"
    mr.target_branch = "main"
    finding = db_session.get(ReviewFinding, world.an_finding.id)
    assert finding is not None
    finding.code_excerpt = EXCERPT
    db_session.commit()


def proposals(db_session: Session) -> list[FindingClosure]:
    return list(
        db_session.scalars(select(FindingClosure).where(FindingClosure.via == "system")).all()
    )


def test_flagged_lines_are_compared_without_the_trivial_ones() -> None:
    assert flagged_lines(EXCERPT) == [FLAGGED]
    assert still_there(EXCERPT, OLD) is True and still_there(EXCERPT, NEW) is False
    assert still_there(" context only\n+}\n", NEW) is None


def test_a_change_not_on_the_default_branch_is_not_judged_there(
    world: World, db_session: Session, settings: Settings
) -> None:
    world.project.default_branch = "main"
    db_session.commit()
    out, provider = scan(db_session, settings, Repo(NEW))  # the MR is still open
    assert out["not_on_branch"] == 1 and provider.prompts == [] and proposals(db_session) == []


def test_code_still_there_costs_nothing_and_changed_code_is_asked_then_proposed(
    client: TestClient, world: World, as_user: Any, db_session: Session, settings: Settings
) -> None:
    merged(db_session, world)
    out, provider = scan(db_session, settings, Repo(OLD))
    assert out["still"] == 1 and provider.prompts == [] and proposals(db_session) == []
    # Looked at tonight: not again before RESCAN_EVERY_DAYS.
    out, _ = scan(db_session, settings, Repo(NEW), at=NOW + timedelta(days=1))
    assert out["looked"] == 0

    later = NOW + timedelta(days=settings.rescan_every_days + 1)
    out, provider = scan(db_session, settings, Repo(NEW), at=later)
    assert out["proposed"] == 1 and out["asked"] == 1 and len(provider.prompts) == 1
    (proposal,) = proposals(db_session)
    assert (proposal.status, proposal.closed_as, proposal.requested_by) == (
        "proposed",
        "fixed",
        None,
    )
    finding = db_session.get(ReviewFinding, world.an_finding.id)
    assert finding is not None
    db_session.refresh(finding)
    assert finding.status == "open"  # nothing is closed by the job

    # It waits in the decider's queue; the author cannot confirm their own finding.
    todo = client.get("/api/v1/close-requests?view=todo", headers=as_user(world.lead)).json()
    assert [(i["id"], i["via"]) for i in todo["items"]] == [(proposal.id, "system")]
    own = client.post(f"/api/v1/close-requests/{proposal.id}/confirm", headers=as_user(world.an))
    assert own.status_code == 403
    done = client.post(
        f"/api/v1/close-requests/{proposal.id}/confirm", headers=as_user(world.lead), json={}
    )
    assert done.status_code == 200, done.text
    assert (done.json()["status"], done.json()["closed_as"]) == ("closed", "fixed")
    db_session.refresh(finding)
    assert finding.status == "fixed" and finding.severity == "critical"  # the score keeps it


def test_a_file_that_is_gone_is_proposed_for_free_and_a_refusal_is_final(
    client: TestClient, world: World, as_user: Any, db_session: Session, settings: Settings
) -> None:
    merged(db_session, world)
    out, provider = scan(db_session, settings, Repo(None))
    assert out["proposed"] == 1 and provider.prompts == []
    (proposal,) = proposals(db_session)
    assert "không còn" in (proposal.reason or "")
    refused = client.post(
        f"/api/v1/close-requests/{proposal.id}/reject",
        headers=as_user(world.lead),
        json={"note": "File chỉ đổi tên, lỗi vẫn còn."},
    )
    assert refused.status_code == 200, refused.text
    later = NOW + timedelta(days=settings.rescan_every_days + 1)
    out, _ = scan(db_session, settings, Repo(None), at=later)
    assert out["looked"] == 0 and len(proposals(db_session)) == 1

    # The same finding in a newer review of the MR: the refusal is about the problem, so it
    # holds for this copy too.
    db_session.expire_all()
    first = db_session.get(ReviewFinding, world.an_finding.id)
    old = db_session.get(Review, world.an_review.id)
    assert first is not None and old is not None
    first.fingerprint = first.fingerprint or "same-problem"

    def clone(row: Any, **changes: Any) -> Any:
        skip = {"id", "created_at", "updated_at"}
        values = {c.key: getattr(row, c.key) for c in row.__table__.columns if c.key not in skip}
        return type(row)(**{**values, **changes})

    newer = clone(old, reviewed_sha="c" * 40)
    db_session.add(newer)
    db_session.flush()
    db_session.add(clone(first, review_id=newer.id, rescanned_at=None, status="open"))
    db_session.commit()
    out, _ = scan(db_session, settings, Repo(None), at=later)
    assert out["proposed"] == 0 and len(proposals(db_session)) == 1


def test_no_model_call_past_the_nights_cap_or_for_a_repo_closed_to_external_llms(
    world: World, db_session: Session, settings: Settings
) -> None:
    merged(db_session, world)
    capped = settings.model_copy(update={"rescan_max_ai": 0})
    out, provider = scan(db_session, capped, Repo(NEW))
    assert out["later"] == 1 and provider.prompts == []  # first in line tomorrow, not in a week
    out, provider = scan(db_session, capped, Repo(NEW), at=NOW + timedelta(days=1))
    assert out["later"] == 1
    world.project.allow_external_llm = False
    db_session.commit()
    later = NOW + timedelta(days=settings.rescan_every_days + 1)
    out, provider = scan(db_session, settings, Repo(NEW), at=later)
    assert out["skipped"] == 1 and provider.prompts == [] and proposals(db_session) == []


def test_a_branch_gitlab_no_longer_answers_for_proposes_nothing(
    world: World, db_session: Session, settings: Settings
) -> None:
    class Blind(Repo):
        def tree_paths(self, project_id: int, ref: str, limit: int = 5000) -> list[str]:
            raise GitLabError("404", status_code=404)

    merged(db_session, world)
    out, _ = scan(db_session, settings, Blind(None))  # a revoked token, a renamed branch
    assert out["skipped"] == 1 and proposals(db_session) == []


def test_the_authors_own_request_or_dispute_replaces_a_waiting_proposal(
    client: TestClient, world: World, as_user: Any, db_session: Session, settings: Settings
) -> None:
    merged(db_session, world)
    scan(db_session, settings, Repo(None))
    (proposal,) = proposals(db_session)
    raised = client.post(
        f"/api/v1/findings/{world.an_finding.id}/dispute",
        headers=as_user(world.an),
        json={"reason": "File chỉ đổi tên, và finding này vốn sai."},
    )
    assert raised.status_code == 201, raised.text
    db_session.refresh(proposal)
    assert proposal.status == "cancelled"  # withdrawn, not refused: nobody said "not fixed"
