"""AI on test cases (docs/specs/30 §6-§8.2): ask for cases written from sources, a review of a
suite, or the cases a merge request calls for; follow the run; add what it proposes.

Who: whoever may edit the dự án's test cases (`docs.edit`). Limits: RUNS_PER_DAY a person
(retries count), ACTIVE_PER_USER at once, and the month's LLM budget.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from rq import Queue
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin_settings import monthly_budget_usd
from app.api.audit import audit
from app.api.deps import get_queue, get_session
from app.api.routers.doc_drafts import FileIn
from app.api.routers.project_docs import _iso
from app.api.routers.testcases import CaseFields, CaseOut, case_outs
from app.api.security import CurrentPrincipal, Principal
from app.assistant import importers
from app.config import Settings, get_settings
from app.docs import service as docs
from app.docs import synthesis
from app.docstudio import kb, trace
from app.docstudio import service as ds
from app.models import (
    AuditLog,
    BizDoc,
    MergeRequest,
    Project,
    ProjectDocument,
    TestAiRun,
    TestCase,
    TestSection,
    TestSuite,
    User,
)
from app.testcases import ai, approval, content
from app.testcases import bulk as bulk_ops
from app.testcases import fields as tf
from app.testcases import links as tl
from app.testcases import service as tc
from app.testcases import sources as origin
from app.workers.knowledge_jobs import month_spend_usd
from app.workers.queues import review_queue

router = APIRouter(tags=["testcases"])
SessionDep = Annotated[Session, Depends(get_session)]
QueueDep = Annotated[Queue, Depends(get_queue)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
LIST_DAYS = 14


AiKind = Literal["generate", "audit", "impact", "links", "duplicates", "convert"]


class StudioPick(BaseModel):
    """§16: a DocStudio BRD / SRS; `sections` are paths of its outline (none: the whole text)."""

    id: int
    sections: list[Annotated[str, Field(max_length=1_000)]] = Field(
        default_factory=list, max_length=origin.SECTIONS_MAX
    )


class RunIn(BaseModel):
    kind: AiKind
    business_project_id: int
    suite_id: int | None = None
    section_id: int | None = None  # links: only the cases of this section (and below)
    merge_request_id: int | None = None
    # generate: add the dự án's documents naming the Jira keys asked for (§15.2 G2).
    auto_docs: bool = False
    doc_ids: list[int] = Field(default_factory=list, max_length=ai.MAX_SOURCES)
    # §16: DocStudio documents, and business items (modules, functions) of the approved knowledge.
    biz_docs: list[StudioPick] = Field(default_factory=list, max_length=ai.MAX_SOURCES)
    kb_scope: list[Annotated[str, Field(max_length=400)]] = Field(
        default_factory=list, max_length=origin.SCOPE_MAX
    )
    jira_keys: list[str] = Field(default_factory=list, max_length=ai.MAX_JIRA)
    urls: list[str] = Field(default_factory=list, max_length=ai.MAX_SOURCES)
    files: list[FileIn] = Field(default_factory=list, max_length=ai.MAX_SOURCES)
    instruction: str | None = Field(default=None, max_length=ai.INSTRUCTION_MAX)
    count: int = Field(default=ai.DEFAULT_COUNT, ge=1, le=ai.MAX_COUNT)
    # convert (§15.12 G8): the cases of the suite to rewrite, and which way.
    case_ids: list[int] = Field(default_factory=list, max_length=ai.CONVERT_MAX_CASES)
    direction: Literal["to_bdd", "to_steps"] | None = None


class RunOut(BaseModel):
    id: int
    kind: str
    business_project_id: int
    suite_id: int | None
    suite_name: str | None
    merge_request_id: int | None
    mr_label: str | None
    status: str
    running: bool
    error: str | None
    input: dict[str, Any]
    sources: list[dict[str, Any]] | None
    result: dict[str, Any] | None
    model: str | None
    cost_usd: float | None
    applied_count: int | None
    created_at: str | None
    finished_at: str | None


class RunList(BaseModel):
    runs: list[RunOut]
    per_day: int
    used_today: int
    max_sources: int
    max_count: int


class ApplyItem(CaseFields):
    index: int = Field(ge=0, le=ai.MAX_PROPOSED)
    # The proposal's section path edited ("A > B"; "" = the suite's root); its folders are made.
    section: str | None = Field(default=None, max_length=1_000)


class ApplyIn(BaseModel):
    items: list[ApplyItem] = Field(min_length=1, max_length=ai.MAX_PROPOSED)
    suite_id: int | None = None  # where they go (the run's suite by default)
    status: Literal["draft", "approved"] = "draft"


class ApplyOut(BaseModel):
    added: list[CaseOut]


def _hide_studio(
    data: dict[str, Any], sources: list[dict[str, Any]] | None, result: dict[str, Any] | None
) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None]:
    """§16.2: for someone who may not read DocStudio, a run does not name what of it was read
    (its titles are also in the warnings)."""
    hidden = [s for s in sources or [] if str(s.get("via", "")).startswith("docstudio")]
    if not hidden and not data.get("biz_docs") and not data.get("kb_scope"):
        return sources, result
    data.pop("biz_docs", None)
    data.pop("kb_scope", None)
    shown = [
        {
            "n": s.get("n"),
            "via": s["via"],
            "chars": s.get("chars"),
            "title": "Nguồn DocStudio",
            "error": "không đọc được" if s.get("error") else None,
        }
        if s in hidden
        else s
        for s in sources or []
    ]
    if result and result.get("warnings"):
        result = {**result, "warnings": ["Có nguồn không đọc được hoặc quá dài."]}
    return shown if sources is not None else None, result


def _out(session: Session, principal: Principal, run: TestAiRun, now: datetime) -> RunOut:
    suite = session.get(TestSuite, run.suite_id) if run.suite_id else None
    mr = session.get(MergeRequest, run.merge_request_id) if run.merge_request_id else None
    data = dict(run.input or {})
    # The texts of pasted sources are not sent back: their names are enough.
    data["files"] = [
        {"name": f.get("name"), "kind": f.get("kind")} for f in data.get("files") or []
    ]
    sources, result, error = run.sources, run.result, run.error
    if not ds.may_view(principal, run.business_project_id):
        shown, result = _hide_studio(data, sources, result)
        if shown is not sources and error:
            error = "Lượt AI bị lỗi."
        sources = shown
    return RunOut(
        id=run.id,
        kind=run.kind,
        business_project_id=run.business_project_id,
        suite_id=run.suite_id,
        suite_name=suite.name if suite else None,
        merge_request_id=run.merge_request_id,
        mr_label=f"!{mr.iid} {mr.title or ''}".strip() if mr else None,
        status=run.status,
        running=ai.running(run, now),
        error=error,
        input=data,
        sources=sources,
        result=result,
        model=run.model,
        cost_usd=run.cost_usd,
        applied_count=run.applied_count,
        created_at=_iso(run.created_at),
        finished_at=_iso(run.finished_at),
    )


def _may_use(principal: Principal, kind: str, bp_id: int) -> bool:
    """AI on testcases is tests.ai; the impact analysis of a merge request (§15.3) is tests.mr_ai
    on its own (it picks the tests to run, it designs no case). docs/specs/21 §18: both were
    split off tests.edit / tests.manage. Applying what the AI wrote still needs tests.edit."""
    if kind == "impact":
        return tc.may(principal, "tests.mr_ai", bp_id)
    return tc.may(principal, "tests.ai", bp_id)


def _run(session: Session, principal: Principal, run_id: int, *, lock: bool = False) -> TestAiRun:
    run = session.get(TestAiRun, run_id)
    if run is None or not tc.may_view(principal, run.business_project_id):
        raise HTTPException(404, "không tìm thấy lượt AI")
    if not _may_use(principal, run.kind, run.business_project_id):
        raise HTTPException(403, "bạn không có quyền sửa testcase của dự án này")
    if lock:  # only once the caller may use it: a refused caller takes no row lock
        locked = session.scalars(
            select(TestAiRun)
            .where(TestAiRun.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()
        if locked is None:
            raise HTTPException(404, "không tìm thấy lượt AI")
        run = locked
    return run


def _used_today(session: Session, user_id: int, now: datetime) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == ai.REQUEST_ACTION,
                AuditLog.actor_user_id == user_id,
                AuditLog.at >= now - timedelta(days=1),
            )
        )
        or 0
    )


def _check_limits(
    session: Session, principal: Principal, settings: Settings, now: datetime
) -> None:
    session.get(User, principal.user_id, with_for_update=True)
    if _used_today(session, principal.user_id, now) >= ai.RUNS_PER_DAY:
        raise HTTPException(429, f"đã dùng {ai.RUNS_PER_DAY} lượt AI testcase trong 24 giờ")
    mine = session.scalars(
        select(TestAiRun).where(
            TestAiRun.created_by == principal.user_id, TestAiRun.status.in_(ai.ACTIVE)
        )
    ).all()
    if sum(1 for r in mine if ai.running(r, now)) >= ai.ACTIVE_PER_USER:
        raise HTTPException(
            429, f"đang có {ai.ACTIVE_PER_USER} lượt AI đang chạy; đợi xong rồi thử tiếp"
        )
    budget = monthly_budget_usd(session, settings)
    if budget > 0 and month_spend_usd(session) >= budget:
        raise HTTPException(409, "đã dùng hết ngân sách LLM của tháng")


def _enqueue(session: Session, queue: Queue, run: TestAiRun) -> None:
    try:
        review_queue(queue, asked=True, bp_id=run.business_project_id).enqueue(
            "app.testcases.ai.ai_job",
            run.id,
            run.requested_at.isoformat(),
            job_id=f"test-ai-{run.id}-{int(run.requested_at.timestamp() * 1000)}",
            job_timeout=ai.JOB_TIMEOUT_S,
        )
    except Exception:
        run.status = "failed"
        run.error = "Không xếp hàng được; thử lại."
        run.finished_at = datetime.now(UTC)
        session.commit()
        raise HTTPException(503, "could not queue the AI run") from None


@router.get("/testcases/ai", response_model=RunList)
def list_runs(
    principal: CurrentPrincipal,
    session: SessionDep,
    business_project_id: int,
    kind: AiKind | None = None,
    suite_id: int | None = None,
) -> RunList:
    bp = tc.project_for(session, principal, business_project_id)
    editor = tc.may(principal, "tests.ai", bp.id)
    if not editor and not (kind in (None, "impact") and tc.may(principal, "tests.mr_ai", bp.id)):
        raise tc.denied("tests.ai")
    now = datetime.now(UTC)
    query = (
        select(TestAiRun)
        .where(
            TestAiRun.business_project_id == bp.id,
            TestAiRun.status.in_(("queued", "fetching", "writing", "ready", "failed"))
            | (
                (TestAiRun.status == "applied")
                & (TestAiRun.created_at >= now - timedelta(days=LIST_DAYS))
            ),
        )
        .order_by(TestAiRun.created_at.desc())
        .limit(30)
    )
    if kind:
        query = query.where(TestAiRun.kind == kind)
    if not editor:  # tests.mr_ai alone: the impact analyses only
        query = query.where(TestAiRun.kind == "impact")
    if suite_id is not None:
        query = query.where(TestAiRun.suite_id == suite_id)
    return RunList(
        runs=[_out(session, principal, r, now) for r in session.scalars(query)],
        per_day=ai.RUNS_PER_DAY,
        used_today=_used_today(session, principal.user_id, now),
        max_sources=ai.MAX_SOURCES,
        max_count=ai.MAX_COUNT,
    )


@router.post("/testcases/ai", response_model=RunOut, status_code=201)
def create_run(
    body: RunIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
) -> RunOut:
    # Impact (§15.3) is tests.mr_ai on its own (checked below); every other kind is tests.ai.
    bp = tc.project_for(
        session,
        principal,
        body.business_project_id,
        need=None if body.kind == "impact" else "tests.ai",
    )
    data: dict[str, Any] = {"instruction": (body.instruction or "").strip() or None}
    suite_id = mr_id = None
    if body.kind in ("generate", "audit", "links", "duplicates", "convert"):
        if body.suite_id is None:
            raise HTTPException(422, "chọn bộ testcase")
        suite = tc.suite_for(session, principal, body.suite_id, need="tests.ai")
        if bp.id not in tc.projects_of(session, suite):
            raise HTTPException(422, "bộ testcase không thuộc dự án này")
        suite_id = suite.id
    if body.kind == "convert":
        if body.direction is None:
            raise HTTPException(422, "chọn chiều chuyển đổi (to_bdd hoặc to_steps)")
        wanted = list(dict.fromkeys(body.case_ids))
        if not wanted:
            raise HTTPException(422, "chọn testcase cần chuyển đổi")
        in_suite = set(
            session.scalars(
                select(TestCase.id).where(TestCase.id.in_(wanted), TestCase.suite_id == suite_id)
            )
        )
        if in_suite != set(wanted):
            raise HTTPException(422, "có testcase không thuộc bộ testcase này")
        data |= {"case_ids": wanted, "direction": body.direction}
    if body.kind == "links" and body.section_id is not None:
        section = session.get(TestSection, body.section_id)
        if section is None or section.suite_id != suite_id:
            raise HTTPException(422, "thư mục không thuộc bộ testcase này")
        data["section_id"] = section.id
    if body.kind == "generate":
        ds.llm_allowed(session, bp.id)  # §16: the same door as DocStudio's own generation
        biz_docs = list({p.id: p for p in body.biz_docs}.values())
        scope = list(dict.fromkeys(body.kb_scope))
        _check_studio(session, principal, bp.id, [p.id for p in biz_docs], scope)
        studio = len(biz_docs) + (1 if scope else 0)
        keys = tc.jira_keys(body.jira_keys)
        if body.auto_docs and keys:
            # The reverse way (§15.2 G2): an uncovered issue and the documents naming it.
            taken = len(body.doc_ids) + studio + len(body.files) + len(body.urls)
            room = ai.MAX_SOURCES - taken - 1
            found = [
                session.get(ProjectDocument, d.id)
                for d in tl.documents_mentioning(session, bp.id, keys)
                if d.id not in body.doc_ids
            ]
            picked = [
                d.id for d in found if d is not None and docs.may_view_doc(session, principal, d)
            ]
            body.doc_ids = [*body.doc_ids, *picked[: max(room, 0)]]
        try:
            urls = (
                synthesis.clean_urls(
                    body.urls, files=len(body.files) + len(body.doc_ids) + studio + 1
                )
                if body.urls
                else []
            )
        except synthesis.LinkError as exc:
            raise HTTPException(422, str(exc)) from None
        count = len(urls) + len(body.files) + len(body.doc_ids) + studio + (1 if keys else 0)
        if count == 0:
            raise HTTPException(422, "chọn ít nhất một nguồn: tài liệu, Jira, link hoặc văn bản")
        if count > ai.MAX_SOURCES:
            raise HTTPException(422, f"tối đa {ai.MAX_SOURCES} nguồn mỗi lần (Jira tính là một)")
        for doc_id in body.doc_ids:
            doc = docs.document_for(session, principal, doc_id)
            if bp.id not in docs.projects_of(session, doc):
                raise HTTPException(422, "tài liệu không thuộc dự án này")
        kinds = (*importers.DOCUMENT_KINDS, synthesis.PASTE_KIND)
        if any(f.kind not in kinds for f in body.files):
            raise HTTPException(422, "loại nguồn không hợp lệ")
        data |= {
            "doc_ids": list(dict.fromkeys(body.doc_ids)),
            "biz_docs": [p.model_dump() for p in biz_docs],
            "kb_scope": scope,
            "jira_keys": keys,
            "urls": urls,
            "files": [f.model_dump() for f in body.files],
            "count": body.count,
        }
    if body.kind == "impact":
        tc.require(principal, "tests.mr_ai", bp.id)
        mr = session.get(MergeRequest, body.merge_request_id) if body.merge_request_id else None
        repo = session.get(Project, mr.project_id) if mr and mr.project_id else None
        if mr is None or repo is None or repo.business_project_id != bp.id:
            raise HTTPException(422, "merge request không thuộc dự án này")
        if repo.allow_external_llm is False:
            raise HTTPException(409, "repo không cho phép gửi dữ liệu ra LLM ngoài")
        mr_id = mr.id
    now = datetime.now(UTC)
    _check_limits(session, principal, settings, now)
    run = TestAiRun(
        kind=body.kind,
        business_project_id=bp.id,
        suite_id=suite_id,
        merge_request_id=mr_id,
        input=data,
        status="queued",
        created_by=principal.user_id,
        created_at=now,
        requested_at=now,
        requested_by=principal.user_id,
    )
    session.add(run)
    session.flush()
    audit(
        session,
        principal.user_id,
        ai.REQUEST_ACTION,
        f"test_ai:{run.id}",
        kind=body.kind,
        business_project=bp.id,
        suite=suite_id,
        merge_request=mr_id,
    )
    session.commit()
    _enqueue(session, queue, run)
    return _out(session, principal, run, now)


class StudioDocOut(BaseModel):
    id: int
    kind: str
    title: str
    status: str
    stale: bool  # the business items it was written from changed since
    chars: int
    updated_at: str | None


class StudioItemOut(BaseModel):
    key: str
    kind: str
    title: str
    chars: int  # with everything under it, as sent to the model


class StudioOut(BaseModel):
    allowed: bool  # may read DocStudio in this dự án
    source_chars: int  # what the model reads of one source at most
    docs: list[StudioDocOut] = Field(default_factory=list)
    version: int | None = None
    items: list[StudioItemOut] = Field(default_factory=list)


STUDIO_LIST = 200


# Before /testcases/ai/{run_id}: "studio" is not a run.
@router.get("/testcases/ai/studio", response_model=StudioOut)
def studio_sources(
    principal: CurrentPrincipal, session: SessionDep, business_project_id: int
) -> StudioOut:
    """§16: what of DocStudio can be a source here: its BRD / SRS, and the modules and functions
    of the approved knowledge."""
    bp = tc.project_for(session, principal, business_project_id, need="tests.ai")
    if not ds.may_view(principal, bp.id):
        return StudioOut(allowed=False, source_chars=ai.DOC_CHARS)
    head = kb.current(session, bp.id)
    items = list(head.items or []) if head else []
    current = kb.by_key(items)
    rows = session.execute(
        select(
            BizDoc.id,
            BizDoc.kind,
            BizDoc.title,
            BizDoc.status,
            BizDoc.refs,
            BizDoc.updated_at,
            func.length(BizDoc.body).label("chars"),
        )
        .where(
            BizDoc.business_project_id == bp.id,
            BizDoc.kind.in_(origin.STUDIO_KINDS),
            BizDoc.replaced_by.is_(None),
            BizDoc.status.in_(origin.STUDIO_STATUSES),
        )
        .order_by(BizDoc.id.desc())
        .limit(STUDIO_LIST)
    )
    return StudioOut(
        allowed=True,
        source_chars=ai.DOC_CHARS,
        docs=[
            StudioDocOut(
                id=r.id,
                kind=r.kind,
                title=r.title,
                status=r.status,
                stale=trace.staleness(dict(r.refs or {}), current).stale,
                chars=r.chars or 0,
                updated_at=_iso(r.updated_at),
            )
            for r in rows
            if r.chars
        ],
        version=head.number if head else None,
        items=[
            StudioItemOut(
                key=i["key"],
                kind=i["kind"],
                title=i["title"],
                chars=sum(
                    len(j["title"]) + len(j["key"]) + len(j.get("body") or "") + 10
                    for j in items
                    if j["key"] == i["key"] or j["key"].startswith(i["key"] + "/")
                ),
            )
            for i in items
            if i["kind"] != "rule"
        ],
    )


@router.get("/testcases/ai/studio/{doc_id}/sections", response_model=list[dict[str, Any]])
def studio_sections(
    doc_id: int, principal: CurrentPrincipal, session: SessionDep
) -> list[dict[str, Any]]:
    """The sections of one BRD / SRS, to pick from when it is too long to send whole."""
    doc = session.get(BizDoc, doc_id)
    if (
        doc is None
        or doc.kind not in origin.STUDIO_KINDS
        or not ds.may_view(principal, doc.business_project_id)
    ):
        raise HTTPException(404, "không tìm thấy tài liệu DocStudio")
    return origin.outline(doc.body or "")


def _check_studio(
    session: Session, principal: Principal, bp_id: int, picks: list[int], scope: list[str]
) -> None:
    """§16: the asker reads DocStudio there, and what is chosen exists now."""
    if not picks and not scope:
        return
    if not ds.may_view(principal, bp_id):
        raise HTTPException(403, "bạn không có quyền xem DocStudio của dự án này")
    if picks:
        found = set(
            session.scalars(
                select(BizDoc.id).where(
                    BizDoc.id.in_(picks),
                    BizDoc.business_project_id == bp_id,
                    BizDoc.kind.in_(origin.STUDIO_KINDS),
                    BizDoc.replaced_by.is_(None),
                    BizDoc.status.in_(origin.STUDIO_STATUSES),
                )
            )
        )
        if found != set(picks):
            raise HTTPException(422, "có tài liệu DocStudio không còn hoặc không thuộc dự án này")
    if scope and set(scope) - set(kb.by_key(kb.current_items(session, bp_id))):
        raise HTTPException(422, "có module / chức năng không còn trong kho nghiệp vụ")


@router.get("/testcases/ai/{run_id}", response_model=RunOut)
def get_run(run_id: int, principal: CurrentPrincipal, session: SessionDep) -> RunOut:
    return _out(session, principal, _run(session, principal, run_id), datetime.now(UTC))


@router.post("/testcases/ai/{run_id}/retry", response_model=RunOut)
def retry_run(
    run_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
) -> RunOut:
    run = _run(session, principal, run_id, lock=True)
    now = datetime.now(UTC)
    if ai.running(run, now):
        raise HTTPException(409, "lượt AI đang chạy")
    if run.status in ("applied", "discarded"):
        raise HTTPException(409, "lượt AI đã dùng hoặc đã bỏ: tạo yêu cầu mới")
    if run.kind == "generate":
        data = run.input or {}
        ds.llm_allowed(session, run.business_project_id)
        _check_studio(
            session,
            principal,
            run.business_project_id,
            [int(p["id"]) for p in data.get("biz_docs") or []],
            list(data.get("kb_scope") or []),
        )
    _check_limits(session, principal, settings, now)
    run.status = "queued"
    run.error = run.model = None
    run.result = None
    run.sources = None
    run.cost_usd = None
    run.finished_at = run.started_at = None
    run.requested_at = now
    run.requested_by = principal.user_id
    audit(
        session,
        principal.user_id,
        ai.REQUEST_ACTION,
        f"test_ai:{run.id}",
        kind=run.kind,
        retry=True,
    )
    session.commit()
    _enqueue(session, queue, run)
    return _out(session, principal, run, now)


@router.post("/testcases/ai/{run_id}/apply", response_model=ApplyOut)
def apply_run(
    run_id: int, body: ApplyIn, principal: CurrentPrincipal, session: SessionDep
) -> ApplyOut:
    """Add the chosen proposals (edited on the screen if need be) to a suite."""
    run = _run(session, principal, run_id, lock=True)
    if run.status not in ("ready", "applied") or not run.result:
        raise HTTPException(409, "lượt AI chưa có kết quả")
    if run.kind == "links":
        raise HTTPException(422, "gợi ý liên kết áp dụng qua /apply-links")
    if run.kind == "duplicates":
        raise HTTPException(422, "testcase trùng áp dụng qua /apply-duplicates")
    if run.kind == "convert":
        raise HTTPException(422, "chuyển đổi áp dụng qua /apply-convert")
    proposals = (
        run.result.get("missing") if run.kind == "impact" else run.result.get("cases")
    ) or []
    suite_id = body.suite_id or run.suite_id
    if suite_id is None:
        raise HTTPException(422, "chọn bộ testcase nhận testcase mới")
    suite = tc.suite_for(session, principal, suite_id, edit=True)
    if run.business_project_id not in tc.projects_of(session, suite):
        raise HTTPException(422, "bộ testcase không thuộc dự án này")
    session.refresh(suite, with_for_update=True)  # one apply (and its folders) at a time
    # §15.9: "approved" needs tests.approve while the dự án's approval is on (403).
    status = (
        approval.guard_status(
            session,
            principal,
            suite.business_project_id,
            before=None,
            wanted=body.status,
            content_changed=False,
            suite=suite,
        )
        or "draft"
    )
    case_fields = tf.rows(session, suite.business_project_id, "case")
    folders: dict[tuple[int | None, str], int] = {}
    applied = set(run.result.get("applied") or [])
    added = []
    position = tc.next_position(session, suite.id)
    scope_items = origin.read_scope(session, run) if run.kind == "generate" else []
    for item in body.items:
        if item.index >= len(proposals) or item.index in applied:
            continue
        base = dict(proposals[item.index])
        base.update(item.model_dump(exclude={"index"}, exclude_none=True))
        base["status"] = status
        try:
            values = tc.clean(base)
            values.pop("code", None)
            if "section_id" not in values:
                values["section_id"] = content.section_for_path(
                    session, suite.id, str(base.get("section") or ""), folders
                )
            tc.check_refs(session, suite, values)
            # §15.8: the suite's dự án fields only, values checked; AI is not blocked by a
            # required field (its default fills it, if any).
            values["custom"] = tf.clean_custom(
                session,
                suite.business_project_id,
                "case",
                values.get("custom"),
                suite_id=suite.id,
                template=values.get("template") or "text",
                partial=False,
                enforce_required=False,
                defaults=True,
                fields=case_fields,
            )
        except tc.FieldError as exc:
            raise HTTPException(422, f"đề xuất {item.index + 1}: {exc}") from None
        case = tc.create(
            session,
            suite,
            values,
            user_id=principal.user_id,
            source="ai",
            position=position,
            fields=case_fields,
        )
        if run.kind == "generate":
            for source in origin.rows_for(run, proposals[item.index], scope_items):
                source.case_id = case.id
                session.add(source)
        position += 1
        applied.add(item.index)
        added.append(case)
    session.flush()
    if not added:
        raise HTTPException(409, "không có đề xuất nào mới để thêm")
    run.result = {**run.result, "applied": sorted(applied)}
    run.applied_count = len(applied)
    run.status = "applied"
    audit(
        session,
        principal.user_id,
        "testcase.ai.apply",
        f"test_ai:{run.id}",
        suite=suite.id,
        added=len(added),
    )
    session.commit()
    return ApplyOut(added=case_outs(session, added))


class LinkItem(BaseModel):
    id: int  # the case
    jira_keys: list[str] = Field(default_factory=list, max_length=tc.LIST_MAX)
    code_paths: list[str] = Field(default_factory=list, max_length=tc.LIST_MAX)


class LinksIn(BaseModel):
    # The accepted suggestions (edited on the screen if need be): added to what each case has.
    items: list[LinkItem] = Field(min_length=1, max_length=ai.LINKS_MAX_CASES)


class LinksOut(BaseModel):
    changed: int
    cases: list[CaseOut]


@router.post("/testcases/ai/{run_id}/apply-links", response_model=LinksOut)
def apply_links(
    run_id: int, body: LinksIn, principal: CurrentPrincipal, session: SessionDep
) -> LinksOut:
    """Accept link suggestions in one go (§15.2 G2): each case changed through the editor's
    rules, so each gets a revision; a case outside the run's suggestions is refused."""
    run = _run(session, principal, run_id, lock=True)
    if run.kind != "links" or run.status not in ("ready", "applied") or not run.result:
        raise HTTPException(409, "lượt AI chưa có gợi ý liên kết")
    suggested = {i.get("id") for i in run.result.get("links") or [] if isinstance(i, dict)}
    wanted = {i.id: i for i in body.items}
    if set(wanted) - suggested:
        raise HTTPException(422, "có testcase không nằm trong gợi ý của lượt AI này")
    cases = list(
        session.scalars(
            select(TestCase).where(TestCase.id.in_(wanted)).order_by(TestCase.id).with_for_update()
        )
    )
    suites: dict[int, TestSuite] = {}
    changed: list[TestCase] = []
    for case in cases:
        suite = suites.get(case.suite_id) or tc.suite_for(
            session, principal, case.suite_id, edit=True
        )
        suites[suite.id] = suite
        item = wanted[case.id]
        try:
            values = tc.clean(
                {
                    "jira_keys": [*(case.jira_keys or []), *item.jira_keys],
                    "code_paths": [*(case.code_paths or []), *item.code_paths],
                },
                partial=True,
            )
            tc.check_refs(session, suite, values, current=case)
            if tc.change(session, case, values, user_id=principal.user_id, via="ai"):
                changed.append(case)
        except tc.FieldError as exc:
            raise HTTPException(422, f"{content.key('case', case.id)}: {exc}") from None
    done = set(run.result.get("applied") or []) | set(wanted)
    run.result = {**run.result, "applied": sorted(done)}
    run.applied_count = len(done)
    run.status = "applied"
    audit(
        session,
        principal.user_id,
        "testcase.ai.links",
        f"test_ai:{run.id}",
        changed=len(changed),
    )
    session.commit()
    return LinksOut(changed=len(changed), cases=case_outs(session, changed))


