"""An accepted risk names the decision behind it (docs/specs/37 §4)

Revision ID: b1d3f5a7c9e4
Revises: a4c6e8f0b2d5
Create Date: 2027-01-10
"""

import sqlalchemy as sa
from alembic import op

revision = "b1d3f5a7c9e4"
down_revision = "a4c6e8f0b2d5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accepted_risks", sa.Column("reference", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("accepted_risks", "reference")
