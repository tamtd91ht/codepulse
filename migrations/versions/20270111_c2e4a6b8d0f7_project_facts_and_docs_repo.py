"""A dự án declares its system facts and names its documents repo (docs/specs/37 §5, §6)

Revision ID: c2e4a6b8d0f7
Revises: b1d3f5a7c9e4
Create Date: 2027-01-11
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c2e4a6b8d0f7"
down_revision = "b1d3f5a7c9e4"
branch_labels = None
depends_on = None

FK = "fk_business_projects_docs_project_id_projects"


def upgrade() -> None:
    op.add_column("business_projects", sa.Column("review_facts", postgresql.JSONB(), nullable=True))
    op.add_column("business_projects", sa.Column("docs_project_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        FK, "business_projects", "projects", ["docs_project_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint(FK, "business_projects", type_="foreignkey")
    op.drop_column("business_projects", "docs_project_id")
    op.drop_column("business_projects", "review_facts")
