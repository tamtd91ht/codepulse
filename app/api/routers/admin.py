"""Admin endpoints (docs/specs/09; Admin screen in docs/specs/10). Every change is audited."""

import logging
import secrets
from datetime import UTC, date, datetime, time, timedelta
from time import monotonic
from typing import Annotated, Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel
from rq import Retry
from sqlalchemy import ColumnElement, and_, delete, func, or_, select, update
from sqlalchemy import true as sa_true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import avatars
from app.admin_settings import monthly_budget_usd
from app.api.audit import audit
from app.api.deps import get_queue, get_secret_box, get_session
from app.api.locks import busy_as_409, short_lock_wait
from app.api.schemas import (
    AccountLink,
    AccountLinked,
    AccountOut,
    AdminUserOut,
    BranchBulkIn,
    BranchBulkOut,
    BusinessProjectIn,
    BusinessProjectOut,
    ConnectionIn,
    ConnectionOut,
    ConnectionPatch,
    GroupImportIn,
    GroupImportOut,
    MemberIn,
    MemberOut,
    ProjectAddOut,
    ProjectGrantOut,
    ProjectGrantsIn,
    ProjectIn,
    ProjectOut,
    ProjectPatch,
    RepoAssignment,
    RepoRemoval,
    RepoRemovalOut,
    TeamGitlabIn,
    TeamGitlabSyncOut,
    TeamIn,
    TeamOut,
    TeamPatch,
    TeamSyncPerson,
    TeamSyncUnmapped,
    UserIn,
    UserOut,
    UserPatch,
)
from app.api.security import (
    CurrentPrincipal,
    Principal,
    guard_setup,
    require,
    require_setup,
)
from app.collector.clients import make_client
from app.collector.github.client import web_url as github_web_url
from app.collector.gitlab.client import GitLabClient, GitLabError
from app.collector.gitlab.repo_ref import RepoRefError, parse_repo_ref, resolve_repo_ref
from app.collector.removal import REMOVAL_JOB_TIMEOUT, confirmation_phrase, remove_projects
from app.collector.sync import (
    SYNC_JOB_TIMEOUT,
    WEBHOOK_JOB_TIMEOUT,
    Enqueuer,
    client_factory,
    register_webhook,
)
from app.config import Settings, get_settings
from app.crypto import SecretBox
from app.identity.attribution import Attribution, attribute_reviews, rebuild_after_commit
from app.identity.autolink import unmapped_accounts
from app.identity.platform import other_github_host
from app.models import (
    Account,
    AuditLog,
    BusinessProject,
    CommandRun,
    Connection,
    FindingDispute,
    MergeRequest,
    MetricsUserPeriod,
    Project,
    ProjectGrant,
    Review,
    ReviewKnowledge,
    Team,
    TeamMember,
    TelegramRequest,
    User,
)
from app.models.source import ALL_BRANCHES
from app.teams.gitlab_sync import normalize_group_path, sync_team
from app.webhook.jobs import REVIEW_RETRY, review_job_timeout
from app.workers.queues import review_queue

log = logging.getLogger(__name__)
router = APIRouter(tags=["admin"])
SessionDep = Annotated[Session, Depends(get_session)]

# docs/specs/21 B4: each Admin screen is one permission; by default only admins hold them.
ConnectionsAdmin = Annotated[Principal, require("admin.connections")]
ProjectsAdmin = Annotated[Principal, require("admin.projects")]
PeopleAdmin = Annotated[Principal, require("admin.people")]
LlmAdmin = Annotated[Principal, require("admin.llm")]
InsightsAdmin = Annotated[Principal, require("admin.insights")]
# docs/specs/21 §10: admin.projects, or a dự án's Lead / Manager (project.setup) on that dự án.
ProjectsSetup = Annotated[Principal, require_setup()]


def _setup_repos(session: Session, principal: Principal, project_ids: list[int]) -> None:
    """Every repo given lies in a dự án this person sets up (admin.projects: any repo)."""
    if principal.can("admin.projects"):
        return
    for bp_id in set(
        session.scalars(select(Project.business_project_id).where(Project.id.in_(project_ids)))
    ):
        guard_setup(principal, bp_id)


def _is_admin_email(email: str | None, settings: Settings) -> bool:
    return bool(email) and (email or "").lower() in {e.lower() for e in settings.admin_emails}


def _guard_admin_target(principal: Principal, user: User, settings: Settings) -> None:
    """docs/specs/21 §3: admin status comes from ADMIN_EMAILS, never from a permission set. One
    who holds admin.people without being admin must not edit, deactivate, re-email or delete an
    admin (nor their avatar): that would let a delegated right reach above itself."""
    if not principal.is_admin and _is_admin_email(user.primary_email, settings):
        raise HTTPException(403, "only an admin may change an admin")


def _guard_self(principal: Principal, user_id: int, what: str) -> None:
    """docs/specs/21 §3: a non-admin holding an admin.* permission must not change their own
    rights (manage_all, a team role, a dự án grant): the sets they hold would grow by their own
    hand. Admins hold everything already, so they are not limited here."""
    if not principal.is_admin and user_id == principal.user_id:
        raise HTTPException(403, f"you cannot change your own {what}")


def _privileged(session: Session, settings: Settings, user: User) -> bool:
    """An admin, a Quản lý tổng, or a holder of an admin.* permission by a set given to them:
    a delegated admin right (docs/specs/21 §3) must not act on such a person."""
    if _is_admin_email(user.primary_email, settings) or user.manage_all:
        return True
    from sqlalchemy import or_

    from app.models import PermissionSetItem, TeamMember, TeamPermissionSet, UserPermissionSet

    # Given to them, or to a team they are (or will be) in (docs/specs/21 §11).
    given = select(UserPermissionSet.set_id).where(UserPermissionSet.user_id == user.id)
    by_team = select(TeamPermissionSet.set_id).where(
        TeamPermissionSet.team_id.in_(
            select(TeamMember.team_id).where(TeamMember.user_id == user.id)
        )
    )
    return bool(
        session.scalar(
            select(PermissionSetItem.permission)
            .where(
                or_(PermissionSetItem.set_id.in_(given), PermissionSetItem.set_id.in_(by_team)),
                PermissionSetItem.permission.like("admin.%"),
            )
            .limit(1)
        )
    )


def _beyond_own(principal: Principal, items: dict[str, str]) -> list[str]:
    """The items of `items` a non-admin may not hand out (nor take away): what they do not
    hold, or hold narrower, and every admin.* right (docs/specs/21 §8.8)."""
    from app.permissions.catalog import RANK

    if principal.is_admin:
        return []
    return sorted(
        k
        for k, v in items.items()
        if k.startswith("admin.")
        or (held := principal.perms.get(k)) is None
        or RANK.get(v, 0) > RANK.get(held, 0)
    )


def _guard_team_sets(session: Session, principal: Principal, team_id: int) -> None:
    """docs/specs/21 §11: joining a team gives the sets given to it, leaving takes them. A
    non-admin moves nobody in or out of a team whose sets hold more than they do, or any
    admin.* right: that would hand those rights out (or take them away) by the back door."""
    if principal.is_admin:
        return
    from app.models import PermissionSetItem, TeamPermissionSet

    rows = session.execute(
        select(PermissionSetItem.permission, PermissionSetItem.scope).where(
            PermissionSetItem.set_id.in_(
                select(TeamPermissionSet.set_id).where(TeamPermissionSet.team_id == team_id)
            )
        )
    )
    if beyond := sorted({k for key, scope in rows for k in _beyond_own(principal, {key: scope})}):
        raise HTTPException(
            403,
            f"team có bộ quyền vượt quyền của bạn ({', '.join(beyond)}): chỉ admin đổi thành viên",
        )


def _guard_delegated(
    session: Session, principal: Principal, settings: Settings, user: User, what: str
) -> None:
    """docs/specs/21 §3: a non-admin holding an admin.* permission changes neither their own
    rights nor those of anyone holding power (an admin, a Quản lý tổng, another delegated
    admin): otherwise a delegated right could reach above itself."""
    if principal.is_admin:
        return
    _guard_self(principal, user.id, what)
    if _privileged(session, settings, user):
        raise HTTPException(403, f"chỉ admin đổi được {what} của người này")


def _guard_avatar(session: Session, principal: Principal, settings: Settings, user: User) -> None:
    """docs/specs/21 §17: a delegated admin.people changes their own avatar and a plain
    person's, never that of an admin, a Quản lý tổng or another holder of admin.*."""
    _guard_admin_target(principal, user, settings)
    if principal.is_admin or user.id == principal.user_id:
        return
    if _privileged(session, settings, user):
        raise HTTPException(403, "chỉ admin đổi được ảnh đại diện của người này")


def _keeps_an_admin(session: Session, settings: Settings, leaving: int) -> bool:
    """docs/specs/21 §3 rule 5: at least one active admin must remain once `leaving` is no
    longer one (deactivated, re-emailed or removed)."""
    admins = [e.lower() for e in settings.admin_emails]
    if not admins:
        return True  # no admin configured at all: nothing to keep
    others = session.scalar(
        select(func.count())
        .select_from(User)
        .where(
            func.lower(User.primary_email).in_(admins),
            User.active.is_not(False),
            User.id != leaving,
        )
    )
    return bool(others)


def _get[M](session: Session, model: type[M], ident: int, name: str) -> M:
    row = session.get(model, ident)
    if row is None:
        raise HTTPException(404, f"{name} not found")
    return row


def _require_reachable_base_url(settings: Settings) -> None:
    if urlsplit(settings.app_base_url).hostname in {"localhost", "127.0.0.1", "::1"}:
        raise HTTPException(409, "APP_BASE_URL points at localhost; GitLab could not reach it")


# -- connections ----------------------------------------------------------------------------------


