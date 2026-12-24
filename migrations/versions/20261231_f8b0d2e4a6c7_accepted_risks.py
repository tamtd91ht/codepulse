"""accepted_risks: the register of risks a dự án accepted (docs/specs/36 §4, 11.8)

Revision ID: f8b0d2e4a6c7
Revises: e7a9c1d3f5b6
Create Date: 2026-12-31
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f8b0d2e4a6c7"
down_revision = "e7a9c1d3f5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accepted_risks",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column(
            "business_project_id",
            sa.Integer(),
            sa.ForeignKey("business_projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE")),
        sa.Column("paths", postgresql.JSONB(), nullable=False),
        sa.Column("category", sa.String()),
        sa.Column("keyword", sa.String()),
        sa.Column("max_severity", sa.String()),
        sa.Column("lower_to", sa.String()),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("exit_condition", sa.String()),
        sa.Column("review_at", sa.Date(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column(
            "closure_id",
            sa.BigInteger(),
            sa.ForeignKey("finding_closures.id", ondelete="SET NULL"),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_accepted_risks_business_project_id", "accepted_risks", ["business_project_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_accepted_risks_business_project_id", table_name="accepted_risks")
    op.drop_table("accepted_risks")
