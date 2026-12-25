"""AI help on a set of test cases and the questions it leaves open (docs/specs/38 §5.1). Nothing
an AI says is in the set before a person accepts it."""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.locks import busy_as_409, short_lock_wait
from app.api.routers.docstudio import (
    CASES_MAX,
    EDITABLE,
    DocOut,
    QueueDep,
    SettingsDep,
    _budget,
    _doc_for,
    _doc_out,
    _editable,
    _enqueue,
    _staleness,
    _written_here,
    content_hash,
)
from app.api.routers.test_bugs import (
    NO_PROJECT,
    NOT_CONFIGURED,
    WRITE_OFF,
    BoxDep,
    BugApi,
    FactoryDep,
    _jira_call,
)
from app.api.security import CurrentPrincipal, Principal, load_principal
from app.docstudio import approval, assist, gate, jobs, kb, moves
from app.docstudio import questions as asked_of
from app.docstudio import service as ds
from app.jira.client import JiraError
from app.jira.settings import connection
from app.models import BizCaseRun, BizDoc, BizQuestion, BizVersion, TaskSpace, User
from app.notifications.inbox import notify
from app.tasks import service as ts
from app.tasks import switchover as sw
from app.testcases import bugs

router = APIRouter(tags=["docstudio"])
SessionDep = Annotated[Session, Depends(get_session)]


def _name(user: User | None) -> str | None:
    return (user.full_name or user.primary_email or f"#{user.id}") if user else None


# -- proposals -------------------------------------------------------------------------------------


class ProposalOut(BaseModel):
    id: int
    op: Literal["add", "change", "drop", "keep"]
    case_id: int | None
    case: dict[str, Any] | None
    reason: str
    state: Literal["open", "accepted", "refused"]
    changed: bool  # the case is not as the AI read it: cannot be accepted


class RunOut(BaseModel):
    id: int
    kind: str
    status: str
    rules: list[str]
    proposals: list[ProposalOut]
    error: str | None
    note: str | None  # what the AI did not get to read
    requested_at: datetime
    running: bool


def _followed(session: Session, row: BizCaseRun) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """The proposals with the rules where they are today, and what moved since the AI read them
    (38 §4)."""
    named = set(row.rules or [])
    for p in row.proposals or []:
        named |= {*p["was"], *(p["case"] or {}).get("refs", [])}
    moved = moves.since(session, row.business_project_id, row.base_version or 0, list(named))
    if not moved:
        return list(row.proposals or []), {}

    def now(keys: list[str]) -> list[str]:
        return [moved.get(k, k) for k in keys]

    return [
        {
            **p,
            "was": now(p["was"]),
            "case": {**p["case"], "refs": now(p["case"]["refs"])} if p["case"] else None,
        }
        for p in row.proposals
    ], moved


def _run_out(session: Session, row: BizCaseRun, doc: BizDoc) -> RunOut:
    now = {c["id"]: c for c in _cases(doc)}
    return RunOut(
        id=row.id,
        kind=row.kind,
        status=row.status,
        rules=list(row.rules or []),
        proposals=[
            ProposalOut(
                changed=assist.moved_on(p, now.get(p["case_id"])),
                **{k: p[k] for k in ("id", "op", "case_id", "case", "reason", "state")},
            )
            for p in _followed(session, row)[0]
        ],
        error=row.error,
        note=row.note,
        requested_at=row.requested_at,
        running=jobs.running(row.status, row.requested_at, row.started_at),
    )


