"""Reviewing the documents of DocStudio (docs/specs/38 §5): who may be asked, how a dự án
approves, and the review of each test case."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.routers.docstudio import DocOut, SettingsDep, _doc_for, _doc_out
from app.api.security import CurrentPrincipal
from app.docstudio import approval, gate
from app.docstudio import service as ds
from app.models import BizDoc, BizSettings

router = APIRouter(tags=["docstudio"])
SessionDep = Annotated[Session, Depends(get_session)]
NOTES_MAX = 50  # on one case


class ApproverOut(BaseModel):
    id: int
    name: str


@router.get("/docstudio/{bp_id}/approvers", response_model=list[ApproverOut])
def approvers(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    doc_id: int | None = None,
) -> list[ApproverOut]:
    """Who may be asked to approve a document; of `doc_id`, without those who wrote it."""
    ds.project_for(session, principal, bp_id, need="docstudio.draft")
    found = approval.holders(session, settings, bp_id, "docstudio.doc_approve")
    doc = session.get(BizDoc, doc_id) if doc_id is not None else None
    if (
        doc is not None
        and doc.business_project_id == bp_id
        and not approval.settings_of(session, bp_id)[0]
    ):
        mine = principal.user_id  # who sends it may not approve it either
        found = [f for f in found if f[0].id != mine and not approval.own(doc, f[0].id)]
    return [
        ApproverOut(id=u.id, name=u.full_name or u.primary_email or f"#{u.id}") for u, _ in found
    ]


class SettingsIn(BaseModel):
    self_approve: bool
    remind_days: int = Field(ge=0, le=30)  # working days; 0 = no reminder


class SettingsOut(SettingsIn):
    can_edit: bool


@router.get("/docstudio/{bp_id}/settings", response_model=SettingsOut)
def get_settings(bp_id: int, principal: CurrentPrincipal, session: SessionDep) -> SettingsOut:
    ds.project_for(session, principal, bp_id)
    own, days = approval.settings_of(session, bp_id)
    return SettingsOut(self_approve=own, remind_days=days, can_edit=ds.may_config(principal))


@router.put("/docstudio/{bp_id}/settings", response_model=SettingsOut)
def put_settings(
    bp_id: int, body: SettingsIn, principal: CurrentPrincipal, session: SessionDep
) -> SettingsOut:
    ds.project_for(session, principal, bp_id)
    if not ds.may_config(principal):
        raise HTTPException(403, "cần quyền cấu hình DocStudio")
    said = {**body.model_dump(), "updated_by": principal.user_id}
    session.execute(
        insert(BizSettings)
        .values(business_project_id=bp_id, **said)
        .on_conflict_do_update(
            index_elements=["business_project_id"], set_={**said, "updated_at": func.now()}
        )
    )
    audit(
        session,
        principal.user_id,
        "docstudio.settings",
        f"business_project:{bp_id}",
        business_project_id=bp_id,
        **body.model_dump(),
    )
    session.commit()
    return SettingsOut(**body.model_dump(), can_edit=True)


class CaseReviewIn(BaseModel):
    """One of: a verdict ("" takes it back), a remark, or remarks marked settled or not."""

    verdict: Literal["pass", "fix", "drop", ""] | None = None
    digest: str | None = Field(default=None, max_length=32)  # the words judged (case_info)
    note: str | None = Field(default=None, min_length=1, max_length=2000)
    step: int | None = Field(default=None, ge=1, le=100)  # the step the remark is on
    note_id: int | None = None
    done: bool = True


@router.post("/docstudio/docs/{doc_id}/cases/{case_id}/review", response_model=DocOut)
def review_case(
    doc_id: int,
    case_id: int,
    body: CaseReviewIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """The approver judges a case and says what is wrong; its writers mark that as done. The
    words of the case do not change here, so the approver's reading of the set stays valid."""
    doc = _doc_for(session, principal, doc_id)
    session.refresh(doc, with_for_update=True)
    session.refresh(doc, ["body", "result", "case_review"])
    bp = doc.business_project_id
    case = next((c for c in (doc.result or {}).get("cases") or [] if c.get("id") == case_id), None)
    if doc.kind != "testcases" or case is None:
        raise HTTPException(404, "test case không còn trong bộ")
    if doc.status not in ("draft", "review", "returned"):
        raise HTTPException(409, "bộ test case không ở trạng thái rà soát")
    if not (ds.may_comment(principal, bp) or ds.may(principal, "docstudio.doc_approve", bp)):
        raise HTTPException(403, "bạn không có quyền góp ý tài liệu này")
    note = (body.note or "").strip()
    if body.verdict is None and not note and body.note_id is None:
        raise HTTPException(422, "cần một đánh giá hoặc nhận xét")
    if body.step is not None and body.step > len(case.get("steps") or []):
        raise HTTPException(422, "test case không có bước này")
    now = datetime.now(UTC).isoformat()
    kept = dict(doc.case_review or {})
    entry = dict(kept.get(str(case_id)) or {})
    notes = [dict(n) for n in entry.get("notes") or []]
    if body.verdict is not None:
        if not ds.may(principal, "docstudio.doc_approve", bp):
            raise ds.denied("docstudio.doc_approve")
        if body.verdict and body.digest != gate.digest(case):
            raise HTTPException(409, "test case vừa được sửa: xem lại rồi đánh giá")
        entry["verdict"] = body.verdict or None
        entry["digest"] = gate.digest(case)
        entry["by"], entry["at"] = principal.user_id, now
    if note:
        if len(notes) >= NOTES_MAX:
            raise HTTPException(409, f"test case này đã có {NOTES_MAX} nhận xét")
        number = max((n["id"] for n in notes), default=0) + 1
        said = {"id": number, "step": body.step, "text": note}
        notes.append({**said, "by": principal.user_id, "at": now, "done": False})
    if body.note_id is not None:
        found = next((n for n in notes if n["id"] == body.note_id), None)
        if found is None:
            raise HTTPException(404, "nhận xét không còn")
        found["done"] = body.done
    entry["notes"] = notes
    kept[str(case_id)] = entry
    doc.case_review = kept
    audit(
        session,
        principal.user_id,
        "docstudio.case.review",
        f"biz_doc:{doc.id}",
        business_project_id=bp,
        case=case_id,
        verdict=body.verdict,
    )
    session.commit()
    return _doc_out(session, settings, principal, doc)
