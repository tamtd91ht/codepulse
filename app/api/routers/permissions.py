"""Admin > Phân quyền (docs/specs/21 phase C): the permission catalog, the permission sets, who
holds them, and one person's effective permissions with the set each comes from.

Every endpoint needs `admin.permissions` (by default: admins only). Rules (docs/specs/21 §7):
- a built-in set follows its role: its items and description may change, never its role, its
  name or its existence, and nobody is given it by hand;
- granting a sensitive permission needs `confirm_sensitive`;
- a holder of `admin.permissions` who is not an admin grants nothing they do not hold
  themselves, never `admin.permissions`, and never anything to themselves;
- no request makes anyone an admin: that stays ADMIN_EMAILS, and the bodies take no `builtin`
  or `auto_role`.
"""

from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.security import CurrentPrincipal, Principal, load_principal, require
from app.config import Settings, get_settings
from app.models import (
    BusinessProject,
    PermissionSet,
    PermissionSetItem,
    ProjectGrant,
    Team,
    TeamMember,
    TeamPermissionSet,
    User,
    UserPermissionSet,
)
from app.permissions.catalog import (
    AUTO_ROLES,
    BY_KEY,
    CATALOG,
    RANK,
    SCOPES,
    everything,
    merge,
    valid_item,
)
from app.permissions.explain import explain as explain_check
from app.permissions.explain import scope_meaning

router = APIRouter(tags=["admin"])
SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
PermissionsAdmin = Annotated[Principal, require("admin.permissions")]

SCOPE_LABELS: dict[str, str] = {
    "own": "Của mình",
    "team": "Team",
    "project": "Dự án",
    "all": "Tất cả",
}
ROLE_LABELS: dict[str, str] = {
    "member": "Mọi người",
    "lead": "Lead",
    "manager": "Manager",
    "project_manager": "Quản lý dự án",
    "manage_all": "Quản lý tổng",
    "project_admin": "Lead / Manager dự án",
    "tester": "Tester",
}
META = "admin.permissions"  # who may hand out permissions: only admins grant it


# -- bodies and answers -------------------------------------------------------------------------


class ItemIO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permission: str
    scope: str  # own|team|project|all, or "flag"


class SetCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    # Absent with from_set_id: the source's items (a clone).
    items: list[ItemIO] | None = None
    from_set_id: int | None = None
    confirm_sensitive: bool = False


class SetPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    items: list[ItemIO] | None = None  # replaces the whole list
    confirm_sensitive: bool = False


class SetUsersIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_ids: list[int]
    confirm_sensitive: bool = False


class SetTeamsIn(BaseModel):
    """The teams given a custom set: everyone currently in them holds it (§11)."""

    model_config = ConfigDict(extra="forbid")

    team_ids: list[int]
    confirm_sensitive: bool = False


class TeamRefOut(BaseModel):
    id: int
    name: str


class UserSetsIn(BaseModel):
    """The custom sets given to one person (Admin, Người & Team, Phân quyền)."""

    model_config = ConfigDict(extra="forbid")

    set_ids: list[int]
    confirm_sensitive: bool = False


class PermissionOut(BaseModel):
    key: str
    label: str
    scopes: list[str]
    flag: bool
    sensitive: bool
    # docs/specs/21 §14: sensitive from this scope up only (None: at every scope).
    sensitive_from: str | None = None


class GroupOut(BaseModel):
    name: str
    permissions: list[PermissionOut]


class LabelOut(BaseModel):
    key: str
    label: str


class CatalogOut(BaseModel):
    groups: list[GroupOut]
    scopes: list[LabelOut]
    roles: list[LabelOut]


class PersonOut(BaseModel):
    id: int
    full_name: str | None
    email: str | None


class SetOut(BaseModel):
    id: int
    name: str
    description: str | None
    builtin: bool
    auto_role: str | None
    items: list[ItemIO]
    member_count: int
    # The people given a custom set (a built-in one follows its role: empty).
    members: list[PersonOut]
    # The teams given a custom set (docs/specs/21 §11).
    teams: list[TeamRefOut] = []
    # §14: put away: hidden from the default list, given to nobody new.
    archived: bool = False


class SourceOut(BaseModel):
    set_id: int | None  # None: admin
    name: str
    scope: str


class EffectiveOut(BaseModel):
    key: str
    scope: str
    sources: list[SourceOut]  # widest first
    # docs/specs/31 §21.5: `?explain=1` on /me/permissions: what the scope reaches, in words.
    label: str | None = None
    meaning: str | None = None


class HeldSetOut(BaseModel):
    id: int
    name: str
    auto_role: str | None
    via: str  # "role" | "given" | "personal" | "team"


