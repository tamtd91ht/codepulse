"""The Critical Board's state and deadline columns, and the day's reminders (36 §4, 11.11)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Review, ReviewFinding, UserNotification
from app.review.due import remind
from tests.api.conftest import World

pytestmark = pytest.mark.integration


def opened(db_session: Session, world: World, days_ago: int) -> datetime:
    now = datetime.now(UTC)
    review = db_session.get(Review, world.an_finding.review_id)
    assert review is not None
    # counted_at is the change's time: set through the columns it is computed from.
    review.changed_at = now - timedelta(days=days_ago)
    review.finished_at = now
    db_session.commit()
    return now


def board(client: TestClient, as_user: Any, who: Any, status: str = "unresolved") -> list[Any]:
    r = client.get(f"/api/v1/findings?severity=critical&status={status}", headers=as_user(who))
    assert r.status_code == 200, r.text
    return list(r.json()["items"])


def test_the_board_says_where_a_finding_stands_and_when_it_is_due(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    opened(db_session, world, 10)
    (row,) = board(client, as_user, world.lead)
    assert row["process"] == "open" and row["overdue_days"] == 3  # critical: 7 days
    assert row["due_at"] is not None and row["needs_rotation"] is False

    asked = client.post(
        f"/api/v1/findings/{world.an_finding.id}/close-requests",
        json={"commits": ["c" * 40]},
        headers=as_user(world.an),
    )
    assert asked.status_code == 201, asked.text
    (row,) = board(client, as_user, world.lead)
    assert row["process"] == "close_pending"
    cancelled = client.post(
        f"/api/v1/close-requests/{asked.json()['id']}/cancel", headers=as_user(world.an)
    )
    assert cancelled.status_code == 200, cancelled.text

    raised = client.post(
        f"/api/v1/findings/{world.an_finding.id}/dispute",
        headers=as_user(world.an),
        json={"reason": "Input đã được validate ở tầng trên."},
    )
    assert raised.status_code == 201, raised.text
    # A disputed finding is still someone's to deal with: on the board, with its state.
    (row,) = board(client, as_user, world.lead)
    assert row["process"] == "disputed"
    assert board(client, as_user, world.lead, status="open") == []


def test_each_stage_is_told_once_to_the_right_people(
    world: World, db_session: Session, settings: Settings
) -> None:
    def kinds() -> list[tuple[int, str]]:
        rows = db_session.scalars(
            select(UserNotification).where(UserNotification.kind == "finding_due")
        ).all()
        return sorted((n.user_id, n.title) for n in rows)

    now = opened(db_session, world, 6)  # critical, due in a day
    assert remind(db_session, settings, clock=lambda: now)["soon"] == 1
    assert [uid for uid, _ in kinds()] == [world.an.id]
    assert remind(db_session, settings, clock=lambda: now) == {
        "soon": 0,
        "overdue": 0,
        "escalated": 0,
    }  # told once

    later = now + timedelta(days=2)  # past the deadline: the people who decide for the author
    assert remind(db_session, settings, clock=lambda: later)["overdue"] == 1
    told = {uid for uid, title in kinds() if "quá hạn" in title}
    assert world.lead.id in told and world.an.id not in told
    finding = db_session.get(ReviewFinding, world.an_finding.id)
    assert finding is not None
    db_session.refresh(finding)
    assert finding.due_notice == "overdue"
