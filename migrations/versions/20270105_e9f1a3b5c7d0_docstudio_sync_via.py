"""DocStudio: a re-sync is a way of its own a case changes; the case form is checked

Revision ID: e9f1a3b5c7d0
Revises: d8e0f2a4c6b9
Create Date: 2027-01-05
"""

from alembic import op

revision = "e9f1a3b5c7d0"
down_revision = "d8e0f2a4c6b9"
branch_labels = None
depends_on = None

OLD = "via IN ('editor', 'import', 'ai', 'restore', 'bulk')"
NEW = "via IN ('editor', 'import', 'ai', 'restore', 'bulk', 'sync')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_test_case_revisions_via"), "test_case_revisions", type_="check")
    op.create_check_constraint(op.f("ck_test_case_revisions_via"), "test_case_revisions", NEW)
    op.create_check_constraint(
        op.f("ck_biz_docs_case_form"),
        "biz_docs",
        "case_form IS NULL OR case_form IN ('text','steps')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_biz_docs_case_form"), "biz_docs", type_="check")
    # A re-sync is an import as far as the older code knows: history is kept.
    op.execute("UPDATE test_case_revisions SET via = 'import' WHERE via = 'sync'")
    op.drop_constraint(op.f("ck_test_case_revisions_via"), "test_case_revisions", type_="check")
    op.create_check_constraint(op.f("ck_test_case_revisions_via"), "test_case_revisions", OLD)
