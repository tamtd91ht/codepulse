"""finding_disputes: what a dispute says (`kind`) and a decision that lowers the finding

docs/specs/36 §3 (11.4): the raiser says whether the finding is wrong (`not_a_bug`) or only too
severe (`severity`, with the level they propose); "already fixed" and "accepted risk" are close
requests, not disputes. A lead may answer with `lowered`: the finding stays, at a lower severity
(`severity_before` -> `severity_after`), and the scores are computed again. Rows from before
keep `kind` NULL.

Revision ID: a3c5e7b9d1f2
Revises: f2b4d6a8c0e1
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3c5e7b9d1f2"
down_revision: str | None = "f2b4d6a8c0e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ("kind", "proposed_severity", "severity_before", "severity_after")


def upgrade() -> None:
    for name in COLUMNS:
        op.add_column("finding_disputes", sa.Column(name, sa.String(), nullable=True))
    op.create_check_constraint(
        op.f("ck_finding_disputes_kind"), "finding_disputes", "kind IN ('not_a_bug','severity')"
    )


def downgrade() -> None:
    # A lowered finding keeps its new severity: the decision was a person's.
    op.execute("UPDATE finding_disputes SET decision = 'rejected' WHERE decision = 'lowered'")
    op.drop_constraint(op.f("ck_finding_disputes_kind"), "finding_disputes", type_="check")
    for name in reversed(COLUMNS):
        op.drop_column("finding_disputes", name)
