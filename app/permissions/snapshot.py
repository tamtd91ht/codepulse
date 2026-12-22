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

from app.api.security import load_principal
from app.config import Settings
from app.models import User
from app.permissions.catalog import RANK
from app.permissions.checkup import checkup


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


def role_gaps(session: Session, settings: Settings) -> list[dict[str, Any]]:
    """docs/specs/21 §17: active people (admins aside) who have a role but hold none of the
    built-in set made for it, given to them or to a team they are in. Since §16 a role grants
    nothing, so these people lack what the role used to bring: an admin assigns the set (or
    decides they should not have it). The same list as Rà soát phân quyền (§19)."""
    return [
        {
            "user_id": row["user"]["id"],
            "email": row["user"]["email"],
            "missing": [m["role"] for m in row["missing"]],
        }
        for row in sorted(checkup(session, settings)["role_gaps"], key=lambda r: r["user"]["id"])
    ]
