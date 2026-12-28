"""DocStudio (docs/specs/35): a dự án's versioned business knowledge, imports reviewed item by
item and approved into it, BRD / SRS / test cases / automation scripts generated from it,
approved, exported, pushed to Testcase or a merge request; traceability between them.

Who (§2): reading needs the dự án in one's view and `docs.view` or a DocStudio right there;
`docstudio.use` imports and generates; `docstudio.approve` approves, rolls back, pushes;
`docstudio.config` edits the templates and the automation repos.
"""

import hashlib
import io
import json
import logging
import re
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from rq import Queue
from sqlalchemy import Text, delete, func, or_, select, update
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, undefer
from starlette.concurrency import run_in_threadpool

from app.admin_settings import effective, monthly_budget_usd
from app.api.audit import audit
from app.api.deps import get_queue, get_secret_box, get_session
from app.api.routers.commands import get_command_queue
from app.api.routers.doc_drafts import FileIn, FileOut
from app.api.routers.project_docs import _convert, _file_name, _read_body
from app.api.security import CurrentPrincipal, Principal
from app.collector.clients import make_client
from app.collector.gitlab.client import GitLabError
from app.commands import catalog as command_catalog
from app.commands.jobs import job_id, job_timeout_s
from app.config import Settings, get_settings
from app.crypto import SecretBox
from app.docs import synthesis
from app.docstudio import (
    acceptance,
    ai,
    approval,
    automation,
    changes,
    exports,
    gate,
    impact,
    jobs,
    kb,
    library,
    live,
    moves,
    originals,
    plain,
    preview,
    questions,
    reading,
    shelf,
    templates,
    trace,
)
from app.docstudio import service as ds
from app.docstudio.docx import to_docx
from app.models import (
    BizAutomationTarget,
    BizCaseRun,
    BizChangeset,
    BizDoc,
    BizDocComment,
    BizImport,
    BizImportImage,
    BizSource,
    BizSourceFile,
    BizSourceVersion,
    BizTemplate,
    BizVersion,
    BusinessProject,
    CommandRun,
    Connection,
    Project,
    TestCase,
    TestCaseRevision,
    TestRunTest,
    TestSuite,
    User,
)
from app.models.docstudio import DOC_KINDS, DOC_OPEN, DOC_WRITTEN
from app.notifications.inbox import notify
from app.testcases import approval as tc_approval
from app.testcases import service as tc
from app.testcases import sources as case_sources
from app.workers.knowledge_jobs import month_spend_usd
from app.workers.queues import ASKED_REVIEW_QUEUE, review_queue

log = logging.getLogger(__name__)
router = APIRouter(tags=["docstudio"])
SessionDep = Annotated[Session, Depends(get_session)]
QueueDep = Annotated[Queue, Depends(get_queue)]
CommandQueueDep = Annotated[Queue, Depends(get_command_queue)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
BoxDep = Annotated[SecretBox, Depends(get_secret_box)]
REQUEST_TIMEOUT_S = 20.0
LIST_LIMIT = 100
LIST_MAX = 500
ZIP_MAX = 30
ZIP_BYTES = 60_000_000  # of the uploaded files put into one zip, held in memory
TemplateKind = Literal["brd", "srs", "testcases", "acceptance"]
MANY_GONE = 10  # items an import takes out of the knowledge: from here the approver says why
COMMAND_QUEUE = "commands"  # as get_command_queue
AUTOMATION_CHARS = 1_000_000  # of the knowledge given to a command as a file
CASE_TYPE = {k: v[1] for k, v in ai.CATEGORIES.items()}
FRAMEWORK_LABEL = {
    "selenium_testng": "Java Selenium / TestNG",
    "playwright_ts": "Playwright TypeScript",
    "appium_wdio": "Appium WebdriverIO",
}


# -- shapes ---------------------------------------------------------------------------------------


class ProjectRights(BaseModel):
    id: int
    name: str
    can_use: bool
    can_approve: bool
    # docs/specs/21 §18: every DocStudio right held over this dự án (docstudio.generate…).
    rights: list[str] = []
    version: int | None
    item_count: int


class ProjectsOut(BaseModel):
    projects: list[ProjectRights]
    can_config: bool


class KbOut(BaseModel):
    version: int | None
    created_at: datetime | None
    created_by: str | None
    note: str | None
    current: int | None
    items: list[dict[str, Any]]


class VersionOut(BaseModel):
    number: int
    item_count: int
    note: str | None
    import_id: int | None
    rollback_of: int | None
    created_by: str | None
    created_at: datetime


class CompareOut(BaseModel):
    a: int
    b: int
    added: int
    removed: int
    changed: int
    changes: list[dict[str, Any]]


# Not while the approver reads it (§12.3); an approved one through a revision (38 §5).
EDITABLE = ("draft", "returned")
EDIT_SITTING = timedelta(minutes=10)
CASES_MAX = ai.MAX_CASES * 2  # in one set


TEXT_KINDS = ("brd", "srs", "acceptance")  # a markdown text: edited whole, exported as docx / md


class RollbackIn(BaseModel):
    version: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=300)
    seen: int | None = Field(default=None, ge=1)  # the version the effect was shown for


class RuleIn(BaseModel):
    """§3.1: a rule written by hand, under a node of the tree or (none) for the whole dự án."""

    node_id: int | None = None
    code: str | None = Field(default=None, max_length=kb.CODE_MAX)
    title: str = Field(min_length=1, max_length=kb.TITLE_MAX)
    body: str = Field(default="", max_length=kb.BODY_MAX)


class ItemEditIn(BaseModel):
    """§3.1: `version` is the knowledge the person was looking at, refused when it moved on."""

    version: int = Field(ge=1)
    key: str = Field(min_length=1, max_length=400)
    title: str = Field(min_length=1, max_length=kb.TITLE_MAX)
    body: str = Field(max_length=kb.BODY_MAX)


class ImportIn(BaseModel):
    urls: list[str] = Field(default_factory=list, max_length=jobs.MAX_SOURCES)
    files: list[FileIn] = Field(default_factory=list, max_length=jobs.MAX_SOURCES)
    # Screenshots uploaded with POST /docstudio/{bp}/images, in the order given.
    image_ids: list[int] = Field(default_factory=list, max_length=jobs.MAX_SOURCES)
    instruction: str | None = Field(default=None, max_length=ai.INSTRUCTION_MAX)


class ImportBrief(BaseModel):
    id: int
    status: str
    ai: bool  # read by a model, or each source put in whole (§12)
    place: str | None  # where it was pushed from: common, or a module / function (`node_id`)
    node_id: int | None
    packages: dict[str, int]  # §12.5: total, applied, returned
    summary: str | None
    sources: list[dict[str, Any]]
    counts: dict[str, int]
    base_version: int | None
    applied_version: int | None
    error: str | None
    requested_by: str | None
    requested_at: datetime
    submitted_by: str | None
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    running: bool
    can_discard: bool


class WorkOut(BaseModel):
    kind: str  # import | doc | source
    id: int  # of the import, the document or the source
    state: str  # waiting | working | lost | unknown
    ahead: int | None  # waiting: how many jobs before it in its queue
    beat_at: datetime | None  # working: its worker's last sign of life
    served: bool | None  # waiting: False when no worker is up to take it
    step: str  # queued | reading | ai | command
    done: int
    total: int
    names: list[str]
    items: int
    since: datetime  # of this step
    requested_at: datetime


class WorkListOut(BaseModel):
    now: datetime
    work: list[WorkOut]


class DiscardIn(BaseModel):
    """§12.9: `items` also takes out of the knowledge what the import added to it."""

    items: bool = False


class ImportsDiscard(DiscardIn):
    ids: list[int] = Field(min_length=1, max_length=LIST_LIMIT)


class ItemsDeleteIn(BaseModel):
    """§12.9: several items out at once; `version` is the knowledge the person was looking at."""

    version: int = Field(ge=1)
    keys: list[str] = Field(min_length=1, max_length=5000)


class ImpactIn(BaseModel):
    """docs/specs/38 §3: of items to take out (with all inside them), of going back to a version,
    or of taking out what sources or imports put there."""

    keys: list[str] = Field(default_factory=list, max_length=5000)
    version: int | None = Field(default=None, ge=1)
    sources: list[int] = Field(default_factory=list, max_length=1000)
    imports: list[int] = Field(default_factory=list, max_length=1000)
    draft: bool = False  # the keys are those of the person's own change set (38 §4)


class ImportOut(ImportBrief):
    items: list[dict[str, Any]]
    warnings: list[str]
    current_version: int | None
    can_edit: bool
    can_decide: bool
    model: str | None
    cost_usd: float | None
    # 38 §12: its uploaded documents, each with the documents it is in the library
    documents: list[dict[str, Any]]


class ItemChoice(BaseModel):
    id: int
    decision: Literal["approve", "skip"] | None = None
    label: Literal["new", "changed", "duplicate", "conflict"] | None = None
    resolution: Literal["keep_old", "take_new", "edited"] | None = None
    body: str | None = Field(default=None, max_length=kb.BODY_MAX)


class ItemsIn(BaseModel):
    items: list[ItemChoice] = Field(max_length=ai.MAX_ITEMS)


class DecideIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class PackagesIn(DecideIn):
    # §12.5: the modules (first part of an item's key) this answer is for; none = every one left.
    modules: list[str] | None = Field(default=None, min_length=1, max_length=200)


class ApproveDocIn(BaseModel):
    # The content the approver read (DocOut.content_hash): a change since then is refused.
    content_hash: str = Field(min_length=1, max_length=64)
    # Needed when something is still open (DocOut.blockers); kept and audited.
    reason: str | None = Field(default=None, min_length=3, max_length=1000)


class CaseOptions(BaseModel):
    """docs/specs/38 §10: what a set written by a model is asked for."""

    techniques: list[Literal["equivalence", "boundary", "decision", "state"]] = Field(
        default_factory=list, max_length=4
    )
    types: list[
        Literal["functional", "negative", "boundary", "uiux", "security", "performance"]
    ] = Field(default_factory=list, max_length=6)
    per_rule: int = Field(default=1, ge=1, le=10)
    language: Literal["vi", "en"] = "vi"


class DocIn(BaseModel):
    kind: Literal["brd", "srs", "testcases", "automation", "acceptance"]
    scope: list[str] = Field(default_factory=list, max_length=200)
    parent_id: int | None = None
    instruction: str | None = Field(default=None, max_length=ai.INSTRUCTION_MAX)
    target_id: int | None = None
    title: str | None = Field(default=None, max_length=200)
    # §12: without it a BRD / SRS / test case set is the template filled from the knowledge.
    ai: bool = False
    case_form: Literal["text", "steps"] | None = None  # §12.7, of a test case set
    case_options: CaseOptions | None = None  # 38 §10, of a set written by a model


class DocBrief(BaseModel):
    id: int
    kind: str
    title: str
    status: str
    by_ai: bool
    case_form: str | None  # §12.7: text | steps, of a test case set
    scope: list[str]
    parent_id: int | None
    base_version: int | None
    stale: bool
    stale_keys: list[str]
    cases: int | None
    files: int | None
    error: str | None
    requested_by: str | None
    requested_at: datetime
    approved_by: str | None
    approved_at: datetime | None
    mr_url: str | None
    suite_id: int | None
    running: bool
    revision_of: int | None  # 38 §5: the approved document this one is to replace
    replaced_by: int | None  # the one approved in its place
    imported: bool  # 38 §11: uploaded, not written here


class DocOut(DocBrief):
    # Of an uploaded one: {version_id, source_id, number, file, size, original, newer}
    upload: dict[str, Any] | None
    can_place: bool
    body: str | None
    result: dict[str, Any] | None
    warnings: list[str]
    refs: dict[str, str]
    instruction: str | None
    target: dict[str, Any] | None
    command_run_id: int | None
    mr_branch: str | None
    content_hash: str
    case_ids: list[int]
    comments: list[dict[str, Any]]
    can_comment: bool
    can_edit: bool
    can_approve: bool
    can_submit: bool  # §12.3: to the approver
    can_withdraw: bool  # back from the approver, to change it
    can_return: bool  # the approver sends it back with a reason
    can_clone: bool  # a new draft of an approved document, which stays as it is
    # 38 §5: what keeps it from being approved, [{code, text}]; and who may not, being its author.
    blockers: list[dict[str, str]]
    own: bool
    can_judge: bool  # says of each case whether it will do
    approver: str | None
    override_note: str | None
    # Of a test case set: each case under review by its number, the rules a case may test, the
    # keys of those in the scope, and the number of the next case.
    case_info: dict[str, Any]
    rules: list[dict[str, Any]]
    scope_rules: list[str]
    next_case_id: int
    cases_max: int
    can_generate_tests: bool
    submitted_by: str | None
    submitted_at: datetime | None
    returned_by: str | None
    return_note: str | None
    can_push: bool  # into Testcase: an approved test case set, approver holding tests.edit
    can_sync: bool  # §12.7: again, after the set changed and was approved again
    can_mr: bool  # an approved automation document without its MR yet, approver
    can_regenerate: bool
    can_discard: bool
    model: str | None
    cost_usd: float | None


class DocPatch(BaseModel):
    # The content the change was made on (DocOut.content_hash): a save since then is not lost.
    base_hash: str | None = Field(default=None, min_length=1, max_length=64)
    # The status it had then: a save must not undo an approval its writer never saw.
    base_status: str | None = Field(default=None, max_length=20)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=ai.DOC_MAX)
    cases: list[dict[str, Any]] | None = Field(default=None, max_length=CASES_MAX)
    files: list[dict[str, Any]] | None = Field(default=None, max_length=automation.MAX_FILES)


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class PushCasesIn(BaseModel):
    suite_id: int | None = None  # None: a new suite named after the document


class SyncCasesIn(BaseModel):
    overwrite: bool = False  # also the cases somebody changed by hand in Testcase


def _hand_changed(session: Session, rows: list[TestCase]) -> set[int]:
    """The cases whose content a person changed since this screen last wrote them. A revision
    keeps the case as it was before a change, and this screen's changes are recorded as
    "sync": the first other revision after the last of those holds what this screen left, so
    a case is hand-changed when that differs from the case now. A change of status alone (an
    approval) is not one."""
    kept: dict[int, list[tuple[int, str, dict[str, Any]]]] = {}
    for case_id, number, via, snap in session.execute(
        select(
            TestCaseRevision.case_id,
            TestCaseRevision.number,
            TestCaseRevision.via,
            TestCaseRevision.snapshot,
        )
        .where(TestCaseRevision.case_id.in_([r.id for r in rows]))
        .order_by(TestCaseRevision.number)
    ):
        kept.setdefault(case_id, []).append((number, via, dict(snap or {})))

    def content(values: dict[str, Any]) -> str:
        return json.dumps(
            {k: v for k, v in values.items() if k not in tc.NOT_CONTENT},
            sort_keys=True,
            default=str,
            ensure_ascii=False,
        )

    out: set[int] = set()
    for row in rows:
        revisions = kept.get(row.id) or []
        last = max((n for n, via, _ in revisions if via == "sync"), default=-1)
        left = next((s for n, via, s in revisions if n > last and via != "sync"), None)
        if left is not None and content(left) != content(tc.snapshot(row)):
            out.add(row.id)
    return out


class SyncOut(BaseModel):
    doc: DocOut
    updated: int
    added: int
    same: int
    conflicts: list[str]  # changed by hand in Testcase: left as they are unless `overwrite`
    missing: list[str]  # in Testcase from an earlier sync, no longer in the set: left there


class TemplateOut(BaseModel):
    kind: str
    body: str
    source: str  # project | shared | default
    can_edit: bool


class TemplateIn(BaseModel):
    body: str = Field(min_length=20, max_length=templates.TEMPLATE_MAX)
    business_project_id: int | None = None


class TargetIn(BaseModel):
    business_project_id: int
    project_id: int
    name: str = Field(min_length=1, max_length=120)
    framework: Literal["selenium_testng", "playwright_ts", "appium_wdio"]
    command: str = Field(min_length=1, max_length=200)
    command_source: Literal["repo", "shared"] = "shared"
    target_branch: str = Field(min_length=1, max_length=255)
    folder: str = Field(min_length=1, max_length=200)


class TargetPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    framework: Literal["selenium_testng", "playwright_ts", "appium_wdio"] | None = None
    command: str | None = Field(default=None, min_length=1, max_length=200)
    command_source: Literal["repo", "shared"] | None = None
    target_branch: str | None = Field(default=None, min_length=1, max_length=255)
    folder: str | None = Field(default=None, min_length=1, max_length=200)


class TargetOut(BaseModel):
    id: int
    business_project_id: int
    project_id: int
    repo: str | None
    name: str
    framework: str
    framework_label: str
    command: str
    command_source: str
    target_branch: str
    folder: str
    usable: bool
    blocked: str | None


# -- helpers --------------------------------------------------------------------------------------


def _names(session: Session, ids: set[int | None]) -> dict[int, str]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    return {
        u.id: u.full_name or u.primary_email or f"#{u.id}"
        for u in session.scalars(select(User).where(User.id.in_(wanted)))
    }


def _budget(session: Session, settings: Settings) -> None:
    budget = monthly_budget_usd(session, settings)
    if budget > 0 and month_spend_usd(session) >= budget:
        raise HTTPException(429, "đã dùng hết ngân sách LLM của tháng")


def _enqueue(
    session: Session,
    queue: Queue,
    row: BizImport | BizDoc | BizCaseRun,
    func_name: str,
    prefix: str,
) -> None:
    try:
        review_queue(queue, asked=True, bp_id=row.business_project_id).enqueue(
            func_name,
            row.id,
            row.requested_at.isoformat(),
            job_id=jobs.job_id(prefix, row.id, row.requested_at),
            job_timeout=jobs.timeout_of(row),
        )
    except Exception:
        jobs.move(  # unless somebody dropped it meanwhile
            session,
            type(row),
            row.id,
            row.requested_at,
            "failed",
            ("queued",),
            error="Không xếp hàng được; thử lại.",
            finished_at=datetime.now(UTC),
        )
        raise HTTPException(503, "could not queue the job") from None


def _module(item: dict[str, Any]) -> str:
    """§12.5: an import is settled a module at a time; an item's module is its key's first part."""
    return str(item.get("key") or "").split("/")[0]


def _packages(items: list[dict[str, Any]]) -> dict[str, int]:
    """How many modules an import holds, and how many are in the knowledge or were sent back."""
    stages: dict[str, set[str]] = {}
    for item in items:
        stages.setdefault(_module(item), set()).add(item.get("stage") or "")
    return {
        "total": len(stages),
        "applied": sum(1 for s in stages.values() if s == {"applied"}),
        "returned": sum(1 for s in stages.values() if s == {"returned"}),
    }


def _counts(items: list[dict[str, Any]]) -> dict[str, int]:
    out = {label: 0 for label in kb.LABELS}
    out["approve"] = 0
    for item in items:
        out[item.get("label") or "new"] = out.get(item.get("label") or "new", 0) + 1
        if item.get("decision") == "approve":
            out["approve"] += 1
    out["total"] = len(items)
    return out


def _by_ai(row: BizImport) -> bool:
    return (row.input or {}).get("ai") is not False


def _fit_to_go_in(row: BizImport, items: list[dict[str, Any]]) -> None:
    """§38.6: a whole file, or more than a rule holds, is no item of the knowledge."""
    if stuck := preview.waiting(items, _by_ai(row)):
        raise HTTPException(422, preview.refusal(stuck))