class ProjectPermsOut(BaseModel):
    """docs/specs/21 §13: what the sets of one dự án give, over that dự án only."""

    business_project_id: int
    name: str
    permissions: list[str]
    sets: list[HeldSetOut]


class UserPermissionsOut(BaseModel):
    user: PersonOut
    is_admin: bool
    active: bool
    roles: list[str]
    sets: list[HeldSetOut]
    permissions: list[EffectiveOut]
    project_permissions: list[ProjectPermsOut] = []


class CheckOut(BaseModel):
    """docs/specs/31 §21.5: may I use one permission (on a task, in a dự án), and why."""

    key: str
    label: str
    scope: str | None
    allowed: bool | None  # None: depends on the task
    target: str | None
    reason: str
    lines: list[str]


class ProjectRefOut(BaseModel):
    id: int
    name: str


class MyPermissionsOut(UserPermissionsOut):
    check: CheckOut | None = None
    # The dự án one sees, to ask about one of them (the page's picker).
    projects: list[ProjectRefOut] = []


# -- helpers ------------------------------------------------------------------------------------


def _admin_emails(settings: Settings) -> set[str]:
    return {e.lower() for e in settings.admin_emails}


def _is_admin(user: User, settings: Settings) -> bool:
    return bool(user.primary_email and user.primary_email.lower() in _admin_emails(settings))


def _person(user: User) -> PersonOut:
    return PersonOut(id=user.id, full_name=user.full_name, email=user.primary_email)


def _role_holders(session: Session, settings: Settings, today: date) -> dict[str, set[int]]:
    """Who holds each built-in set through their role (as load_principal decides it), admins
    left out: they hold everything without any set."""
    admins = _admin_emails(settings)
    users = session.execute(
        select(User.id, User.primary_email, User.active, User.manage_all, User.is_tester)
    )
    active: set[int] = set()
    manage_all: set[int] = set()
    tester: set[int] = set()
    for uid, email, is_active, all_projects, flagged_tester in users:
        if is_active is False or (email and email.lower() in admins):
            continue
        active.add(uid)
        if all_projects:
            manage_all.add(uid)
        if flagged_tester:
            tester.add(uid)
    qa_teams = set(session.scalars(select(Team.id).where(Team.is_qa.is_(True))))
    lead: set[int] = set()
    manager: set[int] = set()
    for m in session.scalars(select(TeamMember).where(TeamMember.joined_at <= today)):
        if m.left_at is not None and m.left_at <= today:
            continue
        if m.team_id in qa_teams:
            tester.add(m.user_id)
        role = (m.role or "").lower()
        if role == "lead":
            lead.add(m.user_id)
        elif role == "manager":
            manager.add(m.user_id)
    pm = set(session.scalars(select(ProjectGrant.user_id).where(ProjectGrant.role == "manage")))
    project_admin = set(
        session.scalars(select(ProjectGrant.user_id).where(ProjectGrant.admin_role.is_not(None)))
    )
    return {
        "member": active,
        "lead": lead & active,
        "manager": manager & active,
        "project_manager": (pm & active) - manage_all,
        "manage_all": manage_all,
        "project_admin": project_admin & active,
        "tester": tester & active,
    }


def _auto_roles(principal: Principal) -> list[str]:
    """The built-in sets a person holds through their role (mirrors load_principal)."""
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


def _items(session: Session, set_id: int) -> dict[str, str]:
    return {
        str(k): str(v)
        for k, v in session.execute(
            select(PermissionSetItem.permission, PermissionSetItem.scope)
            .where(PermissionSetItem.set_id == set_id)
            .order_by(PermissionSetItem.permission)
        )
    }


def _given(session: Session, set_id: int) -> set[int]:
    return set(
        session.scalars(select(UserPermissionSet.user_id).where(UserPermissionSet.set_id == set_id))
    )


def _teams_of(session: Session, set_id: int) -> list[TeamRefOut]:
    return [
        TeamRefOut(id=t.id, name=t.name)
        for t in session.scalars(
            select(Team)
            .join(TeamPermissionSet, TeamPermissionSet.team_id == Team.id)
            .where(TeamPermissionSet.set_id == set_id)
            .order_by(Team.name)
        )
    ]


def _get_set(session: Session, set_id: int) -> PermissionSet:
    row = session.get(PermissionSet, set_id)
    # A person's own set is edited on their profile only (§9), a dự án's set in that dự án
    # (§13): neither is a set for these endpoints.
    if row is None or row.personal_user_id is not None or row.business_project_id is not None:
        raise HTTPException(404, "permission set not found")
    return row


