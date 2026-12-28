"""DocStudio: the version of the knowledge a content of a source was approved into, kept when the
source is moved or cut afterwards (docs/specs/38 §11).

Revision ID: a4c6e8f0b2d3
Revises: f3b5d7e9a1c2
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a4c6e8f0b2d3"
down_revision: str | None = "f3b5d7e9a1c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE biz_source_versions ADD COLUMN approved_version INTEGER")
    # What is in the knowledge now was approved into it. A source moved before this lost that
    # mark for good: it shows again once it is put in where it is.
    op.execute(
        "UPDATE biz_source_versions SET approved_version = kb_version WHERE kb_version IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE biz_source_versions DROP COLUMN approved_version")
