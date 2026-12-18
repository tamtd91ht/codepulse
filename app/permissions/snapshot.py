"""Everyone's effective permissions as one JSON file, and what changed between two of them
(docs/specs/21 §14): run before and after a migration or an edit of the built-in sets to show
that nobody lost a right.

    codepulse permissions-snapshot --out before.json
    alembic upgrade head
    codepulse permissions-snapshot --out after.json
    codepulse permissions-snapshot-diff before.json after.json   # exit 1 when someone lost one

A snapshot holds keys and scopes, so it shows rights taken away or narrowed. A right that had
no key before (it came with a role) is not in the "before" file: the migration notes say which
built-in set now holds it.
"""

import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.security import Principal, load_principal
from app.config import Settings
from app.models import PermissionSet, TeamPermissionSet, User, UserPermissionSet
from app.permissions.catalog import RANK


def snapshot(session: Session, settings: Settings) -> dict[str, Any]:
    """user id -> {email, admin, permissions, project_permissions}, active people only."""
    out: dict[str, Any] = {}
    for user in session.scalars(select(User).where(User.active.is_not(False)).order_by(User.id)):
        try:
            principal = load_principal(session, user.id, settings)
        except HTTPException:
            continue
        out[str(user.id)] = {
            "email": user.primary_email,
            "admin": principal.is_admin,
            "permissions": dict(sorted(principal.perms.items())),
            "project_permissions": {
                str(bp): sorted(keys) for bp, keys in sorted(principal.project_perms.items())
            },
        }
    return out


def dumps(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True)


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[str]]:
    """`lost`: a right gone or narrowed, a person gone; `gained`: the other way. One line each."""
    lost: list[str] = []
    gained: list[str] = []
    for uid in sorted(set(before) | set(after), key=lambda v: (len(v), v)):
        old, new = before.get(uid), after.get(uid)
        who = f"#{uid} {(old or new or {}).get('email') or ''}".strip()
        if old is None or new is None:
            (gained if old is None else lost).append(
                f"{who}: {'mới' if old is None else 'không còn'}"
            )
            continue
        if old.get("admin") and not new.get("admin"):
            lost.append(f"{who}: không còn là admin")
        a, b = old.get("permissions", {}), new.get("permissions", {})
        for key in sorted(set(a) | set(b)):
            was, now = a.get(key), b.get(key)
            if was == now:
                continue
            line = f"{who}: {key} {was or '—'} → {now or '—'}"
            if now is None or (was is not None and RANK.get(now, 0) < RANK.get(was, 0)):
                lost.append(line)
            else:
                gained.append(line)
        pa, pb = old.get("project_permissions", {}), new.get("project_permissions", {})
        for bp in sorted(set(pa) | set(pb)):
            was_keys, now_keys = set(pa.get(bp, [])), set(pb.get(bp, []))
            for key in sorted(was_keys - now_keys):
                lost.append(f"{who}: dự án {bp}: {key} không còn")
            for key in sorted(now_keys - was_keys):
                gained.append(f"{who}: dự án {bp}: {key} mới")
    return {"lost": lost, "gained": gained}


def _roles(principal: Principal) -> list[str]:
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


def role_gaps(session: Session, settings: Settings) -> list[dict[str, Any]]:
    """docs/specs/21 §17: active people (admins aside) who have a role but hold none of the
    built-in set made for it, given to them or to a team they are in. Since §16 a role grants
    nothing, so these people lack what the role used to bring: an admin assigns the set (or
    decides they should not have it)."""
    sets = {
        str(role): int(set_id)
        for set_id, role in session.execute(
            select(PermissionSet.id, PermissionSet.auto_role).where(
                PermissionSet.auto_role.is_not(None)
            )
        ).tuples()
    }
    out: list[dict[str, Any]] = []
    for user in session.scalars(select(User).where(User.active.is_not(False)).order_by(User.id)):
        try:
            principal = load_principal(session, user.id, settings)
        except HTTPException:
            continue
        if principal.is_admin:
            continue
        held = set(
            session.scalars(
                select(UserPermissionSet.set_id).where(UserPermissionSet.user_id == user.id)
            )
        )
        if principal.own_teams:
            held |= set(
                session.scalars(
                    select(TeamPermissionSet.set_id).where(
                        TeamPermissionSet.team_id.in_(sorted(principal.own_teams))
                    )
                )
            )
        missing = [r for r in _roles(principal) if r in sets and sets[r] not in held]
        if missing:
            out.append({"user_id": user.id, "email": user.primary_email, "missing": missing})
    return out
