"""Permission catalog upgrade (docs/specs/21 §14): rights that had no key of their own
(`jira.view`, `jira.sync`, `docs.archive`, `tasks.export`, `tests.export`, `mcp.self`,
`project.members`, `audit.view`), the "project" scope where it was missing, and
`permission_sets.archived_at`.

Nobody loses anything: each new right goes to the built-in sets whose people could already do
that, and every set holding `docs.edit` (custom, personal and dự án sets included) gets
`docs.archive` at the same scope, since editing used to include archiving. Only missing items
are inserted: what an admin already changed stays.

BUILTIN is a literal copy of app/permissions/catalog.BUILTIN_SETS at this revision (tests
compare the two).

Revision ID: a3d5f7b9c1e6
Revises: e0a2c4d6f8b1
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3d5f7b9c1e6"
down_revision: str | None = "e0a2c4d6f8b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


BUILTIN: dict[str, dict[str, str]] = {
    "member": {
        "overview.view": "flag",
        "evaluation.view": "own",
        "report.member": "own",
        "report.mcp": "own",
        "report.export": "flag",
        "metrics.person": "own",
        "review.view": "own",
        "review.request": "own",
        "metrics.team": "own",
        "finding.close_request": "own",
        "dispute.raise": "own",
        "evidence.view": "own",
        "evidence.edit_self": "own",
        "dpi.view": "own",
        "dpi.self": "own",
        "dpi.dispute": "own",
        "knowledge.view": "flag",
        "telegram.self": "flag",
        "docs.view": "flag",
        "tests.view": "flag",
        "tasks.view": "flag",
        "tasks.create": "flag",
        "tasks.edit": "own",
        "tasks.assign": "own",
        "tasks.transition": "own",
        "tasks.comment": "flag",
        "tasks.attach": "flag",
        "tasks.worklog": "own",
        "tasks.link": "own",
        "feedback.submit": "flag",
        "presence.view": "own",
        "jira.view": "flag",
        "mcp.self": "flag",
        "tasks.export": "all",
        "tests.export": "all",
    },
    "lead": {
        "insights.view": "flag",
        "members.view": "flag",
        "evaluation.view": "team",
        "report.member": "team",
        "report.mcp": "team",
        "report.export": "flag",
        "metrics.person": "team",
        "metrics.team": "team",
        "review.view": "team",
        "finding.close_decide": "team",
        "dispute.decide": "team",
        "dispute.ai_check": "team",
        "evidence.view": "team",
        "evidence.lead": "team",
        "dpi.view": "team",
        "dpi.assess": "team",
        "dpi.defects": "team",
        "tasks.edit": "team",
        "tasks.assign": "team",
        "tasks.transition": "team",
        "tasks.worklog": "team",
        "tasks.link": "team",
        "tasks.moderate": "team",
        "tests.run": "team",
        "presence.view": "team",
    },
    "manager": {
        "insights.view": "flag",
        "members.view": "flag",
        "metrics.team": "team",
        "finding.close_decide": "team",
        "finding.lower_far": "team",
        "assistant.use": "flag",
        "dpi.distribution": "team",
        "presence.view": "team",
    },
    "project_manager": {
        "insights.view": "flag",
        "members.view": "flag",
        "evaluation.view": "project",
        "report.member": "project",
        "report.mcp": "project",
        "report.export": "flag",
        "review.view": "project",
        "review.request": "project",
        "review.rerun": "project",
        "review.author": "project",
        "knowledge.edit": "project",
        "criteria.assign": "project",
        "dpi.view": "project",
        "dpi.defects": "project",
        "jira.sync": "project",
        "docs.archive": "project",
        "docs.view": "flag",
        "docs.edit": "project",
        "tests.view": "flag",
        "tests.edit": "project",
        "tests.delete": "project",
        "tests.approve": "project",
        "tests.run": "project",
        "tests.manage": "project",
        "tasks.view": "flag",
        "tasks.create": "flag",
        "tasks.edit": "project",
        "tasks.assign": "project",
        "tasks.transition": "project",
        "tasks.delete": "project",
        "tasks.comment": "flag",
        "tasks.attach": "flag",
        "tasks.worklog": "project",
        "tasks.link": "project",
        "tasks.moderate": "project",
        "tasks.sprint": "project",
        "tasks.manage": "project",
    },
    "manage_all": {
        "insights.view": "flag",
        "members.view": "flag",
        "evaluation.view": "all",
        "report.member": "all",
        "report.mcp": "all",
        "report.export": "flag",
        "review.view": "all",
        "review.request": "all",
        "review.rerun": "all",
        "review.author": "all",
        "knowledge.edit": "all",
        "criteria.assign": "all",
        "dpi.view": "all",
        "dpi.distribution": "all",
        "dpi.calibrate": "all",
        "dpi.defects": "all",
        "jira.sync": "all",
        "docs.archive": "all",
        "docs.view": "flag",
        "docs.edit": "all",
        "tests.view": "flag",
        "tests.edit": "all",
        "tests.delete": "all",
        "tests.approve": "all",
        "tests.run": "all",
        "tests.manage": "all",
        "tasks.view": "flag",
        "tasks.create": "flag",
        "tasks.edit": "all",
        "tasks.assign": "all",
        "tasks.transition": "all",
        "tasks.delete": "all",
        "tasks.comment": "flag",
        "tasks.attach": "flag",
        "tasks.worklog": "all",
        "tasks.link": "all",
        "tasks.moderate": "all",
        "tasks.sprint": "all",
        "tasks.manage": "all",
    },
    "project_admin": {
        "project.setup": "project",
        "project.criteria": "project",
        "project.permissions": "project",
        "project.members": "project",
    },
    "tester": {
        "overview.view": "flag",
        "tests.view": "flag",
        "tests.edit": "all",
        "tests.run": "all",
        "tasks.view": "flag",
        "tasks.create": "flag",
        "tasks.edit": "own",
        "tasks.assign": "own",
        "tasks.transition": "own",
        "tasks.comment": "flag",
        "tasks.attach": "flag",
        "tasks.worklog": "own",
        "tasks.link": "own",
        "docs.view": "flag",
    },
}

# What this revision adds to the built-in sets: (role, permission, scope).
GIVEN: tuple[tuple[str, str, str], ...] = (
    ("member", "jira.view", "flag"),
    ("member", "mcp.self", "flag"),
    ("member", "tasks.export", "all"),
    ("member", "tests.export", "all"),
    ("project_manager", "jira.sync", "project"),
    ("project_manager", "docs.archive", "project"),
    ("manage_all", "jira.sync", "all"),
    ("manage_all", "docs.archive", "all"),
    ("project_admin", "project.members", "project"),
)
NEW_KEYS = (
    "jira.view",
    "jira.sync",
    "docs.archive",
    "tasks.export",
    "tests.export",
    "mcp.self",
    "project.members",
    "audit.view",
)


def upgrade() -> None:
    op.add_column(
        "permission_sets", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
    )
    bind = op.get_bind()
    give = sa.text(
        "INSERT INTO permission_set_items (set_id, permission, scope) "
        "SELECT id, :permission, :scope FROM permission_sets "
        "WHERE auto_role = :role ON CONFLICT DO NOTHING"
    )
    for role, permission, scope in GIVEN:
        bind.execute(give, {"role": role, "permission": permission, "scope": scope})
    # Editing a document included archiving it: whoever edits keeps archiving.
    bind.execute(
        sa.text(
            "INSERT INTO permission_set_items (set_id, permission, scope) "
            "SELECT set_id, 'docs.archive', scope FROM permission_set_items "
            "WHERE permission = 'docs.edit' AND scope IN ('project', 'all') "
            "ON CONFLICT DO NOTHING"
        )
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM permission_set_items WHERE permission = ANY(:keys)"),
        {"keys": list(NEW_KEYS)},
    )
    # Scopes the older catalog does not know are ignored by it (`merge` drops them).
    op.drop_column("permission_sets", "archived_at")
