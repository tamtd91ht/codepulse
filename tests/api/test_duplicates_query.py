"""Which open findings another change of the repo holds (docs/specs/37 §3)."""

import pytest
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import MergeRequest, Review, ReviewFinding
from app.review.duplicates import NOTE, open_elsewhere, settle
from tests.api.conftest import World

pytestmark = pytest.mark.integration


def test_a_commits_review_sees_what_an_mr_holds_open_and_the_reverse(
    world: World, db_session: Session
) -> None:
    """One of mr_id / commit_sha is NULL on every review: neither may hide the other kind."""
    paths = {"app/a.py"}
    seen = open_elsewhere(db_session, world.binh_review, world.project, paths)
    assert [(o.id, o.severity, o.line_start) for o in seen] == [
        (world.an_finding.id, "critical", 3)
    ]
    # Its own change holds nothing "elsewhere".
    assert open_elsewhere(db_session, world.an_review, world.project, paths) == []
    theirs = ReviewFinding(
        review_id=world.binh_review.id,
        severity="high",
        category="bug",
        file_path="app/a.py",
        line_start=9,
        title="Null",
    )
    db_session.add(theirs)
    db_session.flush()
    # The fixture's commit review failed: a review that did not finish holds nothing.
    assert open_elsewhere(db_session, world.an_review, world.project, paths) == []
    world.binh_review.status = "done"
    db_session.flush()
    back = open_elsewhere(db_session, world.an_review, world.project, paths)
    assert [o.id for o in back] == [theirs.id]
    # An MR closed without merging holds nothing open: its code went nowhere.
    mr = db_session.get(MergeRequest, world.an_review.mr_id)
    assert mr is not None
    mr.state = "closed"
    db_session.flush()
    assert open_elsewhere(db_session, world.binh_review, world.project, paths) == []


def note_on(session: Session, world: World) -> ReviewFinding:
    """A note in the commit's review saying the MR's finding is the one to fix."""
    world.binh_review.status = "done"
    note = ReviewFinding(
        review_id=world.binh_review.id,
        severity="info",
        category="security",
        file_path="app/a.py",
        line_start=3,
        title="SQL injection",
        message=(
            f"Ghép chuỗi vào SQL.\n{NOTE}{world.an_finding.id} đang mở (review "
            f"#{world.an_review.id}, mức critical): không tính lại cho thay đổi này "
            "(mức review báo: high)."
        ),
        duplicate_of=world.an_finding.id,
    )
    session.add(note)
    session.flush()
    return note


def test_a_note_whose_finding_sits_on_a_closed_mr_is_a_finding_again(
    world: World, db_session: Session, settings: Settings
) -> None:
    """docs/specs/37 §3: "not charged here" holds only while the named finding is tracked."""
    note = note_on(db_session, world)
    assert settle(db_session, settings) == {"repointed": 0, "restored": 0, "waiting": 0}
    mr = db_session.get(MergeRequest, world.an_review.mr_id)
    assert mr is not None
    mr.state = "closed"
    db_session.flush()
    assert settle(db_session, settings)["restored"] == 1
    db_session.refresh(note)
    assert (note.severity, note.duplicate_of) == ("high", None)  # what its review reported
    assert f"Finding gốc #{world.an_finding.id} không còn được theo dõi" in (note.message or "")
    assert settle(db_session, settings)["restored"] == 0  # once


def test_a_note_follows_its_finding_into_the_changes_next_review(
    world: World, db_session: Session, settings: Settings
) -> None:
    note = note_on(db_session, world)
    world.an_finding.fingerprint = "fp-sqli"
    world.an_review.status = "superseded"
    again = Review(
        target_type="mr",
        mr_id=world.an_review.mr_id,
        reviewed_sha="c" * 40,
        status="running",
        rubric_version=world.an_review.rubric_version,
    )
    db_session.add(again)
    db_session.flush()
    assert settle(db_session, settings)["waiting"] == 1  # its change is being reviewed
    again.status = "done"
    carried = ReviewFinding(
        review_id=again.id,
        severity="critical",
        category="security",
        file_path="app/a.py",
        line_start=4,
        title="SQL injection",
        fingerprint="fp-sqli",
    )
    db_session.add(carried)
    db_session.flush()
    assert settle(db_session, settings)["repointed"] == 1
    db_session.refresh(note)
    assert (note.severity, note.duplicate_of) == ("info", carried.id)
    assert f"{NOTE}{carried.id} đang mở" in (note.message or "")
    # The next review no longer reports it: nobody is fixing it for the commit's change.
    again.status = "superseded"
    db_session.add(
        Review(
            target_type="mr",
            mr_id=world.an_review.mr_id,
            reviewed_sha="e" * 40,
            status="done",
            rubric_version=world.an_review.rubric_version,
        )
    )
    db_session.flush()
    assert settle(db_session, settings)["restored"] == 1
    db_session.refresh(note)
    assert (note.severity, note.duplicate_of) == ("high", None)
    assert "review mới nhất của thay đổi đó không còn báo" in (note.message or "")
