"""finding_disputes.decision_note: the lead's answer to the developer when deciding a
dispute (docs/specs/09, 2026-12-18): shown on the developer's Khiếu nại page and notification.

Revision ID: d6a8c0e2f4b5
Revises: c5f7a9b1d3e4
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d6a8c0e2f4b5"
down_revision: str | None = "c5f7a9b1d3e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("finding_disputes", sa.Column("decision_note", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("finding_disputes", "decision_note")
