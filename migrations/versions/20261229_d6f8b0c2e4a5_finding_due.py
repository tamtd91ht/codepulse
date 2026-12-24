"""due dates for open critical/high findings (docs/specs/36 §4, 11.11; D1)

`business_projects.due_days_critical` / `due_days_high`: a dự án's own deadlines (NULL: the
settings FINDING_DUE_DAYS_CRITICAL / FINDING_DUE_DAYS_HIGH). `review_findings.due_notice`: the
last reminder sent about the finding's deadline (soon | overdue | escalated).

Revision ID: d6f8b0c2e4a5
Revises: c5e7a9b1d3f4
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

revision = "d6f8b0c2e4a5"
down_revision = "c5e7a9b1d3f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("business_projects", sa.Column("due_days_critical", sa.Integer(), nullable=True))
    op.add_column("business_projects", sa.Column("due_days_high", sa.Integer(), nullable=True))
    op.add_column("review_findings", sa.Column("due_notice", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("review_findings", "due_notice")
    op.drop_column("business_projects", "due_days_high")
    op.drop_column("business_projects", "due_days_critical")
