"""DocStudio: a document is sent to the approver, and may come back (docs/specs/35 §12.3)

Revision ID: b0d2f4a6c8e9
Revises: a9c1e3f5b7d8
Create Date: 2027-01-02
"""

import sqlalchemy as sa
from alembic import op

revision = "b0d2f4a6c8e9"
down_revision = "a9c1e3f5b7d8"
branch_labels = None
depends_on = None

OLD = "status IN ('queued','writing','running','draft','approved','failed','discarded')"
NEW = (
    "status IN ('queued','writing','running','draft','review','returned','approved',"
    "'failed','discarded')"
)


def upgrade() -> None:
    op.add_column("biz_docs", sa.Column("submitted_by", sa.Integer(), nullable=True))
    op.add_column("biz_docs", sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("biz_docs", sa.Column("returned_by", sa.Integer(), nullable=True))
    op.add_column("biz_docs", sa.Column("return_note", sa.String(), nullable=True))
    op.create_foreign_key(
        op.f("fk_biz_docs_submitted_by_users"),
        "biz_docs",
        "users",
        ["submitted_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_biz_docs_returned_by_users"),
        "biz_docs",
        "users",
        ["returned_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_constraint(op.f("ck_biz_docs_status"), "biz_docs", type_="check")
    op.create_check_constraint(op.f("ck_biz_docs_status"), "biz_docs", NEW)


def downgrade() -> None:
    # A document waiting for its approver, or sent back, is a draft again.
    op.execute("UPDATE biz_docs SET status = 'draft' WHERE status IN ('review','returned')")
    op.drop_constraint(op.f("ck_biz_docs_status"), "biz_docs", type_="check")
    op.create_check_constraint(op.f("ck_biz_docs_status"), "biz_docs", OLD)
    op.drop_constraint(op.f("fk_biz_docs_returned_by_users"), "biz_docs", type_="foreignkey")
    op.drop_constraint(op.f("fk_biz_docs_submitted_by_users"), "biz_docs", type_="foreignkey")
    op.drop_column("biz_docs", "return_note")
    op.drop_column("biz_docs", "returned_by")
    op.drop_column("biz_docs", "submitted_at")
    op.drop_column("biz_docs", "submitted_by")