def _validate(items: list[ItemIO]) -> dict[str, str]:
    out: dict[str, str] = {}
    bad: list[str] = []
    for item in items:
        if item.permission in out:
            bad.append(f"{item.permission}: trùng")
        elif not valid_item(item.permission, item.scope):
            bad.append(f"{item.permission}={item.scope}")
        else:
            out[item.permission] = item.scope
    if bad:
        raise HTTPException(422, f"quyền hoặc phạm vi không hợp lệ: {', '.join(bad)}")
    return out


def _widened(old: dict[str, str], new: dict[str, str]) -> dict[str, str]:
    """What `new` grants beyond `old`: added permissions, or wider scopes."""
    return {k: v for k, v in new.items() if k not in old or RANK[v] > RANK[old[k]]}


def _confirm_sensitive(granted: dict[str, str], confirmed: bool) -> None:
    sensitive = sorted(k for k, scope in granted.items() if BY_KEY[k].sensitive_at(scope))
    if sensitive and not confirmed:
        raise HTTPException(
            422,
            {
                "message": "Cấp quyền nhạy cảm cần xác nhận (confirm_sensitive)",
                "sensitive": sensitive,
            },
        )


def _within_own(principal: Principal, granted: dict[str, str]) -> None:
    """A non-admin hands out only what they hold, at most as wide, and never the right to hand
    out rights."""
    if principal.is_admin:
        return
    if META in granted:
        raise HTTPException(403, "chỉ admin cấp được quyền phân quyền")
    beyond = sorted(
        k
        for k, v in granted.items()
        if (held := principal.perms.get(k)) is None or RANK[v] > RANK[held]
    )
    if beyond:
        raise HTTPException(403, f"không cấp được quyền mình không có: {', '.join(beyond)}")


def _holds(principal: Principal, row: PermissionSet, session: Session) -> bool:
    if row.auto_role is not None:
        return row.auto_role in _auto_roles(principal)
    if principal.user_id in _given(session, row.id):
        return True
    # Through a team they are in (§11).
    return bool(
        session.scalar(
            select(TeamPermissionSet.team_id).where(
                TeamPermissionSet.set_id == row.id,
                TeamPermissionSet.team_id.in_(sorted(principal.own_teams)),
            )
        )
    )


def _set_out(
    session: Session, row: PermissionSet, holders: dict[str, set[int]], people: dict[int, User]
) -> SetOut:
    items = _items(session, row.id)
    if row.auto_role is not None:
        count, members = len(holders.get(row.auto_role, set())), []
    else:
        given = sorted(uid for uid in _given(session, row.id) if uid in people)
        members = [_person(people[uid]) for uid in given]
        count = sum(1 for uid in given if people[uid].active is not False)
    return SetOut(
        id=row.id,
        name=row.name,
        description=row.description,
        builtin=row.builtin,
        auto_role=row.auto_role,
        items=[ItemIO(permission=k, scope=v) for k, v in items.items()],
        member_count=count,
        members=members,
        teams=_teams_of(session, row.id) if row.auto_role is None else [],
        archived=row.archived_at is not None,
    )


def _one_out(session: Session, settings: Settings, row: PermissionSet) -> SetOut:
    people = {u.id: u for u in session.scalars(select(User))}
    holders = _role_holders(session, settings, datetime.now(UTC).date())
    return _set_out(session, row, holders, people)


def _write_items(session: Session, set_id: int, items: dict[str, str]) -> None:
    session.execute(delete(PermissionSetItem).where(PermissionSetItem.set_id == set_id))
    session.add_all(
        PermissionSetItem(set_id=set_id, permission=k, scope=v) for k, v in items.items()
    )


def _name_free(session: Session, name: str, except_id: int | None = None) -> None:
    query = select(PermissionSet.id).where(
        func.lower(PermissionSet.name) == name.lower(),
        PermissionSet.business_project_id.is_(None),
    )
    if except_id is not None:
        query = query.where(PermissionSet.id != except_id)
    if session.scalar(query) is not None:
        raise HTTPException(409, f'đã có bộ quyền tên "{name}"')


# -- endpoints ----------------------------------------------------------------------------------


@router.get("/admin/permissions/catalog")
def permission_catalog(principal: PermissionsAdmin) -> CatalogOut:
    """Every permission, grouped by feature as the matrix shows them, and the scope labels."""
    groups: dict[str, list[PermissionOut]] = {}
    for p in CATALOG:
        groups.setdefault(p.group, []).append(
            PermissionOut(
                key=p.key,
                label=p.label,
                scopes=list(p.scopes),
                flag=p.is_flag,
                sensitive=p.sensitive,
                sensitive_from=p.sensitive_from,
            )
        )
    return CatalogOut(
        groups=[GroupOut(name=name, permissions=perms) for name, perms in groups.items()],
        scopes=[LabelOut(key=s, label=SCOPE_LABELS[s]) for s in SCOPES],
        roles=[LabelOut(key=r, label=ROLE_LABELS[r]) for r in AUTO_ROLES],
    )


