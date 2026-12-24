"""finding_closures: `awaiting_merge`, and why a check did not close (`reason_code`)

docs/specs/36 §3 (user 2026-12-24, replacing the 2026-12-18 "a fix on any branch closes"): a
close request whose commits are not on the default branch yet waits (`awaiting_merge`: in flight,
not in the lead's queue, no check paid); a job sees the commit reach the default branch and runs
the check then (`merge_checked_at`: when it last looked).

`reason_code` says why a check left a request open, so the queue can be filtered and decided in
batches; rows from before keep it NULL (their reason is free text).

Revision ID: f2b4d6a8c0e1
Revises: e6a1c8f40b27
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2b4d6a8c0e1"
down_revision: str | None = "e6a1c8f40b27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATUSES = (
    "'pending','checking','proposed','unmet','closed','rejected','failed','cancelled','reopened'"
)
NEW_STATUSES = (
    "'pending','checking','proposed','unmet','awaiting_merge','closed','rejected','failed',"
    "'cancelled','reopened'"
)
OLD_OPEN = "status IN ('pending','checking','proposed','unmet')"
NEW_OPEN = "status IN ('pending','checking','proposed','unmet','awaiting_merge')"


def _status_check(statuses: str) -> None:
    op.drop_constraint(op.f("ck_finding_closures_status"), "finding_closures", type_="check")
    op.create_check_constraint(
        op.f("ck_finding_closures_status"), "finding_closures", f"status IN ({statuses})"
    )


def _open_index(where: str) -> None:
    op.drop_index("uq_finding_closures_pending", table_name="finding_closures")
    op.create_index(
        "uq_finding_closures_pending",
        "finding_closures",
        ["finding_id"],
        unique=True,
        postgresql_where=sa.text(where),
    )


def upgrade() -> None:
    op.add_column("finding_closures", sa.Column("reason_code", sa.String(), nullable=True))
    op.add_column(
        "finding_closures",
        sa.Column("merge_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    _status_check(NEW_STATUSES)
    _open_index(NEW_OPEN)


def downgrade() -> None:
    # Back in the lead's queue, as a request the check has not run on.
    op.execute("UPDATE finding_closures SET status = 'pending' WHERE status = 'awaiting_merge'")
    _open_index(OLD_OPEN)
    _status_check(OLD_STATUSES)
    op.drop_column("finding_closures", "merge_checked_at")
    op.drop_column("finding_closures", "reason_code")
