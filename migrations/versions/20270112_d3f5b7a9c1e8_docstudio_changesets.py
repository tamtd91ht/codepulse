"""Changes of the DocStudio knowledge gathered and approved once (docs/specs/38 §4)

Revision ID: d3f5b7a9c1e8
Revises: c2e4a6b8d0f7
Create Date: 2027-01-12
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d3f5b7a9c1e8"
down_revision = "c2e4a6b8d0f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "biz_changesets",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("business_project_id", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(), server_default="open", nullable=False),
        sa.Column("steps", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("added", sa.Integer(), server_default="0", nullable=False),
        sa.Column("changed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("removed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("undo", postgresql.JSONB(), nullable=True),
        sa.Column("rev", sa.Integer(), server_default="0", nullable=False),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Integer(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(), nullable=True),
        sa.Column("applied_version", sa.Integer(), nullable=True),
        sa.Column("moved", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('open','review','returned','applied','discarded')",
            name=op.f("ck_biz_changesets_status"),
        ),
        sa.ForeignKeyConstraint(
            ["business_project_id"],
            ["business_projects.id"],
            name=op.f("fk_biz_changesets_business_project_id_business_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_biz_changesets_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"],
            ["users.id"],
            name=op.f("fk_biz_changesets_decided_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_biz_changesets")),
    )
    op.create_index(
        op.f("ix_biz_changesets_business_project_id"), "biz_changesets", ["business_project_id"]
    )
    op.create_index(
        "uq_biz_changesets_unfinished",
        "biz_changesets",
        ["business_project_id", "created_by"],
        unique=True,
        postgresql_where=sa.text("status IN ('open','review','returned')"),
    )


def downgrade() -> None:
    op.drop_table("biz_changesets")