@router.get("/admin/permission-sets")
def list_permission_sets(
    principal: PermissionsAdmin, session: SessionDep, settings: SettingsDep
) -> list[SetOut]:
    """Built-in sets first (in role order), then the custom ones by name."""
    people = {u.id: u for u in session.scalars(select(User))}
    holders = _role_holders(session, settings, datetime.now(UTC).date())
    order: dict[str, int] = {r: i for i, r in enumerate(AUTO_ROLES)}
    rows = sorted(
        # A person's own set is edited on their profile, not listed here (§9).
        session.scalars(
            select(PermissionSet).where(
                PermissionSet.personal_user_id.is_(None),
                PermissionSet.business_project_id.is_(None),  # a dự án's sets: in it (§13)
            )
        ),
        key=lambda s: (not s.builtin, order.get(s.auto_role or "", 99), s.name.lower()),
    )
    return [_set_out(session, row, holders, people) for row in rows]


@router.post("/admin/permission-sets", status_code=201)
def create_permission_set(
    body: SetCreateIn, principal: PermissionsAdmin, session: SessionDep, settings: SettingsDep
) -> SetOut:
    """A custom set, given by hand. With `from_set_id`: a copy of that set (its items unless
    `items` is given), which grants nobody anything yet."""
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "tên bộ quyền trống")
    _name_free(session, name)
    description = body.description
    if body.from_set_id is not None:
        source = _get_set(session, body.from_set_id)
        source_items = _items(session, source.id)
        items = (
            _validate(body.items) if body.items is not None else merge(list(source_items.items()))
        )
        if description is None:
            description = source.description
        # Copied items were confirmed when they were granted; only additions need it again.
        new = _widened(source_items, items)
    else:
        items = _validate(body.items or [])
        new = items
    _within_own(principal, items)
    _confirm_sensitive(new, body.confirm_sensitive)
    row = PermissionSet(name=name, description=description, builtin=False, auto_role=None)
    session.add(row)
    session.flush()
    _write_items(session, row.id, items)
    audit(
        session,
        principal.user_id,
        "permission_set.create",
        f"permission_set:{row.id}",
        name=name,
        items=items,
        from_set_id=body.from_set_id,
    )
    session.commit()
    return _one_out(session, settings, row)


@router.patch("/admin/permission-sets/{set_id}")
def update_permission_set(
    set_id: int,
    body: SetPatchIn,
    principal: PermissionsAdmin,
    session: SessionDep,
    settings: SettingsDep,
) -> SetOut:
    """Name, description, items (the whole list). A built-in set keeps its name and role."""
    row = _get_set(session, set_id)
    changes: dict[str, Any] = {}
    if body.name is not None and body.name.strip() != row.name:
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "tên bộ quyền trống")
        if row.builtin:
            raise HTTPException(409, "bộ có sẵn không đổi tên được")
        _name_free(session, name, row.id)
        changes["renamed"] = {"from": row.name, "to": name}
        row.name = name
    if "description" in body.model_fields_set and body.description != row.description:
        changes["description"] = True
        row.description = body.description
    if body.items is not None:
        old = _items(session, row.id)
        new = _validate(body.items)
        granted = _widened(old, new)
        if granted and not principal.is_admin and _holds(principal, row, session):
            raise HTTPException(403, "không tự cấp thêm quyền cho mình")
        _within_own(principal, granted)
        _confirm_sensitive(granted, body.confirm_sensitive)
        if new != old:
            _write_items(session, row.id, new)
            changes["added"] = granted
            changes["removed"] = sorted(set(old) - set(new))
            changes["narrowed"] = {
                k: v for k, v in new.items() if k in old and RANK[v] < RANK[old[k]]
            }
    if changes:
        audit(
            session,
            principal.user_id,
            "permission_set.update",
            f"permission_set:{row.id}",
            name=row.name,
            **changes,
        )
    session.commit()
    return _one_out(session, settings, row)


