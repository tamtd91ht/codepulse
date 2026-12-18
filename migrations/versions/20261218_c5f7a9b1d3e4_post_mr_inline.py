"""projects.post_mr_inline: inline MR discussions for critical/high findings (docs/specs/06,
task 6.2). Off by default: a repo opts in from Admin > Dự án & Repo.

Revision ID: c5f7a9b1d3e4
Revises: b4e6a8c0d2f3
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5f7a9b1d3e4"
down_revision: str | None = "b4e6a8c0d2f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("post_mr_inline", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("projects", "post_mr_inline")
