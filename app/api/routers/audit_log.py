"""The audit log on a screen (docs/specs/21 §14): `audit.view`.

`GET /audit-log`: newest first, a page at a time. Scope "all" reads every row, the system-wide
ones included (permission sets, accounts, tokens); "project" only the rows that belong to a
dự án one manages (`audit_log.business_project_id`), and among those never who was given
which rights or tokens (`permission_set.*`, `api_token.*`: scope "all" reads them). Read-only:
the table is append-only and nothing here changes it. Reading the log is not itself logged (it
would bury the log).
"""

import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import ColumnElement, String, cast, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_session
from app.api.security import Principal, require
from app.config import Settings, get_settings
from app.models import AuditLog, BusinessProject, User

router = APIRouter(tags=["audit-log"])
SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
Viewer = Annotated[Principal, require("audit.view")]

PAGE = 50
PAGE_MAX = 200
MAX_DAYS = 366
DEFAULT_DAYS = 30
ACTION = re.compile(r"^[a-z0-9_.]{1,80}$")
# Rows about who holds which rights or tokens, even when tied to a dự án: scope "all" only.
SYSTEM_ACTIONS = ("permission_set.", "api_token.")


class PersonRef(BaseModel):
    id: int
    name: str


class ProjectRef(BaseModel):
    id: int
    name: str


class AuditRow(BaseModel):
    id: int
    at: datetime
    actor: PersonRef | None
    action: str
    target: str | None
    details: dict[str, Any] | None
    business_project: ProjectRef | None


class AuditPage(BaseModel):
    items: list[AuditRow]
    total: int
    limit: int
    offset: int
    date_from: date
    date_to: date
    # "all": every row; "project": the rows of the dự án in `projects` only.
    scope: str
    projects: list[ProjectRef]


def _like(text: str) -> str:
    return "%" + re.sub(r"([\\%_])", r"\\\1", text) + "%"


def reach(principal: Principal) -> set[int] | None:
    """The dự án whose rows one reads; None: every row, the system-wide ones included."""
    if principal.is_admin or principal.scope("audit.view") == "all":
        return None
    return principal.managed_projects() or set()


@router.get("/audit-log")
def audit_log(
    principal: Viewer,
    session: SessionDep,
    settings: SettingsDep,
    business_project_id: int | None = None,
    actor_id: int | None = None,
    action: Annotated[str | None, Query(max_length=80)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
    limit: Annotated[int, Query(ge=1, le=PAGE_MAX)] = PAGE,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> AuditPage:
    """`action`: an action or its prefix ("permission_set" finds permission_set.update);
    `q`: text in the target or the details. At most MAX_DAYS days, the last 30 by default."""
    tz = ZoneInfo(settings.report_tz)
    today = datetime.now(tz).date()
    last = min(date_to or today, today)
    first = date_from or last - timedelta(days=DEFAULT_DAYS - 1)
    if first > last:
        raise HTTPException(422, "ngày bắt đầu sau ngày kết thúc")
    if (last - first).days >= MAX_DAYS:
        raise HTTPException(422, f"khoảng xem tối đa {MAX_DAYS} ngày")
    seen = reach(principal)
    conds: list[ColumnElement[bool]] = [
        AuditLog.at >= datetime.combine(first, time(), tz).astimezone(UTC),
        AuditLog.at < datetime.combine(last + timedelta(days=1), time(), tz).astimezone(UTC),
    ]
    if seen is not None:
        conds.append(AuditLog.business_project_id.in_(seen or {0}))
        conds.extend(AuditLog.action.not_like(f"{prefix}%") for prefix in SYSTEM_ACTIONS)
    if business_project_id is not None:
        if seen is not None and business_project_id not in seen:
            raise HTTPException(404, "dự án not found")
        conds.append(AuditLog.business_project_id == business_project_id)
    if actor_id is not None:
        conds.append(AuditLog.actor_user_id == actor_id)
    if action and action.strip():
        wanted = action.strip().lower()
        if not ACTION.match(wanted):
            raise HTTPException(422, "hành động không hợp lệ")
        conds.append(or_(AuditLog.action == wanted, AuditLog.action.like(_like(wanted)[1:])))
    if q and q.strip():
        pattern = _like(q.strip())
        conds.append(
            or_(AuditLog.target.ilike(pattern), cast(AuditLog.details, String).ilike(pattern))
        )
    total = session.scalar(select(func.count()).select_from(AuditLog).where(*conds)) or 0
    rows = list(
        session.scalars(
            select(AuditLog)
            .where(*conds)
            .order_by(AuditLog.at.desc(), AuditLog.id.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    people = {
        u.id: u
        for u in session.scalars(
            select(User).where(User.id.in_({r.actor_user_id for r in rows if r.actor_user_id}))
        )
    }
    listed = select(BusinessProject).order_by(BusinessProject.name)
    if seen is not None:
        listed = listed.where(BusinessProject.id.in_(seen or {0}))
    projects = {bp.id: bp.name for bp in session.scalars(listed)}

    def person(user_id: int | None) -> PersonRef | None:
        if user_id is None:
            return None
        user = people.get(user_id)
        name = (user.full_name or user.primary_email) if user else None
        return PersonRef(id=user_id, name=name or f"#{user_id}")

    return AuditPage(
        items=[
            AuditRow(
                id=r.id,
                at=r.at,
                actor=person(r.actor_user_id),
                action=r.action,
                target=r.target,
                details=r.details,
                business_project=(
                    ProjectRef(id=r.business_project_id, name=projects[r.business_project_id])
                    if r.business_project_id in projects
                    else None
                ),
            )
            for r in rows
        ],
        total=int(total),
        limit=limit,
        offset=offset,
        date_from=first,
        date_to=last,
        scope="all" if seen is None else "project",
        projects=[ProjectRef(id=i, name=n) for i, n in projects.items()],
    )