def _import_brief(
    principal: Principal, row: BizImport, names: dict[int, str], items: list[dict[str, Any]]
) -> ImportBrief:
    return ImportBrief(
        id=row.id,
        status=row.status,
        ai=_by_ai(row),
        place=row.place,
        node_id=row.node_id,
        packages=_packages(items),
        summary=row.summary,
        sources=list(row.sources or []),
        counts=_counts(items),
        base_version=row.base_version,
        applied_version=row.applied_version,
        error=row.error,
        requested_by=names.get(row.requested_by or 0),
        requested_at=row.requested_at,
        submitted_by=names.get(row.submitted_by or 0),
        decided_by=names.get(row.decided_by or 0),
        decided_at=row.decided_at,
        decision_note=row.decision_note,
        running=jobs.running(row.status, row.requested_at, row.started_at),
        can_discard=row.status != "discarded" and _may_discard(principal, row),
    )


def _import_for(session: Session, principal: Principal, import_id: int) -> BizImport:
    row = session.get(BizImport, import_id)
    if row is None or not ds.may_view(principal, row.business_project_id):
        raise HTTPException(404, "import not found")
    return row


def _may_discard(principal: Principal, row: BizImport) -> bool:
    """One's own with docstudio.import_delete; anyone's for the approver."""
    bp = row.business_project_id
    own = row.requested_by == principal.user_id and ds.may(principal, "docstudio.import_delete", bp)
    return own or ds.may_approve(principal, bp)


def _import_out(session: Session, principal: Principal, row: BizImport) -> ImportOut:
    items = list(row.items or [])
    by_ai = _by_ai(row)
    names = _names(session, {row.requested_by, row.submitted_by, row.decided_by})
    head = kb.current(session, row.business_project_id)
    bp = row.business_project_id
    return ImportOut(
        **_import_brief(principal, row, names, items).model_dump(),
        items=[
            i if by_ai else {**i, "held": preview.held(i), "units": preview.units(i)} for i in items
        ],
        warnings=list(row.warnings or []),
        current_version=head.number if head else None,
        can_edit=_may_choose(principal, row),
        can_decide=row.status == "review" and ds.may_approve(principal, bp),
        model=row.model,
        cost_usd=float(row.cost_usd) if row.cost_usd is not None else None,
        documents=shelf.of_versions(
            session, [int(i) for i in (row.input or {}).get("source_versions") or []]
        ),
    )


