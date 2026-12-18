"""GitLab members of a repo or dự án -> CodePulse people, and commit authors -> people (outside
docs/specs/05, requested by the user 2026-10-26; see app/identity/members.py). Admin only;
every change is audited, one entry per linked account with its previous owner.

Errors are in Vietnamese: the Admin screen shows them as they are to a non-technical admin."""

from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_queue, get_secret_box, get_session
from app.api.locks import busy_as_409, short_lock_wait
from app.api.schemas import (
    AccountLinked,
    AccountOut,
    AuthorLinkIn,
    GitLabMemberOut,
    GitLabMembersImport,
    GitLabMembersImported,
    GitLabMembersOut,
)
from app.api.security import Principal, require
from app.collector.gitlab.client import GitLabError
from app.collector.sync import Enqueuer, client_factory
from app.config import Settings, get_settings
from app.crypto import SecretBox
from app.identity.attribution import Attribution, attribute_reviews, rebuild_after_commit
from app.identity.members import (
    Choice,
    GitLabUser,
    ImportRefused,
    Member,
    failure_reason,
    fetch_members,
    import_members,
    link_email,
    lookup_user,
    resolve,
    suggest,
)
from app.models import Account, BusinessProject, Connection, Project, User

router = APIRouter(tags=["identity"])
SessionDep = Annotated[Session, Depends(get_session)]


def _importer(principal: Annotated[Principal, require("gitlab_members.import")]) -> Principal:
    """`gitlab_members.import` (docs/specs/21 §4). No built-in set holds it, so as before
    spec 21 only admins, unless a set gives it."""
    return principal


ImporterPrincipal = Annotated[Principal, Depends(_importer)]

REFUSED = {
    "unknown_gitlab_user": (404, "Không tìm thấy tài khoản GitLab {0} nữa; lấy lại danh sách."),
    "inactive": (409, "{0}: tài khoản GitLab không còn hoạt động."),
    "email_taken": (409, "Email {0} đã là của một người khác; chọn 'Gắn với' người đó."),
    "account_linked": (
        409,
        "{0} đã được gắn với một người khác; lấy lại danh sách để xem người đó.",
    ),
    "person_has_account": (409, "Người được chọn đã có một tài khoản GitLab khác."),
    "user_not_found": (404, "Không tìm thấy người được chọn; tải lại trang."),
}


# Why GitLab did not answer, said to a non-technical admin.
FAILURE = {
    "unauthorized": "token của bot sai hoặc đã hết hạn (cập nhật ở tab Kết nối GitLab)",
    "forbidden": "token của bot không đủ quyền (cần scope read_api và quyền vào repo)",
    "not_found": "bot không thấy repo (chưa được thêm vào repo, hoặc repo đã đổi chỗ)",
    "unreachable": "không kết nối được GitLab (mạng hoặc quá thời gian chờ)",
    "error": "GitLab báo lỗi; thử lại sau",
}


def _refused(exc: ImportRefused) -> HTTPException:
    status, text = REFUSED.get(exc.code, (409, "{0}"))
    return HTTPException(status, text.format(str(exc)))


def _gitlab_only(connection: Connection) -> None:
    """Member import makes `gitlab_user` accounts, the sign-in identity (docs/specs/34 §1): a
    GitHub user id there would let the GitLab user with that same number sign in as them."""
    if connection.kind == "github":
        raise HTTPException(400, "Nhập thành viên chưa hỗ trợ kết nối GitHub (chỉ GitLab).")


def _members(
    session: Session, box: SecretBox, settings: Settings, projects: list[Project]
) -> dict[str, Any]:
    connections = {
        c.id: c
        for c in session.scalars(
            select(Connection).where(Connection.id.in_({p.connection_id for p in projects}))
        )
        if c.kind != "github"
    }
    projects = [p for p in projects if p.connection_id in connections]
    linked = {
        int(key)
        for key in session.scalars(
            select(Account.external_key).where(
                Account.kind == "gitlab_user", Account.user_id.is_not(None)
            )
        )
        if key.isdigit()
    }
    session.commit()  # no transaction stays open while GitLab is paginated
    listing = fetch_members(projects, connections, client_factory(box), linked)
    failed = [
        {"repo": f.repo, "reason": f.reason, "message": FAILURE.get(f.reason, f.reason)}
        for f in listing.failed
    ]
    if failed and not listing.members:
        # Nothing could be read: say why rather than an empty list.
        first = failed[0]
        more = f" (và {len(failed) - 1} repo khác)" if len(failed) > 1 else ""
        raise HTTPException(
            502, f"Không lấy được thành viên từ GitLab: {first['repo']}{more}: {first['message']}."
        )
    rows = suggest(session, listing.members, settings.allowed_email_domains)
    return {
        "repos": len(projects),
        "truncated": listing.truncated,
        "failed": failed,
        "emails_skipped": listing.emails_skipped,
        "members": [_member_out(s.member, s.action, s.user_id, s.reason) for s in rows],
    }