@router.delete("/admin/permission-sets/{set_id}", status_code=204)
def delete_permission_set(
    set_id: int, principal: PermissionsAdmin, session: SessionDep
) -> Response:
    """A custom set (its people lose what it gave them). Built-in sets cannot go."""
    row = _get_set(session, set_id)
    if row.builtin or row.auto_role is not None:
        raise HTTPException(409, "bộ có sẵn không xoá được")
    # Taking rights away is handing them out the other way: only within what one holds.
    _within_own(principal, _items(session, row.id))
    given = sorted(_given(session, row.id))
    audit(
        session,
        principal.user_id,
        "permission_set.delete",
        f"permission_set:{row.id}",
        name=row.name,
        items=_items(session, row.id),
        users=given,
    )
    session.delete(row)
    session.commit()
    return Response(status_code=204)


class ArchiveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    archived: bool


@router.post("/admin/permission-sets/{set_id}/archive")
def archive_permission_set(
    set_id: int,
    body: ArchiveIn,
    principal: PermissionsAdmin,
    session: SessionDep,
    settings: SettingsDep,
) -> SetOut:
    """docs/specs/21 §14: put a custom set away, or bring it back. Nobody's rights change: its
    holders keep it; an archived set is only given to nobody new. Bringing one back makes it
    grantable again, so that needs the rights it holds, as giving it does."""
    row = _get_set(session, set_id)
    if row.builtin or row.auto_role is not None:
        raise HTTPException(409, "bộ có sẵn không lưu trữ được")
    if body.archived != (row.archived_at is not None):
        if not body.archived:
            _within_own(principal, _items(session, row.id))
        row.archived_at = datetime.now(UTC) if body.archived else None
        audit(
            session,
            principal.user_id,
            "permission_set.archive" if body.archived else "permission_set.unarchive",
            f"permission_set:{row.id}",
            name=row.name,
        )
        session.commit()
    return _one_out(session, settings, row)


def _not_archived(row: PermissionSet) -> None:
    if row.archived_at is not None:
        raise HTTPException(409, f"bộ quyền “{row.name}” đã lưu trữ: khôi phục trước khi gán")


@router.put("/admin/permission-sets/{set_id}/users")
def set_permission_set_users(
    set_id: int,
    body: SetUsersIn,
    principal: PermissionsAdmin,
    session: SessionDep,
    settings: SettingsDep,
) -> SetOut:
    """Replace who is given a custom set. A built-in set follows its role instead."""
    row = _get_set(session, set_id)
    if row.builtin or row.auto_role is not None:
        raise HTTPException(409, "bộ có sẵn tự gán theo vai trò, không gán tay")
    wanted = set(body.user_ids)
    known = set(session.scalars(select(User.id).where(User.id.in_(wanted)))) if wanted else set()
    if missing := sorted(wanted - known):
        raise HTTPException(422, f"không có người: {', '.join(map(str, missing))}")
    current = _given(session, row.id)
    added, removed = wanted - current, current - wanted
    items = _items(session, row.id)
    if added:
        _not_archived(row)
        if not principal.is_admin:
            if principal.user_id in added:
                raise HTTPException(403, "không tự gán bộ quyền cho mình")
            _within_own(principal, items)
        _confirm_sensitive(items, body.confirm_sensitive)
    if removed and not principal.is_admin:
        # Taking a set away is handing rights out the other way: only within what one holds.
        _within_own(principal, items)
    if removed:
        session.execute(
            delete(UserPermissionSet).where(
                UserPermissionSet.set_id == row.id, UserPermissionSet.user_id.in_(removed)
            )
        )
    session.add_all(
        UserPermissionSet(user_id=uid, set_id=row.id, granted_by=principal.user_id)
        for uid in sorted(added)
    )
    if added or removed:
        audit(
            session,
            principal.user_id,
            "permission_set.assign",
            f"permission_set:{row.id}",
            name=row.name,
            added=sorted(added),
            removed=sorted(removed),
        )
    session.commit()
    return _one_out(session, settings, row)