class DuplicateGroup(BaseModel):
    keep: int
    duplicates: list[int] = Field(min_length=1, max_length=100)


class DuplicatesIn(BaseModel):
    # The accepted groups (a group may be narrowed, or another of its cases kept).
    groups: list[DuplicateGroup] = Field(min_length=1, max_length=100)


class DuplicatesOut(BaseModel):
    changed: int
    batch_id: int | None


@router.post("/testcases/ai/{run_id}/apply-duplicates", response_model=DuplicatesOut)
def apply_duplicates(
    run_id: int, body: DuplicatesIn, principal: CurrentPrincipal, session: SessionDep
) -> DuplicatesOut:
    """§15.10: the chosen duplicates become obsolete (revision "ai"), as one bulk op that can be
    undone. Each group must be within one group the run proposed."""
    run = _run(session, principal, run_id, lock=True)
    if run.kind != "duplicates" or run.status not in ("ready", "applied") or not run.result:
        raise HTTPException(409, "lượt AI chưa có kết quả tìm trùng")
    group_of: dict[int, int] = {}
    for n, group in enumerate(run.result.get("groups") or []):
        if isinstance(group, dict):
            for case_id in [group.get("keep"), *(group.get("duplicates") or [])]:
                if isinstance(case_id, int):
                    group_of[case_id] = n
    wanted: list[int] = []
    for item in body.groups:
        home = group_of.get(item.keep)
        if home is None or any(group_of.get(d) != home for d in item.duplicates):
            raise HTTPException(422, "có testcase không nằm trong cùng nhóm trùng của lượt AI")
        if item.keep in item.duplicates:
            raise HTTPException(422, "testcase giữ lại không thể là bản trùng")
        wanted += [d for d in item.duplicates if d not in wanted]
    kept = {g.keep for g in body.groups}
    if kept & set(wanted):
        raise HTTPException(422, "testcase giữ lại không thể là bản trùng")
    cases = list(
        session.scalars(
            select(TestCase).where(TestCase.id.in_(wanted)).order_by(TestCase.id).with_for_update()
        )
    )
    suites: dict[int, TestSuite] = {}
    for case in cases:
        if case.suite_id != run.suite_id:
            raise HTTPException(409, f"{content.key('case', case.id)} đã chuyển sang bộ khác")
        if case.suite_id not in suites:
            suites[case.suite_id] = tc.suite_for(session, principal, case.suite_id, edit=True)
    got = bulk_ops.mark_obsolete(
        session,
        principal,
        cases,
        suites,
        summary=f"{bulk_ops.LABEL['duplicates']}: {len(cases)} testcase",
    )
    done = set(run.result.get("applied") or []) | set(wanted)
    run.result = {**run.result, "applied": sorted(done)}
    run.applied_count = len(done)
    run.status = "applied"
    audit(
        session,
        principal.user_id,
        "testcase.ai.duplicates",
        f"test_ai:{run.id}",
        changed=got.changed,
        batch=got.batch_id,
    )
    session.commit()
    return DuplicatesOut(changed=got.changed, batch_id=got.batch_id)


