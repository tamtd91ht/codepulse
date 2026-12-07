"""Permissions apart from roles (docs/specs/21 §16): a built-in set is held only when it is
given, to the person or to a team they are in, no longer through a role.

Nobody's rights change at the cutover: each person is given the built-in sets their role gave
them today (as app/api/security.load_principal decided it), and each QA team is given the Tester
set, so that joiners of a QA team still get it. Rows already there stay.

Deploy: run this migration and start the new code together (no rolling overlap): old code
creates accounts without the "Thành viên" row, new code before the migration sees nobody holding
a role's set. Admins (ADMIN_EMAILS) are given rows too: harmless, they hold everything anyway.

Downgrade takes back every hand or team grant of a built-in set: roles give them again. An
upgrade after that derives the grants from roles again, so a set taken from someone by hand
after the first upgrade comes back.

Revision ID: b4e6a8c0d2f3
Revises: a3d5f7b9c1e6
Create Date: 2026-12-07
"""

# ruff: noqa: S608 - the SQL is built from constants of this file only, never from input.
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4e6a8c0d2f3"
down_revision: str | None = "a3d5f7b9c1e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Who held each role's set on the day (mirrors load_principal; admins too: harmless, they hold
# everything anyway). Memberships current today; the role names as team_members stores them.
# A membership that starts later counts too: under the role rule it would have given the set
# on that day, and nothing will now.
_CURRENT = "(tm.left_at IS NULL OR tm.left_at > CURRENT_DATE)"
HOLDERS: dict[str, str] = {
    "member": "SELECT u.id FROM users u",
    "lead": f"SELECT tm.user_id FROM team_members tm WHERE lower(tm.role) = 'lead' AND {_CURRENT}",
    "manager": (
        f"SELECT tm.user_id FROM team_members tm WHERE lower(tm.role) = 'manager' AND {_CURRENT}"
    ),
    "project_manager": (
        "SELECT g.user_id FROM project_grants g JOIN users u ON u.id = g.user_id "
        "WHERE g.role = 'manage' AND NOT coalesce(u.manage_all, false)"
    ),
    "manage_all": "SELECT u.id FROM users u WHERE coalesce(u.manage_all, false)",
    "project_admin": "SELECT g.user_id FROM project_grants g WHERE g.admin_role IS NOT NULL",
    "tester": "SELECT u.id FROM users u WHERE u.is_tester",
}


def upgrade() -> None:
    bind = op.get_bind()
    for role, holders in HOLDERS.items():
        bind.execute(
            sa.text(
                "INSERT INTO user_permission_sets (user_id, set_id, created_at, updated_at) "
                "SELECT DISTINCT h.id, s.id, now(), now() "
                f"FROM ({holders}) AS h(id) "
                "JOIN permission_sets s ON s.auto_role = :role "
                "ON CONFLICT DO NOTHING"
            ),
            {"role": role},
        )
    # A QA team keeps giving the Tester set to whoever is in it.
    bind.execute(
        sa.text(
            "INSERT INTO team_permission_sets (team_id, set_id, created_at, updated_at) "
            "SELECT t.id, s.id, now(), now() FROM teams t "
            "JOIN permission_sets s ON s.auto_role = 'tester' "
            "WHERE t.is_qa ON CONFLICT DO NOTHING"
        )
    )


def downgrade() -> None:
    for table in ("user_permission_sets", "team_permission_sets"):
        op.execute(
            sa.text(
                f"DELETE FROM {table} WHERE set_id IN "
                "(SELECT id FROM permission_sets WHERE auto_role IS NOT NULL)"
            )
        )