@router.get("/connections", response_model=list[ConnectionOut])
def list_connections(principal: CurrentPrincipal, session: SessionDep) -> list[ConnectionOut]:
    # docs/specs/21 §10: a dự án's Lead / Manager picks the connection when adding a repo.
    if not (
        principal.can("admin.connections")
        or principal.can("admin.projects")
        or principal.can("project.setup")
    ):
        raise HTTPException(403, "thiếu quyền kết nối GitLab")
    repos = (
        select(Project.connection_id, func.count().label("n"))
        .group_by(Project.connection_id)
        .subquery()
    )
    rows = session.execute(
        select(Connection, func.coalesce(repos.c.n, 0))
        .outerjoin(repos, repos.c.connection_id == Connection.id)
        .order_by(Connection.id)
    ).all()
    return [
        ConnectionOut(id=c.id, name=c.name, kind=c.kind, base_url=c.base_url, repos=int(n))
        for c, n in rows
    ]


@router.post("/connections", response_model=ConnectionOut, status_code=201)
def create_connection(
    body: ConnectionIn,
    principal: ConnectionsAdmin,
    session: SessionDep,
    box: Annotated[SecretBox, Depends(get_secret_box)],
) -> Connection:
    base_url = str(body.base_url).rstrip("/")
    if body.kind == "github":
        base_url = github_web_url(base_url)  # api.github.com / …/api/v3 -> the web address
        if other := other_github_host(session, base_url):
            raise HTTPException(
                409,
                f"Đã có kết nối GitHub tới {other}: mỗi hệ thống chỉ nối một máy chủ GitHub "
                "(tài khoản GitHub được nhận theo id, chỉ duy nhất trên một máy chủ).",
            )
    connection = Connection(
        name=body.name,
        kind=body.kind,
        base_url=base_url,
        token_encrypted=box.encrypt(body.token),
        webhook_secret_encrypted=box.encrypt(body.webhook_secret or secrets.token_urlsafe(32)),
    )
    session.add(connection)
    session.flush()
    audit(session, principal.user_id, "connection.create", f"connection:{connection.id}")
    session.commit()
    return connection


@router.patch("/connections/{connection_id}", response_model=ConnectionOut)
def update_connection(
    connection_id: int,
    body: ConnectionPatch,
    principal: ConnectionsAdmin,
    session: SessionDep,
    box: Annotated[SecretBox, Depends(get_secret_box)],
) -> Connection:
    connection = _get(session, Connection, connection_id, "connection")
    changed = sorted(body.model_dump(exclude_none=True))  # field names only, never the token
    if not changed:
        raise HTTPException(422, "nothing to update: pass name and/or token")
    if body.name is not None:
        connection.name = body.name
    if body.token is not None:
        # Check the new token before replacing the old one: the operator revokes the old token next.
        try:
            with make_client(
                connection.kind, connection.base_url, body.token, max_retries=1
            ) as client:
                client.current_user()
        except GitLabError as exc:
            source = "GitHub" if connection.kind == "github" else "GitLab"
            raise HTTPException(422, f"{source} rejected the token ({exc})") from None
        connection.token_encrypted = box.encrypt(body.token)
    audit(
        session,
        principal.user_id,
        "connection.update",
        f"connection:{connection.id}",
        fields=changed,
    )
    session.commit()
    return connection


@router.delete("/connections/{connection_id}", status_code=204)
def delete_connection(connection_id: int, principal: ConnectionsAdmin, session: SessionDep) -> None:
    """Remove a GitLab connection nobody uses; its repos (and their history) must go first."""
    connection = _get(session, Connection, connection_id, "connection")
    repos = session.scalar(
        select(func.count()).select_from(Project).where(Project.connection_id == connection.id)
    )
    if repos:
        raise HTTPException(
            409, f"connection still has {repos} repo(s); remove them first (Dự án & Repo → Gỡ hẳn)"
        )
    session.delete(connection)
    audit(
        session,
        principal.user_id,
        "connection.delete",
        f"connection:{connection_id}",
        name=connection.name,
        base_url=connection.base_url,
    )
    try:
        session.commit()
    except IntegrityError:  # a repo was registered on it meanwhile
        session.rollback()
        raise HTTPException(409, "a repo was just added to this connection; try again") from None


# -- business projects ("dự án") ---------------------------------------------------------------


@router.get("/business-projects", response_model=list[BusinessProjectOut])
def list_business_projects(
    principal: ProjectsSetup, session: SessionDep
) -> list[BusinessProjectOut]:
    """Every dự án for admin.projects; the ones they set up for a Lead / Manager of a dự án."""
    mine = principal.setup_projects()
    repos = (
        select(Project.business_project_id, func.count().label("n"))
        .where(Project.tracked)
        .group_by(Project.business_project_id)
        .subquery()
    )
    grants = (
        select(ProjectGrant.business_project_id, func.count().label("n"))
        .group_by(ProjectGrant.business_project_id)
        .subquery()
    )
    rows = session.execute(
        select(BusinessProject, func.coalesce(repos.c.n, 0), func.coalesce(grants.c.n, 0))
        .outerjoin(repos, repos.c.business_project_id == BusinessProject.id)
        .outerjoin(grants, grants.c.business_project_id == BusinessProject.id)
        .where(BusinessProject.id.in_(mine) if mine is not None else sa_true())
        .order_by(BusinessProject.name)
    ).all()
    return [
        BusinessProjectOut(
            id=bp.id,
            name=bp.name,
            description=bp.description,
            repos=int(n),
            grants=int(g),
            claude_repo_connection_id=bp.claude_repo_connection_id,
            claude_repo_path=bp.claude_repo_path,
            claude_repo_ref=bp.claude_repo_ref,
            claude_repo_include=bp.claude_repo_include,
            review_rules=bp.review_rules,
            severity_rules=bp.severity_rules,
            review_facts=bp.review_facts,
            docs_project_id=bp.docs_project_id,
            due_days_critical=bp.due_days_critical,
            due_days_high=bp.due_days_high,
        )
        for bp, n, g in rows
    ]


@router.post("/business-projects", response_model=BusinessProjectOut, status_code=201)
def create_business_project(
    body: BusinessProjectIn, principal: ProjectsAdmin, session: SessionDep
) -> BusinessProject:
    bp = BusinessProject(name=body.name, description=body.description)
    session.add(bp)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "a dự án with this name exists") from None
    audit(session, principal.user_id, "business_project.create", f"business_project:{bp.id}")
    session.commit()
    return bp


@router.patch("/business-projects/{bp_id}", response_model=BusinessProjectOut)
def update_business_project(
    bp_id: int, body: BusinessProjectIn, principal: ProjectsSetup, session: SessionDep
) -> BusinessProject:
    """Name and description: admin.projects. The dự án's review rules: also its Lead /
    Manager (docs/specs/21 §10), who sends the name and description unchanged."""
    bp = _get(session, BusinessProject, bp_id, "dự án")
    guard_setup(principal, bp.id)
    if not principal.can("admin.projects") and (
        body.name != bp.name or (body.description or None) != (bp.description or None)
    ):
        raise HTTPException(403, "chỉ admin đổi tên, mô tả dự án")
    old_name = bp.name
    bp.name, bp.description = body.name, body.description
    rules_changed = "review_rules" in body.model_fields_set
    # The dự án's own deadlines for open findings: who sets it up (admin, its Lead / Manager).
    for field in ("due_days_critical", "due_days_high"):
        if field in body.model_fields_set:
            setattr(bp, field, getattr(body, field))
    severity_change: dict[str, Any] = {}
    if "severity_rules" in body.model_fields_set:
        new_rules = [r.model_dump() for r in body.severity_rules or []] or None
        if new_rules != bp.severity_rules:
            # Who changed what lowers the dự án's findings is on record, old and new.
            severity_change = {
                "severity_rules_before": bp.severity_rules,
                "severity_rules": new_rules,
            }
        bp.severity_rules = new_rules
    # docs/specs/37 §5, §6: what the analyses of this dự án's findings are told and may open.
    context_change: dict[str, Any] = {}
    if "review_facts" in body.model_fields_set:
        new_facts = [f.model_dump() for f in body.review_facts or []] or None
        if new_facts != bp.review_facts:
            context_change["review_facts"] = len(new_facts or [])
        bp.review_facts = new_facts
    if "docs_project_id" in body.model_fields_set and body.docs_project_id != bp.docs_project_id:
        if body.docs_project_id is not None:
            repo = session.get(Project, body.docs_project_id)
            if repo is None or repo.business_project_id != bp.id:
                raise HTTPException(422, "repo tài liệu phải là một repo của chính dự án này")
            if repo.allow_external_llm is False:
                raise HTTPException(422, "repo này không cho dùng LLM bên ngoài: AI không mở được")
        context_change["docs_project_id"] = body.docs_project_id
        bp.docs_project_id = body.docs_project_id
    if rules_changed:
        bp.review_rules = (body.review_rules or "").strip() or None
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "a dự án with this name exists") from None
    audit(
        session,
        principal.user_id,
        "business_project.update",
        f"business_project:{bp.id}",
        old_name=old_name,
        name=bp.name,
        **({"review_rules": len(bp.review_rules or "")} if rules_changed else {}),
        **severity_change,
        **context_change,
    )
    session.commit()
    return bp


@router.delete("/business-projects/{bp_id}", status_code=204)
def delete_business_project(bp_id: int, principal: ProjectsAdmin, session: SessionDep) -> None:
    """Only the grouping goes: its repos (and their history) stay, unassigned. Jira projects it
    was fed by lose that scope, and their issues routed to it are routed again (docs/specs/27
    §15): to the other scopes, else to every dự án left."""
    from app.jira.scopes import recompute
    from app.models import JiraProjectScope

    bp = _get(session, BusinessProject, bp_id, "dự án")
    session.execute(
        update(Project).where(Project.business_project_id == bp.id).values(business_project_id=None)
    )
    jira_ids = list(
        session.scalars(
            select(JiraProjectScope.jira_project_id).where(
                JiraProjectScope.business_project_id == bp.id
            )
        )
    )
    session.execute(delete(JiraProjectScope).where(JiraProjectScope.business_project_id == bp.id))
    for jira_id in jira_ids:
        recompute(session, jira_id)
    # docs/specs/22 §11: the dự án's own criteria sets outlive it, archived and shared (their
    # scores are review history, which is never deleted: AGENTS.md); the name says whose they
    # were. Its links go first: they hold the sets with ON DELETE RESTRICT.
    from app.models import CriteriaSet, ProjectCriteriaSet

    session.execute(
        delete(ProjectCriteriaSet).where(ProjectCriteriaSet.business_project_id == bp.id)
    )
    for own in session.scalars(select(CriteriaSet).where(CriteriaSet.business_project_id == bp.id)):
        own.name = f"{own.name[:60]} ({bp.name[:24]}, đã xoá #{own.id})"
        own.archived = True
        own.business_project_id = None
    session.flush()
    session.delete(bp)
    audit(session, principal.user_id, "business_project.delete", f"business_project:{bp_id}")
    session.commit()