@router.put("/admin/permission-sets/{set_id}/teams")
def set_permission_set_teams(
    set_id: int,
    body: SetTeamsIn,
    principal: PermissionsAdmin,
    session: SessionDep,
    settings: SettingsDep,
) -> SetOut:
    """Replace the teams given a custom set (docs/specs/21 §11): whoever is in such a team now
    holds it, joiners get it, leavers lose it. Same rules as giving it to people."""
    row = _get_set(session, set_id)
    if row.builtin or row.auto_role is not None:
        raise HTTPException(409, "bộ có sẵn tự gán theo vai trò, không gán cho team")
    wanted = set(body.team_ids)
    known = set(session.scalars(select(Team.id).where(Team.id.in_(wanted)))) if wanted else set()
    if missing := sorted(wanted - known):
        raise HTTPException(422, f"không có team: {', '.join(map(str, missing))}")
    current = set(
        session.scalars(select(TeamPermissionSet.team_id).where(TeamPermissionSet.set_id == row.id))
    )
    added, removed = wanted - current, current - wanted
    items = _items(session, row.id)
    if (added or removed) and not principal.is_admin:
        mine = set(
            session.scalars(
                select(TeamMember.team_id).where(TeamMember.user_id == principal.user_id)
            )
        )  # any membership, past or scheduled: no handing oneself rights through a team
        if added & mine:
            raise HTTPException(403, "không gán bộ quyền cho team của chính mình")
        _within_own(principal, items)
    if added:
        _not_archived(row)
        _confirm_sensitive(items, body.confirm_sensitive)
    if removed:
        session.execute(
            delete(TeamPermissionSet).where(
                TeamPermissionSet.set_id == row.id, TeamPermissionSet.team_id.in_(removed)
            )
        )
    session.add_all(
        TeamPermissionSet(team_id=tid, set_id=row.id, granted_by=principal.user_id)
        for tid in sorted(added)
    )
    if added or removed:
        audit(
            session,
            principal.user_id,
            "permission_set.assign_team",
            f"permission_set:{row.id}",
            name=row.name,
            added=sorted(added),
            removed=sorted(removed),
        )
    session.commit()
    return _one_out(session, settings, row)


@router.get("/admin/users/{user_id}/permissions")
def user_permissions(
    user_id: int, principal: PermissionsAdmin, session: SessionDep, settings: SettingsDep
) -> UserPermissionsOut:
    """Xem trước: what one person holds now, and which sets give each permission."""
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(404, "user not found")
    return _effective(session, settings, user)


@router.get("/me/permissions")
def my_permissions(
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    explain: bool = False,
    check: Annotated[str | None, Query(max_length=64)] = None,
    task: Annotated[str | None, Query(max_length=40)] = None,
    project: int | None = None,
) -> MyPermissionsOut:
    """Quyền của tôi (docs/specs/31 §21.5): what Admin > Phân quyền shows of a person, for the
    caller only (no admin.permissions needed); `explain=1` says what each scope reaches;
    `check=<key>` with `task=<KEY>` or `project=<id>` answers "may I, and why"."""
    user = session.get(User, principal.user_id)
    if user is None:
        raise HTTPException(404, "user not found")
    out = MyPermissionsOut(**_effective(session, settings, user).model_dump())
    seen = principal.visible_projects()
    query = select(BusinessProject.id, BusinessProject.name).order_by(BusinessProject.name)
    if seen is not None:
        query = query.where(BusinessProject.id.in_(sorted(seen)))
    out.projects = [ProjectRefOut(id=i, name=n) for i, n in session.execute(query).all()]
    if explain:
        for item in out.permissions:
            item.label = BY_KEY[item.key].label if item.key in BY_KEY else None
            item.meaning = scope_meaning(item.key, item.scope)
    if check:
        names = [
            src.name
            for item in out.permissions
            if item.key == check
            for src in item.sources
            if src.set_id is not None
        ]
        result = explain_check(session, principal, check, names, task_key=task, project_id=project)
        out.check = CheckOut(
            key=result.key,
            label=result.label,
            scope=result.scope,
            allowed=result.allowed,
            target=result.target,
            reason=result.reason,
            lines=result.lines,
        )
    return out


