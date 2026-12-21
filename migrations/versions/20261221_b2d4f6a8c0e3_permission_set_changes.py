"""Rights changed on purpose (docs/specs/21 §18.5, step 2; user 2026-12-21), and bot accounts.

- "Thành viên" no longer exports (tasks.export, tests.export, tests.export_audit were at "all",
  against its "one's own work"); "Quản lý dự án" gets them at "project", "Quản lý tổng" at "all",
  "Tester" gets tests.export at "all".
- "Quản lý dự án" / "Quản lý tổng" decide disputes and closing findings of the dự án they manage /
  of every dự án: dispute.decide, dispute.ai_check, finding.close_decide, finding.close_manual.
- "Tester" runs the runs (tests.manage, tests.milestones; not deleting runs, not the
  configuration) and deletes its own tasks (tasks.delete: own).
- users.is_bot: accounts the collector's bot patterns name (GitLab project / group bots, ghost,
  CI bots…) are marked, and lose the "Thành viên" set every new account was given.

Only built-in sets change: a set an admin made is the admin's. An item an admin already set on a
built-in set is left as it is (ON CONFLICT DO NOTHING).

Revision ID: b2d4f6a8c0e3
Revises: a1c5e7f9b3d2
Create Date: 2026-12-21
"""

import sqlalchemy as sa
from alembic import op

revision: str = "b2d4f6a8c0e3"
down_revision: str | None = "a1c5e7f9b3d2"
branch_labels = None
depends_on = None

# (role, permission, scope) given to built-in sets.
GIVEN: tuple[tuple[str, str, str], ...] = (
    ("project_manager", "dispute.decide", "project"),
    ("project_manager", "dispute.ai_check", "project"),
    ("project_manager", "finding.close_decide", "project"),
    ("project_manager", "finding.close_manual", "project"),
    ("project_manager", "tasks.export", "project"),
    ("project_manager", "tests.export", "project"),
    ("project_manager", "tests.export_audit", "project"),
    ("manage_all", "dispute.decide", "all"),
    ("manage_all", "dispute.ai_check", "all"),
    ("manage_all", "finding.close_decide", "all"),
    ("manage_all", "finding.close_manual", "all"),
    ("manage_all", "tasks.export", "all"),
    ("manage_all", "tests.export", "all"),
    ("manage_all", "tests.export_audit", "all"),
    ("tester", "tests.manage", "all"),
    ("tester", "tests.milestones", "all"),
    ("tester", "tests.export", "all"),
    ("tester", "tasks.delete", "own"),
)
# (role, permission, scope it had) taken from built-in sets.
TAKEN: tuple[tuple[str, str, str], ...] = (
    ("member", "tasks.export", "all"),
    ("member", "tests.export", "all"),
    ("member", "tests.export_audit", "all"),
)
# app/identity/autolink.BOT_PATTERNS at this revision, as PostgreSQL regular expressions.
BOT_PATTERNS: tuple[str, ...] = (
    r"\[bot\]",
    r"^renovate",
    r"^dependabot",
    r"^project_[0-9]+_bot",
    r"^group_[0-9]+_bot",
    r"(^|[-_.])ci[-_.]?bot",
    r"^ghost$",
)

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
        "docstudio.view": "flag",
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
        "dispute.decide": "project",
        "dispute.ai_check": "project",
        "finding.close_decide": "project",
        "finding.close_manual": "project",
        "tasks.export": "project",
        "tests.export": "project",
        "tests.export_audit": "project",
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
        "docstudio.view": "flag",
        "docs.edit": "project",
        "docs.create": "project",
        "docs.version": "project",
        "docs.ai": "project",
        "docstudio.use": "project",
        "docstudio.generate": "project",
        "docstudio.generate_tests": "project",
        "docstudio.draft": "project",
        "docstudio.approve": "project",
        "docstudio.doc_approve": "project",
        "docstudio.rollback": "project",
        "docstudio.push_tests": "project",
        "docstudio.mr": "project",
        "tests.view": "flag",
        "tests.edit": "project",
        "tests.import": "project",
        "tests.sections": "project",
        "tests.shared_steps": "project",
        "tests.ai": "project",
        "tests.delete": "project",
        "tests.approve": "project",
        "tests.run": "project",
        "tests.manage": "project",
        "tests.run_delete": "project",
        "tests.milestones": "project",
        "tests.config": "project",
        "tests.mr_ai": "project",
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
        "dispute.decide": "all",
        "dispute.ai_check": "all",
        "finding.close_decide": "all",
        "finding.close_manual": "all",
        "tasks.export": "all",
        "tests.export": "all",
        "tests.export_audit": "all",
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
        "docstudio.view": "flag",
        "docs.edit": "all",
        "docs.create": "all",
        "docs.version": "all",
        "docs.ai": "all",
        "docstudio.use": "all",
        "docstudio.generate": "all",
        "docstudio.generate_tests": "all",
        "docstudio.draft": "all",
        "docstudio.approve": "all",
        "docstudio.doc_approve": "all",
        "docstudio.rollback": "all",
        "docstudio.push_tests": "all",
        "docstudio.mr": "all",
        "tests.view": "flag",
        "tests.edit": "all",
        "tests.import": "all",
        "tests.sections": "all",
        "tests.shared_steps": "all",
        "tests.ai": "all",
        "tests.delete": "all",
        "tests.approve": "all",
        "tests.run": "all",
        "tests.manage": "all",
        "tests.run_delete": "all",
        "tests.milestones": "all",
        "tests.config": "all",
        "tests.mr_ai": "all",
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
        "tests.manage": "all",
        "tests.milestones": "all",
        "tests.export": "all",
        "tasks.delete": "own",
        "overview.view": "flag",
        "tests.view": "flag",
        "tests.edit": "all",
        "tests.import": "all",
        "tests.sections": "all",
        "tests.shared_steps": "all",
        "tests.ai": "all",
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
        "docstudio.view": "flag",
        "docstudio.use": "all",
        "docstudio.generate": "all",
        "docstudio.generate_tests": "all",
        "docstudio.draft": "all",
    },
}