class ConvertIn(BaseModel):
    case_ids: list[int] = Field(min_length=1, max_length=ai.CONVERT_MAX_CASES)
    business_project_id: int | None = None  # sent by the screen; the run decides the dự án


class ConvertOut(BaseModel):
    changed: int
    batch_id: int | None


CONVERT_SUMMARY = "AI chuyển đổi"


@router.post("/testcases/ai/{run_id}/apply-convert", response_model=ConvertOut)
def apply_convert(
    run_id: int, body: ConvertIn, principal: CurrentPrincipal, session: SessionDep
) -> ConvertOut:
    """§15.12 G8: the chosen cases take their proposed form (template bdd with its scenario, or
    steps with their steps), each checked like an edit and kept as revision "ai"; one bulk op
    (kind "edit") undoes them all. An approved case whose content changes goes back to review
    under the dự án's approval rule."""
    run = _run(session, principal, run_id, lock=True)
    if run.kind != "convert" or run.status not in ("ready", "applied") or not run.result:
        raise HTTPException(409, "lượt AI chưa có kết quả chuyển đổi")
    proposals = {
        p.get("case_id"): p for p in run.result.get("proposals") or [] if isinstance(p, dict)
    }
    wanted = list(dict.fromkeys(body.case_ids))
    if set(wanted) - set(proposals):
        raise HTTPException(422, "có testcase không nằm trong đề xuất của lượt AI này")
    cases = list(
        session.scalars(
            select(TestCase).where(TestCase.id.in_(wanted)).order_by(TestCase.id).with_for_update()
        )
    )
    suites: dict[int, TestSuite] = {}
    values: dict[int, dict[str, Any]] = {}
    for case in cases:
        if case.suite_id != run.suite_id:
            raise HTTPException(409, f"{content.key('case', case.id)} đã chuyển sang bộ khác")
        if case.suite_id not in suites:
            suites[case.suite_id] = tc.suite_for(session, principal, case.suite_id, edit=True)
        proposal = proposals[case.id]
        raw = {
            k: proposal[k]
            for k in ("template", "bdd", "steps_list", "preconditions")
            if k in proposal
        }
        try:
            values[case.id] = tc.clean(raw, partial=True, current=case)
            tc.check_refs(session, suites[case.suite_id], values[case.id], current=case)
        except tc.FieldError as exc:
            raise HTTPException(422, f"{content.key('case', case.id)}: {exc}") from None
    before = bulk_ops.change_cases(
        session,
        principal,
        cases,
        suites,
        lambda case: values.get(case.id),
        via="ai",
        content_changed=True,
    )
    first = suites.get(run.suite_id or 0)
    op = bulk_ops.new_op(
        session,
        bp_id=first.business_project_id if first else run.business_project_id,
        user_id=principal.user_id,
        kind="edit",
        summary=f"{CONVERT_SUMMARY}: {len(before)} testcase",
        before=before,
    )
    done = set(run.result.get("applied") or []) | set(wanted)
    run.result = {**run.result, "applied": sorted(done)}
    run.applied_count = len(done)
    run.status = "applied"
    audit(
        session,
        principal.user_id,
        "testcase.ai.convert",
        f"test_ai:{run.id}",
        business_project_id=run.business_project_id,
        changed=len(before),
        batch=op.id if op else None,
    )
    session.commit()
    return ConvertOut(changed=len(before), batch_id=op.id if op else None)


@router.delete("/testcases/ai/{run_id}", status_code=204)
def discard_run(run_id: int, principal: CurrentPrincipal, session: SessionDep) -> None:
    run = _run(session, principal, run_id, lock=True)
    run.status = "discarded"
    run.finished_at = run.finished_at or datetime.now(UTC)
    input_ = dict(run.input or {})
    input_.pop("files", None)  # pasted texts are not kept once dropped
    run.input = input_
    session.commit()