def _member_out(
    member: Member, action: str, user_id: int | None, reason: str | None
) -> GitLabMemberOut:
    return GitLabMemberOut.model_validate(
        {
            "gitlab_id": member.gitlab_id,
            "username": member.username,
            "name": member.name,
            "state": member.state,
            "access": member.access,
            "email": member.email,
            "web_url": member.web_url,
            "repos": member.repos,
            "connection_id": member.connection_id,
            "action": action,
            "user_id": user_id,
            "reason": reason,
        }
    )


@router.get("/gitlab-members/lookup", response_model=GitLabMembersOut)
def lookup_member(
    principal: ImporterPrincipal,
    session: SessionDep,
    box: Annotated[SecretBox, Depends(get_secret_box)],
    settings: Annotated[Settings, Depends(get_settings)],
    q: Annotated[str, Query(min_length=1, max_length=255)],
    connection_id: int | None = None,
) -> dict[str, Any]:
    """One GitLab user by username, numeric id or profile URL, with what to do with them:
    to add a member who is in no tracked repo (or whose repo GitLab would not list)."""
    if connection_id is None:
        connection = session.scalars(
            select(Connection)
            .where(func.coalesce(Connection.kind, "gitlab") != "github")
            .order_by(Connection.id)
        ).first()
    else:
        connection = session.get(Connection, connection_id)
    if connection is None:
        raise HTTPException(404, "Chưa có kết nối GitLab; thêm ở tab Kết nối GitLab.")
    _gitlab_only(connection)
    session.commit()  # no transaction stays open while GitLab answers
    try:
        with client_factory(box)(connection) as client, client.retries(1):
            member = lookup_user(client, connection.id, q)
    except GitLabError as exc:
        raise HTTPException(502, f"GitLab: {FAILURE[failure_reason(exc)]}.") from None
    if member is None:
        raise HTTPException(
            404, f'Không thấy tài khoản GitLab "{q.strip()}" trên {connection.name}.'
        )
    row = suggest(session, [member], settings.allowed_email_domains)[0]
    return {
        "repos": 0,
        "truncated": False,
        "members": [_member_out(row.member, row.action, row.user_id, row.reason)],
    }


