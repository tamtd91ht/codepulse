"""DocStudio: AI proposals on test cases and questions given to somebody (docs/specs/38 §5.1).

Revision ID: a7c9e1f3b5d4
Revises: d3f5b7c9e1a8
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a7c9e1f3b5d4"
down_revision: str | None = "d3f5b7c9e1a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _to(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    name = op.f(f"fk_{table}_{column}_{target}")
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], name=name, ondelete=ondelete)


def upgrade() -> None:
    at = sa.DateTime(timezone=True)
    runs, asks = "biz_case_runs", "biz_questions"
    op.create_table(
        runs,
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("business_project_id", sa.Integer(), nullable=False),
        sa.Column("doc_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default="queued", nullable=False),
        sa.Column("rules", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("cases", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("proposals", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=True),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(10, 4), nullable=True),
        sa.Column("requested_by", sa.Integer(), nullable=True),
        sa.Column("requested_at", at, nullable=False),
        sa.Column("started_at", at, nullable=True),
        sa.Column("finished_at", at, nullable=True),
        sa.CheckConstraint(
            "kind IN ('missing','review','rewrite','regen')", name=op.f("ck_biz_case_runs_kind")
        ),
        sa.CheckConstraint(
            "status IN ('queued','writing','ready','failed','closed')",
            name=op.f("ck_biz_case_runs_status"),
        ),
        _to(runs, "business_project_id", "business_projects", "CASCADE"),
        _to(runs, "doc_id", "biz_docs", "CASCADE"),
        _to(runs, "requested_by", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_biz_case_runs")),
    )
    op.create_index("ix_biz_case_runs_doc_id", runs, ["doc_id", "id"])
    op.create_table(
        asks,
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("doc_id", sa.BigInteger(), nullable=False),
        sa.Column("case_id", sa.Integer(), nullable=True),
        sa.Column("text", sa.String(), nullable=False),
        sa.Column("assignee_id", sa.Integer(), nullable=True),
        sa.Column("asked_by", sa.Integer(), nullable=True),
        sa.Column("asked_at", at, server_default=sa.func.now(), nullable=False),
        sa.Column("task_key", sa.String(), nullable=True),
        sa.Column("task_url", sa.String(), nullable=True),
        sa.Column("answer", sa.String(), nullable=True),
        sa.Column("answered_by", sa.Integer(), nullable=True),
        sa.Column("answered_at", at, nullable=True),
        _to(asks, "doc_id", "biz_docs", "CASCADE"),
        _to(asks, "assignee_id", "users", "SET NULL"),
        _to(asks, "asked_by", "users", "SET NULL"),
        _to(asks, "answered_by", "users", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_biz_questions")),
    )
    op.create_index("ix_biz_questions_doc_id", asks, ["doc_id", "id"])


def downgrade() -> None:
    op.drop_table("biz_questions")
    op.drop_table("biz_case_runs")
