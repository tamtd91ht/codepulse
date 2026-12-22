"""Rà soát phân quyền (docs/specs/21 §19): the people whose rights do not work as whoever gave
them meant, each with what is wrong, for the admin to fix in one place.

Four lists, over active people who are not admins:

- `role_gaps`: a role without the built-in set made for it (§16: a role grants nothing);
- `unreached`: rights held at "project" by someone who manages no dự án (§18.6);
- `no_project`: sets, but no dự án to use them in;
- `no_set`: no set at all (given, through a team, or of a dự án): not even their own work.
"""

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.security import Principal, load_principal
from app.config import Settings
from app.models import PermissionSet, TeamPermissionSet, User, UserPermissionSet
from app.permissions.catalog import PROJECT_ONLY


def roles_of(principal: Principal) -> list[str]:
    """The roles a person has now, as load_principal reads them: what each built-in set is made
    for (the same list as Admin > Phân quyền's suggestions)."""
    roles = ["member"]
    if principal.lead_teams:
        roles.append("lead")
    if principal.managed_teams:
        roles.append("manager")
    if not principal.manages_all and "manage" in principal.project_roles.values():
        roles.append("project_manager")
    if principal.manages_all:
        roles.append("manage_all")
    if principal.project_admin:
        roles.append("project_admin")
    if principal.is_tester:
        roles.append("tester")
    return roles


def _held_sets(session: Session) -> tuple[dict[int, set[int]], dict[int, set[int]]]:
    """The system-wide sets given to each person, and to each team (§11): two queries for
    everyone, not two a person."""
    wide = select(PermissionSet.id).where(PermissionSet.business_project_id.is_(None))
    by_user: dict[int, set[int]] = {}
    for user_id, set_id in session.execute(
        select(UserPermissionSet.user_id, UserPermissionSet.set_id).where(
            UserPermissionSet.set_id.in_(wide)
        )
    ).tuples():
        by_user.setdefault(int(user_id), set()).add(int(set_id))
    by_team: dict[int, set[int]] = {}
    for team_id, set_id in session.execute(
        select(TeamPermissionSet.team_id, TeamPermissionSet.set_id)
    ).tuples():
        by_team.setdefault(int(team_id), set()).add(int(set_id))
    return by_user, by_team


def unreached(principal: Principal) -> tuple[list[str], list[str]]:
    """The rights held at "project" by someone who manages no dự án: (`dead`: over a whole dự án,
    worth nothing; `narrowed`: over people's work, left with one's own or one's team's). A
    dự án-wide right also given at "team" keeps the team's dự án, when there is one: not listed.
    Quản lý tổng manages every dự án, even while there is none."""
    if principal.is_admin or principal.manages_all or principal.managed_projects() != set():
        return [], []
    keys = sorted(
        k
        for k, v in principal.perms.items()
        if v == "project" and not (k in principal.team_granted and principal.team_projects(k))
    )
    return [k for k in keys if k in PROJECT_ONLY], [k for k in keys if k not in PROJECT_ONLY]


def checkup(session: Session, settings: Settings) -> dict[str, list[dict[str, Any]]]:
    builtin = {
        str(role): {"id": int(set_id), "name": str(name)}
        for set_id, role, name in session.execute(
            select(PermissionSet.id, PermissionSet.auto_role, PermissionSet.name).where(
                PermissionSet.auto_role.is_not(None),
                PermissionSet.business_project_id.is_(None),
                PermissionSet.personal_user_id.is_(None),
            )
        ).tuples()
    }
    out: dict[str, list[dict[str, Any]]] = {
        "role_gaps": [],
        "unreached": [],
        "no_project": [],
        "no_set": [],
    }
    by_user, by_team = _held_sets(session)
    users = session.scalars(
        select(User).where(User.active.is_not(False)).order_by(User.full_name, User.id)
    )
    for user in users:
        try:
            principal = load_principal(session, user.id, settings)
        except HTTPException:
            continue
        if principal.is_admin:
            continue
        who = {"id": user.id, "full_name": user.full_name, "email": user.primary_email}
        held = set(by_user.get(user.id, set()))
        for team_id in principal.own_teams:
            held |= by_team.get(team_id, set())
        # A bot holds no "Thành viên" set on purpose (§18.5): not a gap.
        roles = [r for r in roles_of(principal) if not (user.is_bot and r == "member")]
        missing = [
            {"role": r, **builtin[r]}
            for r in roles
            if r in builtin and builtin[r]["id"] not in held
        ]
        if missing:
            out["role_gaps"].append({"user": who, "missing": missing})
        dead, narrowed = unreached(principal)
        if dead or narrowed:
            out["unreached"].append({"user": who, "dead": dead, "narrowed": narrowed})
        if user.is_bot:
            continue
        if not held and not principal.project_perms:
            out["no_set"].append({"user": who})
        elif not principal.project_roles and not principal.manages_all:
            out["no_project"].append({"user": who})
    return out
