"""business_projects.severity_rules: a dự án's own severity rules (docs/specs/36 §4, 11.7)

Revision ID: e7a9c1d3f5b6
Revises: d6f8b0c2e4a5
Create Date: 2026-12-30
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e7a9c1d3f5b6"
down_revision = "d6f8b0c2e4a5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "business_projects", sa.Column("severity_rules", postgresql.JSONB(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("business_projects", "severity_rules")
