"""review_findings: partial index on the file of the open, scored findings (docs/specs/37 §3).

app/review/duplicates.open_elsewhere runs on every review and reads the unresolved findings of
the files a change touches. Built CONCURRENTLY: review_findings is large and written all day.

Revision ID: d3f5b7c9e1a8
Revises: e5a7c9d1f3b2
Create Date: 2027-01-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d3f5b7c9e1a8"
down_revision: str | None = "e5a7c9d1f3b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ix_review_findings_open_file"
WHERE = "status IN ('open','disputed') AND severity <> 'info' AND duplicate_of IS NULL"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            NAME,
            "review_findings",
            ["file_path"],
            postgresql_where=sa.text(WHERE),
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            NAME, table_name="review_findings", postgresql_concurrently=True, if_exists=True
        )
