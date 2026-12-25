"""Which open findings another change of the repo holds (docs/specs/37 §3)."""

import pytest
from sqlalchemy.orm import Session

from app.models import MergeRequest, ReviewFinding
from app.review.duplicates import open_elsewhere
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
