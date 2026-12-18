"""Who may do what in DocStudio (docs/specs/35 §2) and the shared steps of its endpoints."""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.security import Principal
from app.docstudio import jobs
from app.models import AuditLog, BizDoc, BizImport, BusinessProject


def may_use(principal: Principal, bp_id: int | None) -> bool:
    return principal.covers_project("docstudio.use", bp_id)


def may_approve(principal: Principal, bp_id: int | None) -> bool:
    return principal.covers_project("docstudio.approve", bp_id)


def may_view(principal: Principal, bp_id: int | None) -> bool:
    """Reading a dự án's knowledge and documents: whoever reads its documents, or works in
    DocStudio there."""
    if not principal.can_view_project(bp_id):
        return False
    return principal.can("docs.view") or may_use(principal, bp_id) or may_approve(principal, bp_id)


def may_config(principal: Principal) -> bool:
    return principal.can("docstudio.config")


def project_for(
    session: Session,
    principal: Principal,
    bp_id: int,
    *,
    use: bool = False,
    approve: bool = False,
) -> BusinessProject:
    bp = session.get(BusinessProject, bp_id)
    if bp is None or not may_view(principal, bp.id):
        raise HTTPException(404, "dự án not found")
    if use and not may_use(principal, bp.id):
        raise HTTPException(403, "bạn không có quyền dùng DocStudio ở dự án này")
    if approve and not may_approve(principal, bp.id):
        raise HTTPException(403, "cần quyền duyệt DocStudio (docstudio.approve) ở dự án này")
    return bp


def lock(session: Session, bp_id: int) -> None:
    """One writer of a dự án's knowledge at a time (versions are numbered in order)."""
    session.execute(  # FOR NO KEY UPDATE: inserts referencing the dự án are not blocked
        select(BusinessProject.id)
        .where(BusinessProject.id == bp_id)
        .with_for_update(key_share=True)
    )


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
            BizImport.requested_at >= datetime.now(UTC) - jobs.QUEUED_STALE,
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
    if int(active_imports or 0) + int(active_docs or 0) >= jobs.ACTIVE_PER_USER:
        raise HTTPException(
            429, f"đang có {jobs.ACTIVE_PER_USER} việc AI chạy; đợi một việc xong rồi thử lại"
        )
