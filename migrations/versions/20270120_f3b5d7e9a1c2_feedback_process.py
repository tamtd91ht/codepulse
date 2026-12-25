"""Phản ánh: links, answers to the open questions, what a finished one shipped in, and relations
between reports (docs/specs/32 §12).

Revision ID: f3b5d7e9a1c2
Revises: e2a4c6d8f0b1
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f3b5d7e9a1c2"
down_revision: str | None = "e2a4c6d8f0b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for name in ("links", "answers"):
        op.add_column(
            "feedback_items",
            sa.Column(name, postgresql.JSONB(), server_default="[]", nullable=False),
        )
    op.add_column("feedback_items", sa.Column("done_version", sa.String(), nullable=True))
    op.add_column("feedback_items", sa.Column("accepted_by", sa.String(), nullable=True))
    op.create_table(
        "feedback_relations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("other_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('related', 'duplicate', 'from')", name=op.f("ck_feedback_relations_kind")
        ),
        sa.CheckConstraint("item_id <> other_id", name=op.f("ck_feedback_relations_two")),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["feedback_items.id"],
            name=op.f("fk_feedback_relations_item_id_feedback_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["other_id"],
            ["feedback_items.id"],
            name=op.f("fk_feedback_relations_other_id_feedback_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_feedback_relations_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback_relations")),
        sa.UniqueConstraint(
            "item_id", "other_id", name=op.f("uq_feedback_relations_item_id_other_id")
        ),
    )
    op.create_index(
        op.f("ix_feedback_relations_other_id"), "feedback_relations", ["other_id"], unique=False
    )


def downgrade() -> None:
    op.drop_table("feedback_relations")
    for name in ("accepted_by", "done_version", "answers", "links"):
        op.drop_column("feedback_items", name)