def _effective(session: Session, settings: Settings, user: User) -> UserPermissionsOut:
    """One person's effective permissions, the sets they hold and where each comes from."""
    person = _person(user)
    if _is_admin(user, settings):
        return UserPermissionsOut(
            user=person,
            is_admin=True,
            active=user.active is not False,
            roles=["admin"],
            sets=[],
            permissions=[
                EffectiveOut(
                    key=k, scope=v, sources=[SourceOut(set_id=None, name="Admin", scope=v)]
                )
                for k, v in everything().items()
            ],
        )
    if user.active is False:
        return UserPermissionsOut(
            user=person, is_admin=False, active=False, roles=[], sets=[], permissions=[]
        )
    held = load_principal(session, user.id, settings)
    roles = _auto_roles(held)
    given = select(UserPermissionSet.set_id).where(UserPermissionSet.user_id == user.id)
    via_team = set(
        session.scalars(
            select(TeamPermissionSet.set_id).where(
                TeamPermissionSet.team_id.in_(sorted(held.own_teams))
            )
        )
    )
    given_ids = set(session.scalars(given))
    by_role: dict[str, int] = {r: i for i, r in enumerate(AUTO_ROLES)}
    sets = sorted(
        session.scalars(
            select(PermissionSet).where(
                PermissionSet.business_project_id.is_(None),
                PermissionSet.auto_role.in_(roles)
                | PermissionSet.id.in_(given)
                | PermissionSet.id.in_(sorted(via_team)),
            )
        ),
        key=lambda s: (s.auto_role is None, by_role.get(s.auto_role or "", 99), s.name.lower()),
    )
    sources: dict[str, list[SourceOut]] = {}
    for s in sets:
        for key, scope in _items(session, s.id).items():
            if valid_item(key, scope):
                sources.setdefault(key, []).append(SourceOut(set_id=s.id, name=s.name, scope=scope))
    order = {p.key: i for i, p in enumerate(CATALOG)}
    return UserPermissionsOut(
        user=person,
        is_admin=False,
        active=True,
        roles=roles,
        sets=[
            HeldSetOut(
                id=s.id,
                name="Quyền riêng" if s.personal_user_id is not None else s.name,
                auto_role=s.auto_role,
                via="role"
                if s.auto_role is not None
                else "personal"
                if s.personal_user_id is not None
                else "team"
                if s.id in via_team and s.id not in given_ids
                else "given",
            )
            for s in sets
        ],
        permissions=[
            EffectiveOut(
                key=k,
                scope=v,
                sources=sorted(sources.get(k, []), key=lambda src: -RANK[src.scope]),
            )
            for k, v in sorted(held.perms.items(), key=lambda kv: order.get(kv[0], 999))
        ],
        project_permissions=_project_permissions(session, held, given_ids, order),
    )


def _project_permissions(
    session: Session, held: Principal, given_ids: set[int], order: dict[str, int]
) -> list[ProjectPermsOut]:
    """The rights the sets of each dự án give (§13), with those sets."""
    if not held.project_perms:
        return []
    names = dict(
        session.execute(
            select(BusinessProject.id, BusinessProject.name).where(
                BusinessProject.id.in_(sorted(held.project_perms))
            )
        ).tuples()
    )
    rows = session.scalars(
        select(PermissionSet)
        .where(
            PermissionSet.id.in_(sorted(given_ids)),
            PermissionSet.business_project_id.in_(sorted(held.project_perms)),
        )
        .order_by(PermissionSet.name)
    ).all()
    out: list[ProjectPermsOut] = []
    for bp, keys in sorted(held.project_perms.items(), key=lambda kv: names.get(kv[0], "")):
        out.append(
            ProjectPermsOut(
                business_project_id=bp,
                name=names.get(bp, f"#{bp}"),
                permissions=sorted(keys, key=lambda k: order.get(k, 999)),
                sets=[
                    HeldSetOut(
                        id=s.id,
                        name="Quyền riêng" if s.personal_user_id is not None else s.name,
                        auto_role=None,
                        via="project",
                    )
                    for s in rows
                    if s.business_project_id == bp
                ],
            )
        )
    return out


@router.put("/admin/users/{user_id}/permission-sets")
def set_user_permission_sets(
    user_id: int,
    body: UserSetsIn,
    principal: PermissionsAdmin,
    session: SessionDep,
    settings: SettingsDep,
) -> UserPermissionsOut:
    """Replace the custom sets given to one person, from their profile; the same rules as
    giving a set to people (docs/specs/21 §7): never to oneself, only within what one holds,
    sensitive permissions confirmed. Built-in sets follow roles and are not given by hand."""
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(404, "user not found")
    if _is_admin(user, settings):
        raise HTTPException(409, "admin đã có mọi quyền")
    if not principal.is_admin and user.id == principal.user_id:
        raise HTTPException(403, "không tự gán bộ quyền cho mình")
    wanted = set(body.set_ids)
    rows = {
        r.id: r for r in session.scalars(select(PermissionSet).where(PermissionSet.id.in_(wanted)))
    }
    if missing := sorted(wanted - set(rows)):
        raise HTTPException(422, f"không có bộ quyền: {', '.join(map(str, missing))}")
    if auto := sorted(r.name for r in rows.values() if r.builtin or r.auto_role is not None):
        raise HTTPException(409, f"bộ có sẵn tự gán theo vai trò, không gán tay: {', '.join(auto)}")
    if local := sorted(r.name for r in rows.values() if r.business_project_id is not None):
        raise HTTPException(409, f"bộ quyền của dự án gán trong dự án đó: {', '.join(local)}")
    current = set(
        session.scalars(
            select(UserPermissionSet.set_id)
            .join(PermissionSet, PermissionSet.id == UserPermissionSet.set_id)
            .where(
                UserPermissionSet.user_id == user.id,
                PermissionSet.personal_user_id.is_(None),
                PermissionSet.business_project_id.is_(None),
            )
        )
    )
    if personal := sorted(r.name for r in rows.values() if r.personal_user_id is not None):
        raise HTTPException(409, f"quyền riêng của một người sửa ở mục Quyền riêng: {personal}")
    added, removed = wanted - current, current - wanted
    granted: dict[str, str] = {}
    for set_id in sorted(added):
        _not_archived(rows[set_id])
        for key, scope in _items(session, set_id).items():
            if key not in granted or RANK[scope] > RANK[granted[key]]:  # the widest given
                granted[key] = scope
    if not principal.is_admin:
        for set_id in sorted(added | removed):
            _within_own(principal, _items(session, set_id))
    if added:
        _confirm_sensitive(granted, body.confirm_sensitive)
    if removed:
        session.execute(
            delete(UserPermissionSet).where(
                UserPermissionSet.user_id == user.id, UserPermissionSet.set_id.in_(removed)
            )
        )
    session.add_all(
        UserPermissionSet(user_id=user.id, set_id=set_id, granted_by=principal.user_id)
        for set_id in sorted(added)
    )
    if added or removed:
        audit(
            session,
            principal.user_id,
            "permission_set.assign",
            f"user:{user.id}",
            added=sorted(added),
            removed=sorted(removed),
        )
    session.commit()
    return user_permissions(user.id, principal, session, settings)


