"""A rejected dispute takes more evidence and goes back to the queue (docs/specs/37 §10).

Revision ID: e2a4c6d8f0b1
Revises: d1f3b5c7e9a8
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2a4c6d8f0b1"
down_revision: str | None = "d1f3b5c7e9a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_finding_dispute_events_kind"


def upgrade() -> None:
    op.add_column("finding_disputes", sa.Column("needed_evidence", sa.String(), nullable=True))
    op.drop_constraint(op.f(NAME), "finding_dispute_events", type_="check")
    op.create_check_constraint(
        op.f(NAME),
        "finding_dispute_events",
        "kind IN ('edited', 'added', 'rejected', 'reopened')",
    )


def downgrade() -> None:
    # Review history is never deleted (docs/specs/AGENTS.md): the new steps stay as additions.
    op.drop_constraint(op.f(NAME), "finding_dispute_events", type_="check")
    op.execute(
        "UPDATE finding_dispute_events SET kind = 'added' WHERE kind IN ('rejected', 'reopened')"
    )
    op.create_check_constraint(op.f(NAME), "finding_dispute_events", "kind IN ('edited', 'added')")
    op.drop_column("finding_disputes", "needed_evidence")
