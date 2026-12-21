"""Permission sets (docs/specs/21): named bundles of catalog permissions (app/permissions/
catalog.py), each at a scope, given to people or teams. Built-in sets are the templates the app
ships, one per role (`auto_role`); since docs/specs/21 §16 they too are held only when given:
a role shapes what a scope reaches, never which permissions."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Connection,
    DateTime,
    ForeignKey,
    Index,
    UniqueConstraint,
    event,
    func,
    insert,
    literal,
    select,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin
from app.models.identity import User


class PermissionSet(TimestampMixin, Base):
    __tablename__ = "permission_sets"
    __table_args__ = (
        CheckConstraint(
            "auto_role IS NULL OR auto_role IN "
            "('member','lead','manager','project_manager','manage_all','project_admin','tester')",
            name="auto_role",
        ),
        UniqueConstraint("auto_role"),
        # docs/specs/21 §13: a dự án's set is never a built-in one.
        CheckConstraint(
            "business_project_id IS NULL OR (NOT builtin AND auto_role IS NULL)",
            name="project_not_builtin",
        ),
        # Names unique per owner (the system, or one dự án); a person's own set, one per owner.
        Index(
            "uq_permission_sets_owner_name",
            func.coalesce(text("business_project_id"), 0),
            func.lower(text("name")),
            unique=True,
        ),
        Index(
            "uq_permission_sets_personal_owner",
            "personal_user_id",
            func.coalesce(text("business_project_id"), 0),
            unique=True,
            postgresql_where=text("personal_user_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    description: Mapped[str | None]
    builtin: Mapped[bool] = mapped_column(default=False)
    # The role a built-in set is made for (built-in sets only): a suggestion shown next to the
    # people of that role, never a grant (docs/specs/21 §16).
    auto_role: Mapped[str | None]
    # A person's own set (the permissions ticked on their profile, docs/specs/21 §9): hidden
    # from the list of sets, given to that person only.
    personal_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # docs/specs/21 §13: None = holds across the system; else a set of that dự án only, whose
    # items count over that dự án while its holder still has a grant there.
    business_project_id: Mapped[int | None] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE"), index=True
    )
    # docs/specs/21 §14: a custom set put away: out of the default list and given to nobody
    # new. Whoever already holds it keeps what it gives until it is taken from them.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PermissionSetItem(Base):
    __tablename__ = "permission_set_items"

    set_id: Mapped[int] = mapped_column(
        ForeignKey("permission_sets.id", ondelete="CASCADE"), primary_key=True
    )
    permission: Mapped[str] = mapped_column(primary_key=True)  # a catalog key
    scope: Mapped[str]  # own|team|project|all, or "flag"


class UserPermissionSet(TimestampMixin, Base):
    __tablename__ = "user_permission_sets"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    set_id: Mapped[int] = mapped_column(
        ForeignKey("permission_sets.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    granted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class TeamPermissionSet(TimestampMixin, Base):
    """A custom set given to everyone currently in a team (docs/specs/21 §11, e.g. the QA team
    holds "Tester"): one rule instead of assigning each person."""

    __tablename__ = "team_permission_sets"

    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True
    )
    set_id: Mapped[int] = mapped_column(
        ForeignKey("permission_sets.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    granted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


@event.listens_for(User, "after_insert")
def _give_member_set(_mapper: Any, connection: Connection, target: User) -> None:
    """docs/specs/21 §16: a new account starts with the "Thành viên" set, given like any set
    (so it can be taken away); whichever code path makes the account. A bot account gets none
    (§18.5)."""
    if target.is_bot:
        return
    connection.execute(
        insert(UserPermissionSet).from_select(
            ["user_id", "set_id"],
            select(literal(target.id), PermissionSet.id).where(PermissionSet.auto_role == "member"),
        )
    )
