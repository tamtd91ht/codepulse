"""DocStudio: screenshots as an import's own sources (docs/specs/35 §4), uploaded with
docstudio.use rather than through the project documents' draft images.

Revision ID: f8a0c2e4b6d9
Revises: e7b9d1f3a5c8
Create Date: 2026-12-18
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f8a0c2e4b6d9"
down_revision: str | None = "e7b9d1f3a5c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The DDL of the model as written on this day (app/models/docstudio.py), frozen here.
STATEMENTS = (
    """
    CREATE TABLE biz_import_images (
        id SERIAL NOT NULL,
        business_project_id INTEGER NOT NULL,
        import_id BIGINT,
        uploaded_by INTEGER,
        name VARCHAR NOT NULL,
        mime VARCHAR NOT NULL,
        size INTEGER NOT NULL,
        position INTEGER DEFAULT '0' NOT NULL,
        data BYTEA NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_biz_import_images PRIMARY KEY (id),
        CONSTRAINT fk_biz_import_images_business_project_id_business_projects
            FOREIGN KEY(business_project_id) REFERENCES business_projects (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_import_images_import_id_biz_imports
            FOREIGN KEY(import_id) REFERENCES biz_imports (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_import_images_uploaded_by_users
            FOREIGN KEY(uploaded_by) REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX ix_biz_import_images_business_project_id "
    "ON biz_import_images (business_project_id)",
    "CREATE INDEX ix_biz_import_images_import_id ON biz_import_images (import_id)",
    "CREATE INDEX ix_biz_import_images_uploaded_by ON biz_import_images (uploaded_by)",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.drop_table("biz_import_images")
