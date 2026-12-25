"""Who may do what in DocStudio (docs/specs/35 §2) and the shared steps of its endpoints."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.security import Principal
from app.docstudio import jobs
from app.models import AuditLog, BizCaseRun, BizDoc, BizImport, BusinessProject, Project
from app.permissions.catalog import BY_KEY


def confirmed(confirm: Annotated[bool, Query()] = False) -> None:
    """docs/specs/38 §3: nothing is deleted by a request that does not say it was confirmed."""
    if not confirm:
        raise HTTPException(400, "thao tác này cần xác nhận (confirm=true)")


CONFIRMED = [Depends(confirmed)]


def may_use(principal: Principal, bp_id: int | None) -> bool:
    return principal.covers_project("docstudio.use", bp_id)


def may_approve(principal: Principal, bp_id: int | None) -> bool:
    return principal.covers_project("docstudio.approve", bp_id)


def may(principal: Principal, key: str, bp_id: int | None) -> bool:
    """docs/specs/21 §18: a DocStudio right (docstudio.generate, docstudio.rollback…) over the
    whole of dự án `bp_id`."""
    return principal.covers_project(key, bp_id)


def denied(key: str) -> HTTPException:
    perm = BY_KEY.get(key)
    what = perm.label[0].lower() + perm.label[1:] if perm else key
    return HTTPException(403, f"bạn không có quyền {what} ({key}) ở dự án này")


# The DocStudio rights over a dự án (all but the flags docstudio.view and docstudio.config).
PROJECT_RIGHTS: tuple[str, ...] = tuple(
    k for k, p in BY_KEY.items() if k.startswith("docstudio.") and not p.is_flag
)


def rights_in(principal: Principal, bp_id: int | None) -> list[str]:
    """The DocStudio rights held over dự án `bp_id`, for the screen's buttons."""
    return [k for k in PROJECT_RIGHTS if may(principal, k, bp_id)]


def may_view(principal: Principal, bp_id: int | None) -> bool:
    """Reading a dự án's knowledge and documents: docstudio.view (§18: given to whoever read the
    project documents), or any DocStudio right there."""
    if not principal.can_view_project(bp_id):
        return False
    return principal.can("docstudio.view") or any(may(principal, k, bp_id) for k in PROJECT_RIGHTS)


def may_comment(principal: Principal, bp_id: int | None) -> bool:
    """Say something about a generated document: whoever edits drafts or approves them."""
    return may(principal, "docstudio.draft", bp_id) or may(
        principal, "docstudio.doc_approve", bp_id
    )


def may_config(principal: Principal) -> bool:
    return principal.can("docstudio.config")


def project_for(
    session: Session,
    principal: Principal,
    bp_id: int,
    *,
    use: bool = False,
    approve: bool = False,
    need: str | None = None,
) -> BusinessProject:
    bp = session.get(BusinessProject, bp_id)
    if bp is None or not may_view(principal, bp.id):
        raise HTTPException(404, "dự án not found")
    if use and not may_use(principal, bp.id):
        raise HTTPException(403, "bạn không có quyền dùng DocStudio ở dự án này")
    if approve and not may_approve(principal, bp.id):
        raise HTTPException(403, "cần quyền duyệt DocStudio (docstudio.approve) ở dự án này")
    if need is not None and not may(principal, need, bp.id):
        raise denied(need)
    return bp


def llm_open(session: Session, bp_id: int) -> bool:
    """AGENTS.md: a dự án whose repos all keep their code from outside LLMs (and a local LLM
    setting) send nothing out. Business documents are not code, but the rule is applied the
    same way to stay on the safe side: at least one repo of the dự án must allow it, or none
    exist. Shared by DocStudio and the test cases written from documents (docs/specs/30 §16)."""
    repos = list(
        session.scalars(
            select(Project.allow_external_llm).where(Project.business_project_id == bp_id)
        )
    )
    return not repos or any(r is not False for r in repos)


