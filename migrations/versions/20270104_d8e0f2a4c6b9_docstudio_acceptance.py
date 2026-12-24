"""DocStudio: the acceptance report is a kind of document (docs/specs/35 §12.8)

Revision ID: d8e0f2a4c6b9
Revises: c7d9e1f3a5b8
Create Date: 2027-01-04
"""

from alembic import op

revision = "d8e0f2a4c6b9"
down_revision = "c7d9e1f3a5b8"
branch_labels = None
depends_on = None

OLD = "kind IN ('brd','srs','testcases','automation')"
NEW = "kind IN ('brd','srs','testcases','automation','acceptance')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_biz_docs_kind"), "biz_docs", type_="check")
    op.create_check_constraint(op.f("ck_biz_docs_kind"), "biz_docs", NEW)


def downgrade() -> None:
    # A report is a text like a BRD: it is kept, never deleted with the kind.
    op.execute("UPDATE biz_docs SET kind = 'brd' WHERE kind = 'acceptance'")
    op.drop_constraint(op.f("ck_biz_docs_kind"), "biz_docs", type_="check")
    op.create_check_constraint(op.f("ck_biz_docs_kind"), "biz_docs", OLD)
