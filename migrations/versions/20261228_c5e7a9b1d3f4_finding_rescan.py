"""the nightly re-scan of open critical/high findings (docs/specs/36 §4, 11.10)

`review_findings.rescanned_at`: when the job last looked at the finding on the default branch.
`finding_closures.via` may be `system`: a proposal the job made, for a decider to confirm.

Revision ID: c5e7a9b1d3f4
Revises: b4d6f8a0c2e3
Create Date: 2026-12-28
"""

import sqlalchemy as sa
from alembic import op

revision = "c5e7a9b1d3f4"
down_revision = "b4d6f8a0c2e3"
branch_labels = None
depends_on = None

CHECK = "ck_finding_closures_via"  # the full name: passed through op.f()


def upgrade() -> None:
    op.add_column(
        "review_findings",
        sa.Column("rescanned_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.drop_constraint(op.f(CHECK), "finding_closures", type_="check")
    op.create_check_constraint(op.f(CHECK), "finding_closures", "via IN ('web','mcp','system')")


def downgrade() -> None:
    # A waiting proposal would be read as an accepted-risk one by the older code: withdrawn.
    op.execute(
        "UPDATE finding_closures SET status = 'cancelled' "
        "WHERE via = 'system' AND status = 'proposed'"
    )
    op.execute("UPDATE finding_closures SET via = 'web' WHERE via = 'system'")
    op.drop_constraint(op.f(CHECK), "finding_closures", type_="check")
    op.create_check_constraint(op.f(CHECK), "finding_closures", "via IN ('web','mcp')")
    op.drop_column("review_findings", "rescanned_at")