def content_hash(doc: BizDoc) -> str:
    """What an approval is about: the title, the text and the cases / files."""
    payload = json.dumps(
        {"t": doc.title, "b": doc.body, "r": doc.result}, sort_keys=True, ensure_ascii=False
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


def _staleness(doc: BizDoc, current: dict[str, dict[str, Any]]) -> trace.Staleness:
    if doc.status not in DOC_WRITTEN or not doc.refs or doc.replaced_by:
        return trace.Staleness()
    return trace.staleness(dict(doc.refs), current)


def _doc_brief(
    doc: BizDoc,
    names: dict[int, str],
    current: dict[str, dict[str, Any]],
    counts: tuple[int | None, int | None] | None = None,
) -> DocBrief:
    """`counts`: (cases, files) read in SQL for a list; else from the loaded result."""
    stale = _staleness(doc, current)
    if counts is None:
        loaded = doc.__dict__.get("result") or {}
        counts = (len(loaded.get("cases") or []), len(loaded.get("files") or []))
    return DocBrief(
        id=doc.id,
        kind=doc.kind,
        title=doc.title,
        status=doc.status,
        by_ai=doc.by_ai,
        case_form=(doc.case_form or "steps") if doc.kind == "testcases" else None,
        scope=list(doc.scope or []),
        parent_id=doc.parent_id,
        base_version=doc.base_version,
        stale=stale.stale,
        stale_keys=(stale.changed + stale.removed)[:50],
        cases=(counts[0] or 0) if doc.kind == "testcases" and not doc.imported else None,
        files=(counts[1] or 0) if doc.kind == "automation" else None,
        error=doc.error,
        requested_by=names.get(doc.requested_by or 0),
        requested_at=doc.requested_at,
        approved_by=names.get(doc.approved_by or 0),
        approved_at=doc.approved_at,
        mr_url=doc.mr_url,
        suite_id=doc.suite_id,
        running=doc.status == "running"
        or jobs.running(doc.status, doc.requested_at, doc.started_at),
        revision_of=doc.revision_of,
        replaced_by=doc.replaced_by,
        imported=doc.imported,
    )


def _upload(session: Session, doc: BizDoc) -> dict[str, Any] | None:
    """38 §11: the file an uploaded document is, and whether the source has a newer one."""
    row = session.get(BizSourceVersion, doc.source_version_id) if doc.source_version_id else None
    if row is None:
        return None
    last = session.scalar(
        select(func.max(BizSourceVersion.number)).where(BizSourceVersion.source_id == row.source_id)
    )
    meta = row.meta or {}
    return {
        "version_id": row.id,
        "source_id": row.source_id,
        "number": row.number,
        "file": meta.get("file"),
        "size": meta.get("size"),
        "original": bool(meta.get("original")),
        "plain": bool(meta.get("plain", meta.get("pasted"))),
        "newer": int(last or 0) > row.number,
    }


def _in_progress(doc: BizDoc) -> bool:
    """Being written or run now (a job a dead worker left behind is not)."""
    if doc.status == "running":
        return True
    return jobs.running(doc.status, doc.requested_at, doc.started_at)


DOC_CONTENT = [undefer(BizDoc.body), undefer(BizDoc.result), undefer(BizDoc.case_review)]


def _doc_for(session: Session, principal: Principal, doc_id: int) -> BizDoc:
    doc = session.get(BizDoc, doc_id, options=DOC_CONTENT)
    if doc is None or not ds.may_view(principal, doc.business_project_id):
        raise HTTPException(404, "tài liệu không tồn tại")
    return doc


def _target_out(session: Session, target: BizAutomationTarget) -> TargetOut:
    project = session.get(Project, target.project_id)
    blocked = None
    if project is None:
        blocked = "repo không còn"
    elif project.review_enabled is False:
        blocked = "repo đang tắt review: code không được gửi tới LLM"
    elif project.allow_external_llm is False:
        blocked = "repo không cho gửi code tới LLM bên ngoài"
    return TargetOut(
        id=target.id,
        business_project_id=target.business_project_id,
        project_id=target.project_id,
        repo=project.path_with_namespace if project else None,
        name=target.name,
        framework=target.framework,
        framework_label=FRAMEWORK_LABEL.get(target.framework, target.framework),
        command=target.command,
        command_source=target.command_source,
        target_branch=target.target_branch,
        folder=target.folder,
        usable=blocked is None,
        blocked=blocked,
    )


def _sync_run(session: Session, settings: Settings, doc: BizDoc) -> None:
    """An automation document follows its command run: when the run ends, its files become the
    draft (read once, then kept on the document)."""
    if doc.kind != "automation" or doc.status != "running" or doc.command_run_id is None:
        return
    run = session.get(CommandRun, doc.command_run_id)
    if run is not None and run.status in ("queued", "running"):
        return
    # One reader turns the finished run into the draft; a concurrent one skips it.
    locked = session.scalar(
        select(BizDoc)
        .where(BizDoc.id == doc.id, BizDoc.status == "running")
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if locked is None:
        session.rollback()
        session.refresh(doc)
        return
    if run is None:
        doc.status, doc.error = "failed", "lần chạy command không còn"
    elif run.status in ("queued", "running"):
        return
    elif run.status != "succeeded":
        doc.status = "failed"
        doc.error = (run.error or f"command {run.status}")[:500]
    else:
        target = session.get(BizAutomationTarget, doc.target_id) if doc.target_id else None
        folder = target.folder if target else ""
        meta = dict(run.meta or {})
        download = str(meta.get("download") or "")
        files: list[dict[str, Any]] = []
        warnings: list[str] = []
        expired = run.files_deleted_at is not None
        if download and not expired and folder:
            try:
                files, warnings = automation.collect(
                    settings.command_runs_dir, run.id, download, list(run.files or []), folder
                )
            except (OSError, ValueError, zipfile.BadZipFile) as exc:
                warnings = [f"Không đọc được kết quả ({exc.__class__.__name__})."]
        if not files:
            doc.status = "failed"
            doc.error = (
                "Kết quả của lần chạy đã hết hạn lưu; chạy lại."
                if expired
                else "Command không tạo file nào trong thư mục đích."
            )
            doc.warnings = warnings
        else:
            doc.status = "draft"
            doc.result = {**(doc.result or {}), "files": files}
            doc.warnings = warnings
            doc.cost_usd = run.cost_usd
    doc.finished_at = datetime.now(UTC)
    session.commit()


def case_states(doc: BizDoc) -> dict[int, dict[str, Any]]:
    result = doc.result or {}
    kept = doc.case_review or {}
    return {
        int(c["id"]): gate.case_state(c, kept.get(str(c["id"])) or {}, result.get("origin"))
        for c in (result.get("cases") or [] if doc.kind == "testcases" else [])
    }


def _blockers(
    doc: BizDoc, items: list[dict[str, Any]], states: dict[int, dict[str, Any]]
) -> list[dict[str, str]]:
    if doc.imported:  # as it was written elsewhere: read and approved, or sent back
        return []
    return gate.blockers(
        doc.kind,
        stale=_staleness(doc, kb.by_key(items)).stale,
        body=doc.body,
        cases=list((doc.result or {}).get("cases") or []),
        states=states,
        items=items,
        scope=list(doc.scope or []),
    )


def _rules_out(doc: BizDoc, items: list[dict[str, Any]]) -> dict[str, Any]:
    """What a case of the set may be linked to: the rules of the scope and those it inherits,
    and a place in it only while it has no rule (38 §5)."""
    if doc.kind != "testcases" or doc.imported or doc.status not in DOC_WRITTEN:
        return {"rules": [], "scope_rules": [], "next_case_id": 1, "cases_max": CASES_MAX}
    scope = list(doc.scope or [])
    inside = kb.descendants(items, scope) if scope else kb.ordered(items)
    shared = kb.inherited(items, scope) if scope else []
    titles = kb.by_key(items)
    wide = gate.places_with_rules(items)
    result = doc.result or {}
    ids = [int(c["id"]) for c in result.get("cases") or []]
    return {
        "rules": [
            {
                "key": i["key"],
                "code": i.get("code"),
                "title": i["title"],
                "place": (titles.get(i.get("parent") or "") or {}).get("title"),
            }
            for i in [*inside, *shared]
            if i["kind"] == "rule" or i["key"] not in wide
        ],
        "scope_rules": [i["key"] for i in inside if i["kind"] == "rule"],
        "cases_max": CASES_MAX,
        "next_case_id": max([int(result.get("last_id") or 0), *ids]) + 1,
    }


def _own_comment(principal: Principal, bp_id: int, comment: BizDocComment) -> bool:
    return comment.user_id == principal.user_id and ds.may_comment(principal, bp_id)


def _may_place(principal: Principal, bp_id: int) -> bool:
    return any(ds.may(principal, k, bp_id) for k in ("docstudio.draft", "docstudio.doc_approve"))


def _written_here(doc: BizDoc) -> None:
    """38 §11: an uploaded document is changed where it was written, and uploaded again."""
    if doc.imported:
        raise HTTPException(409, "tài liệu tải lên không sửa ở đây: thay bản mới của file ở nguồn")


def _doc_out(
    session: Session,
    settings: Settings,
    principal: Principal,
    doc: BizDoc,
    items: list[dict[str, Any]] | None = None,
) -> DocOut:
    """`items`: the current knowledge, when the caller has read it."""
    _sync_run(session, settings, doc)
    bp = doc.business_project_id
    if items is None:
        items = kb.current_items(session, bp)
    current = kb.by_key(items)
    states = case_states(doc)
    own = approval.own(doc, principal.user_id)
    comments = list(
        session.scalars(
            select(BizDocComment)
            .where(BizDocComment.doc_id == doc.id)
            .order_by(BizDocComment.id)
            .limit(200)
        )
    )
    names = _names(
        session,
        {doc.requested_by, doc.approved_by, doc.edited_by, doc.submitted_by, doc.returned_by}
        | {doc.approver_id}
        | {c.user_id for c in comments}
        | {n.get("by") for s in states.values() for n in s["notes"]},
    )
    target = session.get(BizAutomationTarget, doc.target_id) if doc.target_id else None
    return DocOut(
        **_doc_brief(doc, names, current).model_dump(),
        upload=_upload(session, doc),
        can_place=doc.imported and doc.status in DOC_WRITTEN and _may_place(principal, bp),
        body=doc.body,
        result=doc.result,
        warnings=list(doc.warnings or []),
        refs=dict(doc.refs or {}),
        instruction=doc.instruction,
        target=_target_out(session, target).model_dump() if target else None,
        command_run_id=doc.command_run_id,
        mr_branch=doc.mr_branch,
        content_hash=content_hash(doc),
        case_ids=list(doc.case_ids or []),
        comments=[
            {
                "id": c.id,
                "user": names.get(c.user_id or 0),
                "user_id": c.user_id,
                "body": c.body,
                "created_at": c.created_at,
                "edited_at": c.edited_at,
                "can_edit": _own_comment(principal, bp, c),
                "can_delete": _own_comment(principal, bp, c)
                or ds.may(principal, "docstudio.comment_moderate", bp),
            }
            for c in comments
        ],
        can_comment=ds.may_comment(principal, bp),
        can_edit=doc.status in EDITABLE
        and not doc.imported
        and ds.may(principal, "docstudio.draft", bp),
        can_approve=doc.status == "review"
        and ds.may(principal, "docstudio.doc_approve", bp)
        and (not own or approval.settings_of(session, bp)[0]),
        own=own,
        can_judge=doc.status in DOC_OPEN and ds.may(principal, "docstudio.doc_approve", bp),
        blockers=_blockers(doc, items, states) if doc.status in DOC_OPEN else [],
        approver=names.get(doc.approver_id or 0),
        override_note=doc.override_note if doc.status == "approved" else None,
        case_info={
            str(k): {**s, "notes": [{**n, "by": names.get(n.get("by") or 0)} for n in s["notes"]]}
            for k, s in states.items()
        },
        **_rules_out(doc, items),
        can_submit=doc.status in ("draft", "returned") and ds.may(principal, "docstudio.draft", bp),
        can_withdraw=doc.status == "review" and ds.may(principal, "docstudio.draft", bp),
        can_return=doc.status == "review" and ds.may(principal, "docstudio.doc_approve", bp),
        can_clone=doc.status == "approved"
        and not doc.imported
        and doc.replaced_by is None
        and ds.may(principal, "docstudio.draft", bp),
        # Of the state it is in now: an approved document does not still say it was sent back.
        submitted_by=names.get(doc.submitted_by or 0) if doc.status == "review" else None,
        submitted_at=doc.submitted_at if doc.status == "review" else None,
        returned_by=names.get(doc.returned_by or 0) if doc.status == "returned" else None,
        return_note=doc.return_note if doc.status == "returned" else None,
        can_push=doc.kind == "testcases"
        and not doc.imported
        and doc.status == "approved"
        and doc.replaced_by is None
        and not (doc.case_ids and doc.suite_id is not None)
        and ds.may(principal, "docstudio.push_tests", bp)
        and tc.may_edit(principal, bp)
        and tc.may(principal, "tests.suites", bp),  # the screen always makes a new suite
        can_sync=doc.kind == "testcases"
        and not doc.imported
        and doc.status == "approved"
        and doc.replaced_by is None
        and bool(doc.case_ids)
        and doc.suite_id is not None
        and ds.may(principal, "docstudio.push_tests", bp)
        and tc.may_edit(principal, bp),
        can_mr=doc.kind == "automation"
        and doc.status == "approved"
        and doc.replaced_by is None
        and not doc.mr_url
        and ds.may(principal, "docstudio.mr", bp),
        can_generate_tests=ds.may(principal, "docstudio.generate_tests", bp),
        can_regenerate=doc.status in (*DOC_WRITTEN, "failed")
        and not doc.imported
        and ds.may(principal, _generate_right(doc.kind), bp),
        can_discard=ds.may(principal, "docstudio.doc_delete", bp)
        and doc.status != "discarded"
        and not _in_progress(doc)
        and (
            doc.status not in ("approved", "review")
            or ds.may(principal, "docstudio.doc_approve", bp)
        ),
        model=doc.model,
        cost_usd=float(doc.cost_usd) if doc.cost_usd is not None else None,
    )


# -- dự án and knowledge --------------------------------------------------------------------------


@router.get("/docstudio/projects", response_model=ProjectsOut)
def projects(principal: CurrentPrincipal, session: SessionDep) -> ProjectsOut:
    query = select(BusinessProject).order_by(BusinessProject.name)
    seen = principal.visible_projects()
    if seen is not None:
        query = query.where(BusinessProject.id.in_(seen))
    rows = [bp for bp in session.scalars(query) if ds.may_view(principal, bp.id)]
    heads: dict[int, tuple[int, int]] = {}
    if rows:
        newest = (
            select(BizVersion.business_project_id, func.max(BizVersion.number).label("n"))
            .where(BizVersion.business_project_id.in_([bp.id for bp in rows]))
            .group_by(BizVersion.business_project_id)
            .subquery()
        )
        for bp_id, number, count in session.execute(
            select(BizVersion.business_project_id, BizVersion.number, BizVersion.item_count).join(
                newest,
                (newest.c.business_project_id == BizVersion.business_project_id)
                & (newest.c.n == BizVersion.number),
            )
        ):
            heads[bp_id] = (number, count)
    return ProjectsOut(
        projects=[
            ProjectRights(
                id=bp.id,
                name=bp.name,
                can_use=ds.may_use(principal, bp.id),
                can_approve=ds.may_approve(principal, bp.id),
                rights=ds.rights_in(principal, bp.id),
                version=heads.get(bp.id, (None, 0))[0],
                item_count=heads.get(bp.id, (None, 0))[1],
            )
            for bp in rows
        ],
        can_config=ds.may_config(principal),
    )


@router.get("/docstudio/{bp_id}/kb", response_model=KbOut)
def knowledge(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> KbOut:
    ds.project_for(session, principal, bp_id)
    head = kb.current(session, bp_id)
    row = kb.version(session, bp_id, version) if version is not None else head
    if version is not None and row is None:
        raise HTTPException(404, "phiên bản không tồn tại")
    names = _names(session, {row.created_by} if row else set())
    return KbOut(
        version=row.number if row else None,
        created_at=row.created_at if row else None,
        created_by=names.get(row.created_by or 0) if row else None,
        note=row.note if row else None,
        current=head.number if head else None,
        items=list(row.items or []) if row else [],
    )


@router.get("/docstudio/{bp_id}/kb/versions", response_model=list[VersionOut])
def versions(bp_id: int, principal: CurrentPrincipal, session: SessionDep) -> list[VersionOut]:
    ds.project_for(session, principal, bp_id)
    rows = list(
        session.scalars(
            select(BizVersion)
            .where(BizVersion.business_project_id == bp_id)
            .order_by(BizVersion.number.desc())
            .limit(200)
        )
    )
    names = _names(session, {r.created_by for r in rows})
    return [
        VersionOut(
            number=r.number,
            item_count=r.item_count,
            note=r.note,
            import_id=r.import_id,
            rollback_of=r.rollback_of,
            created_by=names.get(r.created_by or 0),
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/docstudio/{bp_id}/kb/compare", response_model=CompareOut)
def compare(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    a: Annotated[int, Query(ge=1)],
    b: Annotated[int, Query(ge=1)],
) -> CompareOut:
    ds.project_for(session, principal, bp_id)
    old, new = kb.version(session, bp_id, a), kb.version(session, bp_id, b)
    if old is None or new is None:
        raise HTTPException(404, "phiên bản không tồn tại")
    result = kb.compare(list(old.items or []), list(new.items or []))
    return CompareOut(
        a=a,
        b=b,
        added=result.added,
        removed=result.removed,
        changed=result.changed,
        changes=[
            {"key": c.key, "change": c.change, "before": c.before, "after": c.after}
            for c in result.changes[:500]
        ],
    )


def _written_docs(
    session: Session, bp_id: int, kinds: tuple[str, ...], keys: list[str] | None = None
) -> list[dict[str, Any]]:
    """The documents with a content and what they rest on; of a test case set, its cases too
    (never the files of a script). All of them: a rule tested only by an old set
    is tested. `keys`: those resting on any of them."""
    query = (
        select(
            BizDoc.id,
            BizDoc.kind,
            BizDoc.title,
            BizDoc.status,
            BizDoc.refs,
            BizDoc.scope,
            BizDoc.requested_by,
            BizDoc.imported,
        )
        .where(
            BizDoc.business_project_id == bp_id,
            BizDoc.status.in_(DOC_WRITTEN),
            BizDoc.replaced_by.is_(None),
            BizDoc.kind.in_(kinds),
        )
        .order_by(BizDoc.id.desc())
    )
    if keys is not None:
        query = query.where(BizDoc.refs.has_any(sql_cast(keys, ARRAY(Text))))
    docs = session.execute(query).all()
    sets = [d.id for d in docs if d.kind == "testcases"]
    cases: dict[int, list[dict[str, Any]]] = {}
    if sets:
        for doc_id, found in session.execute(
            select(BizDoc.id, BizDoc.result["cases"]).where(BizDoc.id.in_(sets))
        ):
            cases[doc_id] = list(found or [])
    return [
        {
            "id": d.id,
            "kind": d.kind,
            "title": d.title,
            "status": d.status,
            "refs": dict(d.refs or {}),
            "scope": list(d.scope or []),
            "imported": d.imported,
            "places": list(d.scope or []) if d.imported else [],
            "requested_by": d.requested_by,
            "cases": cases.get(d.id, []),
        }
        for d in docs
    ]


def _own_steps(session: Session, principal: Principal, bp_id: int) -> changes.Steps:
    found = session.scalar(
        select(BizChangeset.steps).where(
            BizChangeset.business_project_id == bp_id,
            BizChangeset.created_by == principal.user_id,
            BizChangeset.status.in_(("open", "review", "returned")),
        )
    )
    return list(found or [])


@router.post("/docstudio/{bp_id}/kb/impact", response_model=impact.Impact)
def kb_impact(
    bp_id: int, body: ImpactIn, principal: CurrentPrincipal, session: SessionDep
) -> impact.Impact:
    ds.project_for(session, principal, bp_id)
    head = kb.current(session, bp_id)
    items = list(head.items or []) if head else []
    if body.version is not None:
        old = kb.version(session, bp_id, body.version)
        if old is None:
            raise HTTPException(404, "phiên bản không tồn tại")
        then = list(old.items or [])
        keys = [c.key for c in kb.compare(items, then).changes]
        out = impact.rolled_back(items, then, _written_docs(session, bp_id, DOC_KINDS, keys))
    else:
        steps = _own_steps(session, principal, bp_id) if body.draft else []
        known = {s["after"]["key"]: s["before"]["key"] for s in steps if s["before"] and s["after"]}
        hit = impact.under(changes.overlay(items, steps), body.keys)
        if body.sources or body.imports:
            sources = session.scalars(
                select(BizSource).where(
                    BizSource.business_project_id == bp_id, BizSource.id.in_(body.sources)
                )
            )
            imports = session.scalars(
                select(BizImport).where(
                    BizImport.business_project_id == bp_id, BizImport.id.in_(body.imports)
                )
            )
            theirs = library.items_from(session, items, list(sources))
            theirs += [k for row in imports for k in _added(row)]
            hit += kb.without(items, theirs)[1]
        keys = [known.get(i["key"], i["key"]) for i in hit]
        out = impact.of(hit, _written_docs(session, bp_id, DOC_KINDS, keys), known)
    out.version = head.number if head else None
    return out


@router.post(
    "/docstudio/{bp_id}/kb/rollback",
    response_model=VersionOut,
    status_code=201,
    dependencies=ds.CONFIRMED,
)
def rollback(
    bp_id: int, body: RollbackIn, principal: CurrentPrincipal, session: SessionDep
) -> VersionOut:
    """§3: a rollback is a new version holding an older one's items (history kept)."""
    ds.project_for(session, principal, bp_id, need="docstudio.rollback")
    ds.lock(session, bp_id)
    old = kb.version(session, bp_id, body.version)
    if old is None:
        raise HTTPException(404, "phiên bản không tồn tại")
    head = kb.current(session, bp_id)
    if head is not None and head.number == old.number:
        raise HTTPException(409, "đây đã là phiên bản hiện hành")
    if body.seen is not None and (head is None or head.number != body.seen):
        raise HTTPException(409, "kho vừa có phiên bản mới: xem lại rồi quay về")
    note = (body.note or "").strip() or f"Quay về phiên bản {old.number}"
    now, then = list(head.items or []) if head else [], list(old.items or [])
    moved = moves.undone(session, bp_id, old.number, now, then)
    if moved:
        try:
            moves.settled(session, bp_id, moved)
        except library.Refused as exc:
            raise HTTPException(409, str(exc)) from None
    row = kb.save_version(
        session,
        bp_id,
        then,
        user_id=principal.user_id,
        note=note,
        rollback_of=old.number,
    )
    if moved:  # items that had moved go back to where they were, with what names them
        moves.follow(session, bp_id, moved, now, list(row.items))
    audit(
        session,
        principal.user_id,
        "docstudio.rollback",
        f"business_project:{bp_id}",
        business_project_id=bp_id,
        to=old.number,
        version=row.number,
    )
    session.commit()
    return _made(session, principal, row)


def _made(session: Session, principal: Principal, row: BizVersion) -> VersionOut:
    return VersionOut(
        number=row.number,
        item_count=row.item_count,
        note=row.note,
        import_id=None,
        rollback_of=row.rollback_of,
        created_by=_names(session, {principal.user_id}).get(principal.user_id or 0),
        created_at=row.created_at,
    )


def _seen(session: Session, bp_id: int, version: int) -> list[dict[str, Any]]:
    """The knowledge's items under the dự án lock, when it is still the one the person saw."""
    ds.lock(session, bp_id)
    head = kb.current(session, bp_id)
    if head is None or head.number != version:
        raise HTTPException(409, "kho vừa có phiên bản mới: tải lại rồi thử lại")
    return list(head.items or [])


@router.post("/docstudio/{bp_id}/kb/items", response_model=VersionOut, status_code=201)
def add_kb_rule(
    bp_id: int, body: RuleIn, principal: CurrentPrincipal, session: SessionDep
) -> VersionOut:
    """§3.1: one rule typed in, no AI and no approval, as a new version. It never replaces an
    item, so it does not ask which version the person was looking at."""
    ds.project_for(session, principal, bp_id, need="docstudio.kb_add")
    title, code = kb.clean_text(body.title, kb.TITLE_MAX), (body.code or "").strip()
    if not title:
        raise HTTPException(422, "nhập tên quy tắc")
    if code and kb.rule_code(code) is None:
        raise HTTPException(422, "mã quy tắc gồm chữ rồi số, ví dụ R1, AC-2, BR.10")
    ds.lock(session, bp_id)
    ds.check_hand_adds(session, principal.user_id)
    place = kb.COMMON_KEY
    if body.node_id is not None:
        try:
            place = library.node_of(session, bp_id, body.node_id).key
        except library.Refused as exc:
            raise HTTPException(409, f"{exc}: tải lại rồi chọn lại") from None
    try:
        items, item = kb.add_rule(
            kb.current_items(session, bp_id), place, code=code or None, title=title, body=body.body
        )
    except kb.Taken as exc:
        old = exc.args[0]
        named = f"{old['code']} · {old['title']}" if old.get("code") else old["title"]
        by_code = code and old.get("code")
        hint = "dùng mã khác" if by_code else "đặt tên khác hẳn (tên trùng hoặc quá giống)"
        raise HTTPException(409, f"ở đây đã có “{named}”: sửa quy tắc đó, hoặc {hint}") from None
    return _by_hand(session, principal, bp_id, items, "add", item, f"Thêm “{item['title']}”")


@router.patch("/docstudio/{bp_id}/kb/items", response_model=VersionOut)
def edit_kb_item(
    bp_id: int, body: ItemEditIn, principal: CurrentPrincipal, session: SessionDep
) -> VersionOut:
    """§3.1: one item corrected by hand, as a new version (history kept)."""
    ds.project_for(session, principal, bp_id, need="docstudio.kb_edit")
    items = _seen(session, bp_id, body.version)
    if not kb.clean_text(body.title, kb.TITLE_MAX):
        raise HTTPException(422, "nhập tên mục")
    try:
        items, item = kb.edit_item(items, body.key, title=body.title, body=body.body)
    except KeyError:
        raise HTTPException(404, "mục không có trong kho") from None
    except kb.Unchanged:
        raise HTTPException(422, "nội dung chưa thay đổi") from None
    except kb.Original:
        raise HTTPException(
            422, "nội dung mục này là bản gốc của nguồn: thay bản mới ở nguồn, ở đây chỉ sửa tên"
        ) from None
    return _by_hand(session, principal, bp_id, items, "edit", item, f"Sửa “{item['title']}”")


@router.delete("/docstudio/{bp_id}/kb/items", response_model=VersionOut, dependencies=ds.CONFIRMED)
def delete_kb_item(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    key: Annotated[str, Query(min_length=1, max_length=400)],
    version: Annotated[int, Query(ge=1)],
) -> VersionOut:
    """§3.1: an item and all under it leave the knowledge, as a new version: an older one still
    holds them and a rollback brings them back."""
    ds.project_for(session, principal, bp_id, need="docstudio.kb_delete")
    items = _seen(session, bp_id, version)
    try:
        left, gone = kb.remove_item(items, key)
    except KeyError:
        raise HTTPException(404, "mục không có trong kho") from None
    item = next(i for i in gone if i["key"] == key)
    more = f" và {len(gone) - 1} mục bên trong" if len(gone) > 1 else ""
    note = f"Xoá “{item['title']}”{more}"
    return _by_hand(session, principal, bp_id, left, "delete", item, note, removed=len(gone))


@router.post(
    "/docstudio/{bp_id}/kb/items/delete", response_model=VersionOut, dependencies=ds.CONFIRMED
)
def delete_kb_items(
    bp_id: int, body: ItemsDeleteIn, principal: CurrentPrincipal, session: SessionDep
) -> VersionOut:
    """§12.9: the items named leave the knowledge as one new version. A module or a function
    that still holds an item not named stays."""
    ds.project_for(session, principal, bp_id, need="docstudio.kb_delete")
    items = _seen(session, bp_id, body.version)
    left, gone = kb.without(items, body.keys)
    if not gone:
        raise HTTPException(404, "không mục nào trong số này còn trong kho")
    note = f"Xoá {len(gone)} mục"
    return _by_hand(session, principal, bp_id, left, "delete", gone[0], note, removed=len(gone))


def _by_hand(
    session: Session,
    principal: Principal,
    bp_id: int,
    items: list[dict[str, Any]],
    what: str,
    item: dict[str, Any],
    note: str,
    **details: Any,
) -> VersionOut:
    row = kb.save_version(session, bp_id, items, user_id=principal.user_id, note=note)
    audit(
        session,
        principal.user_id,
        f"docstudio.kb.{what}",
        f"business_project:{bp_id}",
        business_project_id=bp_id,
        key=item["key"],
        version=row.number,
        **details,
    )
    session.commit()
    return _made(session, principal, row)


# -- imports (F1, F2) -----------------------------------------------------------------------------


@router.post("/docstudio/{bp_id}/extract", response_model=FileOut)
async def extract_file(
    bp_id: int,
    request: Request,
    principal: CurrentPrincipal,
    session: SessionDep,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
) -> FileOut:
    """The text of one uploaded file (raw bytes as the body), sent with an import as a source.
    Nothing is stored. Same reader as the document drafts (docx, pdf, xlsx, md, txt...)."""
    name, kind = _file_name(filename)
    await run_in_threadpool(lambda: ds.project_for(session, principal, bp_id, use=True))
    data = await _read_body(request, session)

    def convert() -> FileOut:
        text, meta = _convert(name, kind, data)
        text = text.replace("\r\n", "\n").strip()
        if not text:
            raise HTTPException(422, f"{name} không có nội dung chữ")
        limit = synthesis.SOURCE_CHARS
        return FileOut(
            name=name,
            kind=kind,
            size=len(data),
            chars=len(text),
            truncated=len(text) > limit,
            text=text[:limit],
            pages=meta.get("pages"),
        )

    return await run_in_threadpool(convert)


def _unfinished(session: Session, wanted: set[tuple[str, int]]) -> set[tuple[str, int]]:
    """Of these pieces of work, the ones the database still says are going on."""
    ids = {kind: [i for k, i in wanted if k == kind] for kind in ("import", "doc", "source")}
    queries = {
        "import": select(BizImport.id).where(
            BizImport.id.in_(ids["import"]), BizImport.status.in_(jobs.IMPORT_ACTIVE)
        ),
        # A document follows its command run a moment later (`_sync_run`): the run decides.
        "doc": select(BizDoc.id)
        .outerjoin(CommandRun, CommandRun.id == BizDoc.command_run_id)
        .where(
            BizDoc.id.in_(ids["doc"]),
            or_(
                BizDoc.status.in_(jobs.DOC_ACTIVE),
                (BizDoc.status == "running") & CommandRun.status.in_(("queued", "running")),
            ),
        ),
        "source": select(BizSource.id)
        .join(BizSourceVersion, BizSourceVersion.source_id == BizSource.id)
        .where(
            BizSource.id.in_(ids["source"]),
            or_(
                BizSourceVersion.state == "queued",
                BizSource.suggestion["status"].astext == "queued",
            ),
        ),
    }
    return {(k, i) for k, query in queries.items() if ids[k] for i in session.scalars(query)}


@router.get("/docstudio/{bp_id}/work", response_model=WorkListOut)
def work_in_progress(
    bp_id: int, principal: CurrentPrincipal, session: SessionDep, queue: QueueDep
) -> WorkListOut:
    """§11: the AI and reading work of the dự án not finished yet, and whether each one's job is
    really waiting, working or lost."""
    ds.project_for(session, principal, bp_id)
    imports = session.execute(
        select(
            BizImport.id,
            BizImport.status,
            BizImport.requested_at,
            BizImport.started_at,
            BizImport.progress,
        )
        .where(BizImport.business_project_id == bp_id, BizImport.status.in_(jobs.IMPORT_ACTIVE))
        .order_by(BizImport.id.desc())
        .limit(LIST_LIMIT)
    ).all()
    docs = session.execute(
        select(
            BizDoc.id, BizDoc.status, BizDoc.requested_at, BizDoc.started_at, BizDoc.command_run_id
        )
        .where(
            BizDoc.business_project_id == bp_id,
            BizDoc.status.in_((*jobs.DOC_ACTIVE, "running")),
        )
        .order_by(BizDoc.id.desc())
        .limit(LIST_LIMIT)
    ).all()
    # The newest version of a source: being read, or waiting for the AI to propose a place (then
    # the job may be an older version's: a new text given meanwhile has none of its own).
    newest = (
        select(
            BizSourceVersion.source_id,
            func.max(BizSourceVersion.id).label("id"),
            func.array_agg(BizSourceVersion.id).label("all_ids"),
        )
        .join(BizSource, BizSource.id == BizSourceVersion.source_id)
        .where(BizSource.business_project_id == bp_id, BizSource.deleted_at.is_(None))
        .group_by(BizSourceVersion.source_id)
        .subquery()
    )
    reads = session.execute(
        select(
            BizSource.id,
            BizSourceVersion.id,
            BizSourceVersion.state,
            BizSourceVersion.created_at,
            newest.c.all_ids,
        )
        .join(newest, newest.c.source_id == BizSource.id)
        .join(BizSourceVersion, BizSourceVersion.id == newest.c.id)
        .where(
            or_(
                BizSourceVersion.state == "queued",
                (BizSource.place == "inbox") & (BizSource.suggestion["status"].astext == "queued"),
            )
        )
        .order_by(BizSource.id.desc())
        .limit(LIST_LIMIT)
    ).all()
    session.rollback()  # no transaction held while Redis is read

    rows: list[tuple[list[str], dict[str, Any]]] = []
    for i in imports:
        said = i.progress or {}
        begun = i.status != "queued"
        step = str(said.get("step") or ("reading" if i.status == "fetching" else "ai"))
        rows.append(
            (
                [jobs.job_id("biz-import", i.id, i.requested_at)],
                {
                    "kind": "import",
                    "id": i.id,
                    "step": step if begun else "queued",
                    "done": int(said.get("done") or 0),
                    "total": int(said.get("total") or 0),
                    "names": list(said.get("names") or []),
                    "items": int(said.get("items") or 0),
                    "since": (i.started_at if begun else None) or i.requested_at,
                    "requested_at": i.requested_at,
                },
            )
        )
    blank: dict[str, Any] = {"done": 0, "total": 0, "names": [], "items": 0}
    for d in docs:
        command = d.status == "running" and d.command_run_id is not None
        rows.append(
            (
                [
                    job_id(d.command_run_id)
                    if command
                    else jobs.job_id("biz-doc", d.id, d.requested_at)
                ],
                blank
                | {
                    "kind": "doc",
                    "id": d.id,
                    "step": "command" if command else "queued" if d.status == "queued" else "ai",
                    "since": d.started_at or d.requested_at,
                    "requested_at": d.requested_at,
                },
            )
        )
    for source_id, version_id, state, at, all_ids in reads:
        rows.append(
            (
                [reading.job_id(v) for v in ([version_id] if state == "queued" else all_ids)],
                blank
                | {
                    "kind": "source",
                    "id": source_id,
                    "step": "reading" if state == "queued" else "ai",
                    "since": at,
                    "requested_at": at,
                },
            )
        )
    looks = live.looker(queue)([job for ids, _ in rows for job in ids])
    now = datetime.now(UTC)
    seen_all = [(live.together(looks[job] for job in ids), row) for ids, row in rows]
    # Read before Redis, a row may have ended since: only what is still unfinished is "lost".
    lost = {(r["kind"], r["id"]) for s, r in seen_all if s.state == live.LOST}
    ended = lost - _unfinished(session, lost)
    up: dict[str, bool | None] = {}
    out = []
    for seen, row in seen_all:
        if (row["kind"], row["id"]) in ended:
            continue
        if seen.state == live.LOST and now - row["requested_at"] < live.GRACE:
            seen = live.Look(live.UNKNOWN)  # its job may not be queued yet
        serving = None
        if seen.state == live.WAITING:
            tier_name = COMMAND_QUEUE if row["step"] == "command" else ASKED_REVIEW_QUEUE
            if tier_name not in up:
                up[tier_name] = live.served(queue, tier_name)
            serving = up[tier_name]
        out.append(
            WorkOut(**row, state=seen.state, ahead=seen.ahead, beat_at=seen.beat_at, served=serving)
        )
    return WorkListOut(now=now, work=out)


@router.get("/docstudio/{bp_id}/imports", response_model=list[ImportBrief])
def list_imports(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    gone: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = LIST_LIMIT,
) -> list[ImportBrief]:
    """Newest first. `gone`: only those dropped."""
    ds.project_for(session, principal, bp_id)
    dropped = BizImport.status == "discarded"
    rows = list(
        session.scalars(
            select(BizImport)
            .options(undefer(BizImport.items))
            .where(
                BizImport.business_project_id == bp_id,
                dropped if gone else ~dropped,
            )
            .order_by(BizImport.id.desc())
            .limit(limit)
        )
    )
    names = _names(
        session,
        {r.requested_by for r in rows}
        | {r.submitted_by for r in rows}
        | {r.decided_by for r in rows},
    )
    return [_import_brief(principal, r, names, list(r.items or [])) for r in rows]


@router.post("/docstudio/{bp_id}/imports", response_model=ImportOut, status_code=201)
def create_import(
    bp_id: int,
    body: ImportIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
) -> ImportOut:
    ds.project_for(session, principal, bp_id, use=True)
    urls = [u.strip() for u in body.urls if u.strip()]
    if not urls and not body.files and not body.image_ids:
        raise HTTPException(422, "chọn ít nhất một nguồn: file, link, văn bản hoặc ảnh")
    if len(urls) + len(body.files) > jobs.MAX_SOURCES:
        raise HTTPException(422, f"tối đa {jobs.MAX_SOURCES} nguồn mỗi lần")
    for url in urls:
        if not url.startswith(("http://", "https://")):
            raise HTTPException(422, f"link không hợp lệ: {url[:80]}")
    ds.llm_allowed(session, bp_id)
    ds.check_quota(session, principal.user_id)
    _budget(session, settings)
    now = datetime.now(UTC)
    row = BizImport(
        business_project_id=bp_id,
        status="queued",
        input={
            "urls": urls,
            "files": [f.model_dump() for f in body.files],
            "images": len(set(body.image_ids)),
            "instruction": (body.instruction or "").strip() or None,
        },
        requested_by=principal.user_id,
        requested_at=now,
    )
    session.add(row)
    session.flush()
    _attach_images(session, principal, row, list(dict.fromkeys(body.image_ids)))
    audit(
        session,
        principal.user_id,
        "docstudio.run",
        f"biz_import:{row.id}",
        business_project_id=bp_id,
        sources=len(urls) + len(body.files) + len(set(body.image_ids)),
    )
    session.commit()
    _enqueue(session, queue, row, "app.docstudio.jobs.import_job", "biz-import")
    return _import_out(session, principal, row)


class ImageOut(BaseModel):
    id: int
    name: str
    mime: str
    size: int


def _attach_images(session: Session, principal: Principal, row: BizImport, ids: list[int]) -> None:
    """One's own screenshots, uploaded for this dự án and not yet used, join the import."""
    if not ids:
        return
    found = {
        r.id: r
        for r in session.scalars(
            select(BizImportImage).where(BizImportImage.id.in_(ids)).with_for_update()
        )
    }
    for position, image_id in enumerate(ids):
        image = found.get(image_id)
        if (
            image is None
            or image.import_id is not None
            or image.uploaded_by != principal.user_id
            or image.business_project_id != row.business_project_id
        ):
            raise HTTPException(422, "ảnh không còn: tải lại ảnh")
        image.import_id, image.position = row.id, position


def _drop_images(session: Session, import_id: int) -> None:
    """An import that ended keeps its sources' names (`sources`); the bytes go."""
    session.execute(delete(BizImportImage).where(BizImportImage.import_id == import_id))


def _staged_image(session: Session, principal: Principal, image_id: int) -> BizImportImage:
    """Only one's own screenshot, still waiting to be sent (the form's preview)."""
    row = session.get(BizImportImage, image_id)
    if (
        row is None
        or row.import_id is not None
        or row.uploaded_by != principal.user_id
        or not ds.may_use(principal, row.business_project_id)
    ):
        raise HTTPException(404, "image not found")
    return row


def _staged_count(session: Session, user_id: int) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(BizImportImage)
            .where(BizImportImage.uploaded_by == user_id, BizImportImage.import_id.is_(None))
        )
        or 0
    )


@router.post("/docstudio/{bp_id}/images", response_model=ImageOut, status_code=201)
async def upload_image(
    bp_id: int,
    request: Request,
    principal: CurrentPrincipal,
    session: SessionDep,
    filename: Annotated[str, Query(max_length=255)] = "",
) -> ImageOut:
    """A screenshot as an import source (raw bytes: PNG, JPEG, WebP, GIF ≤ 5 MB), kept until
    it is sent with an import (a day at most) and then until that import ends."""

    def allowed() -> None:
        ds.project_for(session, principal, bp_id, use=True)
        if _staged_count(session, principal.user_id) >= synthesis.STAGED_PER_USER:
            raise HTTPException(429, "quá nhiều ảnh chưa gửi: bắt đầu import hoặc bỏ bớt ảnh")
        session.commit()  # no transaction held while the body streams in

    await run_in_threadpool(allowed)
    limit = synthesis.IMAGE_MAX_BYTES
    too_big = f"ảnh lớn hơn {limit // (1024 * 1024)} MB"
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, too_big)
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise HTTPException(413, too_big)
    mime = synthesis.image_mime(bytes(data[:16]))
    if mime is None:
        raise HTTPException(422, "chỉ nhận ảnh PNG, JPEG, WebP, GIF")
    image = bytes(data)
    del data

    def store() -> ImageOut:
        ds.project_for(session, principal, bp_id, use=True)
        now = datetime.now(UTC)
        session.get(User, principal.user_id, with_for_update=True)  # one count at a time
        # One's own images never sent with an import go after a day.
        session.execute(
            delete(BizImportImage).where(
                BizImportImage.uploaded_by == principal.user_id,
                BizImportImage.import_id.is_(None),
                BizImportImage.created_at < now - synthesis.STAGED_KEEP,
            )
        )
        staged = _staged_count(session, principal.user_id)
        if staged >= synthesis.STAGED_PER_USER:
            raise HTTPException(429, "quá nhiều ảnh chưa gửi: bắt đầu import hoặc bỏ bớt ảnh")
        raw = filename.replace("\\", "/").rsplit("/", 1)[-1]
        name = " ".join("".join(ch for ch in raw if ch.isprintable()).split())[:120]
        row = BizImportImage(
            business_project_id=bp_id,
            uploaded_by=principal.user_id,
            name=name or f"Ảnh chụp {now:%H%M%S}-{staged + 1}",
            mime=mime,
            size=len(image),
            data=image,
            created_at=now,
        )
        session.add(row)
        session.commit()
        return ImageOut(id=row.id, name=row.name, mime=row.mime, size=row.size)

    return await run_in_threadpool(store)


@router.get("/docstudio/images/{image_id}")
def get_image(image_id: int, principal: CurrentPrincipal, session: SessionDep) -> Response:
    """One's own screenshot not yet sent (its type checked when uploaded); once sent, the
    import keeps only its name."""
    row = _staged_image(session, principal, image_id)
    data = session.scalar(select(BizImportImage.data).where(BizImportImage.id == row.id))
    return Response(
        content=data or b"",
        media_type=row.mime,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, max-age=600",
        },
    )


@router.delete("/docstudio/images/{image_id}", status_code=204, dependencies=ds.CONFIRMED)
def delete_image(image_id: int, principal: CurrentPrincipal, session: SessionDep) -> None:
    """Take back a screenshot not yet sent with an import."""
    row = _staged_image(session, principal, image_id)
    session.delete(row)
    session.commit()


@router.get("/docstudio/imports/{import_id}", response_model=ImportOut)
def get_import(import_id: int, principal: CurrentPrincipal, session: SessionDep) -> ImportOut:
    return _import_out(session, principal, _import_for(session, principal, import_id))


def _may_choose(principal: Principal, row: BizImport) -> bool:
    bp = row.business_project_id
    if row.status == "ready":
        own = row.requested_by == principal.user_id and ds.may_use(principal, bp)
        return own or ds.may_approve(principal, bp)
    return row.status == "review" and ds.may_approve(principal, bp)


def may_choose(principal: Principal, row: BizImport) -> None:
    if row.status not in ("ready", "review"):
        raise HTTPException(409, "import không còn chỉnh được")
    if not _may_choose(principal, row):
        raise HTTPException(
            403,
            "import đang chờ duyệt: chỉ người duyệt sửa được"
            if row.status == "review"
            else "chỉ người import hoặc người duyệt chọn mục được",
        )


@router.patch("/docstudio/imports/{import_id}/items", response_model=ImportOut)
def choose_items(
    import_id: int, body: ItemsIn, principal: CurrentPrincipal, session: SessionDep
) -> ImportOut:
    """The importer picks while the result is ready; the approver adjusts while it waits."""
    row = _locked_import(session, principal, import_id)
    may_choose(principal, row)
    bp = row.business_project_id
    items = [dict(i) for i in row.items or []]
    by_id = {i.get("id"): i for i in items}
    for choice in body.items:
        item = by_id.get(choice.id)
        if item is None:
            raise HTTPException(422, f"mục {choice.id} không có trong import")
        if item.get("stage") == "applied":
            raise HTTPException(409, f"mục {choice.id} thuộc gói đã duyệt vào kho")
        given = choice.model_fields_set
        if "decision" in given:
            item["decision"] = choice.decision
        if item.get("label") == "gone":
            continue  # only taken out or kept
        if "label" in given and choice.label is not None:
            item["label"] = choice.label
        if "resolution" in given:
            original = item.get("original")
            if choice.resolution == "edited" and original and not original.get("whole"):
                raise HTTPException(
                    422, f"mục {choice.id} là bản gốc của nguồn: thay bản mới ở nguồn để sửa"
                )
            item["resolution"] = choice.resolution
        if "body" in given:
            item["edited_body"] = kb.clean_text(choice.body, kb.BODY_MAX) or None
        if item.get("resolution") == "edited" and not item.get("edited_body"):
            raise HTTPException(422, f"mục {choice.id}: sửa tay cần nội dung")
    row.items = items
    audit(
        session,
        principal.user_id,
        "docstudio.import.items",
        f"biz_import:{row.id}",
        business_project_id=bp,
        items=len(body.items),
    )
    session.commit()
    return _import_out(session, principal, row)


def _locked_import(session: Session, principal: Principal, import_id: int) -> BizImport:
    row = _import_for(session, principal, import_id)
    session.refresh(row, with_for_update=True)
    return row


@router.post("/docstudio/imports/{import_id}/submit", response_model=ImportOut)
def submit_import(
    import_id: int, principal: CurrentPrincipal, session: SessionDep, settings: SettingsDep
) -> ImportOut:
    row = _locked_import(session, principal, import_id)
    bp = row.business_project_id
    own = row.requested_by == principal.user_id and ds.may_use(principal, bp)
    if not own and not ds.may_approve(principal, bp):
        raise HTTPException(403, "chỉ người import gửi duyệt được")
    if row.status != "ready":
        raise HTTPException(409, "chỉ gửi duyệt được import đã đọc xong")
    items = [dict(i) for i in row.items or []]
    left = [i for i in items if i.get("stage") != "applied"]
    if not any(i.get("decision") == "approve" for i in left):
        raise HTTPException(422, "chọn ít nhất một mục để đưa vào kho")
    _fit_to_go_in(row, left)
    for item in left:
        item.pop("stage", None)  # a module sent back is looked at again
    row.items = items
    row.status = "review"
    row.submitted_by, row.submitted_at = principal.user_id, datetime.now(UTC)
    audit(
        session,
        principal.user_id,
        "docstudio.import.submit",
        f"biz_import:{row.id}",
        business_project_id=row.business_project_id,
    )
    picked = sum(1 for i in left if i.get("decision") == "approve")
    notify(
        session,
        approval.asked(session, settings, bp, "docstudio.approve"),
        kind="docstudio.import",
        title=f"Import #{row.id} chờ duyệt vào kho nghiệp vụ: {picked} mục",
        body=row.summary,
        link=f"/docstudio?project={bp}&tab=imports&import={row.id}",
        actor_id=principal.user_id,
        ref=f"biz_import:{row.id}",
    )
    session.commit()
    return _import_out(session, principal, row)


@router.post("/docstudio/imports/{import_id}/approve", response_model=ImportOut)
def approve_import(
    import_id: int,
    body: PackagesIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> ImportOut:
    """§4.5: the chosen items become a new version. Labels are worked out again against the
    knowledge as it is now (it may have moved on since the import read it). §12.5: of the
    modules named only, the others wait; the import is done when none is left."""
    row = _import_for(session, principal, import_id)
    bp = row.business_project_id
    if not ds.may_approve(principal, bp):
        raise HTTPException(403, "cần quyền duyệt DocStudio (docstudio.approve) ở dự án này")
    ds.lock(session, bp)
    session.refresh(row, with_for_update=True)
    if row.status != "review":
        raise HTTPException(409, "import không ở trạng thái chờ duyệt")
    current = kb.current_items(session, bp)
    items = [dict(i) for i in row.items or []]
    mine = [
        i
        for i in items
        if not i.get("stage") and (body.modules is None or _module(i) in body.modules)
    ]
    chosen = [i for i in mine if i.get("decision") == "approve"]
    if not chosen and not (mine and row.applied_version):
        raise HTTPException(422, "không có mục nào được chọn")
    _fit_to_go_in(row, chosen)
    removed = sum(1 for i in chosen if i.get("label") == "gone")
    if removed >= MANY_GONE and not (body.note or "").strip():
        raise HTTPException(422, f"duyệt gỡ {removed} mục khỏi kho cần ghi chú lý do")
    # Against today's knowledge: what was corrected or deleted since is looked at again first,
    # or an old import would silently undo it (§3.1).
    moved = kb.moved_on(chosen, current)
    if moved:
        row.items = items
        session.commit()
        names = "; ".join(i["title"][:60] for i in moved[:5])
        raise HTTPException(
            409, f"kho đã đổi ở {len(moved)} mục ({names}): xem lại và chọn lại các mục này"
        )
    unresolved = [
        i["title"]
        for i in chosen
        if i.get("label") == "conflict" and i.get("resolution") not in kb.RESOLUTIONS
    ]
    if unresolved:
        raise HTTPException(
            422, "còn mục mâu thuẫn chưa xử lý: " + "; ".join(t[:60] for t in unresolved[:5])
        )
    try:
        new_items, changed = kb.apply(current, chosen)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if chosen:
        note = (body.note or "").strip() or (row.summary or f"Import #{row.id}")
        version = kb.save_version(
            session, bp, new_items, user_id=principal.user_id, note=note, import_id=row.id
        )
        number = version.number
    else:
        # Nothing picked in these modules and an earlier one is in the knowledge already:
        # they are settled as they are, without a version that changes nothing.
        number = int(row.applied_version or 0)
    for item in mine:
        item["stage"] = "applied"  # settled, picked or not
    row.items = items
    row.applied_version = number
    if not any(not i.get("stage") for i in items):
        if any(i.get("stage") == "returned" for i in items):
            row.status = "ready"  # the modules sent back are the importer's to change
        else:
            row.status = "applied"
            _drop_images(session, row.id)
            library.applied(session, row, number)
            _documents_follow(session, settings, principal, row)
    row.decided_by, row.decided_at = principal.user_id, datetime.now(UTC)
    row.decision_note = (body.note or "").strip() or None
    audit(
        session,
        principal.user_id,
        "docstudio.import.approve",
        f"biz_import:{row.id}",
        business_project_id=bp,
        version=number,
        changed=changed,
    )
    session.commit()
    return _import_out(session, principal, row)


@router.post("/docstudio/imports/{import_id}/return", response_model=ImportOut)
def return_import(
    import_id: int, body: PackagesIn, principal: CurrentPrincipal, session: SessionDep
) -> ImportOut:
    """Back to the importer, who changes the picks and sends it again. §12.5: of the modules
    named only; the import goes back once no module is left to decide."""
    row = _locked_import(session, principal, import_id)
    if not ds.may_approve(principal, row.business_project_id):
        raise HTTPException(403, "cần quyền duyệt DocStudio (docstudio.approve) ở dự án này")
    if row.status != "review":
        raise HTTPException(409, "import không ở trạng thái chờ duyệt")
    items = [dict(i) for i in row.items or []]
    mine = [
        i
        for i in items
        if not i.get("stage") and (body.modules is None or _module(i) in body.modules)
    ]
    if not mine:
        raise HTTPException(422, "không có gói nào để trả lại")
    theirs = [dict(i) for i in items]  # as it was: which modules were sent back before
    for item in mine:
        item["stage"] = "returned"
    row.items = items
    if not any(not i.get("stage") for i in items):
        row.status = "ready"
    row.decided_by, row.decided_at = principal.user_id, datetime.now(UTC)
    said = (body.note or "").strip()
    if said and body.modules:
        said = f"{', '.join(sorted({_module(i) for i in mine}))}: {said}"
    earlier = row.decision_note if any(i.get("stage") == "returned" for i in theirs) else None
    row.decision_note = "\n".join(t for t in (earlier, said) if t)[:2000] or None
    audit(
        session,
        principal.user_id,
        "docstudio.import.return",
        f"biz_import:{row.id}",
        business_project_id=row.business_project_id,
    )
    session.commit()
    return _import_out(session, principal, row)


def _added(row: BizImport) -> list[str]:
    """The keys an import put in the knowledge as new items. What it changed was there before
    it and is not its own to take out: a rollback is how a change is undone."""
    whole = row.status == "applied"
    return [
        i["key"]
        for i in row.items or []
        if i.get("decision") == "approve"
        and i.get("label") == "new"
        and not i.get("matches")
        and (whole or i.get("stage") == "applied")
    ]


def _discard(
    session: Session, principal: Principal, rows: list[BizImport], *, items: bool = False
) -> int:
    """The rows are locked, the dự án too. Every check comes before the first change: all of
    them or none. An import already in the knowledge leaves the list and keeps what it put
    there, unless `items` (§12.9): then what it added goes too, as one new version, and its
    sources wait again. How many items went."""
    if not all(_may_discard(principal, row) for row in rows):
        raise HTTPException(
            403, "cần quyền huỷ import của mình (docstudio.import_delete), hoặc quyền duyệt"
        )
    if any(row.status == "discarded" for row in rows):
        raise HTTPException(409, "import đã được huỷ")
    removed = 0
    if items and rows:
        bp_id = rows[0].business_project_id
        if not ds.may(principal, "docstudio.kb_delete", bp_id):
            raise ds.denied("docstudio.kb_delete")
        keys = [k for row in rows for k in _added(row)]
        left, gone = kb.without(kb.current_items(session, bp_id), keys)
        if gone:
            removed = len(gone)
            named = ", ".join(f"#{row.id}" for row in rows[:10])
            version = kb.save_version(
                session,
                bp_id,
                left,
                user_id=principal.user_id,
                note=f"Xoá import {named}: gỡ {removed} mục nó đã thêm",
            )
            audit(
                session,
                principal.user_id,
                "docstudio.kb.delete",
                f"business_project:{bp_id}",
                business_project_id=bp_id,
                version=version.number,
                removed=removed,
                imports=[row.id for row in rows],
            )
    for row in rows:
        was = row.status
        row.status = "discarded"
        row.finished_at = row.finished_at or datetime.now(UTC)
        _drop_images(session, row.id)
        if items or was != "applied":
            # Not in the knowledge (any more): its sources wait again.
            library.released(session, row, forget=items)
        audit(
            session,
            principal.user_id,
            "docstudio.import.discard",
            f"biz_import:{row.id}",
            business_project_id=row.business_project_id,
            was=was,
            items=items,
        )
    return removed


@router.post(
    "/docstudio/imports/{import_id}/discard", response_model=ImportOut, dependencies=ds.CONFIRMED
)
def discard_import(
    import_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    body: DiscardIn | None = None,
) -> ImportOut:
    row = _import_for(session, principal, import_id)
    ds.lock(session, row.business_project_id)  # before the import, as an approval does
    session.refresh(row, with_for_update=True)
    _discard(session, principal, [row], items=bool(body and body.items))
    session.commit()
    return _import_out(session, principal, row)


@router.post("/docstudio/{bp_id}/imports/discard", status_code=204, dependencies=ds.CONFIRMED)
def discard_imports(
    bp_id: int, body: ImportsDiscard, principal: CurrentPrincipal, session: SessionDep
) -> None:
    """Several imports of the dự án dropped at once: all of them or none."""
    ds.project_for(session, principal, bp_id)
    ds.lock(session, bp_id)
    ids = set(body.ids)
    rows = list(
        session.scalars(
            select(BizImport)
            .where(BizImport.business_project_id == bp_id, BizImport.id.in_(ids))
            .order_by(BizImport.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if len(rows) != len(ids):
        raise HTTPException(409, "có import không còn ở đây: tải lại rồi chọn lại")
    _discard(session, principal, rows, items=body.items)
    session.commit()


@router.post("/docstudio/imports/{import_id}/retry", response_model=ImportOut)
def retry_import(
    import_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
) -> ImportOut:
    row = _import_for(session, principal, import_id)
    ds.lock(session, row.business_project_id)  # before the import, as an approval does
    session.refresh(row, with_for_update=True)
    bp = row.business_project_id
    if not ds.may_use(principal, bp):
        raise HTTPException(403, "bạn không có quyền dùng DocStudio ở dự án này")
    stuck = row.status in jobs.IMPORT_ACTIVE and not jobs.running(
        row.status, row.requested_at, row.started_at
    )
    if row.status != "failed" and not stuck:
        raise HTTPException(409, "chỉ chạy lại được import lỗi")
    try:
        library.retryable(session, row)
    except library.Refused as exc:
        raise HTTPException(409, str(exc)) from None
    with_ai = (row.input or {}).get("ai") is not False
    if with_ai:
        ds.check_quota(session, principal.user_id)
        _budget(session, settings)
    else:
        ds.check_plain(session, principal.user_id)
    row.status, row.error, row.progress = "queued", None, None
    row.requested_at, row.started_at, row.finished_at = datetime.now(UTC), None, None
    # Still its own requester's, whoever runs it again: "one's own import" gives rights over it.
    row.requested_by = row.requested_by or principal.user_id
    audit(
        session,
        principal.user_id,
        "docstudio.run" if with_ai else ds.PLAIN_ACTION,
        f"biz_import:{row.id}",
        business_project_id=bp,
    )
    session.commit()
    _enqueue(session, queue, row, "app.docstudio.jobs.import_job", "biz-import")
    return _import_out(session, principal, row)


# -- documents (F3, F4, F5, F6) -------------------------------------------------------------------


@router.get("/docstudio/{bp_id}/docs", response_model=list[DocBrief])
def list_docs(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    kind: Annotated[str | None, Query(max_length=20)] = None,
    status: Annotated[
        Literal["draft", "review", "returned", "approved", "failed"] | None, Query()
    ] = None,
    ids: Annotated[str | None, Query(pattern=r"^\d{1,18}(,\d{1,18})*$", max_length=6000)] = None,
    limit: Annotated[int, Query(ge=1, le=LIST_MAX)] = LIST_LIMIT,
) -> list[DocBrief]:
    """`ids`: these ones, those behind a number of the overview (38 §7)."""
    ds.project_for(session, principal, bp_id)
    query = (
        select(BizDoc)
        .where(BizDoc.business_project_id == bp_id, BizDoc.status != "discarded")
        .order_by(BizDoc.id.desc())
    )
    if ids:
        query = query.where(BizDoc.id.in_([int(i) for i in ids.split(",")]))
    else:
        query = query.limit(limit)
    if kind:
        query = query.where(BizDoc.kind == kind)
    if status:
        # The library of approved documents: its newest 100, not the newest 100 of any kind.
        query = query.where(BizDoc.status == status)
    if status == "approved":
        query = query.where(BizDoc.replaced_by.is_(None))
    rows = list(session.scalars(query))
    for doc in rows:
        if doc.status == "running":
            _sync_run(session, settings, doc)
    # Only the counts of cases and files: a document's result may hold megabytes of scripts.
    counts: dict[int, tuple[int | None, int | None]] = {}
    if rows:
        for doc_id, cases, files in session.execute(
            select(
                BizDoc.id,
                func.jsonb_array_length(BizDoc.result["cases"]),
                func.jsonb_array_length(BizDoc.result["files"]),
            ).where(BizDoc.id.in_([d.id for d in rows]))
        ):
            counts[doc_id] = (cases, files)
    current = kb.by_key(kb.current_items(session, bp_id))
    names = _names(session, {d.requested_by for d in rows} | {d.approved_by for d in rows})
    return [_doc_brief(d, names, current, counts.get(d.id, (None, None))) for d in rows]


def _check_parent(
    session: Session, bp_id: int, parent_id: int | None, kinds: tuple[str, ...]
) -> BizDoc | None:
    if parent_id is None:
        return None
    parent = session.get(BizDoc, parent_id, options=[undefer(BizDoc.result)])
    if parent is None or parent.business_project_id != bp_id or parent.kind not in kinds:
        raise HTTPException(422, "tài liệu nguồn không hợp lệ")
    if parent.replaced_by is not None:
        raise HTTPException(422, f"tài liệu nguồn đã có bản mới được duyệt (#{parent.replaced_by})")
    if parent.status not in DOC_WRITTEN:
        raise HTTPException(422, "tài liệu nguồn chưa có nội dung")
    return parent


def _start_automation(
    session: Session,
    settings: Settings,
    principal: Principal,
    command_queue: Queue,
    doc: BizDoc,
    parent: BizDoc,
    target: BizAutomationTarget,
) -> None:
    """§5 automation: a command run of the team's skill on the target repo, with the approved
    test cases written into the clone first."""
    if settings.llm_provider != "claude_code":
        raise HTTPException(409, "chạy command cần LLM_PROVIDER=claude_code")
    project = session.get(Project, target.project_id)
    out = _target_out(session, target)
    if project is None or not out.usable:
        raise HTTPException(409, out.blocked or "repo không dùng được")
    if project.business_project_id != doc.business_project_id:
        raise HTTPException(409, "repo không còn thuộc dự án này")
    if not command_catalog.COMMAND_NAME.match(target.command):
        raise HTTPException(422, "tên command không hợp lệ")
    bp = session.get(BusinessProject, doc.business_project_id)
    if target.command_source == "shared" and not (
        bp and bp.claude_repo_external_id and bp.claude_repo_path
    ):
        raise HTTPException(422, "dự án chưa có repo .claude dùng chung")
    busy = session.scalar(
        select(CommandRun.id)
        .where(CommandRun.project_id == project.id, CommandRun.status.in_(("queued", "running")))
        .limit(1)
    )
    if busy is not None:
        raise HTTPException(409, "repo đang chạy một command khác; đợi xong rồi thử lại")
    cases = list((parent.result or {}).get("cases") or [])
    if not cases:
        raise HTTPException(422, "bộ test case trống")
    items = kb.current_items(session, doc.business_project_id)
    cited = {r for c in cases for r in c.get("refs") or []}
    full, short = originals.expand(
        session, [i for i in items if i["key"] in cited], AUTOMATION_CHARS
    )
    doc.warnings = short or None
    items = [kb.by_key(full).get(i["key"], i) for i in items]
    files = automation.inputs(
        cases,
        items,
        project=bp.name if bp else "",
        framework=FRAMEWORK_LABEL.get(target.framework, target.framework),
        folder=target.folder,
        title=parent.title,
        instruction=doc.instruction,
    )
    run = CommandRun(
        project_id=project.id,
        business_project_id=doc.business_project_id,
        source=target.command_source,
        command=target.command,
        arguments=automation.arguments(target.framework, target.folder),
        ref=target.target_branch,
        status="queued",
        started_by_user_id=principal.user_id,
        meta={"inputs": files, "docstudio_doc": doc.id},
    )
    session.add(run)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "repo đang chạy một command khác; đợi xong rồi thử lại") from None
    doc.command_run_id = run.id
    audit(
        session,
        principal.user_id,
        "command.run",
        f"project:{project.id}",
        command=target.command,
        source=target.command_source,
        ref=target.target_branch,
        run_id=run.id,
        docstudio_doc=doc.id,
    )
    session.commit()
    timeout_s = int(effective(session, settings)["command_timeout_min"]) * 60
    try:
        command_queue.enqueue(
            "app.commands.jobs.run_command_job",
            run.id,
            timeout_s,
            job_id=job_id(run.id),
            job_timeout=job_timeout_s(timeout_s),
        )
    except Exception:
        log.exception("docstudio command run not queued")
        run.status, run.error, run.finished_at = "failed", "không xếp hàng được", datetime.now(UTC)
        doc.status, doc.error = "failed", "Không xếp hàng được; thử lại."
        session.commit()
        raise HTTPException(503, "the job queue is not reachable") from None


def _acceptance_doc(
    session: Session, principal: Principal, bp_id: int, title: str, scope: list[str], tz: str
) -> BizDoc:
    """§12.8: the report as a draft: the functions in scope, the approved documents it rests
    on, and how the cases those test case sets made in Testcase last ran."""
    head = kb.current(session, bp_id)
    items = list(head.items or []) if head else []
    scoped = kb.descendants(items, scope) if scope else kb.ordered(items)
    if not scoped:
        raise HTTPException(422, "phạm vi đã chọn không còn trong kho")
    keys = kb.by_key(items)
    wanted = {f["key"] for f in acceptance.functions_of(scoped)}

    def covers(doc: BizDoc) -> bool:
        mine = list(doc.scope or [])
        if scope and doc.imported and not mine:
            return False  # an upload without a place is about none (38 §11)
        return (
            not scope
            or not mine
            or any(
                a == b or a.startswith(f"{b}/") or b.startswith(f"{a}/")
                for a in scope
                for b in mine
            )
        )

    approved = [
        d
        for d in session.scalars(
            select(BizDoc)
            .where(
                BizDoc.business_project_id == bp_id,
                BizDoc.status == "approved",
                BizDoc.replaced_by.is_(None),
                BizDoc.kind.in_(("brd", "srs", "testcases")),
            )
            .order_by(BizDoc.id.desc())
            .limit(500)
        )
        if covers(d)
    ]
    labels = {"brd": "BRD", "srs": "SRS", "testcases": "Test case"}
    basis = acceptance.Basis([(labels[d.kind], d.id, d.title) for d in approved[:20]])
    tallies: dict[str, acceptance.Tally] = {}
    counted: set[tuple[int, int]] = set()
    sets = [d for d in approved if d.kind == "testcases" and d.case_ids and d.suite_id]
    every = sorted({int(c) for d in sets for c in d.case_ids})
    code_of: dict[int, str | None] = {}
    last: dict[int, str] = {}
    if every:
        code_of = {
            case_id: code
            for case_id, code in session.execute(
                select(TestCase.id, TestCase.code).where(TestCase.id.in_(every))
            )
        }
        when = func.coalesce(TestRunTest.tested_at, TestRunTest.created_at)
        # The run each case was last in, then every row of the case in that run: a case with
        # parameters has a row a set of values, and one failed row is a failed case.
        newest = dict(
            session.execute(
                select(TestRunTest.case_id, TestRunTest.run_id)
                .where(TestRunTest.case_id.in_(every))
                .distinct(TestRunTest.case_id)
                .order_by(TestRunTest.case_id, when.desc(), TestRunTest.id.desc())
            ).all()
        )
        seen_rows: dict[int, set[str]] = {}
        if newest:
            for case_id, run_id, status in session.execute(
                select(TestRunTest.case_id, TestRunTest.run_id, TestRunTest.status).where(
                    TestRunTest.case_id.in_(list(newest)),
                    TestRunTest.run_id.in_(set(newest.values())),
                )
            ):
                if case_id is not None and newest.get(case_id) == run_id:
                    seen_rows.setdefault(case_id, set()).add(status)
        for case_id, statuses in seen_rows.items():
            other = sorted(statuses - {"passed", "failed", "untested"})
            if "failed" in statuses:
                last[case_id] = "failed"
            elif other:
                last[case_id] = other[0]
            elif "untested" in statuses:
                last[case_id] = "untested"
            else:
                last[case_id] = "passed"
    for doc in sets:
        mine = {code_of[c]: c for c in doc.case_ids if code_of.get(c)}
        for case in (doc.result or {}).get("cases") or []:
            case_id = mine.get(f"TC-{case.get('id')}")
            if case_id is None:
                continue
            # A case is counted once, at the function of the first rule it follows.
            for ref in case.get("refs") or []:
                item = keys.get(ref)
                at = (item.get("parent") if item and item["kind"] == "rule" else ref) or ""
                if at in wanted:
                    if (doc.id, case_id) not in counted:
                        counted.add((doc.id, case_id))
                        tallies.setdefault(at, acceptance.Tally()).add(last.get(case_id))
                    break
    project = session.get(BusinessProject, bp_id)
    now = datetime.now(UTC)
    text, warnings = acceptance.body(
        project=project.name if project else "",
        title=title,
        items=scoped,
        version=head.number if head else None,
        basis=basis,
        tallies=tallies,
        today=now.astimezone(ZoneInfo(tz)).strftime("%d/%m/%Y"),
        template=templates.template_for(session, "acceptance", bp_id)[0],
    )
    doc = BizDoc(
        business_project_id=bp_id,
        kind="acceptance",
        title=title,
        status="draft",
        by_ai=False,
        scope=scope,
        body=text,
        warnings=warnings,
        refs=trace.refs_of(scoped),
        base_version=head.number if head else None,
        requested_by=principal.user_id,
        requested_at=now,
        started_at=now,
        finished_at=now,
    )
    session.add(doc)
    session.flush()
    audit(
        session,
        principal.user_id,
        ds.PLAIN_ACTION,
        f"biz_doc:{doc.id}",
        business_project_id=bp_id,
        kind="acceptance",
    )
    session.commit()
    return doc


def _generate_right(kind: str) -> str:
    """docs/specs/21 §18: writing a BRD / SRS is docstudio.generate; test cases and automation
    scripts docstudio.generate_tests."""
    return (
        "docstudio.generate" if kind in ("brd", "srs", "acceptance") else "docstudio.generate_tests"
    )


def _plain_doc(
    session: Session,
    principal: Principal,
    bp_id: int,
    kind: str,
    title: str,
    scope: list[str],
    parent: BizDoc | None,
    case_form: str | None = None,
) -> BizDoc:
    """§12: a draft made here and now, without a model: the template with its rule tables filled
    from the knowledge, or one empty case a rule."""
    head = kb.current(session, bp_id)
    items = list(head.items or []) if head else []
    scoped = kb.descendants(items, scope) if scope else kb.ordered(items)
    if not scoped:
        raise HTTPException(422, "phạm vi đã chọn không còn trong kho")
    shared = kb.inherited(items, scope)
    scope_refs = trace.refs_of(scoped + shared)
    now = datetime.now(UTC)
    doc = BizDoc(
        business_project_id=bp_id,
        kind=kind,
        title=title,
        status="draft",
        by_ai=False,
        case_form=case_form,
        scope=scope,
        parent_id=parent.id if parent else None,
        base_version=head.number if head else None,
        requested_by=principal.user_id,
        requested_at=now,
        started_at=now,
        finished_at=now,
    )
    if kind in templates.TEMPLATE_KINDS:
        template, _where = templates.template_for(session, kind, bp_id)
        doc.body, doc.warnings = plain.doc_body(template, scoped, shared, scope)
        doc.refs = scope_refs
    else:
        made, doc.warnings = plain.cases(scoped)
        if not made:
            raise HTTPException(422, "phạm vi đã chọn không có quy tắc nào để lập test case")
        doc.result = {"cases": made}
        doc.refs = trace.case_refs(made, scope_refs)
    session.add(doc)
    session.flush()
    audit(
        session,
        principal.user_id,
        ds.PLAIN_ACTION,
        f"biz_doc:{doc.id}",
        business_project_id=bp_id,
        kind=kind,
    )
    session.commit()
    return doc


@router.post("/docstudio/{bp_id}/docs", response_model=DocOut, status_code=201)
def create_doc(
    bp_id: int,
    body: DocIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
    command_queue: CommandQueueDep,
) -> DocOut:
    # docs/specs/21 §18: BRD / SRS are docstudio.generate, test cases and scripts
    # docstudio.generate_tests.
    ds.project_for(session, principal, bp_id, need=_generate_right(body.kind))
    items = kb.current_items(session, bp_id)
    keys = kb.by_key(items)
    scope = list(dict.fromkeys(k for k in body.scope if k in keys))
    now = datetime.now(UTC)
    if body.kind == "automation":
        parent = _check_parent(session, bp_id, body.parent_id, ("testcases",))
        if parent is None or parent.status != "approved":
            raise HTTPException(422, "chọn một bộ test case đã duyệt")
        if parent.imported:
            raise HTTPException(422, "bộ tải lên từ file chưa có test case để viết script")
        target = session.get(BizAutomationTarget, body.target_id) if body.target_id else None
        if target is None or target.business_project_id != bp_id:
            raise HTTPException(422, "chọn repo automation của dự án")
        ds.check_quota(session, principal.user_id)
        _budget(session, settings)
        doc = BizDoc(
            business_project_id=bp_id,
            kind="automation",
            title=(body.title or f"Automation - {parent.title}")[:200],
            status="running",
            scope=list(parent.scope or []),
            parent_id=parent.id,
            instruction=(body.instruction or "").strip() or None,
            target_id=target.id,
            refs=dict(parent.refs or {}),
            base_version=parent.base_version,
            requested_by=principal.user_id,
            requested_at=now,
            started_at=now,
        )
        session.add(doc)
        session.flush()
        audit(
            session,
            principal.user_id,
            "docstudio.run",
            f"biz_doc:{doc.id}",
            business_project_id=bp_id,
        )
        _start_automation(session, settings, principal, command_queue, doc, parent, target)
        return _doc_out(session, settings, principal, doc)
    if not items:
        raise HTTPException(422, "kho nghiệp vụ trống: import và duyệt nghiệp vụ trước")
    if body.scope and not scope:
        raise HTTPException(422, "phạm vi đã chọn không có trong kho")
    if body.kind == "acceptance":
        # §12.8: written from what the system holds, whatever `ai` says.
        ds.check_plain(session, principal.user_id)
        names = [keys[k]["title"] for k in scope[:3]]
        title = body.title or "Biên bản nghiệm thu - " + (", ".join(names) or "toàn bộ kho")
        doc = _acceptance_doc(session, principal, bp_id, title[:200], scope, settings.report_tz)
        return _doc_out(session, settings, principal, doc)
    parent_kinds = {"srs": ("brd",), "testcases": ("brd", "srs"), "brd": ()}[body.kind]
    parent = _check_parent(session, bp_id, body.parent_id, parent_kinds) if parent_kinds else None
    if parent is not None and not scope:
        scope = list(parent.scope or [])
        if parent.imported:  # its places may not be in the knowledge, and none is not "all"
            scope = [k for k in scope if k in keys]
            if not scope:
                raise HTTPException(
                    422, "tài liệu tải lên này chưa gắn chức năng nào có trong kho: chọn phạm vi"
                )
    if body.ai:
        ds.llm_allowed(session, bp_id)
        ds.check_quota(session, principal.user_id)
        _budget(session, settings)
    else:
        ds.check_plain(session, principal.user_id)
    form = body.case_form if body.kind == "testcases" else None
    label = {"brd": "BRD", "srs": "SRS", "testcases": "Test case"}[body.kind]
    names = [keys[k]["title"] for k in scope[:3]]
    title = body.title or f"{label} - " + (", ".join(names) if names else "toàn bộ kho")
    if not body.ai:
        doc = _plain_doc(session, principal, bp_id, body.kind, title[:200], scope, parent, form)
        return _doc_out(session, settings, principal, doc)
    doc = BizDoc(
        business_project_id=bp_id,
        kind=body.kind,
        title=title[:200],
        status="queued",
        case_form=form,
        options=body.case_options.model_dump()
        if body.case_options and body.kind == "testcases"
        else None,
        scope=scope,
        parent_id=parent.id if parent else None,
        instruction=(body.instruction or "").strip() or None,
        requested_by=principal.user_id,
        requested_at=now,
    )
    session.add(doc)
    session.flush()
    audit(
        session,
        principal.user_id,
        "docstudio.run",
        f"biz_doc:{doc.id}",
        business_project_id=bp_id,
        kind=body.kind,
    )
    session.commit()
    _enqueue(session, queue, doc, "app.docstudio.jobs.doc_job", "biz-doc")
    return _doc_out(session, settings, principal, doc)


@router.get("/docstudio/docs/{doc_id}", response_model=DocOut)
def get_doc(
    doc_id: int, principal: CurrentPrincipal, session: SessionDep, settings: SettingsDep
) -> DocOut:
    return _doc_out(session, settings, principal, _doc_for(session, principal, doc_id))


def _editable(
    session: Session, principal: Principal, doc_id: int, need: str = "docstudio.draft"
) -> BizDoc:
    doc = _doc_for(session, principal, doc_id)
    session.refresh(doc, with_for_update=True)
    # The refresh leaves the deferred content unloaded, and the brief counts cases from it.
    session.refresh(doc, ["body", "result", "case_review"])
    if not ds.may(principal, need, doc.business_project_id):
        raise ds.denied(need)
    return doc


def _check_steps(raw: Any, n: int) -> None:
    """What a person typed is refused, never cut without a word."""
    if not isinstance(raw, dict):
        return
    steps = [s for s in raw.get("steps") or [] if isinstance(s, dict)]
    if len(steps) > 40 or len(raw.get("refs") or []) > 20:
        raise HTTPException(422, f"test case {n}: tối đa 40 bước và 20 quy tắc")
    for i, step in enumerate(steps, start=1):
        if str(step.get("expected") or "").strip() and not str(step.get("action") or "").strip():
            raise HTTPException(422, f"test case {n}: bước {i} có kết quả mà chưa có thao tác")


@router.patch("/docstudio/docs/{doc_id}", response_model=DocOut)
def edit_doc(
    doc_id: int,
    body: DocPatch,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """A draft, or one sent back. An approved document stays as it is: a revision is edited."""
    doc = _editable(session, principal, doc_id)
    if doc.status == "review":
        raise HTTPException(409, "tài liệu đang chờ duyệt: rút lại rồi mới sửa")
    if doc.status == "approved":
        raise HTTPException(409, "tài liệu đã duyệt: mở bản sửa đổi để sửa")
    if doc.status not in EDITABLE:
        raise HTTPException(409, "tài liệu chưa sẵn sàng để sửa")
    _written_here(doc)
    if body.base_hash and body.base_hash != content_hash(doc):
        raise HTTPException(409, "tài liệu vừa được người khác lưu trong lúc bạn sửa")
    if body.base_status and body.base_status != doc.status:
        raise HTTPException(409, "tài liệu vừa đổi trạng thái (duyệt, trả lại) trong lúc bạn sửa")
    given = body.model_fields_set
    items: list[dict[str, Any]] | None = None
    if "title" in given and body.title:
        doc.title = kb.clean_text(" ".join(body.title.split()), 200) or doc.title
    if "body" in given:
        if doc.kind not in TEXT_KINDS or not body.body:
            raise HTTPException(422, "cần nội dung văn bản (BRD / SRS / biên bản nghiệm thu)")
        doc.body = body.body
    if "cases" in given and body.cases is not None:
        if doc.kind != "testcases":
            raise HTTPException(422, "tài liệu này không có danh sách test case")
        items = kb.current_items(session, doc.business_project_id)
        current = kb.by_key(items)
        # Also the rules of a case dropped since: taking that back is accepted.
        old_refs = {**((doc.result or {}).get("past_refs") or {}), **(doc.refs or {})}
        # What the knowledge holds now, and what the set rested on: a rule gone since stays
        # named (the set is stale) instead of being dropped by a save.
        valid = set(current) | set(old_refs)
        wide = gate.places_with_rules(items) - set(old_refs)
        cases = []
        # A case keeps its number (it is the case's code in Testcase); one sent without a
        # number takes the next one never used, and no two share one.
        given_ids = [r.get("id") for r in body.cases if isinstance(r, dict)]
        used = {int(i) for i in given_ids if isinstance(i, int)}
        used |= {int(c["id"]) for c in (doc.result or {}).get("cases") or [] if "id" in c}
        taken: set[int] = set()
        for n, raw in enumerate(body.cases, start=1):
            if isinstance(raw, dict) and not isinstance(raw.get("id"), int):
                raw = {**raw, "id": max(used, default=0) + 1}
                used.add(raw["id"])
            _check_steps(raw, n)
            case = ai.clean_case(raw, valid, n)
            if case is None:
                raise HTTPException(422, f"test case {n}: cần tiêu đề và ít nhất một Rx/AC hợp lệ")
            if any(r in wide for r in case["refs"]):
                raise HTTPException(
                    422, f"test case {n}: gắn với quy tắc cụ thể, không gắn cả chức năng"
                )
            if case["id"] in taken:
                raise HTTPException(
                    422, f"test case {n}: số {case['id']} đã dùng cho một test case khác"
                )
            taken.add(case["id"])
            cases.append(case)
        if not cases:
            raise HTTPException(422, "bộ cần ít nhất một test case")
        refs = {}
        for key in {r for c in cases for r in c["refs"]}:
            # A ref kept keeps the content it was written from (staleness stays visible).
            refs[key] = old_refs.get(key) or current[key]["hash"]
        last = max(int((doc.result or {}).get("last_id") or 0), *used, *taken)
        doc.result = {**(doc.result or {}), "cases": cases, "last_id": last, "past_refs": old_refs}
        doc.refs = refs
    if "files" in given and body.files is not None:
        if doc.kind != "automation":
            raise HTTPException(422, "chỉ tài liệu automation có file")
        target = session.get(BizAutomationTarget, doc.target_id) if doc.target_id else None
        folder = target.folder if target else ""
        files = []
        total = 0
        for raw in body.files:
            path = str(raw.get("path") or "").strip()
            content = str(raw.get("content") or "")
            if not path or not automation._keep(path, folder):
                raise HTTPException(422, f"file {path[:80]} phải nằm trong `{folder}`")
            total += len(content.encode())
            if total > automation.MAX_TOTAL_BYTES:
                raise HTTPException(422, "tổng dung lượng file quá 2 MB")
            files.append({"path": path, "content": content, "size": len(content.encode())})
        doc.result = {**(doc.result or {}), "files": files}
    # Cases are saved as they are typed: one line of audit for a sitting, not one a save.
    sitting = (
        given <= {"cases", "base_hash", "base_status"}
        and doc.edited_by == principal.user_id
        and doc.status == "draft"
        and doc.updated_at > datetime.now(UTC) - EDIT_SITTING
    )
    doc.status = "draft"  # one sent back, once changed, is to be sent again
    doc.edited_by = principal.user_id
    approval.wrote(doc, principal.user_id)
    questions.settle(session, doc, principal.user_id)
    if not sitting:
        audit(
            session,
            principal.user_id,
            "docstudio.doc.edit",
            f"biz_doc:{doc.id}",
            business_project_id=doc.business_project_id,
        )
    session.commit()
    return _doc_out(session, settings, principal, doc, items)


def _replaced(session: Session, doc: BizDoc) -> BizDoc | None:
    """The approved document `doc` takes the place of: the one it was made from, or, that one
    gone or replaced since, the one that holds now. The dự án is locked."""
    at = doc.revision_of
    seen = {doc.id}
    while at is not None and at not in seen:
        seen.add(at)
        old = session.get(BizDoc, at, options=DOC_CONTENT, with_for_update=True)
        if old is None:
            return None
        if old.status == "approved":
            if old.replaced_by is None:
                return old
            at = old.replaced_by
        elif old.status == "discarded":
            at = old.revision_of
        else:
            return None
    return None


def _give_back(session: Session, doc: BizDoc) -> None:
    """An approved document goes: what it replaced is replaced by what replaced it, or holds
    again, with the cases it has in Testcase now. The dự án is locked."""
    for old in session.scalars(
        select(BizDoc)
        .where(BizDoc.replaced_by == doc.id)
        .options(*DOC_CONTENT)
        .order_by(BizDoc.id.desc())
        .with_for_update()
    ):
        old.replaced_by = doc.replaced_by
        if doc.replaced_by is None and old.kind == "testcases" and doc.suite_id is not None:
            old.suite_id, old.case_ids = doc.suite_id, list(doc.case_ids or [])
            last = [int((d.result or {}).get("last_id") or 0) for d in (old, doc)]
            old.result = {**(old.result or {}), "last_id": max(last)}


@router.delete("/docstudio/docs/{doc_id}", status_code=204, dependencies=ds.CONFIRMED)
def discard_doc(doc_id: int, principal: CurrentPrincipal, session: SessionDep) -> Response:
    """A draft or a failed run is dropped (kept as `discarded`, never deleted); an approved
    document needs the approver too."""
    ds.lock(session, _doc_for(session, principal, doc_id).business_project_id)
    doc = _editable(session, principal, doc_id, "docstudio.doc_delete")
    if doc.status == "approved" and not ds.may(
        principal, "docstudio.doc_approve", doc.business_project_id
    ):
        raise HTTPException(403, "tài liệu đã duyệt: cần thêm quyền duyệt tài liệu để xoá")
    if doc.status == "review" and not ds.may(
        principal, "docstudio.doc_approve", doc.business_project_id
    ):
        # §12.3: not from under the approver who is reading it.
        raise HTTPException(409, "tài liệu đang chờ duyệt: rút lại rồi mới xoá")
    if _in_progress(doc):
        raise HTTPException(409, "tài liệu đang được sinh; đợi xong rồi xoá")
    if doc.status == "discarded":
        raise HTTPException(409, "tài liệu đã bị xoá")
    if doc.status == "approved":
        _give_back(session, doc)
    doc.status = "discarded"
    audit(
        session,
        principal.user_id,
        "docstudio.doc.discard",
        f"biz_doc:{doc.id}",
        business_project_id=doc.business_project_id,
    )
    session.commit()
    return Response(status_code=204)


@router.post("/docstudio/docs/{doc_id}/approve", response_model=DocOut)
def approve_doc(
    doc_id: int,
    body: ApproveDocIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """The approver approves what they read: a change since (`content_hash`) is refused. 38 §5:
    only what was sent for approval, not one's own, and nothing left open without a reason.
    Whoever holds the right may, also when somebody else was asked."""
    ds.lock(session, _doc_for(session, principal, doc_id).business_project_id)
    doc = _editable(session, principal, doc_id, "docstudio.doc_approve")
    bp = doc.business_project_id
    if doc.status != "review":
        raise HTTPException(409, "chỉ duyệt được tài liệu đang chờ duyệt")
    if approval.own(doc, principal.user_id) and not approval.settings_of(session, bp)[0]:
        raise HTTPException(403, "bạn tạo, sửa hoặc gửi tài liệu này: cần người khác duyệt")
    if body.content_hash != content_hash(doc):
        raise HTTPException(409, "tài liệu vừa được sửa; tải lại và xem bản mới trước khi duyệt")
    left = _blockers(doc, kb.current_items(session, bp), case_states(doc))
    reason = " ".join((body.reason or "").split())
    if left and not reason:
        raise HTTPException(409, "chưa duyệt được: " + "; ".join(b["text"] for b in left))
    _approved(
        session,
        doc,
        principal.user_id,
        **({"override": [b["code"] for b in left], "reason": reason} if left else {}),
    )
    session.commit()
    return _doc_out(session, settings, principal, doc)


def _approved(session: Session, doc: BizDoc, user_id: int, **said: Any) -> None:
    """A document waiting becomes the approved one, in the place of the one it was made from.
    The dự án is locked; whether `user_id` may is the caller's to check."""
    doc.status = "approved"
    doc.approved_by, doc.approved_at = user_id, datetime.now(UTC)
    doc.override_note = said.get("reason")
    old = _replaced(session, doc)
    if old is not None:
        old.replaced_by = doc.id
        if old.kind == "testcases" and old.suite_id is not None:
            # Pushed or synced since the revision was opened: the same cases go on.
            doc.suite_id, doc.case_ids = old.suite_id, list(old.case_ids or [])
    approval.decided(session, doc, actor_id=user_id)
    audit(
        session,
        user_id,
        "docstudio.doc.approve",
        f"biz_doc:{doc.id}",
        business_project_id=doc.business_project_id,
        kind=doc.kind,
        **said,
    )


def _documents_follow(
    session: Session, settings: Settings, principal: Principal, row: BizImport
) -> None:
    """38 §12: the uploaded documents of an import that went into the knowledge. One waiting to
    be approved as a document is approved with it, and the newer file of an approved document
    takes its place, when whoever approves the import may approve the document too (the right,
    and not their own unless the dự án lets them); otherwise it waits for its approver as before.
    Only a file of which something went in: one whose items were all left out was not approved
    by anyone. A draft, or one sent back, is nobody's to approve and stays as it is. The dự án is
    locked; the documents are read locked, as a return or a withdrawal locks them alone."""
    bp = row.business_project_id
    may = ds.may(principal, "docstudio.doc_approve", bp)
    alone = approval.settings_of(session, bp)[0]
    went = [
        i.get("source") or {}
        for i in row.items or []
        if i.get("decision") == "approve" and i.get("stage") == "applied"
    ]
    taken = session.execute(
        select(BizSourceVersion, BizSource)
        .join(BizSource, BizSource.id == BizSourceVersion.source_id)
        .where(
            BizSourceVersion.import_id == row.id,
            BizSource.type == "doc",
            BizSource.deleted_at.is_(None),
        )
        .order_by(BizSourceVersion.id)
    ).all()
    now = datetime.now(UTC)
    holders: list[Any] | None = None
    for version, source in taken:
        name = kb.clean_text(source.name, kb.SOURCE_MAX)
        if not any(s.get("version") == version.id or s.get("name") == name for s in went):
            continue
        docs = shelf.standing(session, source.id, lock=True)
        here = [d for d in docs if d.source_version_id == version.id]
        waiting = [d for d in here if d.status == "review"]
        fresh: list[BizDoc] = []
        text: str | None = None
        for old in docs:
            if (
                old.status != "approved"
                or (old.source_version_id or 0) >= version.id
                # One document of a kind at a time: another being written or waiting, of this
                # file or of one before, is settled first by its own approver.
                or any(d.kind == old.kind and d.status != "approved" for d in docs)
                or any(d.kind == old.kind for d in here)
            ):
                continue
            if text is None:
                text = (
                    session.scalar(
                        select(BizSourceVersion.text).where(BizSourceVersion.id == version.id)
                    )
                    or ""
                )
            if not text:
                break
            doc = shelf.draft(
                session,
                source,
                version,
                text,
                kind=old.kind,
                title=old.title,
                scope=list(old.scope or []),
                base=old,
                by=version.created_by,
            )
            doc.status = "review"
            doc.submitted_at = now  # sent by nobody: it came with the import
            audit(
                session,
                principal.user_id,
                "docstudio.doc.follow",
                f"biz_doc:{doc.id}",
                business_project_id=bp,
                kind=doc.kind,
                source=source.id,
                uploader=version.created_by,
                import_id=row.id,
            )
            here.append(doc)
            fresh.append(doc)
        for doc in [*waiting, *fresh]:
            if may and (alone or not approval.own(doc, principal.user_id)):
                doc.base_version = row.applied_version
                _approved(session, doc, principal.user_id, import_id=row.id)
            elif doc in fresh:
                if holders is None:
                    holders = approval.holders(session, settings, bp, "docstudio.doc_approve")
                approval.waits(session, settings, doc, actor_id=principal.user_id, may=holders)


def _not_replaced(doc: BizDoc) -> None:
    if doc.replaced_by is not None:
        raise HTTPException(409, f"đã có bản mới được duyệt (#{doc.replaced_by}): dùng bản đó")


class SubmitDocIn(BaseModel):
    approver_id: int | None = None  # None: whoever may approve in the dự án
    content_hash: str | None = Field(default=None, max_length=64)  # what the sender saw


class ReturnDocIn(BaseModel):
    note: str = Field(min_length=3, max_length=1000)


def _moved(
    session: Session, settings: Settings, principal: Principal, doc: BizDoc, action: str
) -> DocOut:
    audit(
        session,
        principal.user_id,
        f"docstudio.doc.{action}",
        f"biz_doc:{doc.id}",
        business_project_id=doc.business_project_id,
        kind=doc.kind,
    )
    session.commit()
    return _doc_out(session, settings, principal, doc)


@router.post("/docstudio/docs/{doc_id}/submit", response_model=DocOut)
def submit_doc(
    doc_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    body: SubmitDocIn | None = None,
) -> DocOut:
    """§12.3 "Gửi duyệt": a draft, or one that came back, goes to the approver and is not
    changed until it is approved, returned or withdrawn."""
    doc = _editable(session, principal, doc_id)
    if doc.status not in ("draft", "returned"):
        raise HTTPException(409, "chỉ gửi duyệt được bản nháp")
    if body and body.content_hash and body.content_hash != content_hash(doc):
        raise HTTPException(409, "tài liệu vừa được người khác lưu: xem lại rồi gửi")
    bp = doc.business_project_id
    approver = body.approver_id if body else None
    if approver is not None:
        may = approval.holders(session, settings, bp, "docstudio.doc_approve")
        if approver not in {u.id for u, _ in may}:
            raise HTTPException(422, "người được chọn không có quyền duyệt tài liệu ở dự án này")
        mine = approver == principal.user_id or approval.own(doc, approver)
        if mine and not approval.settings_of(session, bp)[0]:
            raise HTTPException(422, "người được chọn đã tạo hoặc sửa tài liệu: chọn người khác")
    doc.status = "review"
    doc.submitted_by, doc.submitted_at = principal.user_id, datetime.now(UTC)
    doc.approver_id, doc.reminded_at = approver, None
    approval.wrote(doc, principal.user_id)
    approval.waits(session, settings, doc, actor_id=principal.user_id)
    return _moved(session, settings, principal, doc, "submit")


@router.post("/docstudio/docs/{doc_id}/withdraw", response_model=DocOut)
def withdraw_doc(
    doc_id: int, principal: CurrentPrincipal, session: SessionDep, settings: SettingsDep
) -> DocOut:
    """ "Rút lại để sửa": back to a draft, whoever of the drafters asks."""
    doc = _editable(session, principal, doc_id)
    if doc.status != "review":
        raise HTTPException(409, "tài liệu không ở trạng thái chờ duyệt")
    doc.status = "draft"
    return _moved(session, settings, principal, doc, "withdraw")


@router.post("/docstudio/docs/{doc_id}/return", response_model=DocOut)
def return_doc(
    doc_id: int,
    body: ReturnDocIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """ "Trả lại": the approver says what is missing; the drafter changes it and sends again."""
    doc = _editable(session, principal, doc_id, "docstudio.doc_approve")
    if doc.status != "review":
        raise HTTPException(409, "chỉ trả lại được tài liệu đang chờ duyệt")
    doc.status = "returned"
    doc.returned_by, doc.return_note = principal.user_id, " ".join(body.note.split())
    approval.decided(session, doc, actor_id=principal.user_id, note=doc.return_note)
    return _moved(session, settings, principal, doc, "return")


@router.post("/docstudio/docs/{doc_id}/clone", response_model=DocOut, status_code=201)
def clone_doc(
    doc_id: int, principal: CurrentPrincipal, session: SessionDep, settings: SettingsDep
) -> DocOut:
    """ "Mở bản sửa đổi" (38 §5): a draft with the content of an approved document, which stays
    approved as it is until the revision is. One at a time: the one open already is given."""
    old = _editable(session, principal, doc_id)
    if old.status != "approved":
        raise HTTPException(409, "chỉ mở bản sửa đổi từ tài liệu đã duyệt")
    _written_here(old)
    if old.replaced_by is not None:
        raise HTTPException(409, f"tài liệu đã có bản mới được duyệt (#{old.replaced_by})")
    open_ = session.scalar(
        select(BizDoc.id)
        .where(BizDoc.revision_of == old.id, BizDoc.status.in_(DOC_OPEN))
        .order_by(BizDoc.id.desc())
        .limit(1)
    )
    if open_ is not None:
        session.rollback()
        return _doc_out(session, settings, principal, _doc_for(session, principal, open_))
    ds.check_plain(session, principal.user_id)
    now = datetime.now(UTC)
    suffix = " (bản sửa)"
    base = old.title.removesuffix(suffix)[: 200 - len(suffix)]
    doc = BizDoc(
        business_project_id=old.business_project_id,
        kind=old.kind,
        title=base + suffix,
        status="draft",
        by_ai=old.by_ai,
        case_form=old.case_form,
        options=old.options,
        # §12.10: approved in its turn, it goes over the cases the old one made.
        suite_id=old.suite_id,
        case_ids=list(old.case_ids or []),
        scope=list(old.scope or []),
        parent_id=old.parent_id,
        target_id=old.target_id,
        revision_of=old.id,
        instruction=old.instruction,
        body=old.body,
        result=dict(old.result) if old.result else None,
        warnings=[f"Tạo từ tài liệu đã duyệt #{old.id}."],
        refs=dict(old.refs or {}),
        base_version=old.base_version,
        model=old.model,
        requested_by=principal.user_id,
        requested_at=now,
        started_at=now,
        finished_at=now,
    )
    session.add(doc)
    session.flush()
    audit(
        session,
        principal.user_id,
        ds.PLAIN_ACTION,
        f"biz_doc:{doc.id}",
        business_project_id=doc.business_project_id,
        kind=doc.kind,
        clone_of=old.id,
    )
    session.commit()
    return _doc_out(session, settings, principal, doc)


@router.post("/docstudio/docs/{doc_id}/regenerate", response_model=DocOut, status_code=201)
def regenerate_doc(
    doc_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
    command_queue: CommandQueueDep,
) -> DocOut:
    """A new document of the same kind, scope and sources from today's knowledge (the old one
    stays as it was, to compare)."""
    old = _doc_for(session, principal, doc_id)
    _written_here(old)
    parent_id = old.parent_id
    while parent_id is not None:  # from the approved one that holds now
        newer = session.scalar(select(BizDoc.replaced_by).where(BizDoc.id == parent_id))
        if newer is None:
            break
        parent_id = newer
    body = DocIn(
        kind=old.kind,
        scope=list(old.scope or []),
        parent_id=parent_id,
        instruction=old.instruction,
        target_id=old.target_id,
        title=old.title,
        case_form=old.case_form if old.case_form in ("text", "steps") else None,
        case_options=CaseOptions(**old.options) if old.options else None,
        ai=old.by_ai,  # as it was made: a filled template is not handed to a model unasked
    )
    revises = old.id if old.status == "approved" else old.revision_of
    out = create_doc(
        old.business_project_id, body, principal, session, settings, queue, command_queue
    )
    # A text written again takes the place of the approved one. Not a set of cases: its numbers
    # start again, and would go over other cases in Testcase.
    if revises is not None and old.kind in TEXT_KINDS:
        session.execute(update(BizDoc).where(BizDoc.id == out.id).values(revision_of=revises))
        session.commit()
        out.revision_of = revises
    return out


class CheckedIn(BaseModel):
    content_hash: str = Field(min_length=1, max_length=64)


@router.post("/docstudio/docs/{doc_id}/checked", response_model=DocOut)
def checked_doc(
    doc_id: int,
    body: CheckedIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """ "Đã đối chiếu với kho" (38 §5): a person read what changed in the knowledge and says the
    document holds, corrected by hand or as it is. It rests on today's items from now on."""
    doc = _editable(session, principal, doc_id)
    if doc.status not in EDITABLE:
        raise HTTPException(409, "chỉ xác nhận được trên bản nháp")
    if body.content_hash != content_hash(doc):
        raise HTTPException(409, "tài liệu vừa được sửa: tải lại rồi xác nhận")
    head = kb.current(session, doc.business_project_id)
    items = list(head.items or []) if head else []
    current = kb.by_key(items)
    result = dict(doc.result or {})
    if doc.kind == "testcases":
        cases = [
            {**c, "refs": [r for r in c.get("refs") or [] if r in current]}
            for c in result.get("cases") or []
        ]
        bare = [f"TC-{c['id']}" for c in cases if not c["refs"]]
        if bare:
            said = ", ".join(bare[:8])
            raise HTTPException(
                409, f"quy tắc của {said} không còn trong kho: gắn lại hoặc bỏ test case"
            )
        result["cases"] = cases
    if result:
        doc.result = {**result, "past_refs": {}}
    changed = _staleness(doc, current)
    doc.refs = {k: current[k]["hash"] for k in doc.refs or {} if k in current}
    doc.base_version = head.number if head else None
    approval.wrote(doc, principal.user_id)
    audit(
        session,
        principal.user_id,
        "docstudio.doc.checked",
        f"biz_doc:{doc.id}",
        business_project_id=doc.business_project_id,
        changed=changed.changed[:50],
        removed=changed.removed[:50],
    )
    session.commit()
    return _doc_out(session, settings, principal, doc, items)


@router.post("/docstudio/docs/{doc_id}/comments", response_model=DocOut, status_code=201)
def comment_doc(
    doc_id: int,
    body: CommentIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    doc = _doc_for(session, principal, doc_id)
    bp = doc.business_project_id
    if not ds.may_comment(principal, bp):
        raise HTTPException(403, "bạn không có quyền góp ý tài liệu này")
    session.add(BizDocComment(doc_id=doc.id, user_id=principal.user_id, body=body.body.strip()))
    session.commit()
    return _doc_out(session, settings, principal, doc)


def _comment_for(session: Session, doc: BizDoc, comment_id: int) -> BizDocComment:
    row = session.get(BizDocComment, comment_id, with_for_update=True)
    if row is None or row.doc_id != doc.id:
        raise HTTPException(404, "góp ý không tồn tại")
    return row


@router.patch("/docstudio/docs/{doc_id}/comments/{comment_id}", response_model=DocOut)
def edit_comment(
    doc_id: int,
    comment_id: int,
    body: CommentIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """Only one's own words."""
    doc = _doc_for(session, principal, doc_id)
    row = _comment_for(session, doc, comment_id)
    if not _own_comment(principal, doc.business_project_id, row):
        raise HTTPException(403, "chỉ người viết sửa được góp ý của mình")
    row.body, row.edited_at = body.body.strip(), datetime.now(UTC)
    session.commit()
    return _doc_out(session, settings, principal, doc)


@router.delete(
    "/docstudio/docs/{doc_id}/comments/{comment_id}",
    response_model=DocOut,
    dependencies=ds.CONFIRMED,
)
def delete_comment(
    doc_id: int,
    comment_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    doc = _doc_for(session, principal, doc_id)
    bp = doc.business_project_id
    row = _comment_for(session, doc, comment_id)
    if not _own_comment(principal, bp, row) and not ds.may(
        principal, "docstudio.comment_moderate", bp
    ):
        raise ds.denied("docstudio.comment_moderate")
    session.delete(row)
    audit(
        session,
        principal.user_id,
        "docstudio.comment.delete",
        f"biz_doc:{doc.id}",
        business_project_id=bp,
        comment=comment_id,
        author=row.user_id,
    )
    session.commit()
    return _doc_out(session, settings, principal, doc)


def _codes(session: Session, bp_id: int, refs: dict[str, str]) -> dict[str, str]:
    current = kb.by_key(kb.current_items(session, bp_id))
    return {k: (current[k].get("code") or current[k]["title"]) if k in current else k for k in refs}


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def attachment(name: str) -> str:
    plain = re.sub(r"[^A-Za-z0-9._-]+", "_", name) or "document"
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"


def _uploaded(session: Session, doc: BizDoc) -> tuple[bytes, str, str]:
    """38 §11: (the file as it was given, its type, its name); its text when none was kept."""
    kept = session.scalar(
        select(BizSourceFile)
        .where(BizSourceFile.version_id == doc.source_version_id, BizSourceFile.n == 0)
        .options(undefer(BizSourceFile.data))
    )
    if kept is not None:
        return kept.data, kept.mime, kept.name
    text = originals.unmark(doc.body or "").encode()
    return text, "text/markdown; charset=utf-8", f"{kb.slug(doc.title) or doc.id}.md"


def _doc_file(
    session: Session, doc: BizDoc, format: str, template: str | None = None
) -> tuple[bytes, str, str]:
    """(content, its type, a file name without the extension)."""
    name = kb.slug(doc.title) or f"tai-lieu-{doc.id}"
    if doc.kind in TEXT_KINDS:
        if format == "md":
            return (doc.body or "").encode(), "text/markdown; charset=utf-8", name
        if format == "docx":
            return to_docx(doc.body or "", doc.title), DOCX, name
        raise HTTPException(422, "tài liệu này tải được dạng docx hoặc md")
    if doc.kind != "testcases":
        raise HTTPException(422, "script automation xem trên màn hình hoặc qua MR")
    cases = list((doc.result or {}).get("cases") or [])
    codes = _codes(session, doc.business_project_id, dict(doc.refs or {}))
    rules = templates.cases_for(session, doc.business_project_id)  # 38 §10
    if template and format != "xlsx":
        raise HTTPException(422, "mẫu Text / Steps chỉ tải được dạng xlsx")
    if template:
        # §12.4: the sheet a test management tool imports; its section is what the set is for.
        names = _names(session, {doc.requested_by})
        data = exports.to_template(
            cases,
            codes,
            template,
            doc.title,
            section=doc.title,
            by=names.get(doc.requested_by or 0) or "",
            on=doc.requested_at.strftime("%d/%m/%Y %H:%M"),
            prefix=rules["prefix"],
        )
        return data, XLSX, f"{name}-{template}"
    columns, prefix = rules["columns"], rules["prefix"]
    if format == "csv":
        return exports.to_csv(cases, codes, columns, prefix), "text/csv; charset=utf-8", name
    if format == "xlsx":
        return exports.to_xlsx(cases, codes, doc.title, columns, prefix), XLSX, name
    raise HTTPException(422, "test case tải được dạng csv hoặc xlsx")


@router.get("/docstudio/docs/{doc_id}/export")
def export_doc(
    doc_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    format: Annotated[Literal["docx", "csv", "xlsx", "md"], Query()] = "docx",
    template: Annotated[Literal["text", "steps"] | None, Query()] = None,
) -> Response:
    doc = _doc_for(session, principal, doc_id)
    if doc.status not in DOC_WRITTEN:
        raise HTTPException(409, "tài liệu chưa có nội dung")
    if doc.imported:
        data, mime, name = _uploaded(session, doc)
    else:
        data, mime, name = _doc_file(session, doc, format, template)
        name = f"{name}.{format}"
    audit(
        session,
        principal.user_id,
        "docstudio.doc.export",
        f"biz_doc:{doc.id}",
        business_project_id=doc.business_project_id,
        format=f"{format}:{template}" if template else format,
    )
    session.commit()
    return Response(
        content=data,
        media_type=mime,
        headers={"Content-Disposition": attachment(name), "Content-Security-Policy": "sandbox"},
    )


@router.get("/docstudio/{bp_id}/docs/export")
def export_docs(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    ids: Annotated[str, Query(pattern=r"^\d{1,18}(,\d{1,18})*$", max_length=600)],
) -> Response:
    """38 §10: several documents in one zip, the texts as Word and the test cases as Excel."""
    ds.project_for(session, principal, bp_id)
    wanted = list(dict.fromkeys(int(i) for i in ids.split(",")))
    if len(wanted) > ZIP_MAX:
        raise HTTPException(422, f"tải tối đa {ZIP_MAX} tài liệu một lần")
    found = {
        d.id: d
        for d in session.scalars(
            select(BizDoc).where(
                BizDoc.id.in_(wanted),
                BizDoc.business_project_id == bp_id,
                BizDoc.status.in_(DOC_WRITTEN),
                BizDoc.kind != "automation",
            )
        )
    }
    if len(found) != len(wanted):
        raise HTTPException(409, "có tài liệu đã xoá, chưa có nội dung hoặc không tải được")
    size = session.scalar(
        select(func.sum(BizSourceFile.size)).where(
            BizSourceFile.n == 0,
            BizSourceFile.version_id.in_([d.source_version_id or 0 for d in found.values()]),
        )
    )
    if int(size or 0) > ZIP_BYTES:
        raise HTTPException(413, f"file gốc vượt {ZIP_BYTES // 1_000_000} MB: chọn ít tài liệu hơn")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as pack:
        for doc_id in wanted:
            doc = found[doc_id]
            form = "docx" if doc.kind in TEXT_KINDS else "xlsx"
            if doc.imported:
                form = "original"
                data, _mime, name = _uploaded(session, doc)
            else:
                data, _mime, name = _doc_file(session, doc, form)
                name = f"{name}.{form}"
            pack.writestr(f"{doc_id}-{name}", data)  # the number keeps two titles apart
            audit(
                session,
                principal.user_id,
                "docstudio.doc.export",
                f"biz_doc:{doc_id}",
                business_project_id=bp_id,
                format=f"zip:{form}",
            )
    session.commit()
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="docstudio.zip"'},
    )


def _case_fields(doc: BizDoc, case: dict[str, Any], codes: dict[str, str]) -> dict[str, Any]:
    """A case of a set as the Testcase module keeps it. §12.7: a "text" set has its steps in one
    text and what is expected in another; "steps" a row a step."""
    category = case.get("category") or "functional"
    steps = case.get("steps") or []
    out: dict[str, Any] = {
        "title": case["title"],
        "type": CASE_TYPE.get(category, "functional"),
        "priority": case.get("priority") or "medium",
        "preconditions": case.get("preconditions") or None,
        "test_data": case.get("test_data") or None,
        "tags": [ai.CATEGORIES.get(category, ("Functional",))[0]]
        + [f"rx:{codes.get(r, r)}"[:40] for r in case.get("refs") or []],
    }
    if doc.case_form == "text":
        out["template"] = "text"
        out["steps"] = "\n".join(f"{i}. {s.get('action') or ''}" for i, s in enumerate(steps, 1))
        out["expected"] = "\n".join(
            f"{i}. {s.get('expected')}" for i, s in enumerate(steps, 1) if s.get("expected")
        )
        out["steps_list"] = []
        if max(len(out["steps"]), len(out["expected"])) > tc.TEXT_MAX:
            # Testcase would cut the text without a word: the last steps would be lost.
            raise HTTPException(
                422,
                f"test case “{case['title'][:80]}”: bước dài quá {tc.TEXT_MAX} ký tự ở dạng Text; "
                "rút gọn hoặc tạo bộ ở dạng Steps",
            )
    else:
        out["template"] = "steps"
        out["steps_list"] = [
            {"content": s.get("action") or "", "expected": s.get("expected") or ""} for s in steps
        ]
        out["steps"] = out["expected"] = None
    return out


@router.post("/docstudio/docs/{doc_id}/testcases/sync", response_model=SyncOut)
def sync_testcases(
    doc_id: int,
    body: SyncCasesIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> SyncOut:
    """§12.7 "Đồng bộ lại": the set as approved now goes over the cases it made before. A case
    somebody changed by hand in Testcase is left as it is and named, unless `overwrite`; a
    case new in the set is added; one no longer in the set stays in Testcase."""
    doc = _doc_for(session, principal, doc_id)
    session.refresh(doc, with_for_update=True)
    bp = doc.business_project_id
    if not ds.may(principal, "docstudio.push_tests", bp):
        raise ds.denied("docstudio.push_tests")
    if doc.kind != "testcases" or doc.status != "approved":
        raise HTTPException(409, "chỉ đồng bộ được bộ test case đã duyệt")
    _not_replaced(doc)
    if not doc.case_ids or doc.suite_id is None:
        raise HTTPException(409, "bộ test case này chưa được đưa vào Testcase")
    if not tc.may_edit(principal, bp):
        raise HTTPException(403, "bạn không có quyền sửa testcase của dự án này (tests.edit)")
    suite = tc.suite_for(session, principal, doc.suite_id, edit=True)
    rows = list(
        session.scalars(select(TestCase).where(TestCase.id.in_(doc.case_ids)).with_for_update())
    )
    away = {row.code: row for row in rows if row.code and row.suite_id != suite.id}
    rows = [row for row in rows if row.suite_id == suite.id]
    by_code = {row.code: row for row in rows if row.code}
    by_hand = _hand_changed(session, rows)
    wanted = [f"TC-{c.get('id')}" for c in (doc.result or {}).get("cases") or []]
    if len(set(wanted)) != len(wanted):
        raise HTTPException(422, "bộ có hai test case trùng số: sửa bộ rồi duyệt lại")
    status = "approved" if tc_approval.may_approve(principal, bp) else "review"
    codes = _codes(session, bp, dict(doc.refs or {}))
    names = kb.by_key(kb.current_items(session, bp))
    position = tc.next_position(session, suite.id)
    ids = [row.id for row in rows] + [row.id for row in away.values()]
    updated = added = same = 0
    conflicts: list[str] = []
    now = case_sources.Now(session, case_sources.of_cases(session, [r.id for r in rows]))
    seen: set[str] = set()
    try:
        for case in (doc.result or {}).get("cases") or []:
            code = f"TC-{case.get('id')}"
            seen.add(code)
            fields = _case_fields(doc, case, codes)
            row = by_code.get(code)
            if row is None and code in away:
                moved = away[code]
                conflicts.append(f"{code} · {moved.title} (đã chuyển sang bộ Testcase khác)"[:160])
                continue
            if row is None:
                if tc.code_taken(session, suite.id, code, None):
                    raise HTTPException(
                        409, f"bộ Testcase đã có một test case mã {code} không do tài liệu này tạo"
                    )
                made: TestCase = tc.create(
                    session,
                    suite,
                    tc.clean({**fields, "status": status, "code": code}),
                    user_id=principal.user_id,
                    source="ai" if doc.by_ai else "manual",
                    position=position + added,
                )
                ids.append(made.id)
                for source in case_sources.pushed_rows(doc, case, names):
                    source.case_id = made.id
                    session.add(source)
                added += 1
            elif row.id in by_hand and not body.overwrite:
                conflicts.append(f"{code} · {row.title}"[:160])
            else:
                case_sources.repoint(session, doc, case, names, row.id, now)
                if tc.change(
                    session,
                    row,
                    tc.clean(fields, partial=True, current=row),
                    user_id=principal.user_id,
                    via="sync",
                ):
                    updated += 1
                else:
                    same += 1
    except tc.FieldError as exc:
        raise HTTPException(422, str(exc)) from None
    missing = [f"{r.code} · {r.title}"[:160] for r in rows if r.code and r.code not in seen]
    doc.case_ids = ids
    audit(
        session,
        principal.user_id,
        "docstudio.doc.testcases",
        f"biz_doc:{doc.id}",
        business_project_id=bp,
        suite_id=suite.id,
        cases=len(ids),
        sync=True,
        updated=updated,
        added=added,
        conflicts=len(conflicts),
    )
    session.commit()
    return SyncOut(
        doc=_doc_out(session, settings, principal, doc),
        updated=updated,
        added=added,
        same=same,
        conflicts=conflicts[:50],
        missing=missing[:50],
    )


@router.post("/docstudio/docs/{doc_id}/testcases", response_model=DocOut)
def push_testcases(
    doc_id: int,
    body: PushCasesIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
) -> DocOut:
    """§5: an approved test case set into the Testcase module (a suite chosen or a new one)."""
    doc = _doc_for(session, principal, doc_id)
    session.refresh(doc, with_for_update=True)
    bp = doc.business_project_id
    if not ds.may(principal, "docstudio.push_tests", bp):
        raise ds.denied("docstudio.push_tests")
    if doc.kind != "testcases" or doc.status != "approved":
        raise HTTPException(409, "chỉ đưa được bộ test case đã duyệt")
    _written_here(doc)
    _not_replaced(doc)
    if doc.case_ids and doc.suite_id is not None:
        raise HTTPException(409, "bộ test case này đã được đưa vào Testcase")
    doc.case_ids = []  # the suite it was in is gone: pushed anew
    if not tc.may_edit(principal, bp):
        raise HTTPException(403, "bạn không có quyền sửa testcase của dự án này (tests.edit)")
    if body.suite_id is not None:
        suite = tc.suite_for(session, principal, body.suite_id, edit=True)
        if suite.business_project_id != bp:
            raise HTTPException(422, "bộ testcase phải thuộc dự án này")
    else:
        tc.require(principal, "tests.suites", bp)
        top = session.scalar(
            select(func.max(TestSuite.position)).where(TestSuite.business_project_id == bp)
        )
        suite = TestSuite(
            business_project_id=bp,
            name=doc.title[:200],
            description=f"Từ DocStudio (tài liệu #{doc.id}).",
            position=int(top or 0) + 1,
            created_by=principal.user_id,
            updated_by=principal.user_id,
        )
        session.add(suite)
        session.flush()
    status = "approved" if tc_approval.may_approve(principal, bp) else "review"
    codes = _codes(session, bp, dict(doc.refs or {}))
    position = tc.next_position(session, suite.id)
    names = kb.by_key(kb.current_items(session, bp))
    ids: list[int] = []
    for n, case in enumerate((doc.result or {}).get("cases") or []):
        values = tc.clean(
            {**_case_fields(doc, case, codes), "status": status, "code": f"TC-{case.get('id')}"}
        )
        row: TestCase = tc.create(
            session,
            suite,
            values,
            user_id=principal.user_id,
            # §12: empty cases a person filled in were not written by a model.
            source="ai" if doc.by_ai else "manual",
            position=position + n,
        )
        ids.append(row.id)
        for source in case_sources.pushed_rows(doc, case, names):
            source.case_id = row.id
            session.add(source)
    doc.suite_id, doc.case_ids = suite.id, ids
    audit(
        session,
        principal.user_id,
        "docstudio.doc.testcases",
        f"biz_doc:{doc.id}",
        business_project_id=bp,
        suite_id=suite.id,
        cases=len(ids),
    )
    session.commit()
    return _doc_out(session, settings, principal, doc)


@router.post("/docstudio/docs/{doc_id}/merge-request", response_model=DocOut)
def merge_request(
    doc_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    box: BoxDep,
) -> DocOut:
    """§5: the approved scripts on a new branch, one MR / PR to the target branch. The target
    branch itself is never written."""
    doc = _doc_for(session, principal, doc_id)
    session.refresh(doc, with_for_update=True)
    bp = doc.business_project_id
    if not ds.may(principal, "docstudio.mr", bp):
        raise ds.denied("docstudio.mr")
    if doc.kind != "automation" or doc.status != "approved":
        raise HTTPException(409, "chỉ tạo MR được cho script automation đã duyệt")
    _not_replaced(doc)
    if doc.mr_url:
        raise HTTPException(409, "đã tạo MR cho tài liệu này")
    target = session.get(BizAutomationTarget, doc.target_id) if doc.target_id else None
    project = session.get(Project, target.project_id) if target else None
    if project is not None and project.business_project_id != bp:
        raise HTTPException(409, "repo không còn thuộc dự án này")
    connection = (
        session.get(Connection, project.connection_id)
        if project and project.connection_id
        else None
    )
    if target is None or project is None or connection is None:
        raise HTTPException(409, "repo automation không còn")
    files = {
        str(f["path"]): str(f.get("content") or "")
        for f in (doc.result or {}).get("files") or []
        if automation._keep(str(f.get("path") or ""), target.folder)
    }
    if not files:
        raise HTTPException(422, "không có file nào để đưa vào MR")
    branch = automation.branch_name(doc.id, doc.title)
    refs = sorted(_codes(session, bp, dict(doc.refs or {})).values())
    parent = (
        session.get(BizDoc, doc.parent_id, options=[undefer(BizDoc.result)])
        if doc.parent_id
        else None
    )
    cases = len(((parent.result if parent else None) or {}).get("cases") or [])
    title, external_id, target_branch = doc.title, project.external_id, target.target_branch
    if branch == target_branch:  # never: the prefix keeps them apart; checked all the same
        raise HTTPException(409, "nhánh MR trùng nhánh đích")
    approved = content_hash(doc)
    # The branch is recorded first: a retry after a partial failure reuses it.
    doc.mr_branch = branch
    session.commit()
    # No retry inside the client: a POST the host applied must not be sent twice. Each step is
    # safe to repeat instead (branch kept, files rewritten, an open MR found again).
    client = make_client(
        connection.kind,
        connection.base_url,
        box.decrypt(connection.token_encrypted),
        timeout=REQUEST_TIMEOUT_S,
        max_retries=0,
    )
    session.rollback()  # no transaction held while the source host answers
    try:
        with client:
            try:
                client.create_branch(external_id, branch, target_branch)
                fresh = True
            except GitLabError as exc:
                if exc.status_code not in (400, 409, 422):  # not "already exists"
                    raise
                fresh = False
            client.commit_files(
                external_id,
                branch,
                f"test: automation scripts from DocStudio #{doc_id}",
                files,
                fresh=fresh,
            )
            try:
                url = client.create_merge_request(
                    external_id,
                    branch,
                    target_branch,
                    f"DocStudio: {title}"[:250],
                    automation.mr_description(
                        title,
                        cases,
                        refs,
                        f"{settings.dashboard_url.rstrip('/')}/docstudio?project={bp}&doc={doc_id}",
                    ),
                )
            except GitLabError as exc:
                if exc.status_code not in (409, 422):
                    raise
                url = client.find_merge_request(external_id, branch, target_branch)
                if not url:
                    raise
    except GitLabError as exc:
        log.warning("docstudio MR failed", extra={"doc_id": doc_id, "status": exc.status_code})
        raise HTTPException(
            502, f"không tạo được MR (HTTP {exc.status_code or '?'}); bấm lại để thử tiếp"
        ) from None
    except (ValueError, KeyError) as exc:
        log.warning("docstudio MR answer unreadable", extra={"doc_id": doc_id})
        raise HTTPException(502, f"máy chủ git trả lời lạ ({exc.__class__.__name__})") from None
    doc = _doc_for(session, principal, doc_id)
    session.refresh(doc, with_for_update=True)
    doc.mr_url, doc.mr_branch = url or None, branch
    if content_hash(doc) != approved:
        doc.warnings = [
            *(doc.warnings or []),
            "MR được tạo từ bản đã duyệt trước khi tài liệu bị sửa.",
        ]
    audit(
        session,
        principal.user_id,
        "docstudio.doc.merge_request",
        f"biz_doc:{doc.id}",
        business_project_id=bp,
        branch=branch,
        files=len(files),
    )
    session.commit()
    return _doc_out(session, settings, principal, doc)


# -- traceability (§6) ----------------------------------------------------------------------------


# -- configuration: templates and automation repos ------------------------------------------------


@router.get("/docstudio/templates/{kind}", response_model=TemplateOut)
def get_template(
    kind: TemplateKind,
    principal: CurrentPrincipal,
    session: SessionDep,
    business_project_id: int | None = None,
) -> TemplateOut:
    if business_project_id is not None:
        ds.project_for(session, principal, business_project_id)
    elif not ds.may_config(principal):
        raise HTTPException(403, "cần quyền cấu hình DocStudio")
    body, source = templates.template_for(session, kind, business_project_id)
    return TemplateOut(kind=kind, body=body, source=source, can_edit=ds.may_config(principal))


@router.put("/docstudio/templates/{kind}", response_model=TemplateOut)
def put_template(
    kind: TemplateKind, body: TemplateIn, principal: CurrentPrincipal, session: SessionDep
) -> TemplateOut:
    if not ds.may_config(principal):
        raise HTTPException(403, "cần quyền cấu hình DocStudio")
    bp_id = body.business_project_id
    if bp_id is not None:
        ds.project_for(session, principal, bp_id)
    try:
        text = templates.checked(kind, body.body)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    row = session.scalar(
        select(BizTemplate).where(
            BizTemplate.kind == kind,
            BizTemplate.business_project_id.is_(None)
            if bp_id is None
            else BizTemplate.business_project_id == bp_id,
        )
    )
    if row is None:
        row = BizTemplate(kind=kind, business_project_id=bp_id, body=text)
        session.add(row)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            raise HTTPException(409, "mẫu vừa được người khác lưu; tải lại rồi lưu") from None
    row.body = text
    row.updated_by = principal.user_id
    audit(
        session,
        principal.user_id,
        "docstudio.template",
        f"biz_template:{kind}",
        business_project_id=bp_id,
    )
    session.commit()
    text, source = templates.template_for(session, kind, bp_id)
    return TemplateOut(kind=kind, body=text, source=source, can_edit=True)


@router.delete("/docstudio/templates/{kind}", response_model=TemplateOut, dependencies=ds.CONFIRMED)
def reset_template(
    kind: TemplateKind,
    principal: CurrentPrincipal,
    session: SessionDep,
    business_project_id: int | None = None,
) -> TemplateOut:
    """Back to the shared template (a dự án's) or to the default (the shared one)."""
    if not ds.may_config(principal):
        raise HTTPException(403, "cần quyền cấu hình DocStudio")
    row = session.scalar(
        select(BizTemplate).where(
            BizTemplate.kind == kind,
            BizTemplate.business_project_id.is_(None)
            if business_project_id is None
            else BizTemplate.business_project_id == business_project_id,
        )
    )
    if row is not None:
        session.delete(row)
        audit(
            session,
            principal.user_id,
            "docstudio.template.reset",
            f"biz_template:{kind}",
            business_project_id=business_project_id,
        )
        session.commit()
    text, source = templates.template_for(session, kind, business_project_id)
    return TemplateOut(kind=kind, body=text, source=source, can_edit=True)


@router.get("/docstudio/{bp_id}/repos")
def repos(bp_id: int, principal: CurrentPrincipal, session: SessionDep) -> list[dict[str, Any]]:
    """The dự án's repos an automation target may point at."""
    ds.project_for(session, principal, bp_id)
    rows = session.scalars(
        select(Project)
        .where(Project.business_project_id == bp_id, Project.tracked.is_(True))
        .order_by(Project.path_with_namespace)
    )
    return [
        {
            "id": p.id,
            "path": p.path_with_namespace,
            "default_branch": p.default_branch,
            "llm_allowed": p.review_enabled is not False and p.allow_external_llm is not False,
        }
        for p in rows
    ]


@router.get("/docstudio/targets", response_model=list[TargetOut])
def list_targets(
    principal: CurrentPrincipal, session: SessionDep, business_project_id: int
) -> list[TargetOut]:
    ds.project_for(session, principal, business_project_id)
    rows = session.scalars(
        select(BizAutomationTarget)
        .where(BizAutomationTarget.business_project_id == business_project_id)
        .order_by(BizAutomationTarget.name)
    )
    return [_target_out(session, t) for t in rows]


def _check_target(
    session: Session, bp_id: int, project_id: int, branch: str, folder: str, command: str
) -> str:
    project = session.get(Project, project_id)
    if project is None or project.business_project_id != bp_id:
        raise HTTPException(422, "repo phải thuộc dự án")
    if not command_catalog.COMMAND_NAME.match(command):
        raise HTTPException(422, "tên command không hợp lệ (vd. automation:generate)")
    if ".." in branch or branch.startswith("-") or " " in branch:
        raise HTTPException(422, "tên nhánh không hợp lệ")
    try:
        return automation.clean_folder(folder)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/docstudio/targets", response_model=TargetOut, status_code=201)
def create_target(body: TargetIn, principal: CurrentPrincipal, session: SessionDep) -> TargetOut:
    if not ds.may_config(principal):
        raise HTTPException(403, "cần quyền cấu hình DocStudio")
    ds.project_for(session, principal, body.business_project_id)
    folder = _check_target(
        session,
        body.business_project_id,
        body.project_id,
        body.target_branch,
        body.folder,
        body.command,
    )
    row = BizAutomationTarget(
        business_project_id=body.business_project_id,
        project_id=body.project_id,
        name=body.name.strip(),
        framework=body.framework,
        command=body.command.strip(),
        command_source=body.command_source,
        target_branch=body.target_branch.strip(),
        folder=folder,
        created_by=principal.user_id,
    )
    session.add(row)
    session.flush()
    audit(
        session,
        principal.user_id,
        "docstudio.target.create",
        f"biz_target:{row.id}",
        business_project_id=body.business_project_id,
    )
    session.commit()
    return _target_out(session, row)


class TargetCheckIn(BaseModel):
    business_project_id: int
    project_id: int
    target_branch: str = Field(min_length=1, max_length=255)
    command: str = Field(min_length=1, max_length=200)
    command_source: Literal["repo", "shared"] = "shared"


@router.post("/docstudio/targets/check")
def check_target(
    body: TargetCheckIn,
    principal: CurrentPrincipal,
    session: SessionDep,
    settings: SettingsDep,
    box: BoxDep,
) -> list[dict[str, Any]]:
    """38 §10 "Kiểm tra kết nối repo": the repo answers, the branch and the command are there.
    Nothing is kept, and nothing is written to the repo."""
    if not ds.may_config(principal):
        raise HTTPException(403, "cần quyền cấu hình DocStudio")
    ds.project_for(session, principal, body.business_project_id)
    branch = body.target_branch.strip()
    _check_target(session, body.business_project_id, body.project_id, branch, "x", body.command)
    out: list[dict[str, Any]] = []

    def say(ok: bool, text: str) -> bool:
        out.append({"ok": ok, "text": text})
        return ok

    say(
        settings.llm_provider == "claude_code",
        "Máy chủ chạy được command .claude"
        if settings.llm_provider == "claude_code"
        else "Máy chủ chưa bật Claude Code (LLM_PROVIDER=claude_code) nên chưa chạy được command",
    )
    project = session.get(Project, body.project_id)
    bp = session.get(BusinessProject, body.business_project_id)
    own = session.get(Connection, project.connection_id) if project else None
    if project is None or own is None:
        say(False, "Repo chưa có kết nối tới máy chủ git")
        return out
    shared = body.command_source == "shared"
    at, where = own, project.external_id
    ref: str | None = branch
    if shared:
        if not (bp and bp.claude_repo_external_id and bp.claude_repo_path):
            say(False, "Dự án chưa có repo .claude dùng chung")
            return out
        other = (
            session.get(Connection, bp.claude_repo_connection_id)
            if bp.claude_repo_connection_id
            else None
        )
        if other is None:
            say(False, "Repo .claude dùng chung chưa có kết nối")
            return out
        at, where, ref = other, bp.claude_repo_external_id, bp.claude_repo_ref
    repo, external_id, command = project.path_with_namespace, project.external_id, body.command
    hosts = [(c.kind, c.base_url, box.decrypt(c.token_encrypted)) for c in (own, at)]
    session.rollback()  # no transaction held while the source host answers

    def reach(host: tuple[str, str, str]) -> Any:
        return make_client(*host, timeout=REQUEST_TIMEOUT_S, max_retries=0)

    try:
        with reach(hosts[0]) as client:
            client.project(external_id)
            say(True, f"Kết nối được {repo}")
            there = client.branch_exists(external_id, branch)
            say(there, f"Có nhánh {branch}" if there else f"Không có nhánh {branch}")
            if not there and not shared:
                return out  # nowhere to look for the command
    except GitLabError as exc:
        code = exc.status_code
        log.warning("docstudio target check failed", extra={"status": code})
        why = {401: "token hết hạn hoặc sai", 403: "token thiếu quyền", 404: "không thấy repo"}
        said = why.get(code or 0, f"HTTP {code}" if code else "máy chủ git không trả lời")
        say(False, f"Không kết nối được {repo}: {said}")
        return out
    try:
        with reach(hosts[1]) as client:
            ref = ref or str(client.project(where)["default_branch"])
            read = command_catalog.shared_commands if shared else command_catalog.repo_commands
            found, problem = command_catalog.safe_listing(
                client, where, ref, read, settings.sensitive_paths
            )
    except (GitLabError, KeyError):
        found, problem = [], "x"
    place = ".claude dùng chung" if shared else "repo"
    if problem:
        say(False, f"Không đọc được command của {place}")
    elif command.strip() in {c.name for c in found}:
        say(True, f"Có command /{command.strip()} trong {place}")
    else:
        say(False, f"Không có command /{command.strip()} trong {place}")
    return out


def _target_for(session: Session, principal: Principal, target_id: int) -> BizAutomationTarget:
    if not ds.may_config(principal):
        raise HTTPException(403, "cần quyền cấu hình DocStudio")
    row = session.get(BizAutomationTarget, target_id)
    if row is None or not ds.may_view(principal, row.business_project_id):
        raise HTTPException(404, "repo automation không tồn tại")
    return row


@router.patch("/docstudio/targets/{target_id}", response_model=TargetOut)
def update_target(
    target_id: int, body: TargetPatch, principal: CurrentPrincipal, session: SessionDep
) -> TargetOut:
    row = _target_for(session, principal, target_id)
    given = body.model_fields_set
    branch = (
        body.target_branch if "target_branch" in given and body.target_branch else row.target_branch
    )
    folder = body.folder if "folder" in given and body.folder else row.folder
    command = body.command if "command" in given and body.command else row.command
    row.folder = _check_target(
        session, row.business_project_id, row.project_id, branch, folder, command
    )
    row.target_branch, row.command = branch.strip(), command.strip()
    if body.name:
        row.name = body.name.strip()
    if body.framework:
        row.framework = body.framework
    if body.command_source:
        row.command_source = body.command_source
    audit(
        session,
        principal.user_id,
        "docstudio.target.update",
        f"biz_target:{row.id}",
        business_project_id=row.business_project_id,
    )
    session.commit()
    return _target_out(session, row)


@router.delete("/docstudio/targets/{target_id}", status_code=204, dependencies=ds.CONFIRMED)
def delete_target(target_id: int, principal: CurrentPrincipal, session: SessionDep) -> Response:
    row = _target_for(session, principal, target_id)
    audit(
        session,
        principal.user_id,
        "docstudio.target.delete",
        f"biz_target:{row.id}",
        business_project_id=row.business_project_id,
    )
    session.delete(row)
    session.commit()
    return Response(status_code=204)
