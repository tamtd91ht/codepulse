"""Whether DocStudio's background work is really going on (docs/specs/35 §11)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from rq.job import Job

from app.docstudio import live

NOW = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)


def job(state: str, beat: timedelta | None = None, started: timedelta | None = None) -> Any:
    return SimpleNamespace(
        get_status=lambda refresh: SimpleNamespace(value=state),
        get_position=lambda: 2,
        # RQ gives its times without a zone, in UTC.
        last_heartbeat=(NOW - beat).replace(tzinfo=None) if beat is not None else None,
        started_at=NOW - started if started is not None else None,
    )


@pytest.mark.parametrize(
    ("found", "state"),
    [
        (None, "lost"),
        (job("queued"), "waiting"),
        (job("started", beat=timedelta(seconds=40)), "working"),
        (job("started", beat=timedelta(minutes=5)), "lost"),
        (job("started", started=timedelta(seconds=5)), "working"),
        (job("failed"), "lost"),
        (job("finished"), "lost"),
    ],
)
def test_a_job_is_waiting_working_or_lost(found: Any, state: str) -> None:
    seen = live._look(found, NOW)
    assert seen.state == state
    assert seen.ahead == (2 if state == "waiting" else None)


def test_the_jobs_are_read_together(monkeypatch: pytest.MonkeyPatch) -> None:
    known = {"a": job("queued"), "b": None}
    monkeypatch.setattr(
        Job, "fetch_many", lambda ids, connection: [known[i] for i in ids], raising=True
    )
    seen = live.look(None, ["a", "b", "a"], NOW)  # type: ignore[arg-type]
    assert {i: s.state for i, s in seen.items()} == {"a": "waiting", "b": "lost"}
    assert live.look(None, [], NOW) == {}  # type: ignore[arg-type]


def test_work_is_lost_only_when_every_job_is() -> None:
    lost, waiting = live.Look(live.LOST), live.Look(live.WAITING, ahead=1)
    assert live.together([lost, waiting]) == waiting
    assert live.together([lost, lost]).state == live.LOST


def test_an_unreadable_queue_never_says_lost() -> None:
    assert live.looker(object())(["a"])["a"].state == "unknown"
    assert live.served(object(), "reviews_asked") is None


def test_where_it_stopped() -> None:
    assert live.stopped_at({"step": "ai", "done": 1, "total": 4}) == " khi mới xong 1/4 phần"
    assert live.stopped_at({"step": "ai", "done": 0, "total": 1}) == ""
    assert live.stopped_at({"step": "reading", "done": 0, "total": 3}) == ""
    assert live.stopped_at(None) == ""
