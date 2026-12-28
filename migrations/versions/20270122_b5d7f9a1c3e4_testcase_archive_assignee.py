"""Testcase: a case can be archived and given to someone, and says what it refers to
(docs/specs/30b §3, §4). Only added columns: nothing a case has is changed.

Revision ID: b5d7f9a1c3e4
Revises: a4c6e8f0b2d3
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b5d7f9a1c3e4"
down_revision: str | None = "a4c6e8f0b2d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("test_cases", sa.Column("assigned_to", sa.Integer(), nullable=True))
    op.add_column(
        "test_cases",
        sa.Column("refs", postgresql.JSONB(), server_default="[]", nullable=False),
    )
    op.add_column(
        "test_cases", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("test_cases", sa.Column("archived_by", sa.Integer(), nullable=True))
    for column in ("assigned_to", "archived_by"):
        op.create_foreign_key(
            op.f(f"fk_test_cases_{column}_users"),
            "test_cases",
            "users",
            [column],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index(op.f("ix_test_cases_assigned_to"), "test_cases", ["assigned_to"])
    op.create_index(op.f("ix_test_cases_archived_at"), "test_cases", ["archived_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_test_cases_archived_at"), table_name="test_cases")
    op.drop_index(op.f("ix_test_cases_assigned_to"), table_name="test_cases")
    for column in ("archived_by", "assigned_to"):
        op.drop_constraint(op.f(f"fk_test_cases_{column}_users"), "test_cases", type_="foreignkey")
    for column in ("archived_by", "archived_at", "refs", "assigned_to"):
        op.drop_column("test_cases", column)
