"""DocStudio: a test case set is Text or Steps (docs/specs/35 §12.7)

Revision ID: c7d9e1f3a5b8
Revises: b0d2f4a6c8e9
Create Date: 2027-01-03
"""

import sqlalchemy as sa
from alembic import op

revision = "c7d9e1f3a5b8"
down_revision = "b0d2f4a6c8e9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("biz_docs", sa.Column("case_form", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("biz_docs", "case_form")
