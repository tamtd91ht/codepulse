"""Disputes (feedback #5): the raiser edits or adds to their argument and withdraws a pending
dispute; each edit or addition is kept in finding_dispute_events (the text it replaced, or
what was added). A withdrawn dispute has decision = 'withdrawn', decided_by = the raiser.

Revision ID: df9258b151c8
Revises: fb2d4f6a8c1e
Create Date: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

revision: str = "df9258b151c8"
down_revision: str | None = "fb2d4f6a8c1e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The DDL of the model as written on this day (app/models/review.py), frozen here.
STATEMENTS = (
    "ALTER TABLE finding_disputes ADD COLUMN reason_edited_at TIMESTAMP WITH TIME ZONE",
    """
    CREATE TABLE finding_dispute_events (
        id BIGSERIAL NOT NULL,
        dispute_id BIGINT NOT NULL,
        kind VARCHAR NOT NULL,
        actor_id INTEGER,
        body VARCHAR NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_finding_dispute_events PRIMARY KEY (id),
        CONSTRAINT fk_finding_dispute_events_dispute_id_finding_disputes
            FOREIGN KEY(dispute_id) REFERENCES finding_disputes (id) ON DELETE CASCADE,
        CONSTRAINT fk_finding_dispute_events_actor_id_users
            FOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE SET NULL,
        CONSTRAINT ck_finding_dispute_events_kind CHECK (kind IN ('edited', 'added'))
    )
    """,
    "CREATE INDEX ix_finding_dispute_events_dispute_id ON finding_dispute_events (dispute_id)",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.drop_table("finding_dispute_events")
    op.drop_column("finding_disputes", "reason_edited_at")
