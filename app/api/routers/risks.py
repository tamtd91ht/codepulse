"""The register of accepted risks of a dự án (docs/specs/36 §4, task 11.8).

Who: whoever sets the dự án up (`guard_setup`: its Lead / Manager, or an admin), as for its
review rules. Entries are never deleted: revoked, with who and when in the audit log."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.schemas import ORM
from app.api.security import Principal, guard_setup, require_setup
from app.models import AcceptedRisk, BusinessProject, Project, User
from app.review.risk_register import MIN_WIDE_KEYWORD, REVIEW_DAYS
from app.review.severity_rules import Category, Glob, checked_paths

router = APIRouter(tags=["accepted-risks"])
SessionDep = Annotated[Session, Depends(get_session)]
Setup = Annotated[Principal, require_setup()]
MAX_DAYS = 365


class RiskIn(BaseModel):
    project_id: int | None = None  # one repo of the dự án; None: all of them
    # Empty: the whole dự án (docs/specs/37 §4), then category, keyword and reference are due.
    paths: list[Glob] = Field(default_factory=list, max_length=20)
    category: Category | None = None
    keyword: str | None = Field(default=None, max_length=100)
    max_severity: Literal["critical", "high", "medium", "low"] | None = None
    reason: str = Field(min_length=10, max_length=1000)
    reference: str | None = Field(default=None, max_length=300)  # ADR code, ticket or link
    exit_condition: str | None = Field(default=None, max_length=500)
    review_in_days: int = Field(default=REVIEW_DAYS, ge=1, le=MAX_DAYS)

    @field_validator("paths")
    @classmethod
    def _narrow(cls, value: list[str]) -> list[str]:
        return checked_paths(value) if any(p.strip() for p in value) else []


class ExtendIn(BaseModel):
    review_in_days: int = Field(default=REVIEW_DAYS, ge=1, le=MAX_DAYS)


class RiskOut(ORM):
    id: int
    business_project_id: int
    project_id: int | None
    project: str | None = None
    paths: list[str]
    category: str | None
    keyword: str | None
    max_severity: str | None
    lower_to: str | None
    reason: str
    reference: str | None = None
    exit_condition: str | None
    review_at: date
    created_by: int | None
    created_by_name: str | None = None
    closure_id: int | None
    revoked_at: datetime | None
    created_at: datetime
    in_force: bool = False


def _many(session: Session, risks: list[AcceptedRisk], today: date) -> list[dict[str, Any]]:
    repo_ids = {r.project_id for r in risks if r.project_id}
    user_ids = {r.created_by for r in risks if r.created_by}
    repos = (
        {p.id: p for p in session.scalars(select(Project).where(Project.id.in_(repo_ids)))}
        if repo_ids
        else {}
    )
    users = (
        {u.id: u for u in session.scalars(select(User).where(User.id.in_(user_ids)))}
        if user_ids
        else {}
    )
    out: list[dict[str, Any]] = []
    for risk in risks:
        repo = repos.get(risk.project_id) if risk.project_id else None
        who = users.get(risk.created_by) if risk.created_by else None
        out.append(
            {
                **{c.key: getattr(risk, c.key) for c in AcceptedRisk.__table__.columns},
                "project": repo.path_with_namespace if repo else None,
                "created_by_name": (who.full_name or who.primary_email) if who else None,
                "in_force": risk.revoked_at is None and risk.review_at >= today,
            }
        )
    return out


def _out(session: Session, risk: AcceptedRisk, today: date) -> dict[str, Any]:
    return _many(session, [risk], today)[0]


def _project(session: Session, principal: Principal, bp_id: int) -> BusinessProject:
    bp = session.get(BusinessProject, bp_id)
    if bp is None:
        raise HTTPException(404, "dự án not found")
    guard_setup(principal, bp.id)
    return bp


def _risk(session: Session, principal: Principal, risk_id: int) -> AcceptedRisk:
    risk = session.get(AcceptedRisk, risk_id)
    if risk is None:
        raise HTTPException(404, "mục sổ rủi ro không tồn tại")
    guard_setup(principal, risk.business_project_id)
    return risk


@router.get("/business-projects/{bp_id}/accepted-risks", response_model=list[RiskOut])
def list_risks(bp_id: int, principal: Setup, session: SessionDep) -> list[dict[str, Any]]:
    _project(session, principal, bp_id)
    today = datetime.now(UTC).date()
    rows = session.scalars(
        select(AcceptedRisk)
        .where(AcceptedRisk.business_project_id == bp_id)
        .order_by(AcceptedRisk.revoked_at.is_not(None), AcceptedRisk.review_at, AcceptedRisk.id)
        .limit(500)
    ).all()
    return _many(session, list(rows), today)


@router.post("/business-projects/{bp_id}/accepted-risks", response_model=RiskOut, status_code=201)
def add_risk(bp_id: int, body: RiskIn, principal: Setup, session: SessionDep) -> dict[str, Any]:
    _project(session, principal, bp_id)
    paths = body.paths  # narrow enough: checked_paths
    keyword = (body.keyword or "").strip() or None
    if keyword is not None and len(keyword) < 3:
        raise HTTPException(422, "từ khoá cần ít nhất 3 ký tự")
    if any(c in p for p in paths for c in "*?[") and not (body.category or keyword):
        # A folder of files, any kind of finding: that is switching the review off there.
        raise HTTPException(
            422, "mẫu có ký tự đại diện cần kèm loại finding hoặc từ khoá để khoanh đúng rủi ro"
        )
    reference = (body.reference or "").strip() or None
    if not paths and not (
        body.category and keyword and len(keyword) >= MIN_WIDE_KEYWORD and reference
    ):
        # Nothing but the finding's own words tells such an entry apart: it needs them all,
        # and the decision it rests on.
        raise HTTPException(
            422,
            "mục cho toàn dự án (không có đường dẫn) cần đủ loại finding, từ khoá "
            f"(ít nhất {MIN_WIDE_KEYWORD} ký tự) và mã ADR / ticket / link làm căn cứ",
        )
    if not paths and body.max_severity is None:
        # A category and one word across every repo: how heavy a finding it may cover is said.
        raise HTTPException(
            422,
            "mục cho toàn dự án cần nêu mức nặng nhất được che (critical / high / medium / low)",
        )
    if body.project_id is not None:
        repo = session.get(Project, body.project_id)
        if repo is None or repo.business_project_id != bp_id:
            raise HTTPException(422, "repo không thuộc dự án này")
    today = datetime.now(UTC).date()
    risk = AcceptedRisk(
        business_project_id=bp_id,
        project_id=body.project_id,
        paths=paths,
        category=body.category,
        keyword=keyword,
        max_severity=body.max_severity,
        reason=body.reason.strip(),
        reference=reference,
        exit_condition=(body.exit_condition or "").strip() or None,
        review_at=today + timedelta(days=body.review_in_days),
        created_by=principal.user_id,
    )
    session.add(risk)
    session.flush()
    audit(
        session,
        principal.user_id,
        "accepted_risk.add",
        f"accepted_risk:{risk.id}",
        business_project_id=bp_id,
        paths=paths,
        category=body.category,
        keyword=keyword,
        max_severity=body.max_severity,
        reference=reference,
    )
    session.commit()
    return _out(session, risk, today)


@router.post("/accepted-risks/{risk_id}/extend", response_model=RiskOut)
def extend_risk(
    risk_id: int, body: ExtendIn, principal: Setup, session: SessionDep
) -> dict[str, Any]:
    """Looked at again and still accepted: in force for another period from today."""
    risk = _risk(session, principal, risk_id)
    if risk.revoked_at is not None:
        raise HTTPException(409, "mục này đã bị thu hồi; thêm mục mới nếu vẫn chấp nhận rủi ro")
    today = datetime.now(UTC).date()
    risk.review_at = today + timedelta(days=body.review_in_days)
    audit(
        session,
        principal.user_id,
        "accepted_risk.extend",
        f"accepted_risk:{risk.id}",
        business_project_id=risk.business_project_id,
        review_at=risk.review_at.isoformat(),
    )
    session.commit()
    return _out(session, risk, today)


@router.post("/accepted-risks/{risk_id}/revoke", response_model=RiskOut)
def revoke_risk(risk_id: int, principal: Setup, session: SessionDep) -> dict[str, Any]:
    """No longer accepted: later reviews score such findings again. The entry stays, revoked."""
    risk = _risk(session, principal, risk_id)
    if risk.revoked_at is None:
        risk.revoked_at = datetime.now(UTC)
        audit(
            session,
            principal.user_id,
            "accepted_risk.revoke",
            f"accepted_risk:{risk.id}",
            business_project_id=risk.business_project_id,
        )
        session.commit()
    return _out(session, risk, datetime.now(UTC).date())