def llm_allowed(session: Session, bp_id: int) -> None:
    if not llm_open(session, bp_id):
        raise HTTPException(409, "mọi repo của dự án đều không cho gửi dữ liệu tới LLM bên ngoài")


def lock(session: Session, bp_id: int) -> None:
    """One writer of a dự án's knowledge at a time (versions are numbered in order)."""
    session.execute(  # FOR NO KEY UPDATE: inserts referencing the dự án are not blocked
        select(BusinessProject.id)
        .where(BusinessProject.id == bp_id)
        .with_for_update(key_share=True)
    )


HAND_ADDS_PER_DAY = 200  # rules a person types in: each one writes a whole version


def check_hand_adds(session: Session, user_id: int | None) -> None:
    done = session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.actor_user_id == user_id,
            AuditLog.action == "docstudio.kb.add",
            AuditLog.at >= datetime.now(UTC) - timedelta(days=1),
        )
    )
    if int(done or 0) >= HAND_ADDS_PER_DAY:
        raise HTTPException(
            429,
            f"tối đa {HAND_ADDS_PER_DAY} quy tắc nhập tay mỗi ngày: dùng Import",
        )


PLAIN_ACTION = "docstudio.plain"  # a push or a document made without a model (§12)
PLAIN_PER_DAY = 200


def check_plain(session: Session, user_id: int | None) -> None:
    """What costs no model call is still not without end: PLAIN_PER_DAY a person a day."""
    if user_id is None:
        return
    made = session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.actor_user_id == user_id,
            AuditLog.action == PLAIN_ACTION,
            AuditLog.at >= datetime.now(UTC) - timedelta(days=1),
        )
    )
    if int(made or 0) >= PLAIN_PER_DAY:
        raise HTTPException(429, f"tối đa {PLAIN_PER_DAY} lần tạo không dùng AI mỗi ngày")


def check_quota(session: Session, user_id: int | None) -> None:
    """docs/specs/35 §4: RUNS_PER_DAY AI runs a person a day (imports and documents), at most
    ACTIVE_PER_USER at once."""
    if user_id is None:
        return
    since = datetime.now(UTC) - timedelta(days=1)
    runs = session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.actor_user_id == user_id,
            AuditLog.action == "docstudio.run",
            AuditLog.at >= since,
        )
    )
    if int(runs or 0) >= jobs.RUNS_PER_DAY:
        raise HTTPException(429, f"tối đa {jobs.RUNS_PER_DAY} lần chạy AI mỗi ngày")
    active_imports = session.scalar(
        select(func.count())
        .select_from(BizImport)
        .where(
            BizImport.requested_by == user_id,
            BizImport.status.in_(jobs.IMPORT_ACTIVE),
            BizImport.input["ai"].astext.is_distinct_from("false"),  # §12: not a model's work
            # A push of many sources writes for longer, its start refreshed at each call.
            func.greatest(BizImport.requested_at, BizImport.started_at)
            >= datetime.now(UTC) - jobs.QUEUED_STALE,
        )
    )
    active_docs = session.scalar(
        select(func.count())
        .select_from(BizDoc)
        .where(
            BizDoc.requested_by == user_id,
            or_(
                BizDoc.status.in_(jobs.DOC_ACTIVE),
                BizDoc.status == "running",
            ),
            BizDoc.requested_at >= datetime.now(UTC) - jobs.QUEUED_STALE,
        )
    )
    active_helps = session.scalar(
        select(func.count())
        .select_from(BizCaseRun)
        .where(
            BizCaseRun.requested_by == user_id,
            BizCaseRun.status.in_(jobs.DOC_ACTIVE),
            BizCaseRun.requested_at >= datetime.now(UTC) - jobs.QUEUED_STALE,
        )
    )
    active = int(active_imports or 0) + int(active_docs or 0) + int(active_helps or 0)
    if active >= jobs.ACTIVE_PER_USER:
        raise HTTPException(
            429, f"đang có {jobs.ACTIVE_PER_USER} việc AI chạy; đợi một việc xong rồi thử lại"
        )
