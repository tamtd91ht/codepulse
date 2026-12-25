"""DocStudio: approver, revisions and the review of each case (docs/specs/38 §5)

Revision ID: e5a7c9d1f3b2
Revises: d3f5b7a9c1e8
Create Date: 2027-01-13
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e5a7c9d1f3b2"
down_revision = "d3f5b7a9c1e8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "biz_settings",
        sa.Column("business_project_id", sa.Integer(), nullable=False),
        sa.Column("self_approve", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("remind_days", sa.Integer(), server_default="2", nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "remind_days BETWEEN 0 AND 30", name=op.f("ck_biz_settings_remind_days")
        ),
        sa.ForeignKeyConstraint(
            ["business_project_id"],
            ["business_projects.id"],
            name=op.f("fk_biz_settings_business_project_id_business_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_biz_settings_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("business_project_id", name=op.f("pk_biz_settings")),
    )
    op.add_column("biz_docs", sa.Column("approver_id", sa.Integer(), nullable=True))
    op.add_column("biz_docs", sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("biz_docs", sa.Column("override_note", sa.String(), nullable=True))
    op.add_column("biz_docs", sa.Column("revision_of", sa.BigInteger(), nullable=True))
    op.add_column("biz_docs", sa.Column("replaced_by", sa.BigInteger(), nullable=True))
    op.add_column(
        "biz_docs",
        sa.Column("writers", postgresql.JSONB(), server_default="[]", nullable=False),
    )
    op.add_column("biz_docs", sa.Column("case_review", postgresql.JSONB(), nullable=True))
    for column, table in (
        ("approver_id", "users"),
        ("revision_of", "biz_docs"),
        ("replaced_by", "biz_docs"),
    ):
        op.create_foreign_key(
            op.f(f"fk_biz_docs_{column}_{table}"),
            "biz_docs",
            table,
            [column],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    for column in (
        "case_review",
        "writers",
        "replaced_by",
        "revision_of",
        "override_note",
        "reminded_at",
        "approver_id",
    ):
        op.drop_column("biz_docs", column)
    op.drop_table("biz_settings")