@router.get("/projects/{project_id}/gitlab-members", response_model=GitLabMembersOut)
def repo_members(
    project_id: int,
    principal: ImporterPrincipal,
    session: SessionDep,
    box: Annotated[SecretBox, Depends(get_secret_box)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """Who has access to the repo, with what CodePulse should do with each of them."""
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "project not found")
    connection = session.get(Connection, project.connection_id)
    if connection is not None:
        _gitlab_only(connection)
    return _members(session, box, settings, [project])


@router.get("/business-projects/{bp_id}/gitlab-members", response_model=GitLabMembersOut)
def project_members(
    bp_id: int,
    principal: ImporterPrincipal,
    session: SessionDep,
    box: Annotated[SecretBox, Depends(get_secret_box)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """The members of every tracked repo of the dự án, once per GitLab user."""
    if session.get(BusinessProject, bp_id) is None:
        raise HTTPException(404, "dự án not found")
    projects = list(
        session.scalars(
            select(Project)
            .where(Project.business_project_id == bp_id, Project.tracked)
            .order_by(Project.path_with_namespace)
        )
    )
    return _members(session, box, settings, projects)


@router.post("/gitlab-members/import", response_model=GitLabMembersImported)
def import_gitlab_members(
    body: GitLabMembersImport,
    principal: ImporterPrincipal,
    session: SessionDep,
    box: Annotated[SecretBox, Depends(get_secret_box)],
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> GitLabMembersImported:
    """Create or pick the person of each confirmed member and link their GitLab account.

    Each member is read back from GitLab first (username, state): the request only says who
    goes to whom, never what the account is called."""
    choices = [Choice(**c.model_dump()) for c in body.members]
    wanted: dict[int, list[int]] = {}
    for c in choices:
        if c.action != "skip":
            wanted.setdefault(c.connection_id, []).append(c.gitlab_id)
    connections = {
        c.id: c for c in session.scalars(select(Connection).where(Connection.id.in_(wanted)))
    }
    if set(wanted) - set(connections):
        raise HTTPException(404, "Không tìm thấy kết nối GitLab; lấy lại danh sách.")
    for connection in connections.values():
        _gitlab_only(connection)
    # Where GitLab listed each member (tracked repos of that connection, from our own table):
    # asked when GET /users/:id is closed on the instance.
    paths = {p for c in choices for p in c.repos}
    repo_ids = {
        (p.connection_id, p.path_with_namespace): p.external_id
        for p in (
            session.scalars(select(Project).where(Project.path_with_namespace.in_(paths)))
            if paths
            else []
        )
    }
    member_of = {
        c.gitlab_id: [
            repo_ids[(c.connection_id, p)] for p in c.repos if (c.connection_id, p) in repo_ids
        ]
        for c in choices
    }
    session.commit()  # no transaction stays open while GitLab answers
    gitlab: dict[int, GitLabUser] = {}
    make = client_factory(box)
    try:
        for connection_id, ids in wanted.items():
            with make(connections[connection_id]) as client:
                gitlab |= resolve(client, ids, member_of)
        result = import_members(session, choices, gitlab, settings.allowed_email_domains)
    except GitLabError as exc:
        session.rollback()
        reason = failure_reason(exc)
        raise HTTPException(
            502, f"Không đọc lại được thành viên từ GitLab: {FAILURE[reason]}. Chưa lưu gì."
        ) from None
    except ImportRefused as exc:
        session.rollback()
        raise _refused(exc) from None
    except IntegrityError:
        session.rollback()  # the same email created concurrently
        raise HTTPException(409, "Email vừa được dùng cho người khác; thử lại.") from None
    attribution = Attribution()
    if body.backfill:
        tz = ZoneInfo(settings.report_tz)
        # A member moved from another person takes their reviews along; the other accounts
        # that got a person (imported, or a commit email the import's autolink tied) take
        # their reviews without a person.
        moved = set(result.moved_account_ids)
        attribution.merge(attribute_reviews(session, tz, moved, unassigned_only=False))
        attribution.merge(
            attribute_reviews(session, tz, [i for i in result.account_ids if i not in moved])
        )
    for item in result.items:
        audit(session, principal.user_id, "identity.import_member", "gitlab", **item)
    audit(
        session,
        principal.user_id,
        "identity.import_members",
        "gitlab",
        created=result.created,
        linked=result.linked,
        skipped=result.skipped,
        autolinked=result.autolinked,
        reviews_attributed=attribution.reviews,
    )
    session.commit()
    queued = rebuild_after_commit(queue, attribution)
    return GitLabMembersImported(
        created=len(result.created),
        linked=result.linked,
        skipped=result.skipped,
        emails_linked=result.emails_linked,
        reviews_attributed=attribution.reviews,
        periods_queued=queued,
    )


@router.post("/identity/authors", response_model=AccountLinked)
@busy_as_409()
def link_author(
    body: AuthorLinkIn,
    principal: ImporterPrincipal,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
) -> AccountLinked:
    """A commit author (from the commit list) to an existing person or a new one."""
    email = body.email.strip().lower()
    short_lock_wait(session)  # a running GitLab sync may hold the account's row (locks.py)
    try:
        if body.create:
            taken = select(User.id).where(func.lower(User.primary_email) == email)
            if session.scalars(taken).first() is not None:
                raise ImportRefused("email_taken", email)
            user = User(
                full_name=(body.name or email.partition("@")[0]).strip(), primary_email=email
            )
            session.add(user)
            session.flush()
            user_id = user.id
        elif body.user_id is not None:
            if session.get(User, body.user_id) is None:
                raise ImportRefused("user_not_found", str(body.user_id))
            user_id = body.user_id
        else:
            raise HTTPException(422, "Chọn một người (user_id) hoặc tạo mới (create: true).")
        account, previous = link_email(session, email, body.name, user_id)
    except ImportRefused as exc:
        session.rollback()
        raise _refused(exc) from None
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Email vừa được dùng cho người khác; thử lại.") from None
    attribution = (
        attribute_reviews(
            session, ZoneInfo(settings.report_tz), [account.id], unassigned_only=False
        )
        if body.backfill
        else Attribution()
    )
    audit(
        session,
        principal.user_id,
        "account.link",
        f"account:{account.id}",
        email=email,
        user_id=user_id,
        previous_user_id=previous,
        created=body.create,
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