def _latest(session: Session, doc_id: int, lock: bool = False) -> BizCaseRun | None:
    query = (
        select(BizCaseRun)
        .where(BizCaseRun.doc_id == doc_id)
        .order_by(BizCaseRun.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return session.scalar(query.with_for_update() if lock else query)


@router.get("/docstudio/docs/{doc_id}/assist", response_model=RunOut | None)
def get_assist(doc_id: int, principal: CurrentPrincipal, session: SessionDep) -> RunOut | None:
    """The last help asked for, until everything it proposed is decided."""
    doc = _doc_for(session, principal, doc_id)
    row = _latest(session, doc.id)
    return _run_out(session, row, doc) if row is not None and row.status != "closed" else None


class AssistIn(BaseModel):
    kind: Literal["missing", "review", "rewrite", "regen"]
    rules: list[str] = Field(default_factory=list, max_length=100)
    cases: list[int] = Field(default_factory=list, max_length=CASES_MAX)


@router.post("/docstudio/docs/{doc_id}/assist", response_model=RunOut, status_code=202)
def ask_assist(
    doc_id: int,
    body: AssistIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
) -> RunOut:
    doc = _editable(session, principal, doc_id)
    _written_here(doc)
    bp = doc.business_project_id
    if not ds.may(principal, "docstudio.generate_tests", bp):
        raise ds.denied("docstudio.generate_tests")
    if doc.kind != "testcases" or doc.status not in EDITABLE:
        raise HTTPException(409, "chỉ nhờ AI trên bản nháp của bộ test case")
    last = _latest(session, doc.id, lock=True)
    if last is not None and jobs.running(last.status, last.requested_at, last.started_at):
        raise HTTPException(409, "AI đang làm yêu cầu trước của bộ này")
    items = kb.current_items(session, bp)
    current = kb.by_key(items)
    there = {c["id"] for c in (doc.result or {}).get("cases") or []}
    rules = [r for r in dict.fromkeys(body.rules) if r in current]
    if body.kind == "missing":
        inside = [i["key"] for i in gate.uncovered(items, list(doc.scope or []), _cases(doc))]
        rules = rules or inside[:100]
        if not rules:
            raise HTTPException(
                409, "mọi quy tắc trong phạm vi đã có test case; chọn một quy tắc cụ thể"
            )
    if body.kind == "regen":
        stale = _staleness(doc, current)
        rules = [*stale.changed, *stale.removed]
        if not rules:
            raise HTTPException(409, "bộ test case đang đúng với kho hiện hành")
    ds.llm_allowed(session, bp)
    ds.check_quota(session, principal.user_id)
    _budget(session, settings)
    if last is not None and last.status == "ready":
        last.status = "closed"  # what was left undecided is let go
    row = BizCaseRun(
        business_project_id=bp,
        doc_id=doc.id,
        kind=body.kind,
        rules=rules,
        cases=[c for c in dict.fromkeys(body.cases) if c in there],
        requested_by=principal.user_id,
        requested_at=datetime.now(UTC),
    )
    session.add(row)
    session.flush()
    audit(
        session,
        principal.user_id,
        "docstudio.run",
        f"biz_doc:{doc.id}",
        business_project_id=bp,
        kind=f"assist.{body.kind}",
    )
    session.commit()
    _enqueue(session, queue, row, "app.docstudio.jobs.assist_job", "biz-assist")
    return _run_out(session, row, doc)


def _cases(doc: BizDoc) -> list[dict[str, Any]]:
    return list((doc.result or {}).get("cases") or [])


class DecideIn(BaseModel):
    accept: list[int] = Field(default_factory=list, max_length=300)
    refuse: list[int] = Field(default_factory=list, max_length=300)
    content_hash: str = Field(min_length=1, max_length=64)  # the set as it was on screen


@router.post("/docstudio/docs/{doc_id}/assist/{run_id}/decide", response_model=DocOut)
def decide_assist(
    doc_id: int,
    run_id: int,
    body: DecideIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """All that is accepted goes into the set at once, or nothing when one of the cases changed."""
    ds.lock(session, _doc_for(session, principal, doc_id).business_project_id)
    doc = _editable(session, principal, doc_id)
    if doc.status not in EDITABLE:
        raise HTTPException(409, "bộ test case không ở trạng thái nháp")
    if body.content_hash != content_hash(doc):
        raise HTTPException(409, "bộ test case vừa được sửa: tải lại rồi quyết định")
    row = _latest(session, doc.id, lock=True)
    if row is None or row.id != run_id or row.status != "ready":
        raise HTTPException(409, "các đề xuất này không còn hiệu lực")
    open_ = {p["id"] for p in row.proposals if p["state"] == "open"}
    accept, refuse = set(body.accept) & open_, set(body.refuse) & open_
    if not accept | refuse or accept & refuse:
        raise HTTPException(422, "chọn đề xuất để chấp nhận hoặc bỏ")
    bp = doc.business_project_id
    items = kb.current_items(session, bp)
    current = kb.by_key(items)
    proposals, moved = _followed(session, row)
    result = dict(doc.result or {})
    try:
        after, clash = assist.apply(result, proposals, accept, CASES_MAX)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    if clash:
        raise HTTPException(409, f"{', '.join(clash)} đã được sửa sau khi AI đọc: bỏ đề xuất đó")
    known = {**(result.get("past_refs") or {}), **(doc.refs or {})}
    used = {r for c in after["cases"] for r in c["refs"]}
    lost = [r for r in used if r not in known and r not in current]
    if lost:
        raise HTTPException(409, "quy tắc của đề xuất không còn trong kho: nhờ AI lại")
    # A rule new to the set is held as the AI read it, not as it is now: changed since, the set
    # is stale.
    read = {
        moved.get(k, k): i["hash"]
        for k, i in kb.by_key(_version_items(session, bp, row.base_version)).items()
    }
    brought = {r for p in proposals if p["id"] in accept and p["case"] for r in p["case"]["refs"]}
    held = {**known, **{k: read[k] for k in brought if k in read and k not in (doc.refs or {})}}
    refs = {k: held.get(k) or current[k]["hash"] for k in used}
    row.proposals = [
        {**p, "state": "accepted" if p["id"] in accept else "refused"}
        if p["id"] in accept | refuse
        else p
        for p in proposals
    ]
    if all(p["state"] != "open" for p in row.proposals):
        row.status = "closed"
        if row.kind == "regen":
            # Each case on them was written again or looked at: they hold as the AI read them.
            for key in {moved.get(r, r) for r in row.rules} & set(refs) & set(read):
                refs[key] = read[key]
    if after["cases"] != _cases(doc) or refs != doc.refs:
        doc.result = {**after, "past_refs": {**known, **refs}}
        doc.refs = refs
        doc.status = "draft"
        doc.edited_by = principal.user_id
        approval.wrote(doc, principal.user_id)
        asked_of.settle(session, doc, principal.user_id)
    audit(
        session,
        principal.user_id,
        "docstudio.assist.decide",
        f"biz_doc:{doc.id}",
        business_project_id=bp,
        kind=row.kind,
        accepted=len(accept),
        refused=len(refuse),
    )
    session.commit()
    return _doc_out(session, settings, principal, doc, items)


def _version_items(session: Session, bp_id: int, number: int | None) -> list[dict[str, Any]]:
    row = session.scalar(
        select(BizVersion).where(
            BizVersion.business_project_id == bp_id, BizVersion.number == (number or 0)
        )
    )
    return list(row.items or []) if row is not None else []


BUSY = "câu hỏi này đang được xử lý ở nơi khác; thử lại sau ít giây"


# -- questions -------------------------------------------------------------------------------------


class QuestionOut(BaseModel):
    id: int | None  # None: nobody was asked yet
    case_id: int | None
    text: str
    assignee: str | None = None
    assignee_id: int | None = None
    task_key: str | None = None
    task_url: str | None = None
    answer: str | None = None
    answered_by: str | None = None
    open: bool = True
    can_answer: bool = False


class QuestionsOut(BaseModel):
    questions: list[QuestionOut]
    people: list[dict[str, Any]]  # who may be asked
    can_ask: bool


@router.get("/docstudio/docs/{doc_id}/questions", response_model=QuestionsOut)
def questions(doc_id: int, principal: CurrentPrincipal, session: SessionDep) -> QuestionsOut:
    """What the document leaves open, whoever was asked, and what was answered."""
    return _questions(session, principal, _doc_for(session, principal, doc_id))


def _questions(session: Session, principal: Principal, doc: BizDoc) -> QuestionsOut:
    bp = doc.business_project_id
    rows = list(
        session.scalars(
            select(BizQuestion).where(BizQuestion.doc_id == doc.id).order_by(BizQuestion.id)
        )
    )
    ids = {i for r in rows for i in (r.assignee_id, r.answered_by) if i}
    names = {u.id: _name(u) for u in session.scalars(select(User).where(User.id.in_(ids)))}
    drafts = ds.may(principal, "docstudio.draft", bp)
    live = {(r.case_id, r.text): r for r in rows if r.answered_at is None}
    there = [] if doc.imported else gate.open_questions(doc.body, _cases(doc))
    out = []
    for case_id, text in there:
        r = live.get((case_id, text))
        mine = drafts or (r is not None and r.assignee_id == principal.user_id)
        out.append(
            QuestionOut(
                id=r.id if r else None,
                case_id=case_id,
                text=text,
                assignee_id=r.assignee_id if r else None,
                assignee=names.get(r.assignee_id or 0) if r else None,
                task_key=r.task_key if r else None,
                task_url=r.task_url if r else None,
                can_answer=mine and doc.status in EDITABLE,
            )
        )
    out += [
        QuestionOut(
            id=r.id,
            case_id=r.case_id,
            text=r.text,
            assignee_id=r.assignee_id,
            assignee=names.get(r.assignee_id or 0),
            task_key=r.task_key,
            task_url=r.task_url,
            answer=r.answer,
            answered_by=names.get(r.answered_by or 0),
            open=False,
        )
        for r in rows
        if r.answered_at is not None
    ]
    may_ask = drafts and doc.status in EDITABLE
    return QuestionsOut(
        questions=out,
        people=[{"id": u.id, "name": _name(u)} for u in ts.people(session, bp)] if may_ask else [],
        can_ask=may_ask,
    )


class AskIn(BaseModel):
    case_id: int | None = None
    text: str = Field(max_length=4_000)
    assignee_id: int


@router.post("/docstudio/docs/{doc_id}/questions", response_model=QuestionsOut)
def ask_question(
    doc_id: int,
    body: AskIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> QuestionsOut:
    """Gives an open question to somebody of the dự án, or to somebody else than before."""
    doc = _editable(session, principal, doc_id)
    _written_here(doc)
    if doc.status not in EDITABLE:
        raise HTTPException(409, "chỉ giao câu hỏi của bản nháp")
    asked = (body.case_id, " ".join(body.text.split()))
    if asked not in gate.open_questions(doc.body, _cases(doc)):
        raise HTTPException(409, "câu hỏi này không còn trong tài liệu")
    if body.assignee_id not in {u.id for u in ts.people(session, doc.business_project_id)}:
        raise HTTPException(422, "người được hỏi không thuộc dự án")
    if not ds.may_view(
        load_principal(session, body.assignee_id, settings), doc.business_project_id
    ):
        raise HTTPException(422, "người này chưa có quyền xem DocStudio của dự án")
    row = session.scalar(
        select(BizQuestion).where(
            BizQuestion.doc_id == doc.id,
            BizQuestion.case_id.is_not_distinct_from(asked[0]),
            BizQuestion.text == asked[1],
            BizQuestion.answered_at.is_(None),
        )
    )
    if row is None:
        row = BizQuestion(doc_id=doc.id, case_id=asked[0], text=asked[1])
        session.add(row)
    row.assignee_id, row.asked_by = body.assignee_id, principal.user_id
    session.flush()
    notify(
        session,
        [body.assignee_id],
        kind="docstudio.question",
        title=f"Bạn được hỏi về “{doc.title}”",
        body=asked[1][:300] or None,
        link=approval.link(doc),
        actor_id=principal.user_id,
        ref=f"biz_question:{row.id}",
    )
    audit(
        session,
        principal.user_id,
        "docstudio.question.ask",
        f"biz_doc:{doc.id}",
        business_project_id=doc.business_project_id,
        question=row.id,
        assignee=body.assignee_id,
    )
    session.commit()
    return _questions(session, principal, doc)


class AnswerIn(BaseModel):
    case_id: int | None = None
    text: str = Field(max_length=4_000)
    answer: str = Field(min_length=1, max_length=1_000)


@router.post("/docstudio/docs/{doc_id}/questions/answer", response_model=DocOut)
@busy_as_409(BUSY)
def answer_question(
    doc_id: int,
    body: AnswerIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """The answer takes the place of the question in the document. By whoever was asked, or a
    writer; the one asked does not become a writer of the document by answering."""
    doc = _doc_for(session, principal, doc_id)
    short_lock_wait(session)
    session.refresh(doc, with_for_update=True)
    session.refresh(doc, ["body", "result", "case_review"])
    _written_here(doc)
    case_id, text = body.case_id, " ".join(body.text.split())
    row = session.scalar(
        select(BizQuestion)
        .where(
            BizQuestion.doc_id == doc.id,
            BizQuestion.case_id.is_not_distinct_from(case_id),
            BizQuestion.text == text,
            BizQuestion.answered_at.is_(None),
        )
        .with_for_update()
    )
    writes = ds.may(principal, "docstudio.draft", doc.business_project_id)
    if not writes and (row is None or row.assignee_id != principal.user_id):
        raise HTTPException(403, "câu hỏi này không giao cho bạn")
    if doc.status not in EDITABLE:
        raise HTTPException(409, "tài liệu đang chờ duyệt hoặc đã duyệt: chưa điền được")
    if (case_id, text) not in gate.open_questions(doc.body, _cases(doc)):
        raise HTTPException(409, "câu hỏi này không còn trong tài liệu")
    answer = kb.clean_text(body.answer, 1_000)
    if not answer or gate.OPEN.search(answer):
        raise HTTPException(422, "cần câu trả lời")
    if case_id is None:
        doc.body = gate.answered(doc.body or "", text, answer)
    else:
        cases = [
            gate.answered_case(c, text, answer) if c["id"] == case_id else c for c in _cases(doc)
        ]
        doc.result = {**(doc.result or {}), "cases": cases}
    if row is None:
        row = BizQuestion(doc_id=doc.id, case_id=case_id, text=text, asked_by=principal.user_id)
        session.add(row)
    row.answer, row.answered_by = answer, principal.user_id
    row.answered_at = datetime.now(UTC)
    doc.status = "draft"
    if writes:
        doc.edited_by = principal.user_id
        approval.wrote(doc, principal.user_id)
    session.flush()
    notify(
        session,
        [row.asked_by],
        kind="docstudio.question",
        title=f"Đã có câu trả lời trong “{doc.title}”",
        body=answer[:300],
        link=approval.link(doc),
        tone="good",
        actor_id=principal.user_id,
        ref=f"biz_question:{row.id}",
    )
    audit(
        session,
        principal.user_id,
        "docstudio.question.answer",
        f"biz_doc:{doc.id}",
        business_project_id=doc.business_project_id,
        question=row.id,
    )
    session.commit()
    return _doc_out(session, settings, principal, doc)


@router.post("/docstudio/docs/{doc_id}/questions/{question_id}/task", response_model=QuestionsOut)
@busy_as_409(BUSY)
def question_task(
    doc_id: int,
    question_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    box: BoxDep,
    factory: FactoryDep,
) -> QuestionsOut:
    """A task for the question: where the dự án keeps its tasks, CodePulse or Jira."""
    doc = _doc_for(session, principal, doc_id)
    bp = doc.business_project_id
    if not ds.may(principal, "docstudio.draft", bp):
        raise ds.denied("docstudio.draft")
    short_lock_wait(session)
    # Locked while Jira answers: a second click finds the task, it does not make another.
    row = session.get(BizQuestion, question_id, with_for_update=True, populate_existing=True)
    if row is None or row.doc_id != doc.id or row.answered_at is not None:
        raise HTTPException(404, "câu hỏi không còn")
    if row.task_key:
        raise HTTPException(409, f"câu hỏi đã có task {row.task_key}")
    where = f"TC-{row.case_id} của " if row.case_id is not None else ""
    title = f"Trả lời câu hỏi: {row.text or 'cần bổ sung'}"[:250]
    text = (
        f"Câu hỏi mở ở {where}“{doc.title}”:\n{row.text}\n\n"
        f"Trả lời tại: {settings.dashboard_url.rstrip('/')}{approval.link(doc)}"
    )
    space = session.get(TaskSpace, bp)
    if space is not None:
        if not ts.can_create(principal, bp):
            raise HTTPException(403, "bạn không tạo được task ở dự án này")
        other = row.assignee_id if row.assignee_id != principal.user_id else None
        to = row.assignee_id if other is None or ts.can_assign_new(principal, bp) else None
        data = {"type": "task", "title": title, "description": text, "assignee_id": to}
        task = ts.create_task(session, space, data, principal.user_id)
        row.task_key, row.task_url = task.key, f"/tasks/{task.key}"
    else:
        if sw.is_retired(session, bp):
            raise HTTPException(409, "dự án đã ngừng dùng Jira")
        conn = connection(session, settings, box)
        if not conn.write_enabled:
            raise HTTPException(409, WRITE_OFF)
        if not conn.configured:
            raise HTTPException(409, NOT_CONFIGURED)
        project = bugs.project_settings(session, bp).jira_project_key
        if not project:
            raise HTTPException(422, NO_PROJECT)
        fields = {
            "project": {"key": project},
            "summary": title,
            "issuetype": {"name": "Task"},
            "description": text,
        }

        def work(api: BugApi) -> tuple[str, str]:
            key = str(api.create_issue(fields).get("key") or "")
            if not bugs.ISSUE_KEY.match(key):
                raise JiraError(None, "Jira không trả về mã issue")
            return key, api.browse_url(key)

        row.task_key, row.task_url = _jira_call(conn, factory, work)
    audit(
        session,
        principal.user_id,
        "docstudio.question.task",
        f"biz_doc:{doc.id}",
        business_project_id=bp,
        question=row.id,
        key=row.task_key,
    )
    session.commit()
    return _questions(session, principal, doc)
