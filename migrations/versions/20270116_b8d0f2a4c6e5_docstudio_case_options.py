"""DocStudio: templates for test cases and acceptance reports, the choices a test case set was
generated with (docs/specs/38 §10).

Revision ID: b8d0f2a4c6e5
Revises: a7c9e1f3b5d4
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b8d0f2a4c6e5"
down_revision: str | None = "a7c9e1f3b5d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE biz_docs ADD COLUMN options JSONB")
    op.execute("ALTER TABLE biz_templates DROP CONSTRAINT ck_biz_templates_kind")
    op.execute(
        "ALTER TABLE biz_templates ADD CONSTRAINT ck_biz_templates_kind "
        "CHECK (kind IN ('brd','srs','testcases','acceptance'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE biz_templates DROP CONSTRAINT ck_biz_templates_kind")
    # NOT VALID: the templates somebody wrote for the new kinds stay; the old code reads none.
    op.execute(
        "ALTER TABLE biz_templates ADD CONSTRAINT ck_biz_templates_kind "
        "CHECK (kind IN ('brd','srs')) NOT VALID"
    )
    op.execute("ALTER TABLE biz_docs DROP COLUMN options")