def upgrade() -> None:
    bind = op.get_bind()
    give = sa.text(
        "INSERT INTO permission_set_items (set_id, permission, scope) "
        "SELECT id, :permission, :scope FROM permission_sets "
        "WHERE auto_role = :role ON CONFLICT DO NOTHING"
    )
    for role, permission, scope in GIVEN:
        bind.execute(give, {"role": role, "permission": permission, "scope": scope})
    take = sa.text(
        "DELETE FROM permission_set_items WHERE permission = :permission AND scope = :scope "
        "AND set_id IN (SELECT id FROM permission_sets WHERE auto_role = :role)"
    )
    for role, permission, scope in TAKEN:
        bind.execute(take, {"role": role, "permission": permission, "scope": scope})

    op.add_column(
        "users", sa.Column("is_bot", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    bind.execute(
        sa.text(
            "UPDATE users SET is_bot = true WHERE id IN (SELECT user_id FROM accounts "
            "WHERE user_id IS NOT NULL AND (external_key ~* ANY(:patterns) "
            "OR coalesce(display_name, '') ~* ANY(:patterns)))"
        ),
        {"patterns": list(BOT_PATTERNS)},
    )
    bind.execute(
        sa.text(
            "DELETE FROM user_permission_sets WHERE user_id IN (SELECT id FROM users WHERE is_bot) "
            "AND set_id IN (SELECT id FROM permission_sets WHERE auto_role = 'member')"
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "INSERT INTO user_permission_sets (user_id, set_id) "
            "SELECT u.id, s.id FROM users u, permission_sets s "
            "WHERE u.is_bot AND s.auto_role = 'member' ON CONFLICT DO NOTHING"
        )
    )
    op.drop_column("users", "is_bot")
    give = sa.text(
        "INSERT INTO permission_set_items (set_id, permission, scope) "
        "SELECT id, :permission, :scope FROM permission_sets "
        "WHERE auto_role = :role ON CONFLICT DO NOTHING"
    )
    for role, permission, scope in TAKEN:
        bind.execute(give, {"role": role, "permission": permission, "scope": scope})
    take = sa.text(
        "DELETE FROM permission_set_items WHERE permission = :permission AND scope = :scope "
        "AND set_id IN (SELECT id FROM permission_sets WHERE auto_role = :role)"
    )
    for role, permission, scope in GIVEN:
        bind.execute(take, {"role": role, "permission": permission, "scope": scope})
