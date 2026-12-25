"""A finding another review already holds open points at it (docs/specs/37 §3)

Revision ID: a4c6e8f0b2d5
Revises: f0a2b4c6d8e1
Create Date: 2027-01-09
"""

import sqlalchemy as sa
from alembic import op

revision = "a4c6e8f0b2d5"
down_revision = "f0a2b4c6d8e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("review_findings", sa.Column("duplicate_of", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_review_findings_duplicate_of_review_findings"),
        "review_findings",
        "review_findings",
        ["duplicate_of"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_review_findings_duplicate_of",
        "review_findings",
        ["duplicate_of"],
        postgresql_where=sa.text("duplicate_of IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_review_findings_duplicate_of", table_name="review_findings")
    op.drop_constraint(
        op.f("fk_review_findings_duplicate_of_review_findings"),
        "review_findings",
        type_="foreignkey",
    )
    op.drop_column("review_findings", "duplicate_of")
