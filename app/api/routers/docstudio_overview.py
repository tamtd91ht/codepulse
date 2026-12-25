"""What waits for whom in DocStudio, how healthy a dự án's documents are, and what rests on what
(docs/specs/38 §7). The overview and the matrix are counted from the same rows."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import ColumnElement, func, not_, or_, select
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.routers.docstudio import SettingsDep, _names, _written_docs
from app.api.security import CurrentPrincipal, Principal
from app.docstudio import approval, exports, gate, kb, trace
from app.docstudio import service as ds
from app.models import (
    AuditLog,
    BizChangeset,
    BizDoc,
    BizImport,
    BizQuestion,
    BizSettings,
    BusinessProject,
    TestStatus,
)
from app.testcases import bugs
from app.testcases import links as tl
from app.testcases import service as tc

router = APIRouter(tags=["docstudio"])
SessionDep = Annotated[Session, Depends(get_session)]
WAITING_MAX = 200  # of one kind
ACTIVITY_DAYS = 7
ACTIVITY_MAX = 50
CELL_DOCS = 50  # named in one cell of a file: a spreadsheet cuts a longer one
Show = Literal["all", "gaps", "gaps_ac", "no_brd", "no_srs", "no_testcases", "stale", "bugs"]
Kind = Literal["module", "function", "rule"]
Place = Annotated[str | None, Query(max_length=400)]


# -- what waits for me ----------------------------------------------------------------------------


class Waiting(BaseModel):
    kind: Literal["doc", "import", "changeset", "returned", "question"]
    id: int  # of the document, import or change set to open
    what: Literal["doc", "import", "changeset"] = "doc"  # that `id` names
    project_id: int
    project: str
    title: str
    who: str | None  # who sent it, sent it back or asked
    at: datetime | None
    note: str | None = None


def _seen(session: Session, principal: Principal) -> dict[int, str]:
    query = select(BusinessProject)
    if (seen := principal.visible_projects()) is not None:
        query = query.where(BusinessProject.id.in_(seen))
    return {bp.id: bp.name for bp in session.scalars(query) if ds.may_view(principal, bp.id)}


def _own(user_id: int) -> ColumnElement[bool]:
    """approval.own, asked of the database."""
    return or_(
        func.coalesce(BizDoc.requested_by, 0) == user_id,
        func.coalesce(BizDoc.submitted_by, 0) == user_id,
        func.coalesce(BizDoc.edited_by, 0) == user_id,
        BizDoc.writers.contains([user_id]),
    )


@router.get("/docstudio/my-work", response_model=list[Waiting])
def my_work(
    principal: CurrentPrincipal, session: SessionDep, settings: SettingsDep
) -> list[Waiting]:
    """In every dự án one sees: what one is to approve, what came back, what one was asked."""
    names = _seen(session, principal)
    me = principal.user_id
    if not names or me is None:
        return []
    found: list[tuple[dict[str, Any], int | None]] = []

    def add(kind: str, id_: int, bp: int, title: str, who: int | None, **more: Any) -> None:
        row = {"kind": kind, "id": id_, "project_id": bp, "project": names[bp], "title": title}
        found.append((row | more, who))

    approves = [b for b in names if ds.may(principal, "docstudio.doc_approve", b)]
    alone = set(
        session.scalars(
            select(BizSettings.business_project_id).where(
                BizSettings.business_project_id.in_(approves), BizSettings.self_approve.is_(True)
            )
        )
    )
    others: dict[int, set[int]] = {}  # dự án -> who else may approve there
    waiting = 0
    for doc in session.scalars(
        select(BizDoc)
        .where(
            BizDoc.business_project_id.in_(approves),
            BizDoc.status == "review",
            BizDoc.replaced_by.is_(None),
            or_(BizDoc.business_project_id.in_(alone), not_(_own(me))),
        )
        .order_by(BizDoc.submitted_at.nulls_last(), BizDoc.id)
    ):
        bp = doc.business_project_id
        if doc.approver_id not in (None, me):
            if bp not in others:
                found_there = approval.holders(session, settings, bp, "docstudio.doc_approve")
                others[bp] = {u.id for u, _ in found_there}
            if doc.approver_id in others[bp] and (
                bp in alone or not approval.own(doc, doc.approver_id)
            ):
                continue  # it waits for them; without the right any more, for whoever has it
        add("doc", doc.id, bp, doc.title, doc.submitted_by, at=doc.submitted_at)
        waiting += 1
        if waiting == WAITING_MAX:
            break

    decides = [b for b in names if ds.may_approve(principal, b)]
    for id_, bp, who, at in session.execute(
        select(
            BizImport.id,
            BizImport.business_project_id,
            BizImport.requested_by,
            BizImport.requested_at,
        )
        .where(BizImport.business_project_id.in_(decides), BizImport.status == "review")
        .order_by(BizImport.id)
        .limit(WAITING_MAX)
    ):
        add("import", id_, bp, f"Import #{id_}", who, at=at, what="import")
    for row in session.scalars(
        select(BizChangeset)
        .where(BizChangeset.business_project_id.in_(decides), BizChangeset.status == "review")
        .order_by(BizChangeset.id)
        .limit(WAITING_MAX)
    ):
        title = f"Thay đổi kho #{row.id}: +{row.added} / ~{row.changed} / -{row.removed}"
        add(
            "changeset",
            row.id,
            row.business_project_id,
            title,
            row.created_by,
            at=row.submitted_at,
            what="changeset",
        )

    for doc in session.scalars(
        select(BizDoc)
        .where(
            BizDoc.business_project_id.in_(names),
            BizDoc.status == "returned",
            or_(BizDoc.requested_by == me, BizDoc.submitted_by == me),
        )
        .order_by(BizDoc.id)
        .limit(WAITING_MAX)
    ):
        add(
            "returned",
            doc.id,
            doc.business_project_id,
            doc.title,
            doc.returned_by,
            at=doc.updated_at,
            note=doc.return_note,
        )
    for row in session.scalars(
        select(BizChangeset).where(
            BizChangeset.business_project_id.in_(names),
            BizChangeset.status == "returned",
            BizChangeset.created_by == me,
        )
    ):
        add(
            "returned",
            row.id,
            row.business_project_id,
            f"Thay đổi kho #{row.id}",
            row.decided_by,
            at=row.decided_at,
            note=row.decision_note,
            what="changeset",
        )

    for back in session.scalars(
        select(BizImport).where(
            BizImport.business_project_id.in_(names),
            BizImport.status == "ready",
            or_(BizImport.requested_by == me, BizImport.submitted_by == me),
            BizImport.items.contains([{"stage": "returned"}]),
        )
    ):
        add(
            "returned",
            back.id,
            back.business_project_id,
            f"Import #{back.id}",
            back.decided_by,
            at=back.decided_at,
            note=back.decision_note,
            what="import",
        )

    asked = session.execute(
        select(BizQuestion, BizDoc.business_project_id, BizDoc.title)
        .join(BizDoc, BizDoc.id == BizQuestion.doc_id)
        .where(
            BizQuestion.assignee_id == me,
            BizQuestion.answered_at.is_(None),
            BizDoc.business_project_id.in_(names),
            BizDoc.status.in_(("draft", "returned")),  # where an answer can be written
        )
        .order_by(BizQuestion.id)
        .limit(WAITING_MAX)
    ).all()
    still = {  # one edited out of the text is no longer asked
        id_: set(gate.open_questions(body, list(cases or [])))
        for id_, body, cases in session.execute(
            select(BizDoc.id, BizDoc.body, BizDoc.result["cases"]).where(
                BizDoc.id.in_({q.doc_id for q, _, _ in asked})
            )
        )
    }
    for question, bp, title in asked:
        if (question.case_id, question.text) in still.get(question.doc_id, set()):
            add(
                "question",
                question.doc_id,
                bp,
                question.text or "Cần bổ sung",
                question.asked_by,
                at=question.asked_at,
                note=title,
            )
    people = _names(session, {who for _, who in found})
    return [Waiting(**row, who=people.get(who or 0)) for row, who in found]


# -- health ---------------------------------------------------------------------------------------


class Activity(BaseModel):
    at: datetime
    who: str | None
    action: str
    title: str
    doc_id: int | None = None
    import_id: int | None = None
    changeset_id: int | None = None


class OverviewOut(BaseModel):
    version: int | None
    totals: dict[str, int]  # trace.totals
    stale: list[int]  # documents
    questions: int
    question_docs: list[int]
    incomplete: int  # cases without a step or an expected result
    incomplete_docs: list[int]
    modules: list[dict[str, str]]
    people: list[dict[str, Any]]
    activity: list[Activity]


DID = {
    "docstudio.run": "tạo",
    "docstudio.plain": "tạo",
    "docstudio.doc.edit": "sửa",
    "docstudio.doc.submit": "gửi duyệt",
    "docstudio.doc.place": "gán lại chức năng cho",
    "docstudio.doc.withdraw": "rút lại",
    "docstudio.doc.approve": "duyệt",
    "docstudio.doc.return": "trả lại",
    "docstudio.doc.checked": "xác nhận đã đối chiếu với kho",
    "docstudio.doc.discard": "xoá",
    "docstudio.doc.restore": "khôi phục",
    "docstudio.doc.testcases": "đưa vào Testcase",
    "docstudio.doc.merge_request": "tạo MR cho",
    "docstudio.assist.decide": "áp dụng đề xuất của AI cho",
    "docstudio.question.answer": "trả lời câu hỏi ở",
    "docstudio.import.submit": "gửi duyệt",
    "docstudio.import.approve": "duyệt",
    "docstudio.import.return": "trả lại",
    "docstudio.import.discard": "huỷ",
    "docstudio.changeset.submit": "gửi duyệt",
    "docstudio.changeset.applied": "duyệt",
    "docstudio.changeset.returned": "trả lại",
}


def _activity(
    session: Session, bp_id: int, module: str | None, person: int | None
) -> tuple[list[Activity], set[int]]:
    """What was done in ACTIVITY_DAYS, and by whom. In a module: to its documents only, an
    import or a change set being about several."""
    query = (
        select(AuditLog)
        .where(
            AuditLog.business_project_id == bp_id,
            AuditLog.action.in_(DID),
            AuditLog.at >= datetime.now(UTC) - timedelta(days=ACTIVITY_DAYS),
        )
        .order_by(AuditLog.at.desc(), AuditLog.id.desc())
    )
    doers = set(
        session.scalars(query.with_only_columns(AuditLog.actor_user_id).order_by(None).distinct())
    )
    if person is not None:
        query = query.where(AuditLog.actor_user_id == person)
    if module:
        inside = [
            f"biz_doc:{d.id}"
            for d in session.execute(
                select(BizDoc.id, BizDoc.refs, BizDoc.scope, BizDoc.imported).where(
                    BizDoc.business_project_id == bp_id
                )
            )
            if trace.touches({"refs": d.refs, "scope": d.scope, "imported": d.imported}, module)
        ]
        query = query.where(AuditLog.target.in_(inside))
    rows = []
    for row in session.scalars(query.limit(ACTIVITY_MAX)):
        what, _, digits = (row.target or "").partition(":")
        if digits.isdigit():
            rows.append((row, what, int(digits)))
    ids = {n for _, what, n in rows if what == "biz_doc"}
    docs = {
        id_: title
        for id_, title in session.execute(select(BizDoc.id, BizDoc.title).where(BizDoc.id.in_(ids)))
    }
    names = _names(session, {row.actor_user_id for row, _, _ in rows})
    out = []
    for row, what, number in rows:
        doc = docs.get(number) if what == "biz_doc" else None
        titles = {"biz_import": f"Import #{number}", "biz_changeset": f"Thay đổi kho #{number}"}
        out.append(
            Activity(
                at=row.at,
                who=names.get(row.actor_user_id or 0),
                action="nhờ AI xem"
                if str((row.details or {}).get("kind")).startswith("assist.")
                else DID[row.action],
                title=doc or titles.get(what, f"Tài liệu #{number}"),
                doc_id=number if doc is not None else None,
                import_id=number if what == "biz_import" else None,
                changeset_id=number if what == "biz_changeset" else None,
            )
        )
    return out, {d for d in doers if d}


def _linked(session: Session, principal: Principal, bp_id: int) -> list[dict[str, Any]] | None:
    """The cases of Testcase written from the knowledge, with the bugs still open; None for who
    may not read Testcase."""
    if not tc.may_view(principal, bp_id):
        return None
    cases = tl.business_cases(session, bp_id)
    states = bugs.known_states(session, {d for c in cases for d in c["defects"]})
    for case in cases:  # one whose state is not known here counts as open
        case["bugs"] = [d for d in case["defects"] if states.get(d) != "closed"]
    return cases


def _matrix(
    session: Session, principal: Principal, bp_id: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]] | None, list[int]]:
    """(rows, documents, linked cases, documents that need writing again)."""
    items = kb.current_items(session, bp_id)
    docs = _written_docs(session, bp_id, trace.COLUMNS)  # a report is about the others
    linked = _linked(session, principal, bp_id)
    current = kb.by_key(items)
    stale = [d["id"] for d in docs if trace.staleness(d["refs"], current).stale]
    return trace.matrix(items, docs, linked), docs, linked, stale


@router.get("/docstudio/{bp_id}/overview", response_model=OverviewOut)
def overview(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    module: Place = None,
    person: int | None = None,
) -> OverviewOut:
    """`person`: whose documents and doings are counted. The coverage is of the whole module:
    who wrote a set does not change what is tested."""
    ds.project_for(session, principal, bp_id)
    rows, docs, _, stale = _matrix(session, principal, bp_id)
    mine = [
        d
        for d in docs
        if trace.touches(d, module) and (person is None or d["requested_by"] == person)
    ]
    ids = [d["id"] for d in mine]
    bodies: dict[int, str | None] = {
        id_: body
        for id_, body in session.execute(
            select(BizDoc.id, BizDoc.body).where(
                BizDoc.id.in_(ids), BizDoc.body.ilike("%cần bổ sung%")
            )
        )
    }
    questions = {d["id"]: gate.questions(bodies.get(d["id"]), d["cases"]) for d in mine}
    incomplete = {d["id"]: sum(gate.incomplete(c) for c in d["cases"]) for d in mine}
    activity, doers = _activity(session, bp_id, module, person)
    people = _names(session, {d["requested_by"] for d in docs} | doers)
    head = kb.current(session, bp_id)
    return OverviewOut(
        version=head.number if head else None,
        totals=trace.totals(rows, module),
        stale=[i for i in ids if i in set(stale)],
        questions=sum(questions.values()),
        question_docs=[i for i, n in questions.items() if n],
        incomplete=sum(incomplete.values()),
        incomplete_docs=[i for i, n in incomplete.items() if n],
        modules=[{"key": r["key"], "title": r["title"]} for r in rows if r["kind"] == "module"],
        people=[
            {"id": i, "name": n} for i, n in sorted(people.items(), key=lambda p: p[1].lower())
        ],
        activity=activity,
    )


# -- the matrix -----------------------------------------------------------------------------------


def _status_names(session: Session, bp_id: int) -> dict[str, str]:
    """The results a dự án added to the usual ones."""
    return {
        key: name
        for key, name in session.execute(
            select(TestStatus.key, TestStatus.name).where(TestStatus.business_project_id == bp_id)
        )
    }


@router.get("/docstudio/{bp_id}/trace")
def trace_matrix(bp_id: int, principal: CurrentPrincipal, session: SessionDep) -> dict[str, Any]:
    ds.project_for(session, principal, bp_id)
    rows, _, _, stale = _matrix(session, principal, bp_id)
    totals = trace.totals(rows)
    return {
        "rows": rows,
        "rules": totals["rules"],
        "covered": totals["covered"],
        "stale_docs": len(stale),
        "statuses": _status_names(session, bp_id),
    }


@router.get("/docstudio/{bp_id}/trace/item")
def trace_item(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    key: Annotated[str, Query(max_length=400)],
) -> dict[str, Any]:
    """The cases behind the numbers of one row."""
    ds.project_for(session, principal, bp_id)
    rows, docs, linked, _ = _matrix(session, principal, bp_id)
    if not any(r["key"] == key for r in rows):
        raise HTTPException(404, "mục không còn trong kho")
    known = {r["key"] for r in rows}

    def here(refs: list[str]) -> bool:
        return any(r in known and trace.within(r, key) for r in refs)

    return {
        "cases": [
            {
                "doc_id": d["id"],
                "doc": d["title"],
                "id": c["id"],
                "title": c.get("title") or "",
                "incomplete": gate.incomplete(c),
            }
            for d in docs
            for c in d["cases"]
            if here(c.get("refs") or [])
        ],
        "linked": None
        if linked is None
        else [{k: v for k, v in c.items() if k != "refs"} for c in linked if here(c["refs"])],
    }


KIND_NAME = {"module": "Module", "function": "Chức năng", "rule": "Quy tắc"}
RESULT_NAME = {  # as the Testcase screens write them
    "untested": "Chưa test",
    "passed": "Passed",
    "failed": "Failed",
    "blocked": "Blocked",
    "retest": "Retest",
    "skipped": "Skipped",
}
STATUS_NAME = {
    "draft": "nháp",
    "review": "chờ duyệt",
    "returned": "bị trả lại",
    "approved": "đã duyệt",
}
SHEET = (
    "Loại",
    "Mã",
    "Mục nghiệp vụ",
    "Nằm trong",
    "Quy tắc",
    "Quy tắc có test case",
    "AC",
    "AC có test case",
    "BRD",
    "SRS",
    "Bộ test case",
    "Số test case",
    "Automation",
    "Test case ở Testcase",
    "Kết quả gần nhất",
    "Bug đang mở",
)


@router.get("/docstudio/{bp_id}/trace/export")
def export_trace(
    bp_id: int,
    principal: CurrentPrincipal,
    session: SessionDep,
    format: Literal["xlsx", "csv"] = "xlsx",
    show: Show = "all",
    module: Place = None,
    kind: Kind | None = None,
    q: Annotated[str, Query(max_length=200)] = "",
) -> Response:
    """The rows on screen, with the same filters."""
    bp = ds.project_for(session, principal, bp_id)
    rows, _, _, _ = _matrix(session, principal, bp_id)
    titles = {r["key"]: r["title"] for r in rows}
    names = RESULT_NAME | _status_names(session, bp_id)

    def docs(cells: list[dict[str, Any]]) -> str:
        said = [
            f"#{c['id']} {c['title']} ({STATUS_NAME.get(c['status'], c['status'])}"
            + (", cần sinh lại)" if c["stale"] else ")")
            for c in cells[:CELL_DOCS]
        ]
        if len(cells) > CELL_DOCS:
            said.append(f"và {len(cells) - CELL_DOCS} tài liệu khác")
        return "\n".join(said)

    lines: list[list[str | int]] = [
        [
            KIND_NAME[r["kind"]],
            r["code"] or "",
            r["title"],
            " / ".join(titles.get(p, p) for p in trace.ancestors(r["key"])[:-1]),
            r["rules"],
            r["covered"],
            r["ac"],
            r["ac_covered"],
            docs(r["brd"]),
            docs(r["srs"]),
            docs(r["testcases"]),
            r["cases"],
            docs(r["automation"]),
            "" if r["linked"] is None else r["linked"],
            ", ".join(f"{names.get(s, s)}: {n}" for s, n in r["results"].items()),
            ", ".join(r["bugs"]),
        ]
        for r in trace.select(rows, show=show, module=module, kind=kind, q=q)
    ]
    data = exports.table(SHEET, lines, "Truy vết", format)
    audit(
        session,
        principal.user_id,
        "docstudio.trace.export",
        f"business_project:{bp_id}",
        business_project_id=bp_id,
        format=format,
        rows=len(lines),
    )
    session.commit()
    mime = (
        "text/csv; charset=utf-8"
        if format == "csv"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    name = f"truy-vet-{kb.slug(bp.name) or bp_id}.{format}"
    return Response(
        content=data,
        media_type=mime,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