class OwnPermissionsIn(BaseModel):
    """The permissions ticked for one person on their profile (§9): key -> scope or "flag"."""

    model_config = ConfigDict(extra="forbid")

    items: dict[str, str]
    confirm_sensitive: bool = False


@router.get("/admin/users/{user_id}/own-permissions")
def get_own_permissions(
    user_id: int, principal: PermissionsAdmin, session: SessionDep
) -> dict[str, str]:
    """The permissions given to this person alone (their own set), key -> scope."""
    if session.get(User, user_id) is None:
        raise HTTPException(404, "user not found")
    row = session.scalars(
        select(PermissionSet).where(
            PermissionSet.personal_user_id == user_id, PermissionSet.business_project_id.is_(None)
        )
    ).first()
    return _items(session, row.id) if row is not None else {}


@router.put("/admin/users/{user_id}/own-permissions")
def set_own_permissions(
    user_id: int,
    body: OwnPermissionsIn,
    principal: PermissionsAdmin,
    session: SessionDep,
    settings: SettingsDep,
) -> UserPermissionsOut:
    """Tick permissions for one person (§9): kept in their own set, created on the first tick
    and removed when emptied; the rules of every grant apply (never to oneself, only within
    what one holds and never admin.permissions for a non-admin, sensitive ones confirmed)."""
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(404, "user not found")
    if _is_admin(user, settings):
        raise HTTPException(409, "admin đã có mọi quyền")
    if not principal.is_admin and user.id == principal.user_id:
        raise HTTPException(403, "không tự cấp quyền cho mình")
    wanted = {k: v for k, v in body.items.items() if v}
    if bad := sorted(k for k, v in wanted.items() if not valid_item(k, v)):
        raise HTTPException(422, f"quyền hoặc phạm vi không hợp lệ: {', '.join(bad)}")
    row = session.scalars(
        select(PermissionSet)
        .where(
            PermissionSet.personal_user_id == user.id, PermissionSet.business_project_id.is_(None)
        )
        .with_for_update()
    ).first()
    before = _items(session, row.id) if row is not None else {}
    widened = {k: v for k, v in wanted.items() if k not in before or RANK[v] > RANK[before[k]]}
    narrowed = {k: v for k, v in before.items() if k not in wanted or RANK[wanted[k]] < RANK[v]}
    if not principal.is_admin:
        # Taking a permission away is handing it out the other way: within what one holds.
        _within_own(principal, {**widened, **narrowed})
    _confirm_sensitive(widened, body.confirm_sensitive)
    if row is None and wanted:
        row = PermissionSet(
            name=f"Quyền riêng #{user.id}",
            description=f"Quyền tick riêng cho {user.full_name or user.primary_email or user.id}",
            builtin=False,
            personal_user_id=user.id,
        )
        session.add(row)
        session.flush()
        session.add(UserPermissionSet(user_id=user.id, set_id=row.id, granted_by=principal.user_id))
    if row is not None:
        if wanted:
            _write_items(session, row.id, wanted)
        else:
            session.delete(row)  # nothing ticked: no empty set left behind
    if widened or narrowed:
        audit(
            session,
            principal.user_id,
            "permission_set.personal",
            f"user:{user.id}",
            before=before,
            after=wanted,
        )
    session.commit()
    return user_permissions(user.id, principal, session, settings)
