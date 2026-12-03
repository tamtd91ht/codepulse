"""project_document_versions.source accepts "mcp": a version written by an agent through the MCP
server (docs/specs/29 §20).

Revision ID: e0a2c4d6f8b1
Revises: d9f1b3c5e7a0
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e0a2c4d6f8b1"
down_revision: str | None = "d9f1b3c5e7a0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "project_document_versions"
OLD_SOURCES = ("upload", "editor", "template", "restore", "link")
SOURCES = (*OLD_SOURCES, "mcp")


def _swap(sources: tuple[str, ...]) -> None:
    op.drop_constraint(op.f(f"ck_{TABLE}_source"), TABLE, type_="check")
    op.create_check_constraint(op.f(f"ck_{TABLE}_source"), TABLE, f"source IN {sources}")


def upgrade() -> None:
    _swap(SOURCES)


def downgrade() -> None:
    op.execute("UPDATE project_document_versions SET source = 'editor' WHERE source = 'mcp'")
    _swap(OLD_SOURCES)
