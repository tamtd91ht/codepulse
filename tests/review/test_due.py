"""Deadlines of open critical / high findings (docs/specs/36 §4, 11.11)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from app.config import Settings
from app.review.due import due_at, due_days, needs_rotation, stage_of

OPENED = datetime(2026, 12, 1, tzinfo=UTC)


def settings(**kw: Any) -> Settings:
    return Settings(**kw)


def test_days_come_from_the_settings_unless_the_du_an_sets_its_own() -> None:
    s = settings()
    assert (due_days("critical", None, s), due_days("high", None, s)) == (7, 30)
    assert due_days("medium", None, s) is None
    own: Any = SimpleNamespace(due_days_critical=3, due_days_high=None)
    assert (due_days("critical", own, s), due_days("high", own, s)) == (3, 30)
    assert due_at("critical", OPENED, own, s) == OPENED + timedelta(days=3)
    assert due_at("low", OPENED, None, s) is None and due_at("high", None, None, s) is None


def test_the_stage_moves_from_soon_to_overdue_to_escalated() -> None:
    def at(days: float) -> str | None:
        return stage_of(OPENED + timedelta(days=days), OPENED, 7, 2)

    assert [at(4), at(5), at(6.9), at(7), at(13.9), at(14)] == [
        None,
        "soon",
        "soon",
        "overdue",
        "overdue",
        "escalated",
    ]


def test_a_secret_in_the_code_needs_rotating() -> None:
    def f(category: str, title: str, message: str = "") -> Any:
        return SimpleNamespace(category=category, title=title, message=message)

    assert needs_rotation(f("security", "Token registry npm hardcode trong .yarnrc.yml"))
    assert needs_rotation(f("security", "Lộ khoá", "API key nằm trong file cấu hình"))
    assert not needs_rotation(f("security", "SQL injection"))
    # About tokens, but no secret is written in the code (docs/specs/37 §2).
    assert not needs_rotation(f("security", "Thiếu kiểm tra thu hồi token ở route /users"))
    assert not needs_rotation(f("maintainability", "Đổi tên biến password"))
