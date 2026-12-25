"""Changes of the knowledge by hand (docs/specs/38 §4): each person gathers theirs in one set,
sends it once, and an approver makes it one version. Proposing needs `docstudio.use`; nothing
reaches the knowledge without `docstudio.approve`."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.routers.docstudio import SettingsDep, _names
from app.api.security import CurrentPrincipal, Principal
from app.docstudio import approval, changes, kb, library, moves
from app.docstudio import service as ds
from app.models import BizChangeset
from app.notifications.inbox import notify

router = APIRouter(tags=["docstudio"])
SessionDep = Annotated[Session, Depends(get_session)]
UNFINISHED = ("open", "review", "returned")
MANY = 10  # items taken out: approving one's own set then needs a reason (38 §4)


class StepIn(BaseModel):
    """One change. Which fields count depends on `op`."""

    id: int | None = None  # the set the person was looking at, none when there was none
    rev: int = Field(ge=0)
    op: Literal[
        "add_rule", "add_place", "edit", "move", "remove", "drop", "priority", "order", "restore"
    ]
    keys: list[str] = Field(default_factory=list, max_length=changes.STEPS_MAX)
    parent: str | None = Field(default=None, max_length=400)
    code: str | None = Field(default=None, max_length=kb.CODE_MAX)
    title: str = Field(default="", max_length=kb.TITLE_MAX)
    body: str = Field(default="", max_length=kb.BODY_MAX)
    # §9. Left out of an "edit", the rule keeps the one it has.
    priority: Literal["high", "medium", "low"] | None = None
    version: int | None = Field(default=None, ge=1)  # restore: the last one that had the items


class StepOut(BaseModel):
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class ChangesetBrief(BaseModel):
    id: int
    status: str
    author: str | None
    mine: bool
    rev: int
    summary: str
    count: int
    removed: int
    note: str | None
    submitted_at: datetime | None
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    applied_version: int | None
    can_decide: bool
    can_undo: bool


class ChangesetOut(ChangesetBrief):
    steps: list[StepOut]
    conflicts: list[str]  # items the knowledge changed under since
    conflict_keys: list[str]
    key: str | None = None  # of what the last change made


class RevIn(BaseModel):
    rev: int = Field(ge=0)
    note: str | None = Field(default=None, max_length=1000)


def _unfinished(session: Session, bp_id: int, user_id: int | None) -> BizChangeset | None:
    return session.scalar(
        select(BizChangeset).where(
            BizChangeset.business_project_id == bp_id,
            BizChangeset.created_by == user_id,
            BizChangeset.status.in_(UNFINISHED),
        )
    )


def _brief(
    session: Session, principal: Principal, rows: list[BizChangeset]
) -> list[ChangesetBrief]:
    names = _names(session, {u for r in rows for u in (r.created_by, r.decided_by)})
    return [
        ChangesetBrief(
            id=r.id,
            status=r.status,
            author=names.get(r.created_by or 0),
            mine=r.created_by == principal.user_id,
            rev=r.rev,
            summary=f"+{r.added} / ~{r.changed} / -{r.removed}",
            count=r.added + r.changed + r.removed,
            removed=r.removed,
            note=r.note,
            submitted_at=r.submitted_at,
            decided_by=names.get(r.decided_by or 0),
            decided_at=r.decided_at,
            decision_note=r.decision_note,
            applied_version=r.applied_version,
            can_decide=r.status == "review" and ds.may_approve(principal, r.business_project_id),
            can_undo=r.status in ("open", "returned")
            and r.created_by == principal.user_id
            and r.undo is not None,
        )
        for r in rows
    ]


def _out(
    session: Session, principal: Principal, row: BizChangeset, key: str | None = None
) -> ChangesetOut:
    conflicts: dict[str, str] = {}
    if row.status in UNFINISHED:
        try:
            changes.apply(kb.current_items(session, row.business_project_id), row.steps)
        except changes.Conflict as exc:
            conflicts = exc.args[0]
    [brief] = _brief(session, principal, [row])
    return ChangesetOut(
        **brief.model_dump(),
        steps=[StepOut(before=s["before"], after=s["after"]) for s in row.steps],
        conflicts=list(dict.fromkeys(conflicts.values())),
        conflict_keys=list(conflicts),
        key=key,
    )


def _set(session: Session, principal: Principal, changeset_id: int) -> BizChangeset:
    """The set, locked after its dự án (the order every writer takes)."""
    row = session.get(BizChangeset, changeset_id)
    if row is None:
        raise HTTPException(404, "bản thay đổi không tồn tại")
    ds.project_for(session, principal, row.business_project_id)
    ds.lock(session, row.business_project_id)
    session.refresh(row, with_for_update=True)
    return row


def _own(session: Session, principal: Principal, changeset_id: int, rev: int) -> BizChangeset:
    row = _set(session, principal, changeset_id)
    if row.created_by != principal.user_id:
        raise HTTPException(403, "đây là bản thay đổi của người khác")
    if row.status not in ("open", "returned"):
        raise HTTPException(409, "bản thay đổi đang chờ duyệt hoặc đã xong")
    if row.rev != rev:
        raise HTTPException(409, "bản thay đổi vừa được sửa ở nơi khác: tải lại rồi thử lại")
    return row


def _log(session: Session, principal: Principal, what: str, row: BizChangeset, **more: Any) -> None:
    audit(
        session,
        principal.user_id,
        f"docstudio.changeset.{what}",
        f"biz_changeset:{row.id}",
        business_project_id=row.business_project_id,
        **more,
    )


@router.get("/docstudio/{bp_id}/changesets", response_model=list[ChangesetBrief])
def list_changesets(
    bp_id: int, principal: CurrentPrincipal, session: SessionDep
) -> list[ChangesetBrief]:
    """Those sent or settled, newest first (another person's draft is their own)."""
    ds.project_for(session, principal, bp_id)
    rows = session.scalars(
        select(BizChangeset)
        .where(
            BizChangeset.business_project_id == bp_id,
            BizChangeset.status.in_(("review", "returned", "applied")),
        )
        .order_by((BizChangeset.status == "review").desc(), BizChangeset.id.desc())
        .limit(50)
    )
    return _brief(session, principal, list(rows))


@router.get("/docstudio/{bp_id}/changeset", response_model=ChangesetOut | None)
def my_changeset(
    bp_id: int, principal: CurrentPrincipal, session: SessionDep
) -> ChangesetOut | None:
    ds.project_for(session, principal, bp_id)
    row = _unfinished(session, bp_id, principal.user_id)
    return _out(session, principal, row) if row else None


@router.get("/docstudio/changesets/{changeset_id}", response_model=ChangesetOut)
def get_changeset(
    changeset_id: int, principal: CurrentPrincipal, session: SessionDep
) -> ChangesetOut:
    row = session.get(BizChangeset, changeset_id)
    if row is None or (row.created_by != principal.user_id and row.status in ("open", "discarded")):
        raise HTTPException(404, "bản thay đổi không tồn tại")
    ds.project_for(session, principal, row.business_project_id)
    return _out(session, principal, row)


@router.post("/docstudio/{bp_id}/changeset/steps", response_model=ChangesetOut)
def add_step(
    bp_id: int, body: StepIn, principal: CurrentPrincipal, session: SessionDep
) -> ChangesetOut:
    """One change into the person's own set, made when there is none."""
    ds.project_for(session, principal, bp_id, use=True)
    ds.lock(session, bp_id)
    row = _unfinished(session, bp_id, principal.user_id)
    if row is None:
        if body.id is not None:
            raise HTTPException(409, "bản thay đổi đã được duyệt hoặc bỏ: tải lại rồi thử lại")
        row = BizChangeset(
            business_project_id=bp_id, created_by=principal.user_id, status="open", steps=[], rev=0
        )
        session.add(row)
        session.flush()
    else:
        if body.id != row.id:
            raise HTTPException(409, "bạn có một bản thay đổi khác đang soạn: tải lại")
        row = _own(session, principal, row.id, body.rev)
    before = list(row.steps)
    try:
        items = kb.current_items(session, bp_id)
        if body.op == "restore":
            then = kb.version(session, bp_id, body.version or 0)
            if then is None or not body.keys:
                raise HTTPException(422, "chọn mục trong thùng rác trước")
            held = list(then.items or [])
            elsewhere = moves.since(session, bp_id, then.number, [i["key"] for i in held])
            steps, _ = changes.restore(items, before, held, body.keys, elsewhere)
            key = None
        else:
            steps, key = _step(items, before, body)
    except kb.Taken as exc:
        old = exc.args[0]
        named = f"{old['code']} · {old['title']}" if old.get("code") else old["title"]
        raise HTTPException(409, f"ở đó đã có “{named}”: dùng mã hoặc tên khác") from None
    except changes.NotAllowed as exc:
        raise HTTPException(409, str(exc)) from None
    except KeyError:
        raise HTTPException(404, "mục không còn trong kho") from None
    except kb.Unchanged:
        raise HTTPException(422, "nội dung chưa thay đổi") from None
    except kb.Original:
        raise HTTPException(
            422, "nội dung mục này là bản gốc của nguồn: thay bản mới ở nguồn, ở đây chỉ sửa tên"
        ) from None
    if changes.size(steps) > changes.SIZE_MAX:
        raise HTTPException(409, "bản thay đổi quá lớn: gửi duyệt bản này trước")
    _hold(row, steps, before)
    session.commit()
    return _out(session, principal, row, key)


def _hold(row: BizChangeset, steps: changes.Steps, undo: changes.Steps) -> None:
    row.steps, row.undo, row.rev = steps, undo, row.rev + 1
    row.added, row.changed, row.removed = changes.counts(steps)
    row.status = "open"  # one sent back is its author's own again once they work on it


def _step(
    items: list[dict[str, Any]], steps: changes.Steps, body: StepIn
) -> tuple[changes.Steps, str | None]:
    title, code = kb.clean_text(body.title, kb.TITLE_MAX), (body.code or "").strip()
    if body.op in ("add_rule", "add_place", "edit") and not title:
        raise HTTPException(422, "nhập tên")
    if code and kb.rule_code(code) is None:
        raise HTTPException(422, "mã quy tắc gồm chữ rồi số, ví dụ R1, AC-2, BR.10")
    if body.op not in ("add_rule", "add_place") and not body.keys:
        raise HTTPException(422, "chọn mục trước")
    if body.op == "add_rule":
        out, new = changes.add_rule(
            items,
            steps,
            body.parent or kb.COMMON_KEY,
            code=code or None,
            title=title,
            body=body.body,
            priority=body.priority,
        )
        return out, new["key"]
    if body.op == "priority":
        return changes.set_priority(items, steps, body.keys, body.priority), None
    if body.op == "order":
        return changes.reorder(items, steps, body.keys), None
    if body.op == "add_place":
        out, new = changes.add_place(items, steps, title=title, parent=body.parent)
        return out, new["key"]
    if body.op == "edit":
        out, new = changes.edit(
            items,
            steps,
            body.keys[0],
            title=title,
            body=body.body,
            code=code or None,
            priority=body.priority if "priority" in body.model_fields_set else changes.KEEP,
        )
        return out, new["key"]
    if body.op == "move":
        return changes.move(items, steps, body.keys, body.parent or kb.COMMON_KEY)[0], None
    if body.op == "drop":
        return changes.drop(items, steps, body.keys), None
    return changes.remove(items, steps, body.keys)[0], None


@router.post("/docstudio/changesets/{changeset_id}/undo", response_model=ChangesetOut)
def undo_step(
    changeset_id: int, body: RevIn, principal: CurrentPrincipal, session: SessionDep
) -> ChangesetOut:
    """The last change taken back; asked again, done again."""
    row = _own(session, principal, changeset_id, body.rev)
    if row.undo is None:
        raise HTTPException(409, "không có thao tác nào để hoàn tác")
    _hold(row, row.undo, list(row.steps))
    session.commit()
    return _out(session, principal, row)


@router.post("/docstudio/changesets/{changeset_id}/submit", response_model=ChangesetOut)
def submit_changeset(
    changeset_id: int,
    body: RevIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> ChangesetOut:
    row = _own(session, principal, changeset_id, body.rev)
    ds.project_for(session, principal, row.business_project_id, use=True)
    if not row.steps:
        raise HTTPException(409, "bản thay đổi chưa có gì")
    _applied(session, row)  # a conflict is the author's to settle, not the approver's
    row.status, row.submitted_at = "review", datetime.now(UTC)
    row.note = kb.clean_text(body.note, 1000) or None
    _log(session, principal, "submit", row, summary=changes.summary(row.steps))
    bp_id = row.business_project_id
    notify(
        session,
        approval.asked(session, settings, bp_id, "docstudio.approve"),
        kind="docstudio.changeset",
        title=f"Bản thay đổi kho nghiệp vụ chờ duyệt: {changes.summary(row.steps)}",
        body=row.note,
        link=f"/docstudio?project={bp_id}&tab=kb&view=items&changeset={row.id}",
        actor_id=principal.user_id,
        ref=f"biz_changeset:{row.id}",
    )
    session.commit()
    return _out(session, principal, row)


@router.post(
    "/docstudio/changesets/{changeset_id}/discard", status_code=204, dependencies=ds.CONFIRMED
)
def discard_changeset(changeset_id: int, principal: CurrentPrincipal, session: SessionDep) -> None:
    """Its author drops it, also while it waits. The row stays."""
    row = _set(session, principal, changeset_id)
    if row.created_by != principal.user_id:
        raise HTTPException(403, "đây là bản thay đổi của người khác")
    if row.status not in UNFINISHED:
        raise HTTPException(409, "bản thay đổi đã xong")
    row.status = "discarded"
    _log(session, principal, "discard", row, summary=changes.summary(row.steps))
    session.commit()


def _applied(session: Session, row: BizChangeset) -> changes.Applied:
    try:
        return changes.apply(kb.current_items(session, row.business_project_id), row.steps)
    except changes.Conflict as exc:
        names = ", ".join(f"“{n}”" for n in list(exc.args[0].values())[:5])
        raise HTTPException(
            409, f"kho đã đổi ở {names} sau khi soạn: bỏ thay đổi ở các mục này rồi làm lại"
        ) from None


@router.post("/docstudio/changesets/{changeset_id}/return", response_model=ChangesetOut)
def return_changeset(
    changeset_id: int, body: RevIn, principal: CurrentPrincipal, session: SessionDep
) -> ChangesetOut:
    row = _waiting(session, principal, changeset_id, body.rev)
    note = kb.clean_text(body.note, 1000)
    if len(note) < 3:
        raise HTTPException(422, "cần ghi lý do trả lại")
    _decide(session, principal, row, "returned", note)
    session.commit()
    return _out(session, principal, row)


def _waiting(session: Session, principal: Principal, changeset_id: int, rev: int) -> BizChangeset:
    row = _set(session, principal, changeset_id)
    ds.project_for(session, principal, row.business_project_id, approve=True)
    if row.status != "review" or row.rev != rev:
        raise HTTPException(409, "bản thay đổi không còn chờ duyệt: tải lại")
    return row


def _decide(
    session: Session, principal: Principal, row: BizChangeset, status: str, note: str | None
) -> None:
    row.status, row.decided_by, row.decided_at = status, principal.user_id, datetime.now(UTC)
    row.decision_note = note
    _log(session, principal, status, row, summary=changes.summary(row.steps), note=note)
    done = "đã được duyệt vào kho" if status == "applied" else "bị trả lại"
    notify(
        session,
        [row.created_by],
        kind="docstudio.changeset",
        title=f"Bản thay đổi kho nghiệp vụ {done}",
        body=note,
        link=f"/docstudio?project={row.business_project_id}&tab=kb&view=items&changeset={row.id}",
        actor_id=principal.user_id,
        ref=f"biz_changeset:{row.id}",
    )


@router.post("/docstudio/changesets/{changeset_id}/approve", response_model=ChangesetOut)
def approve_changeset(
    changeset_id: int, body: RevIn, principal: CurrentPrincipal, session: SessionDep
) -> ChangesetOut:
    """The whole set becomes one version, or nothing does."""
    row = _waiting(session, principal, changeset_id, body.rev)
    bp_id, note = row.business_project_id, kb.clean_text(body.note, 1000) or None
    out = _applied(session, row)
    if row.created_by == principal.user_id and len(out.removed) >= MANY and not note:
        raise HTTPException(
            422, f"bản này do bạn soạn và xoá {len(out.removed)} mục: ghi lý do khi tự duyệt"
        )
    said = f": {row.note}" if row.note else ""
    before = kb.current_items(session, bp_id)
    if out.moved:
        try:
            moves.settled(session, bp_id, out.moved)
        except library.Refused as exc:
            raise HTTPException(409, str(exc)) from None
    version = kb.save_version(
        session,
        bp_id,
        out.items,
        user_id=row.created_by,
        note=f"{changes.summary(row.steps)}{said}",
    )
    if out.moved:
        moves.follow(session, bp_id, out.moved, before, list(version.items))
        row.moved = out.moved
    row.applied_version, row.undo = version.number, None
    _decide(session, principal, row, "applied", note)
    session.commit()
    return _out(session, principal, row)
