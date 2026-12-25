"""Findings keep the reach the review declared for them (docs/specs/37 §2)

Revision ID: f0a2b4c6d8e1
Revises: a1b3c5d7e9f2
Create Date: 2027-01-08
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f0a2b4c6d8e1"
down_revision = "a1b3c5d7e9f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("review_findings", sa.Column("exposure", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("review_findings", "exposure")
