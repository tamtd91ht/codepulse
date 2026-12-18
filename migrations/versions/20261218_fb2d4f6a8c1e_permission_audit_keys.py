"""Permission audit 2026-12-18: rights of their own for what was still decided by role.

New keys (docs/specs/21 §17): dpi.peer (given to the built-in Thành viên set: everyone could
always send peer feedback), report.mcp_calls, tasks.templates, admin.access, admin.system and
usage.view (no built-in set: admins only, as before, until an admin hands them out).

Revision ID: fb2d4f6a8c1e
Revises: f8a0c2e4b6d9
Create Date: 2026-12-18
"""

import sqlalchemy as sa
from alembic import op

revision: str = "fb2d4f6a8c1e"
down_revision: str | None = "f8a0c2e4b6d9"
branch_labels = None
depends_on = None

# The built-in sets as this revision leaves them (a literal copy, tests/permissions/test_catalog).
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
        "dpi.peer": "flag",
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
        "docstudio.use": "project",
        "docstudio.approve": "project",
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
        "docstudio.use": "all",
        "docstudio.approve": "all",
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
        "docstudio.use": "all",
    },
}

# What the built-in sets get (role, permission, scope): nobody loses what they could do.
GIVEN: tuple[tuple[str, str, str], ...] = (("member", "dpi.peer", "flag"),)
NEW_KEYS = (
    "dpi.peer",
    "report.mcp_calls",
    "tasks.templates",
    "admin.access",
    "admin.system",
    "usage.view",
)


def upgrade() -> None:
    give = sa.text(
        "INSERT INTO permission_set_items (set_id, permission, scope) "
        "SELECT id, :permission, :scope FROM permission_sets "
        "WHERE auto_role = :role ON CONFLICT DO NOTHING"
    )
    for role, permission, scope in GIVEN:
        op.get_bind().execute(give, {"role": role, "permission": permission, "scope": scope})


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM permission_set_items WHERE permission = ANY(:keys)"),
        {"keys": list(NEW_KEYS)},
    )