@router.get("/business-projects/{bp_id}/grants", response_model=list[ProjectGrantOut])
def list_grants(bp_id: int, principal: ProjectsSetup, session: SessionDep) -> list[ProjectGrantOut]:
    """Who may see (view) or also act on (manage) this dự án, and its Lead / Manager
    (`admin_role`, docs/specs/21 §10); ADMIN_EMAILS admins need no grant (docs/specs/09
    "Phân quyền theo dự án")."""
    bp = _get(session, BusinessProject, bp_id, "dự án")
    guard_setup(principal, bp.id)
    rows = session.execute(
        select(ProjectGrant, User)
        .join(User, User.id == ProjectGrant.user_id)
        .where(ProjectGrant.business_project_id == bp.id)
        .order_by(User.full_name, User.id)
    ).tuples()
    return [
        ProjectGrantOut(
            user_id=user.id,
            full_name=user.full_name,
            email=user.primary_email,
            active=user.active is not False,
            role=grant.role,
            admin_role=grant.admin_role,
        )
        for grant, user in rows
    ]


@router.get("/business-projects/{bp_id}/grant-candidates", response_model=list[UserOut])
def grant_candidates(bp_id: int, principal: ProjectsSetup, session: SessionDep) -> list[User]:
    """The active people one who staffs this dự án may add to it (docs/specs/21 §10): its
    Manager has no admin.people, so no GET /users."""
    _get(session, BusinessProject, bp_id, "dự án")
    guard_setup(principal, bp_id)
    if not principal.can_staff_project(bp_id):
        raise HTTPException(403, "chỉ Manager của dự án (hoặc admin) đổi được quyền truy cập")
    return list(
        session.scalars(
            select(User).where(User.active.is_not(False)).order_by(User.full_name, User.id)
        )
    )


