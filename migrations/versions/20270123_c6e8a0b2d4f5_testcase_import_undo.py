"""Testcase: an import is kept like a bulk change, to undo it (docs/specs/30b §11.5).
One added column and one more kind of op: nothing existing is changed.

Revision ID: c6e8a0b2d4f5
Revises: b5d7f9a1c3e4
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c6e8a0b2d4f5"
down_revision: str | None = "b5d7f9a1c3e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "('edit', 'move', 'copy', 'replace', 'duplicates')"
NEW = "('edit', 'move', 'copy', 'replace', 'duplicates', 'import')"


def upgrade() -> None:
    op.add_column(
        "test_bulk_ops",
        sa.Column("extra", postgresql.JSONB(), server_default="{}", nullable=False),
    )
    op.drop_constraint(op.f("ck_test_bulk_ops_kind"), "test_bulk_ops", type_="check")
    op.create_check_constraint(op.f("ck_test_bulk_ops_kind"), "test_bulk_ops", f"kind IN {NEW}")


def downgrade() -> None:
    # The undo records of imports only (the cases they made stay).
    op.execute("DELETE FROM test_bulk_ops WHERE kind = 'import'")
    op.drop_constraint(op.f("ck_test_bulk_ops_kind"), "test_bulk_ops", type_="check")
    op.create_check_constraint(op.f("ck_test_bulk_ops_kind"), "test_bulk_ops", f"kind IN {OLD}")
    op.drop_column("test_bulk_ops", "extra")