@router.put("/business-projects/{bp_id}/grants", response_model=list[ProjectGrantOut])
def set_grants(
    bp_id: int,
    body: ProjectGrantsIn,
    principal: ProjectsSetup,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[ProjectGrantOut]:
    """Replace the whole list: people left out lose access, the rest get the role given.

    admin.projects edits any row. A dự án's Manager (docs/specs/21 §10) edits only the rows
    that are, before and after, a "view" grant or a Lead of the dự án: who sees it and who
    sets it up with them; the other managers and Managers stay the admins' to name."""
    # The row lock serialises two admins saving the same dự án (no duplicate-key 500).
    bp = session.get(BusinessProject, bp_id, with_for_update=True)
    if bp is None:
        raise HTTPException(404, "dự án not found")
    guard_setup(principal, bp.id)
    projects_admin = principal.can("admin.projects")
    if not projects_admin and not principal.can_staff_project(bp.id):
        raise HTTPException(403, "chỉ Manager của dự án (hoặc admin) đổi được quyền truy cập")
    wanted: dict[int, tuple[str, str | None]] = {
        g.user_id: (g.role, g.admin_role) for g in body.grants
    }
    if len(wanted) != len(body.grants):
        raise HTTPException(422, "a person is listed twice")
    current = {
        g.user_id: g
        for g in session.scalars(
            select(ProjectGrant).where(ProjectGrant.business_project_id == bp.id)
        )
    }
    current_roles = {uid: (g.role, g.admin_role) for uid, g in current.items()}
    # A grant decides the Quản lý dự án set: a delegated admin.projects (or the dự án's
    # Manager) must not grow (or drop) its own holder's grant here (docs/specs/21 §3).
    if not principal.is_admin and wanted.get(principal.user_id) != current_roles.get(
        principal.user_id
    ):
        _guard_self(principal, principal.user_id, "dự án grant")
    if wanted:
        known = set(session.scalars(select(User.id).where(User.id.in_(wanted))))
        if missing := sorted(set(wanted) - known):
            raise HTTPException(422, f"unknown user ids: {missing[:20]}")
    if not principal.is_admin:
        touched = {
            uid
            for uid in set(wanted) | set(current_roles)
            if wanted.get(uid) != current_roles.get(uid)
        }
        if projects_admin:
            # "manage" gives the Quản lý dự án set: only one who manages this dự án hands it out.
            if any(
                wanted.get(uid, ("view", None))[0] == "manage" for uid in touched
            ) and not principal.can_manage_project(bp.id):
                raise HTTPException(403, "chỉ người quản lý dự án này cấp được quyền manage")
        else:
            staffed = {None, ("view", None), ("manage", "lead")}
            if any(
                wanted.get(uid) not in staffed or current_roles.get(uid) not in staffed
                for uid in touched
            ):
                raise HTTPException(
                    403, "Manager dự án chỉ cấp quyền xem và Lead dự án; quyền khác do admin cấp"
                )
        for uid in sorted(touched):
            person = session.get(User, uid)
            if person is not None:
                _guard_delegated(session, principal, settings, person, "quyền dự án")
    added = 0
    changed: dict[int, list[str]] = {}
    admin_changed: dict[int, list[str | None]] = {}
    for user_id, (role, admin_role) in wanted.items():
        grant = current.get(user_id)
        if grant is None:
            session.add(
                ProjectGrant(
                    business_project_id=bp.id,
                    user_id=user_id,
                    role=role,
                    admin_role=admin_role,
                    granted_by_user_id=principal.user_id,
                )
            )
            added += 1
        elif (grant.role, grant.admin_role) != (role, admin_role):
            if grant.role != role:
                changed[user_id] = [grant.role, role]
            if grant.admin_role != admin_role:
                admin_changed[user_id] = [grant.admin_role, admin_role]
            grant.role, grant.admin_role = role, admin_role
            grant.granted_by_user_id = principal.user_id
    removed = [user_id for user_id in current if user_id not in wanted]
    if removed:
        session.execute(
            delete(ProjectGrant).where(
                ProjectGrant.business_project_id == bp.id, ProjectGrant.user_id.in_(removed)
            )
        )
    audit(
        session,
        principal.user_id,
        "business_project.grants",
        f"business_project:{bp.id}",
        added=added,
        changed={str(u): roles for u, roles in sorted(changed.items())},
        removed=sorted(removed),
        manage=sorted(u for u, (r, _) in wanted.items() if r == "manage"),
        view=sorted(u for u, (r, _) in wanted.items() if r == "view"),
        # docs/specs/21 §10: the dự án's Lead / Manager, only when there are any.
        **(
            {
                "lead": sorted(u for u, (_, a) in wanted.items() if a == "lead"),
                "manager": sorted(u for u, (_, a) in wanted.items() if a == "manager"),
                "admin_changed": {str(u): r for u, r in sorted(admin_changed.items())},
            }
            if admin_changed or any(a for _, a in wanted.values())
            else {}
        ),
    )
    session.commit()
    return list_grants(bp.id, principal, session)


def _guard_repo_move(principal: Principal, target: int | None, sources: set[int | None]) -> None:
    """A repo's dự án decides who sees its work: a delegated admin.projects must not move
    repos into, or out of, a dự án they hold a grant on (docs/specs/21 §3). Without
    admin.projects, the dự án's Lead / Manager was checked with guard_setup instead (§10)."""
    if principal.is_admin or not principal.can("admin.projects"):
        return
    mine = set(principal.project_roles)
    if target in mine or any(bp in mine for bp in sources):
        raise HTTPException(403, "không chuyển repo vào hay ra dự án mình có quyền")


@router.put("/projects/business-project", status_code=204)
def assign_repos(body: RepoAssignment, principal: ProjectsSetup, session: SessionDep) -> None:
    """Put repos into a dự án (or take them out with business_project_id=null). A dự án's
    Lead / Manager (docs/specs/21 §10) moves only repos of the dự án they set up, between them
    or out of them."""
    if body.business_project_id is not None:
        _get(session, BusinessProject, body.business_project_id, "dự án")
    if not principal.can("admin.projects"):
        if body.business_project_id is not None:
            guard_setup(principal, body.business_project_id)
        _setup_repos(session, principal, body.project_ids)
    elif not principal.is_admin:
        sources = set(
            session.scalars(
                select(Project.business_project_id).where(Project.id.in_(body.project_ids))
            )
        )
        _guard_repo_move(principal, body.business_project_id, sources)
    session.execute(
        update(Project)
        .where(Project.id.in_(body.project_ids))
        .values(business_project_id=body.business_project_id)
    )
    audit(
        session,
        principal.user_id,
        "project.assign",
        f"projects:{len(body.project_ids)}",
        project_ids=body.project_ids,
        business_project_id=body.business_project_id,
    )
    session.commit()


# Above this many repos the GitLab check of a bulk branch change is skipped (one call per repo).
BRANCH_CHECK_MAX = 30
BRANCH_CHECK_BUDGET_S = 10.0


@router.put("/projects/review-branch", response_model=BranchBulkOut)
def set_review_branch(
    body: BranchBulkIn,
    principal: ProjectsSetup,
    session: SessionDep,
    box: Annotated[SecretBox, Depends(get_secret_box)],
) -> BranchBulkOut:
    """Set the review branch of many repos at once ("" = default, "*" = every branch). For a
    named branch and a small batch, GitLab is asked which repos do not have it; they are still
    updated (the branch may be created later) and listed so the admin can fix them."""
    projects = list(
        session.scalars(
            select(Project).where(Project.id.in_(body.project_ids)).order_by(Project.id)
        )
    )
    if len(projects) != len(set(body.project_ids)):
        raise HTTPException(404, "some repos were not found")
    _setup_repos(session, principal, body.project_ids)
    value = body.review_branch or None
    for project in projects:
        project.review_branch = value
    checked = bool(value) and value != ALL_BRANCHES and len(projects) <= BRANCH_CHECK_MAX
    # What the GitLab check needs, read now: it runs after the commit, with no DB connection
    # or row lock held while GitLab answers.
    targets: list[tuple[str, str, str, int, str]] = []
    if checked:
        connections = {
            c.id: c
            for c in session.scalars(
                select(Connection).where(Connection.id.in_({p.connection_id for p in projects}))
            )
        }
        targets = [
            (c.kind, c.base_url, c.token_encrypted, p.external_id, p.path_with_namespace)
            for p in projects
            if (c := connections.get(p.connection_id or 0)) is not None
        ]
    audit(
        session,
        principal.user_id,
        "project.review_branch",
        f"projects:{len(projects)}",
        project_ids=[p.id for p in projects],
        review_branch=value or "default",
    )
    session.commit()
    missing: list[str] = []
    if checked and value:
        try:
            missing = _without_branch(box, targets, value)
        except Exception:  # the change is saved; the check is only a hint
            log.warning("review branch check failed", exc_info=True)
            checked = False
    return BranchBulkOut(updated=len(projects), missing=missing, checked=checked)


def _without_branch(
    box: SecretBox, targets: list[tuple[str, str, str, int, str]], branch: str
) -> list[str]:
    """Paths of the repos where GitLab has no branch with exactly this name. A repo GitLab does
    not answer for is not reported; the whole check stops at BRANCH_CHECK_BUDGET_S."""
    missing: list[str] = []
    deadline = monotonic() + BRANCH_CHECK_BUDGET_S
    by_connection: dict[tuple[str, str, str], list[tuple[int, str]]] = {}
    for kind, base_url, token, external_id, path in targets:
        by_connection.setdefault((kind, base_url, token), []).append((external_id, path))
    for (kind, base_url, token), items in by_connection.items():
        for external_id, path in items:
            remaining = deadline - monotonic()
            if remaining <= 0:
                return missing
            # Short and without retries: this runs inside an admin's request.
            with make_client(
                kind, base_url, box.decrypt(token), timeout=min(5.0, remaining), max_retries=0
            ) as client:
                try:
                    if not client.branch_exists(external_id, branch):
                        missing.append(path)
                except GitLabError:
                    continue
    return missing


# -- projects -------------------------------------------------------------------------------------


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(principal: ProjectsSetup, session: SessionDep) -> list[Project]:
    """Every repo for admin.projects; for a dự án's Lead / Manager the repos of the dự án they
    set up (docs/specs/21 §10)."""
    mine = principal.setup_projects()
    query = select(Project).order_by(Project.id)
    if mine is not None:
        query = query.where(Project.business_project_id.in_(mine))
    return list(session.scalars(query))


@router.post("/projects", response_model=ProjectAddOut, status_code=201)
def create_project(
    body: ProjectIn,
    principal: ProjectsSetup,
    session: SessionDep,
    response: Response,
    box: Annotated[SecretBox, Depends(get_secret_box)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> ProjectAddOut:
    """Register one repo from a GitLab link, path or project ID, optionally into a dự án.

    A repo that is already registered is not an error: it is moved into the dự án (and tracked
    again if it was untracked), answered with 200 and `existed`. A new or re-tracked repo gets
    its first sync queued; the webhook stays a separate call (POST /projects/{id}/webhook).
    """
    if body.business_project_id is not None:
        _get(session, BusinessProject, body.business_project_id, "dự án")
    if not principal.can("admin.projects"):
        # docs/specs/21 §10: a Lead / Manager adds repos straight into a dự án they set up.
        if body.business_project_id is None:
            raise HTTPException(422, "chọn dự án để thêm repo vào")
        guard_setup(principal, body.business_project_id)
    chosen = (
        _get(session, Connection, body.connection_id, "connection")
        if body.connection_id is not None
        else None
    )
    ref: int | str
    try:
        if body.external_id is not None:
            if chosen is None:
                raise RepoRefError("chọn kết nối GitLab cho project ID")
            connection, ref = chosen, body.external_id
        else:
            connections = list(session.scalars(select(Connection).order_by(Connection.id)))
            connection, ref = resolve_repo_ref(parse_repo_ref(body.repo or ""), connections, chosen)
    except RepoRefError as exc:
        raise HTTPException(422, str(exc)) from None
    connection_id = connection.id
    try:
        with client_factory(box)(connection) as client:
            info = client.project(ref) if isinstance(ref, int) else client.project_by_path(ref)
    except GitLabError as exc:
        if exc.status_code in (403, 404):
            raise HTTPException(
                404, f"không thấy repo {ref} trên GitLab, hoặc token bot không xem được"
            ) from None
        raise

    project = session.scalars(
        select(Project).where(
            Project.connection_id == connection_id, Project.external_id == int(info["id"])
        )
    ).one_or_none()
    existed = project is not None
    if project is None:
        _guard_repo_move(principal, body.business_project_id, {None})
        project = Project(
            connection_id=connection_id,
            external_id=int(info["id"]),
            path_with_namespace=info["path_with_namespace"],
            default_branch=info.get("default_branch"),
            business_project_id=body.business_project_id,
        )
        session.add(project)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            raise HTTPException(409, "repo vừa được thêm ở nơi khác; thử lại") from None
        audit(
            session,
            principal.user_id,
            "project.create",
            f"project:{project.id}",
            business_project_id=body.business_project_id,
        )
        resync = True
    else:
        changes: dict[str, Any] = {}
        if (
            not principal.can("admin.projects")
            and project.business_project_id != body.business_project_id
            and not principal.can_setup_project(project.business_project_id)
        ):
            # Its dự án decides who sees its history: only an admin moves it out of another
            # dự án, or out of "no dự án" (the admins' repos), as PUT /projects/business-project.
            raise HTTPException(
                409, "repo đã được đăng ký ở dự án khác hoặc chưa gán dự án; nhờ admin chuyển sang"
            )
        if (
            body.business_project_id is not None
            and project.business_project_id != body.business_project_id
        ):
            _guard_repo_move(principal, body.business_project_id, {project.business_project_id})
            changes["business_project_id"] = [
                project.business_project_id,
                body.business_project_id,
            ]
            project.business_project_id = body.business_project_id
        # Renamed or moved on GitLab since it was registered.
        for field in ("path_with_namespace", "default_branch"):
            fresh = info.get(field) or getattr(project, field)
            if fresh != getattr(project, field):
                changes[field] = [getattr(project, field), fresh]
                setattr(project, field, fresh)
        resync = not project.tracked
        if resync:
            project.tracked, project.untracked_at = True, None
            changes["tracked"] = True
        if changes:
            audit(
                session,
                principal.user_id,
                "project.add_existing",
                f"project:{project.id}",
                **changes,
            )
        response.status_code = 200
    session.commit()
    if resync:
        try:
            queue.enqueue(
                "app.collector.sync.sync_project_job",
                project.id,
                job_id=f"sync-project-{project.id}",
                job_timeout=SYNC_JOB_TIMEOUT,
            )
        except Exception:
            # The periodic sync picks it up.
            log.exception("could not queue the first sync", extra={"project_id": project.id})
    return ProjectAddOut.model_validate(project).model_copy(update={"existed": existed})


@router.post("/projects/import-group", response_model=GroupImportOut, status_code=201)
def import_group(
    body: GroupImportIn,
    principal: ProjectsAdmin,
    session: SessionDep,
    box: Annotated[SecretBox, Depends(get_secret_box)],
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> GroupImportOut:
    """One-off: register every active project of a GitLab group (subgroups included).

    Projects are inserted here; each project's webhook and first sync run as worker jobs, so a
    large group cannot outlast the request. Projects created in the group later are not picked
    up; run the import again (already registered projects are skipped).
    """
    if body.register_webhooks:
        _require_reachable_base_url(settings)
    connection = _get(session, Connection, body.connection_id, "connection")
    if body.business_project_id is not None:
        _get(session, BusinessProject, body.business_project_id, "dự án")
    session.commit()  # no transaction stays open while GitLab is paginated
    try:
        with client_factory(box)(connection) as client:
            listed = {int(p["id"]): p for p in client.group_projects(body.group)}
    except GitLabError as exc:
        if exc.status_code in (403, 404):
            raise HTTPException(404, "group not found, or the bot token cannot see it") from None
        raise
    rows = [
        {
            "connection_id": connection.id,
            "external_id": external_id,
            "path_with_namespace": info["path_with_namespace"],
            "default_branch": info.get("default_branch"),
            "business_project_id": body.business_project_id,
        }
        for external_id, info in listed.items()
    ]
    # ON CONFLICT: a concurrent import or POST /projects may have registered some already.
    added = (
        session.execute(
            pg_insert(Project)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["connection_id", "external_id"])
            .returning(Project.id, Project.path_with_namespace)
        ).all()
        if rows
        else []
    )
    audit(
        session,
        principal.user_id,
        "project.import_group",
        f"connection:{connection.id}",
        group=body.group,
        added=[project_id for project_id, _ in added],
    )
    session.commit()

    not_queued: list[str] = []
    for project_id, path in added:
        try:
            if body.register_webhooks:
                queue.enqueue(
                    "app.collector.sync.register_webhook_job",
                    project_id,
                    settings.app_base_url,
                    job_id=f"webhook-project-{project_id}",
                    job_timeout=WEBHOOK_JOB_TIMEOUT,
                )
            queue.enqueue(
                "app.collector.sync.sync_project_job",
                project_id,
                job_id=f"sync-project-{project_id}",
                job_timeout=SYNC_JOB_TIMEOUT,
            )
        except Exception:
            # The project stays registered; the periodic sync picks it up, the Webhook button
            # registers its hook.
            log.exception(
                "could not queue jobs for imported project", extra={"project_id": project_id}
            )
            not_queued.append(path)
    return GroupImportOut(
        added=[path for _, path in added],
        skipped=len(listed) - len(added),
        not_queued=not_queued,
    )


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(
    project_id: int,
    body: ProjectPatch,
    principal: ProjectsSetup,
    session: SessionDep,
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> Project:
    project = _get(session, Project, project_id, "project")
    guard_setup(principal, project.business_project_id)
    changes = body.model_dump(exclude_unset=True)
    if "allow_external_llm" in changes and not principal.can("admin.projects"):
        # docs/specs/21 §3 rule 4: whether code may leave for an external LLM stays an admin's.
        raise HTTPException(403, "chỉ admin đổi được việc gửi code ra LLM bên ngoài")
    production_before = project.production_environment
    if not changes:
        raise HTTPException(422, "nothing to update")
    for key, value in changes.items():
        if key in ("review_rules", "review_rules_paths", "review_branch", "production_environment"):
            value = (value or "").strip() or None  # "" clears (review_branch: default branch)
        elif value is None:
            raise HTTPException(422, f"{key} cannot be null")
        setattr(project, key, value)
    audited = {
        k: (
            len(v)
            if isinstance(v, str) and k not in ("review_branch", "production_environment")
            else v
        )
        for k, v in changes.items()
    }  # sizes, not text (a branch name is not content)
    audit(session, principal.user_id, "project.update", f"project:{project.id}", **audited)
    session.commit()
    if project.production_environment != production_before and project.tracked:
        # docs/specs/20 D2: the MRs of past deployments are only asked for production ones, so a
        # new production environment needs the backfill window collected again.
        try:
            queue.enqueue(
                "app.collector.sync.sync_project_job",
                project.id,
                full=True,
                job_id=f"sync-project-{project.id}",
                job_timeout=SYNC_JOB_TIMEOUT,
            )
        except Exception:
            log.exception("could not queue the re-sync", extra={"project_id": project.id})
    return project


@router.post("/projects/{project_id}/untrack", response_model=ProjectOut)
def untrack_project(project_id: int, principal: ProjectsSetup, session: SessionDep) -> Project:
    """Stop syncing and reviewing a repo; its reviews, scores and history are kept."""
    project = _get(session, Project, project_id, "project")
    guard_setup(principal, project.business_project_id)
    if project.tracked:
        project.tracked, project.untracked_at = False, datetime.now(UTC)
        audit(session, principal.user_id, "project.untrack", f"project:{project.id}")
        session.commit()
    return project


@router.post("/projects/{project_id}/track", response_model=ProjectOut)
def track_project(
    project_id: int,
    principal: ProjectsSetup,
    session: SessionDep,
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> Project:
    """Resume a repo; a sync is queued to catch up on what happened meanwhile."""
    project = _get(session, Project, project_id, "project")
    guard_setup(principal, project.business_project_id)
    if not project.tracked:
        project.tracked, project.untracked_at = True, None
        audit(session, principal.user_id, "project.track", f"project:{project.id}")
        session.commit()
        try:
            queue.enqueue(
                "app.collector.sync.sync_project_job",
                project.id,
                job_id=f"sync-project-{project.id}",
                job_timeout=SYNC_JOB_TIMEOUT,
            )
        except Exception:
            # The periodic sync catches up.
            log.exception("could not queue the catch-up sync", extra={"project_id": project.id})
    return project


@router.post("/projects/remove", response_model=RepoRemovalOut)
def remove_repos(
    body: RepoRemoval,
    principal: ProjectsAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> RepoRemovalOut:
    """Delete repos with their commits, MRs, reviews, findings and disputes (cannot be undone).

    The explicit exception to "review history is never deleted" (see app/collector/removal.py);
    the typed confirmation guards against a slip. Webhooks and metrics are fixed up by jobs.
    """
    paths = list(
        session.scalars(
            select(Project.path_with_namespace)
            .where(Project.id.in_(body.project_ids))
            .order_by(Project.id)
        )
    )
    if len(paths) != len(set(body.project_ids)):
        raise HTTPException(404, "some repos were not found")
    expected = confirmation_phrase(paths)
    if body.confirm.strip().casefold() != expected.casefold():
        raise HTTPException(422, f'type "{expected}" to confirm')
    try:
        result = remove_projects(session, body.project_ids, ZoneInfo(settings.report_tz))
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "a repo is being synced right now; try again shortly") from None
    if not result.paths:  # a concurrent removal got there first
        session.rollback()
        raise HTTPException(404, "repos already removed")
    audit(
        session,
        principal.user_id,
        "project.remove",
        "project:" + ",".join(str(i) for i in result.project_ids),
        paths=result.paths,
        project_ids=result.project_ids,
        gitlab=[list(hook) for hook in result.hooks],
        rows=result.rows,
    )
    session.commit()

    # Each clean-up job is queued on its own: one failure must not skip the others.
    not_queued: list[str] = []
    jobs: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = [
        (
            "app.collector.removal.remove_webhook_job",
            (connection_id, external_id, settings.app_base_url),
            {"job_timeout": REMOVAL_JOB_TIMEOUT, "retry": Retry(max=3, interval=[30, 120, 600])},
        )
        for connection_id, external_id in result.hooks
    ]
    if result.first_day and result.last_day:
        jobs.append(
            (
                "app.scoring.aggregate.recompute_job",
                (result.first_day.isoformat(), result.last_day.isoformat()),
                {"job_timeout": REMOVAL_JOB_TIMEOUT * 6},
            )
        )
    for func_name, args, kwargs in jobs:
        try:
            queue.enqueue(func_name, *args, **kwargs)
        except Exception:
            log.exception("could not queue clean-up after removing repos", extra={"job": func_name})
            not_queued.append(func_name.rsplit(".", 1)[1])
    return RepoRemovalOut(
        removed=result.paths,
        reviews_deleted=result.reviews,
        cleanup_queued=not not_queued,
        not_queued=not_queued,
    )


def _tracked(session: Session, project_id: int) -> Project:
    project = _get(session, Project, project_id, "project")
    if not project.tracked:
        raise HTTPException(409, "repo is not tracked; resume tracking first")
    return project


@router.post("/projects/{project_id}/webhook")
def register_project_webhook(
    project_id: int,
    principal: ProjectsSetup,
    session: SessionDep,
    box: Annotated[SecretBox, Depends(get_secret_box)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """Add the CodePulse hook (APP_BASE_URL + webhook path) to the GitLab project."""
    guard_setup(principal, _get(session, Project, project_id, "project").business_project_id)
    project = _tracked(session, project_id)
    if project.connection_id is None:
        raise HTTPException(409, "project has no GitLab connection")
    connection = _get(session, Connection, project.connection_id, "connection")
    _require_reachable_base_url(settings)
    url, created = register_webhook(
        client_factory(box), box, connection, project, settings.app_base_url
    )
    audit(session, principal.user_id, "project.webhook", f"project:{project.id}", created=created)
    session.commit()
    return {"url": url, "created": created}


@router.post("/projects/{project_id}/sync", status_code=202)
def sync_project_now(
    project_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> dict[str, str]:
    # admin.projects syncs any repo (as an admin did); one who sets up the repo's dự án
    # (docs/specs/21 §10) syncs its repos: one they cannot see is "not found", one they see but
    # no longer tracked still says so (409). Being a team lead alone is no right here (§16).
    projects_admin = principal.can("admin.projects")
    project = _get(session, Project, project_id, "project")
    setup = principal.can_setup_project(project.business_project_id)
    if not (projects_admin or setup):
        if not principal.can_view_project(project.business_project_id):
            raise HTTPException(404, "project not found")
        raise HTTPException(403, "chỉ người quản trị dự án này (hoặc admin) đồng bộ được repo")
    if not projects_admin and not principal.can_view_project(project.business_project_id):
        raise HTTPException(404, "project not found")
    _tracked(session, project_id)
    queue.enqueue(
        "app.collector.sync.sync_project_job",
        project_id,
        job_id=f"sync-project-{project_id}",
        job_timeout=SYNC_JOB_TIMEOUT,
    )
    audit(session, principal.user_id, "project.sync", f"project:{project_id}")
    session.commit()
    return {"status": "queued"}


@router.post("/projects/{project_id}/backfill-reviews", status_code=202)
def backfill_reviews(
    project_id: int,
    principal: ProjectsAdmin,
    session: SessionDep,
    queue: Annotated[Enqueuer, Depends(get_queue)],
    date_from: Annotated[date, Query(alias="from")],
    date_to: Annotated[date, Query(alias="to")],
    settings: Annotated[Settings, Depends(get_settings)],
    include_open: bool = False,
) -> dict[str, int]:
    """Review MRs with no review yet (costs LLM budget): merged in the range, and with
    include_open also MRs still open that were created in the range."""
    project = _tracked(session, project_id)
    if date_to < date_from:
        raise HTTPException(422, "`to` must not be before `from`")
    # Days are the team's days (REPORT_TZ), like reports; the end is the next day, exclusive.
    tz = ZoneInfo(settings.report_tz)
    start = datetime.combine(date_from, time.min, tz)
    end = datetime.combine(date_to + timedelta(days=1), time.min, tz)
    in_range: ColumnElement[bool] = and_(
        MergeRequest.merged_at >= start, MergeRequest.merged_at < end
    )
    if include_open:
        in_range = or_(
            in_range,
            and_(
                MergeRequest.state == "opened",
                MergeRequest.created_at_src >= start,
                MergeRequest.created_at_src < end,
            ),
        )
    reviewed = select(Review.mr_id).where(Review.mr_id.is_not(None))
    mrs = session.scalars(
        select(MergeRequest).where(
            MergeRequest.project_id == project.id,
            in_range,
            MergeRequest.head_sha.is_not(None),
            MergeRequest.id.not_in(reviewed),
        )
    ).all()
    for mr in mrs:
        if mr.head_sha is None:
            continue
        review_queue(queue, bp_id=project.business_project_id).enqueue(
            "app.workers.review_jobs.review_mr_job",
            project.id,
            mr.iid,
            mr.head_sha,
            trigger="backfill",
            requested_by=principal.user_id,
            job_id=f"review-mr-{project.id}-{mr.iid}-{mr.head_sha[:12]}",
            job_timeout=review_job_timeout(settings),
            retry=REVIEW_RETRY,
        )
    audit(
        session,
        principal.user_id,
        "project.backfill_reviews",
        f"project:{project.id}",
        date_from=str(date_from),
        date_to=str(date_to),
        include_open=include_open,
        queued=len(mrs),
    )
    session.commit()
    return {"queued": len(mrs)}


# -- identity -------------------------------------------------------------------------------------


def _admin_user(user: User, settings: Settings) -> AdminUserOut:
    """A model, not a dict: a dict would lose the hidden fields avatar_url is built from."""
    admins = {e.lower() for e in settings.admin_emails}
    out = AdminUserOut.model_validate(user)
    out.is_admin = bool(user.primary_email and user.primary_email.lower() in admins)
    return out


@router.get("/users", response_model=list[AdminUserOut])
def list_users(
    principal: PeopleAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[AdminUserOut]:
    return [_admin_user(u, settings) for u in session.scalars(select(User).order_by(User.id))]


@router.get("/users/{user_id}", response_model=AdminUserOut)
def get_user(
    user_id: int,
    principal: PeopleAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> AdminUserOut:
    """One person's profile (Admin > Người & Team)."""
    return _admin_user(_get(session, User, user_id, "user"), settings)


@router.post("/users", response_model=AdminUserOut, status_code=201)
def create_user(
    body: UserIn,
    principal: PeopleAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> User:
    if not principal.is_admin and _is_admin_email(body.primary_email, settings):
        # An ADMIN_EMAILS address makes its holder admin: a set must not mint one (spec 21 §3).
        raise HTTPException(403, "only an admin may add a person with an ADMIN_EMAILS address")
    user = User(
        full_name=body.full_name, primary_email=body.primary_email.lower(), active=body.active
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "a user with this email exists") from None
    audit(session, principal.user_id, "user.create", f"user:{user.id}")
    session.commit()
    return user


@router.patch("/users/{user_id}", response_model=AdminUserOut)
def update_user(
    user_id: int,
    body: UserPatch,
    principal: PeopleAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> AdminUserOut:
    user = _get(session, User, user_id, "user")
    _guard_admin_target(principal, user, settings)
    if (
        not principal.is_admin
        and user.id != principal.user_id
        and _privileged(session, settings, user)
    ):
        raise HTTPException(403, "chỉ admin sửa được người này")
    changes = body.model_dump(exclude_none=True)
    # Quản lý tổng holds what no delegated right may hand out (docs/specs/21 §3).
    moves_manage_all = "manage_all" in changes and changes["manage_all"] != bool(user.manage_all)
    if moves_manage_all and not principal.is_admin:
        raise HTTPException(403, "chỉ admin cấp hoặc thu Quản lý tổng")
    # The tester flag (docs/specs/31 §21.0): a role, never one's own (it gives no set, 21 §16).
    if "is_tester" in changes and changes["is_tester"] != bool(user.is_tester):
        _guard_self(principal, user.id, "tester flag")
    # docs/specs/21 §18.5: marking a bot takes its "Thành viên" set away, so it is an admin's.
    becomes_bot = "is_bot" in changes and changes["is_bot"] != bool(user.is_bot)
    if becomes_bot and not principal.is_admin:
        raise HTTPException(403, "chỉ admin đánh dấu tài khoản bot")
    if becomes_bot and changes["is_bot"]:
        _guard_self(principal, user.id, "bot flag")
    if "full_name" in changes:
        changes["full_name"] = changes["full_name"].strip()
    if "primary_email" in changes:
        email = changes["primary_email"].strip().lower()
        changes["primary_email"] = email
        admins = {e.lower() for e in settings.admin_emails}
        if user.id == principal.user_id and email not in admins:
            # Admin rights come from ADMIN_EMAILS: this change would lock you out of Admin.
            raise HTTPException(409, "changing your own email would remove your admin rights")
        if email in admins and (user.primary_email or "").lower() not in admins:
            # An ADMIN_EMAILS address makes its holder admin: grant that in the config, not here.
            raise HTTPException(
                409, "this email is in ADMIN_EMAILS and would make the person admin"
            )
        if email == (user.primary_email or "").lower():
            changes.pop("primary_email")
    was_admin = _is_admin_email(user.primary_email, settings)
    stops_being_admin = changes.get("active") is False or (
        "primary_email" in changes and not _is_admin_email(changes["primary_email"], settings)
    )
    still_active = user.active is not False
    if (
        was_admin
        and still_active
        and stops_being_admin
        and not _keeps_an_admin(session, settings, user.id)
    ):
        raise HTTPException(409, "at least one active admin must remain")
    before = {key: getattr(user, key) for key in changes}
    for key, value in changes.items():
        setattr(user, key, value)
    if becomes_bot and changes["is_bot"]:
        _drop_member_set(session, principal.user_id, user.id)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "a user with this email exists") from None
    audit(
        session,
        principal.user_id,
        "user.update",
        f"user:{user.id}",
        **changes,
        **({"previous_email": before["primary_email"]} if "primary_email" in changes else {}),
    )
    session.commit()
    session.refresh(user)
    return _admin_user(user, settings)


def _drop_member_set(session: Session, actor_id: int, user_id: int) -> None:
    """A bot is not a person (docs/specs/21 §18.5): it loses the "Thành viên" set it was given
    when its account was made. Other sets an admin gave it stay."""
    from app.models import PermissionSet, UserPermissionSet

    member = session.execute(
        select(PermissionSet.id, PermissionSet.name).where(PermissionSet.auto_role == "member")
    ).first()
    if member is None:
        return
    gone = session.execute(
        delete(UserPermissionSet).where(
            UserPermissionSet.user_id == user_id, UserPermissionSet.set_id == member.id
        )
    )
    if gone.rowcount:  # type: ignore[attr-defined]
        audit(
            session,
            actor_id,
            "permission_set.assign",
            f"permission_set:{member.id}",
            name=member.name,
            added=[],
            removed=[user_id],
            reason="bot",
        )


@router.put("/users/{user_id}/avatar", response_model=AdminUserOut)
async def upload_avatar(
    user_id: int,
    request: Request,
    principal: PeopleAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> AdminUserOut:
    """Replace a person's avatar with the request body (the image's raw bytes: PNG, JPEG or
    WebP, at most AVATAR_MAX_KB). Each person keeps one file (app/avatars.py)."""
    limit = settings.avatar_max_kb * 1024
    # Hand the connection back to the pool while a slow client streams the body.
    await run_in_threadpool(session.commit)  # nothing written yet: only ends the read
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, f"the image is larger than {settings.avatar_max_kb} KB")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise HTTPException(413, f"the image is larger than {settings.avatar_max_kb} KB")
    return await run_in_threadpool(
        _store_avatar, session, principal, user_id, bytes(data), settings
    )


def _store_avatar(
    session: Session, principal: Principal, user_id: int, data: bytes, settings: Settings
) -> AdminUserOut:
    user = _get(session, User, user_id, "user")
    _guard_avatar(session, principal, settings, user)
    actor = principal.user_id
    try:
        name = avatars.save(settings.avatar_dir, user.id, data, settings.avatar_max_kb)
    except avatars.AvatarError as exc:
        raise HTTPException(422, str(exc)) from None
    user.avatar_file = name
    user.updated_at = datetime.now(UTC)  # new version for the browser cache
    audit(session, actor, "user.avatar", f"user:{user.id}", bytes=len(data), file=name)
    session.commit()
    # Only now the other formats go: the stored name already points at the new file.
    _remove_avatar_files(settings, user.id, keep=name)
    session.refresh(user)
    return _admin_user(user, settings)


def _remove_avatar_files(settings: Settings, user_id: int, keep: str | None = None) -> None:
    """Best effort once the database is committed: a file left behind is harmless (it is
    never served without its name in users.avatar_file), a 500 after the commit is not."""
    try:
        avatars.remove(settings.avatar_dir, user_id, keep=keep)
    except OSError:
        log.exception("could not remove avatar files", extra={"user_id": user_id})


@router.delete("/users/{user_id}/avatar", response_model=AdminUserOut)
def delete_avatar(
    user_id: int,
    principal: PeopleAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> AdminUserOut:
    user = _get(session, User, user_id, "user")
    _guard_avatar(session, principal, settings, user)
    if user.avatar_file is not None:
        user.avatar_file = None
        audit(session, principal.user_id, "user.avatar_remove", f"user:{user.id}")
        session.commit()
        session.refresh(user)
    _remove_avatar_files(settings, user.id)
    return _admin_user(user, settings)


@router.get("/users/{user_id}/avatar")
def get_avatar(
    user_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> FileResponse:
    """A person's avatar, for anyone signed in (it shows wherever their name does)."""
    user = session.get(User, user_id)
    path = (
        avatars.path_of(settings.avatar_dir, user.avatar_file)
        if user and user.avatar_file
        else None
    )
    if path is None:
        raise HTTPException(404, "no avatar")
    return FileResponse(
        path,
        media_type=avatars.MEDIA_TYPES[path.suffix.lstrip(".")],
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'",
            "Content-Disposition": f'inline; filename="avatar{path.suffix}"',
        },
    )


@router.delete("/users/{user_id}", status_code=204)
def delete_user(
    user_id: int,
    principal: PeopleAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> None:
    """Remove a person created by mistake (outside the spec, requested by the user).

    Review history stays (docs/specs/AGENTS.md): their reviews, disputes and Telegram requests
    lose the author instead, their Git/GitLab/Telegram accounts go back to "not linked" so the
    right person can claim them, and the team numbers of the periods they had reviews in are
    re-aggregated without them."""
    if user_id == principal.user_id:
        raise HTTPException(409, "you cannot remove yourself")
    user = _get(session, User, user_id, "user")
    _guard_admin_target(principal, user, settings)
    if not principal.is_admin and _privileged(session, settings, user):
        # docs/specs/21 §8.8: a delegated admin.people removes no one holding power.
        raise HTTPException(403, "chỉ admin xoá được người này")
    if (
        _is_admin_email(user.primary_email, settings)
        and user.active is not False
        and not _keeps_an_admin(session, settings, user.id)
    ):
        raise HTTPException(409, "at least one active admin must remain")
    # The periods their reviews count in (the change's time), and those they finished in.
    first, last = session.execute(
        select(
            func.least(func.min(Review.counted_at), func.min(Review.finished_at)),
            func.greatest(func.max(Review.counted_at), func.max(Review.finished_at)),
        ).where(Review.author_user_id == user_id)
    ).one()
    rows = {
        "reviews": session.execute(
            update(Review).where(Review.author_user_id == user_id).values(author_user_id=None)
        ).rowcount,  # type: ignore[attr-defined]
        "accounts": session.execute(
            update(Account).where(Account.user_id == user_id).values(user_id=None)
        ).rowcount,  # type: ignore[attr-defined]
        "team_members": session.execute(
            delete(TeamMember).where(TeamMember.user_id == user_id)
        ).rowcount,  # type: ignore[attr-defined]
        "metrics": session.execute(
            delete(MetricsUserPeriod).where(MetricsUserPeriod.user_id == user_id)
        ).rowcount,  # type: ignore[attr-defined]
    }
    session.execute(
        update(FindingDispute).where(FindingDispute.raised_by == user_id).values(raised_by=None)
    )
    session.execute(
        update(FindingDispute).where(FindingDispute.decided_by == user_id).values(decided_by=None)
    )
    session.execute(
        update(TelegramRequest).where(TelegramRequest.user_id == user_id).values(user_id=None)
    )
    session.execute(
        update(AuditLog).where(AuditLog.actor_user_id == user_id).values(actor_user_id=None)
    )
    audit(
        session,
        principal.user_id,
        "user.delete",
        f"user:{user_id}",
        email=user.primary_email,
        name=user.full_name,
        rows=rows,
    )
    session.delete(user)
    session.commit()
    _remove_avatar_files(settings, user_id)  # after the commit: the row is really gone
    if first is not None and last is not None:
        tz = ZoneInfo(settings.report_tz)
        try:
            queue.enqueue(
                "app.scoring.aggregate.recompute_job",
                first.astimezone(tz).date().isoformat(),
                last.astimezone(tz).date().isoformat(),
                job_timeout=REMOVAL_JOB_TIMEOUT * 6,
            )
        except Exception:
            log.exception("could not queue the re-aggregation after removing a user")


@router.get("/teams", response_model=list[TeamOut])
def list_teams(principal: PeopleAdmin, session: SessionDep) -> list[Team]:
    return list(session.scalars(select(Team).order_by(Team.name)))


@router.post("/teams", response_model=TeamOut, status_code=201)
def create_team(body: TeamIn, principal: PeopleAdmin, session: SessionDep) -> Team:
    if body.parent_id is not None:
        _get(session, Team, body.parent_id, "parent team")
        # A sub-team of a team one manages widens one's reach (docs/specs/21 §3).
        if not principal.is_admin and body.parent_id in (
            principal.lead_teams | principal.managed_teams | principal.own_teams
        ):
            raise HTTPException(403, "không tạo team con trong team của chính mình")
    team = Team(name=body.name, parent_id=body.parent_id)
    session.add(team)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "team name already used") from None
    audit(session, principal.user_id, "team.create", f"team:{team.id}")
    session.commit()
    return team


@router.patch("/teams/{team_id}", response_model=TeamOut)
def update_team(team_id: int, body: TeamPatch, principal: PeopleAdmin, session: SessionDep) -> Team:
    """docs/specs/31 §21.0 (R2): mark a team as QA (its current members hold the "tester"
    built-in set). A delegated admin.people may not do it to a team they are in: their own
    rights would grow by their own hand (docs/specs/21 §3)."""
    team = _get(session, Team, team_id, "team")
    if body.is_qa is not None and body.is_qa != bool(team.is_qa):
        if not principal.is_admin and team_id in (
            principal.lead_teams | principal.managed_teams | principal.own_teams
        ):
            raise HTTPException(403, "không đổi Team QA của team chính mình")
        team.is_qa = body.is_qa
        audit(session, principal.user_id, "team.update", f"team:{team_id}", is_qa=body.is_qa)
    session.commit()
    return team


@router.get("/teams/{team_id}/members", response_model=list[MemberOut])
def list_members(team_id: int, principal: PeopleAdmin, session: SessionDep) -> list[MemberOut]:
    """Every membership of the team, past ones included (left_at set), current ones first."""
    _get(session, Team, team_id, "team")
    rows = session.execute(
        select(TeamMember, User)
        .join(User, User.id == TeamMember.user_id)
        .where(TeamMember.team_id == team_id)
        .order_by(TeamMember.left_at.is_not(None), User.full_name, TeamMember.joined_at)
    ).all()
    return [
        MemberOut(
            user_id=user.id,
            full_name=user.full_name,
            primary_email=user.primary_email,
            role=member.role,
            joined_at=member.joined_at,
            left_at=member.left_at,
            source=member.source,
        )
        for member, user in rows
    ]


@router.put("/teams/{team_id}/members", status_code=204)
def set_member(
    team_id: int,
    body: MemberIn,
    principal: PeopleAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    _get(session, Team, team_id, "team")
    person = _get(session, User, body.user_id, "user")
    # A team role decides the Lead / Manager sets and who a lead sees: a delegated admin.people
    # changes neither their own teams nor anyone holding power (docs/specs/21 §3).
    _guard_self(principal, body.user_id, "team membership")
    if not principal.is_admin:
        if team_id in principal.lead_teams | principal.managed_teams | principal.own_teams:
            raise HTTPException(403, "không đổi thành viên team của chính mình")
        _guard_delegated(session, principal, settings, person, "team")
        _guard_team_sets(session, principal, team_id)
    member = session.get(TeamMember, (team_id, body.user_id, body.joined_at))
    if member is None:
        member = TeamMember(team_id=team_id, user_id=body.user_id, joined_at=body.joined_at)
        session.add(member)
    member.role, member.left_at = body.role, body.left_at
    audit(
        session,
        principal.user_id,
        "team.member.set",
        f"team:{team_id}",
        user_id=body.user_id,
        role=body.role,
        left_at=str(body.left_at) if body.left_at else None,
    )
    session.commit()


@router.put("/teams/{team_id}/gitlab", response_model=TeamOut)
def set_team_gitlab_group(
    team_id: int, body: TeamGitlabIn, principal: PeopleAdmin, session: SessionDep
) -> Team:
    """docs/specs/31 §20.7 (R2): link the team to a GitLab group, or unlink it (null). Admins
    only: whoever is in the group then joins the team, and with it the permission sets given
    to the team (docs/specs/21 §11), past the guards a delegated admin.people is held to.
    Unlinking keeps the members the sync added; they leave by hand."""
    if not principal.is_admin:
        raise HTTPException(403, "chỉ admin gắn team với nhóm GitLab")
    team = _get(session, Team, team_id, "team")
    path: str | None = None
    if body.group_path and body.group_path.strip():
        try:
            path = normalize_group_path(body.group_path)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    if path != team.gitlab_group_path:
        team.gitlab_group_path = path
        team.gitlab_sync_at = None
        team.gitlab_sync_error = None
        audit(session, principal.user_id, "team.gitlab_group", f"team:{team_id}", group=path)
    session.commit()
    return team


@router.post("/teams/{team_id}/gitlab/sync", response_model=TeamGitlabSyncOut)
def sync_team_gitlab(
    team_id: int,
    principal: PeopleAdmin,
    session: SessionDep,
    box: Annotated[SecretBox, Depends(get_secret_box)],
) -> TeamGitlabSyncOut:
    """ "Đồng bộ ngay": the hourly sync of one team, now (app/teams/gitlab_sync.py). Someone
    waits on it, so fewer retries and a shorter timeout than the job; a GitLab failure comes
    back in `error` (and on the team), members unchanged. Admins only, like linking the group
    (user 2026-12-18): a sync changes who is in the team, and with it who holds the team's
    permission sets (docs/specs/21 §11, §17)."""
    if not principal.is_admin:
        raise HTTPException(403, "chỉ admin đồng bộ team với nhóm GitLab")
    team = _get(session, Team, team_id, "team")
    if not team.gitlab_group_path:
        raise HTTPException(409, "team chưa gắn nhóm GitLab")

    def team_client(connection: Connection) -> GitLabClient:
        return make_client(
            connection.kind,
            connection.base_url,
            box.decrypt(connection.token_encrypted),
            timeout=15.0,
            max_retries=2,
            max_retry_after=10.0,
        )

    outcome = sync_team(session, team_id, team_client, actor_user_id=principal.user_id)
    if outcome is None:  # unlinked while GitLab was read
        raise HTTPException(409, "team chưa gắn nhóm GitLab")
    session.commit()
    names: dict[int, str | None] = {
        user_id: name
        for user_id, name in session.execute(
            select(User.id, User.full_name).where(User.id.in_(outcome.added + outcome.ended))
        )
    }
    team = _get(session, Team, team_id, "team")
    return TeamGitlabSyncOut(
        team=TeamOut.model_validate(team),
        added=[TeamSyncPerson(user_id=u, full_name=names.get(u)) for u in outcome.added],
        ended=[TeamSyncPerson(user_id=u, full_name=names.get(u)) for u in outcome.ended],
        unmapped=[
            TeamSyncUnmapped(gitlab_id=m.gitlab_id, username=m.username, name=m.name)
            for m in outcome.unmapped
        ],
        skipped=outcome.skipped,
        error=outcome.error,
    )


@router.get("/accounts", response_model=list[AccountOut])
def list_accounts(principal: PeopleAdmin, session: SessionDep) -> list[Account]:
    return list(session.scalars(select(Account).order_by(Account.kind, Account.external_key)))


@router.put("/accounts/{account_id}/user", response_model=AccountLinked)
@busy_as_409()
def link_account(
    account_id: int,
    body: AccountLink,
    principal: PeopleAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> AccountLinked:
    short_lock_wait(session)  # a running GitLab sync may hold the account's row (locks.py)
    account = _get(session, Account, account_id, "account")
    # An account acts as its person (sign-in, Telegram): a GitLab sign-in account would log its
    # new owner in as that person, so only admins move one; other accounts never onto or off
    # oneself or anyone holding power (docs/specs/21 §3). A Telegram account is the bot's
    # identity of its person the same way (the bot makes an unlinked one on a first message):
    # linking it to someone would let whoever owns that Telegram act as them (§17), so only
    # admins link one; a delegate may still unlink.
    if not principal.is_admin:
        if account.kind == "gitlab_user":
            raise HTTPException(403, "chỉ admin gắn lại tài khoản đăng nhập GitLab")
        if account.kind == "telegram" and body.user_id is not None:
            raise HTTPException(403, "chỉ admin gắn tài khoản Telegram cho một người")
        for owner_id in (account.user_id, body.user_id):
            if owner_id is not None:
                owner = _get(session, User, owner_id, "user")
                _guard_admin_target(principal, owner, settings)
                _guard_delegated(session, principal, settings, owner, "tài khoản")
    account.user_id = body.user_id
    session.flush()
    # Unlinking never touches reviews: they keep the person they were counted for.
    attribution = (
        attribute_reviews(
            session, ZoneInfo(settings.report_tz), [account.id], unassigned_only=False
        )
        if body.backfill and body.user_id is not None
        else Attribution()
    )
    action = "account.link" if body.user_id else "account.unlink"
    audit(
        session,
        principal.user_id,
        action,
        f"account:{account.id}",
        user_id=body.user_id,
        backfill=body.backfill,
        reviews_attributed=attribution.reviews,
    )
    session.commit()
    queued = rebuild_after_commit(queue, attribution)
    return AccountLinked.model_validate(
        {
            **AccountOut.model_validate(account).model_dump(),
            "reviews_attributed": attribution.reviews,
            "periods_queued": queued,
        }
    )


@router.get("/identity/unmapped", response_model=list[AccountOut])
def list_unmapped(principal: PeopleAdmin, session: SessionDep) -> list[Account]:
    return unmapped_accounts(session)


@router.get("/admin/llm-costs")
def llm_costs(
    principal: LlmAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    months: Annotated[int, Query(ge=1, le=24)] = 6,
) -> dict[str, Any]:
    """LLM spend per month vs MONTHLY_LLM_BUDGET_USD (Admin screen, docs/specs/10).

    Every source the budget counts (app/workers/knowledge_jobs.month_spend_breakdown), counted the
    same way: `cost_usd`/`reviews` the reviews; `knowledge_*` the knowledge builds (each row's
    `meta.cost_usd`, whatever its status); `commands_*` the .claude command runs; `closures_*`
    the checks of close requests (app/workers/closure_jobs); `assistant_*`
    Stetho's turns (app/assistant) from their `assistant.chat` audit rows, `assistant_estimated`
    of them stopped before the CLI priced them and carrying an estimate. `total_usd` is their sum,
    what the budget compares."""
    month = func.date_trunc("month", Review.started_at)
    reviews = session.execute(
        select(month, func.coalesce(func.sum(Review.cost_usd), 0), func.count())
        .where(Review.cost_usd.is_not(None))
        .group_by(month)
        .order_by(month.desc())
        .limit(months)
    ).all()
    turn_month = func.date_trunc("month", AuditLog.at)
    turns = session.execute(
        select(
            turn_month,
            func.coalesce(func.sum(AuditLog.details["cost_usd"].as_float()), 0),
            func.count(),
            func.count().filter(AuditLog.details["cost_estimated"].as_boolean().is_(True)),
        )
        .where(AuditLog.action == "assistant.chat")
        .group_by(turn_month)
        .order_by(turn_month.desc())
        .limit(months)
    ).all()
    run_month = func.date_trunc("month", CommandRun.created_at)
    runs = session.execute(
        select(run_month, func.coalesce(func.sum(CommandRun.cost_usd), 0), func.count())
        .where(CommandRun.cost_usd.is_not(None))
        .group_by(run_month)
        .order_by(run_month.desc())
        .limit(months)
    ).all()
    # One audit row per paid check of a close request (app/workers/closure_jobs), as the
    # budget counts them: in the month the call was made.
    check_month = func.date_trunc("month", AuditLog.at)
    checks = session.execute(
        select(
            check_month,
            func.coalesce(func.sum(AuditLog.details["cost_usd"].as_float()), 0),
            func.count(),
        )
        .where(AuditLog.action == "finding.close_request.cost")
        .group_by(check_month)
        .order_by(check_month.desc())
        .limit(months)
    ).all()
    # Knowledge costs sit in JSON a failed build may have left odd: read in Python, as the
    # budget does, over the months shown.
    now = datetime.now(UTC)
    first = now.year * 12 + now.month - 1 - (months - 1)  # 0-based month index of the oldest
    since = datetime(first // 12, first % 12 + 1, 1, tzinfo=UTC)
    builds: dict[str, list[float]] = {}
    for created_at, data in session.execute(
        select(ReviewKnowledge.created_at, ReviewKnowledge.data).where(
            ReviewKnowledge.created_at >= since
        )
    ).tuples():
        try:
            cost = float((data or {}).get("meta", {}).get("cost_usd") or 0)
        except (TypeError, ValueError, AttributeError):
            continue
        if cost:
            builds.setdefault(created_at.astimezone(UTC).strftime("%Y-%m"), []).append(cost)
    by_month: dict[str, dict[str, Any]] = {}

    def row(m: datetime | str) -> dict[str, Any]:
        key = m if isinstance(m, str) else m.date().isoformat()[:7]
        return by_month.setdefault(
            key,
            {
                "month": key,
                "cost_usd": 0.0,
                "reviews": 0,
                "knowledge_usd": 0.0,
                "knowledge_builds": 0,
                "commands_usd": 0.0,
                "commands_runs": 0,
                "closures_usd": 0.0,
                "closure_checks": 0,
                "assistant_usd": 0.0,
                "assistant_turns": 0,
                "assistant_estimated": 0,
            },
        )

    for m, cost, count in reviews:
        row(m).update(cost_usd=float(cost), reviews=count)
    for key, costs in builds.items():
        row(key).update(knowledge_usd=round(sum(costs), 4), knowledge_builds=len(costs))
    for m, cost, count in runs:
        row(m).update(commands_usd=round(float(cost), 4), commands_runs=count)
    for m, cost, count in checks:
        row(m).update(closures_usd=round(float(cost), 4), closure_checks=count)
    for m, cost, count, estimated in turns:
        row(m).update(
            assistant_usd=round(float(cost), 4),
            assistant_turns=count,
            assistant_estimated=estimated,
        )
    for r in by_month.values():
        r["total_usd"] = round(
            r["cost_usd"]
            + r["knowledge_usd"]
            + r["commands_usd"]
            + r["assistant_usd"]
            + r["closures_usd"],
            4,
        )
    return {
        "budget_usd": monthly_budget_usd(session, settings),
        "months": sorted(by_month.values(), key=lambda r: r["month"], reverse=True)[:months],
    }


class InsightsBackfillIn(BaseModel):
    project_id: int | None = None  # None = every tracked repo


@router.post("/admin/insights/backfill", status_code=202)
def insights_backfill(
    body: InsightsBackfillIn,
    principal: InsightsAdmin,
    session: SessionDep,
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> dict[str, int]:
    """docs/specs/20 (9.12): fill the Insights data of repos synced before Phase 9 — convert
    their stored GitLab rows again, then a full sync (deployments, incidents)."""
    from app.insights.backfill import enqueue_backfill

    if body.project_id is not None:
        project = _get(session, Project, body.project_id, "project")
        if not project.tracked:
            raise HTTPException(409, "the repo is not tracked")
    result = enqueue_backfill(
        session,
        queue,
        None if body.project_id is None else [body.project_id],
        requested_by=principal.user_id,
    )
    audit(
        session,
        principal.user_id,
        "insights.backfill",
        f"project:{body.project_id}" if body.project_id else "projects",
        **result,
    )
    session.commit()
    return result


@router.post("/admin/insights/components/{project_id}", status_code=202)
def insights_components_rebuild(
    project_id: int,
    principal: InsightsAdmin,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Any, Depends(get_queue)],
) -> dict[str, Any]:
    """Queue the AI grouping of a repo's components (docs/specs/20 §4.9b): paths only, no
    source; gated like every LLM call (allow_external_llm, the month's budget)."""
    from app.admin_settings import monthly_budget_usd
    from app.models import RepoComponentMap
    from app.workers.component_jobs import running
    from app.workers.knowledge_jobs import month_spend_usd

    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    if project.allow_external_llm is False:
        raise HTTPException(409, "this repo does not allow an external LLM")
    budget = monthly_budget_usd(session, settings)
    if budget > 0 and month_spend_usd(session) >= budget:
        raise HTTPException(409, "the month's LLM budget is used up")
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    # The row exists before it is locked: two first presses cannot both insert it.
    session.execute(
        pg_insert(RepoComponentMap)
        .values(project_id=project_id, status="new")
        .on_conflict_do_nothing(index_elements=["project_id"])
    )
    row = session.scalars(
        select(RepoComponentMap).where(RepoComponentMap.project_id == project_id).with_for_update()
    ).one()
    if running(row):
        raise HTTPException(409, "a grouping is already running")
    now = datetime.now(UTC)
    row.status, row.error, row.requested_by, row.requested_at = (
        "queued",
        None,
        principal.user_id,
        now,
    )
    audit(session, principal.user_id, "insights.components", f"project:{project_id}")
    session.commit()
    try:
        queue.enqueue(
            "app.workers.component_jobs.component_map_job",
            project_id,
            now.isoformat(),
            job_id=f"component-map-{project_id}-{int(now.timestamp() * 1000)}",
            job_timeout=900,
        )
    except Exception:
        row.status, row.error = "failed", "Không xếp hàng được; thử lại."
        session.commit()
        raise HTTPException(503, "could not queue the grouping") from None
    return {"status": "queued", "requested_at": now.isoformat()}


@router.delete("/admin/insights/components/{project_id}", status_code=204)
def insights_components_reset(
    project_id: int, principal: InsightsAdmin, session: SessionDep
) -> None:
    """Back to the automatic map (drops the AI grouping)."""
    from app.models import RepoComponentMap

    row = session.get(RepoComponentMap, project_id)
    if row is not None:
        session.delete(row)
        audit(session, principal.user_id, "insights.components.reset", f"project:{project_id}")
        session.commit()


@router.get("/admin/insights/backfill")
def insights_backfill_progress(
    principal: InsightsAdmin, session: SessionDep, project_id: int | None = None
) -> dict[str, Any]:
    """Where each repo's Insights backfill is (queued, reconverting, syncing, done, failed)."""
    from app.insights.backfill import progress

    return progress(session, None if project_id is None else [project_id])
