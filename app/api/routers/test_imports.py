"""Testcase import in four steps and the OMICX sheet (docs/specs/30b §11).

`POST /testcases/import/preview` says what an import would do and writes nothing;
`POST /testcases/import/run` does it in one transaction and keeps an undo record (a
`TestBulkOp` of kind "import", undone like any bulk change). The older
`POST /testcases/import` (several tabs at once, always "update") is untouched.
"""

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.deps import get_session
from app.api.routers.testcases import (
    MAX_IMPORT_CELL,
    MAX_IMPORT_CELLS,
    MAX_IMPORT_CHARS,
    _file,
    _guard,
    _project_suites,
)
from app.api.security import CurrentPrincipal, Principal
from app.assistant.knowledge import fold
from app.models import (
    BusinessProject,
    TestCase,
    TestMilestone,
    TestSection,
    TestSuite,
)
from app.models.testcases import PRIORITIES
from app.testcases import approval, content, reports, sheets
from app.testcases import bulk as tb
from app.testcases import fields as tf
from app.testcases import service as tc

router = APIRouter(tags=["testcases"])
SessionDep = Annotated[Session, Depends(get_session)]

Action = Literal["new", "update", "same", "skip", "error"]
ROWS_SHOWN = sheets.MAX_ROWS
EXPORT_MAX = 5000
MAPPING_MAX = len(sheets.MAP_FIELDS) + sheets.MAX_COLS
WORDS_MAX = 200


class SheetIn(BaseModel):
    """One tab and how to read it. `section_id`: every case goes into that section and the
    sheet's Section column is not read (BRD R16); `skip_rows`: sheet rows left out by the
    reader (the row a case starts at, 1 = the first row of the sheet)."""

    name: str = Field(min_length=1, max_length=200)
    suite_id: int | None = None
    suite_name: str | None = Field(default=None, max_length=tc.NAME_MAX)
    section_id: int | None = None
    header_row: int = Field(ge=-1, le=sheets.HEADER_SCAN)
    mapping: dict[str, int]
    rows: list[list[str]] = Field(max_length=sheets.MAX_ROWS + sheets.HEADER_SCAN)
    template: Literal["steps", "text"] | None = None
    duplicates: Literal["update", "skip", "create"] = "update"
    words: dict[str, dict[str, str]] = Field(default_factory=dict)
    skip_rows: list[int] = Field(default_factory=list, max_length=sheets.MAX_ROWS)
    status: Literal["draft", "approved"] = "draft"


class ImportIn(BaseModel):
    business_project_id: int
    file_name: str | None = Field(default=None, max_length=255)
    source_url: str | None = Field(default=None, max_length=2000)
    sheet: SheetIn


class RowOut(BaseModel):
    row: int
    title: str
    section: str
    action: Action
    errors: list[str]
    key: str | None  # the case it matches
    steps: int
    type: str | None
    priority: str | None


class PreviewOut(BaseModel):
    rows: list[RowOut]
    counts: dict[str, int]
    new_sections: list[str]
    dropped_steps: int
    unknown: dict[str, list[str]]
    can_approve: bool
    suite: str


class DoneOut(BaseModel):
    suite_id: int
    name: str
    created: int
    updated: int
    unchanged: int
    skipped: int
    sections: int
    op_id: int | None
    case_ids: list[int]


@dataclass
class _Row:
    row: int
    title: str
    section: str
    action: Action
    errors: list[str] = field(default_factory=list)
    case: TestCase | None = None
    values: dict[str, Any] = field(default_factory=dict)
    path: str | None = None
    milestone: str | None = None
    custom: dict[str, str] = field(default_factory=dict)
    code: str = ""

    @property
    def included(self) -> bool:
        return self.action in ("new", "update", "same")


@dataclass
class _Plan:
    rows: list[_Row]
    suite: TestSuite | None
    root: TestSection | None
    paths: dict[int, str]
    mapped: sheets.Mapped
    new_sections: list[str]


def _parts(path: str) -> tuple[str, ...]:
    return tuple(" ".join(p.split()).casefold() for p in path.split(">") if p.strip())


def _text_key(path: str, title: str) -> str:
    return fold(f"{'>'.join(_parts(path))}|{title}")


def _missing(case: TestCase | None, values: dict[str, Any]) -> list[str]:
    """BRD R5: an imported case needs its steps and what is expected (what an update leaves
    untouched counts as what the case already has)."""
    names = ("template", "bdd", "charter", "steps_list", "steps", "expected")
    seen = SimpleNamespace(
        **{n: values[n] if n in values else getattr(case, n, None) for n in names}
    )
    seen.template = seen.template or "text"
    return tc.problems(seen)  # type: ignore[arg-type]


def _check(sheet: SheetIn) -> None:
    cells = sum(len(r) for r in sheet.rows)
    chars = sum(len(c) for r in sheet.rows for c in r)
    if cells > MAX_IMPORT_CELLS or chars > MAX_IMPORT_CHARS:
        raise HTTPException(413, "bảng tính quá lớn: chia thành nhiều lần nhập")
    if any(
        f not in sheets.MAP_FIELDS and not f.startswith(sheets.CUSTOM_PREFIX) for f in sheet.mapping
    ):
        raise HTTPException(422, "cột ghép không hợp lệ")
    if any(len(r) > sheets.MAX_COLS for r in sheet.rows) or any(
        len(c) > MAX_IMPORT_CELL for r in sheet.rows for c in r
    ):
        raise HTTPException(422, "bảng tính quá lớn")
    if len(sheet.mapping) > MAPPING_MAX or any(len(v) > WORDS_MAX for v in sheet.words.values()):
        raise HTTPException(422, "cấu hình ghép cột quá lớn")
    for kind, chosen in sheet.words.items():
        allowed = PRIORITIES if kind == "priority" else content.TYPE_LABEL
        if kind not in ("priority", "type") or any(v not in allowed for v in chosen.values()):
            raise HTTPException(422, "giá trị ghép cho Ưu tiên / Type không hợp lệ")


def _plan(
    session: Session, principal: Principal, bp: BusinessProject, sheet: SheetIn, *, lock: bool
) -> _Plan:
    """What importing `sheet` does to each of its cases; nothing is written."""
    _check(sheet)
    try:
        mapped = sheets.to_cases(
            sheet.rows, sheet.header_row, sheet.mapping, template=sheet.template, words=sheet.words
        )
    except sheets.SheetError as exc:
        raise HTTPException(422, str(exc)) from None
    suite: TestSuite | None = None
    root: TestSection | None = None
    if sheet.suite_id is not None:
        suite = tc.suite_for(session, principal, sheet.suite_id, need="tests.import")
        if bp.id not in tc.projects_of(session, suite):
            raise HTTPException(422, "bộ testcase không thuộc dự án này")
        if suite.archived_at is not None:
            raise HTTPException(422, "bộ testcase đã lưu trữ: chọn bộ khác")
        if lock:
            session.refresh(suite, with_for_update=True)
    if sheet.section_id is not None:
        root = session.get(TestSection, sheet.section_id)
        if suite is None or root is None or root.suite_id != suite.id:
            raise HTTPException(422, "section đích không thuộc bộ testcase đã chọn")
    existing: list[TestCase] = []
    milestone_ids: dict[str, int] = {}
    if suite is not None:
        query = select(TestCase).where(TestCase.suite_id == suite.id)
        if lock:
            # For the import itself: an edit saved meanwhile waits, or has been seen.
            query = query.order_by(TestCase.id).with_for_update()
        existing = sorted(session.scalars(query), key=lambda c: (c.position, c.id))
        milestone_ids = {
            fold(name): ms_id
            for ms_id, name in session.execute(
                select(TestMilestone.id, TestMilestone.name)
                .where(TestMilestone.business_project_id.in_(tc.projects_of(session, suite)))
                .order_by(TestMilestone.id)
            )
        }
    paths = content.section_paths(session, [suite.id]) if suite else {}
    known = {_parts(p) for p in paths.values()}
    root_path = paths.get(root.id, root.name) if root else None
    by_id = {c.id: c for c in existing}
    by_code = {c.code: c for c in existing if c.code}
    by_text: dict[str, list[TestCase]] = {}
    for c in existing:
        by_text.setdefault(_text_key(paths.get(c.section_id or 0, ""), c.title), []).append(c)
    seen: set[int] = set()
    left_out = set(sheet.skip_rows)
    rows: list[_Row] = [_Row(at, "", "", "error", [why]) for at, why in mapped.bad]
    wanted: list[tuple[str, ...]] = []
    shown: dict[tuple[str, ...], str] = {}
    for at, raw in zip(mapped.rows, mapped.cases, strict=True):
        values = dict(raw)
        case_id = values.pop("case_id", None)
        path = values.pop("section", None)
        milestone = values.pop("milestone", None)
        code = values.pop("code", None) or ""
        custom: dict[str, str] = values.pop("custom_raw", None) or {}
        if root_path is not None:
            path = root_path
        match: TestCase | None = by_id.get(case_id) if case_id is not None else None
        if match is None:
            match = by_code.get(code) if code else None
        if match is None:
            # Without a code (or with one matching nothing): the same title in the same
            # section, among the cases without a code of their own (BRD R15).
            same = [
                c
                for c in by_text.get(_text_key(path or "", values["title"]), [])
                if c.id not in seen and not (code and c.code)
            ]
            match = same[0] if same else None
        if match is not None and match.id in seen:
            match = None  # one case is matched once
        if match is not None:
            seen.add(match.id)
        row = _Row(
            at,
            values["title"],
            path or "",
            "new",
            case=match,
            values=values,
            path=path,
            milestone=milestone,
            custom=custom,
            code=code,
        )
        if match is not None and sheet.duplicates == "skip":
            row.action = "skip"
        elif match is not None and sheet.duplicates == "update" and match.archived_at is not None:
            row.action, row.errors = "error", ["trùng một ca đã lưu trữ: khôi phục ca đó trước"]
        elif match is not None and sheet.duplicates == "update":
            moved = path is not None and _parts(path) != _parts(
                paths.get(match.section_id or 0, "")
            )
            # As the import will see it: its code and milestone count too.
            recoded = bool(code) and code != match.code
            wanted_ms = milestone_ids.get(fold(milestone)) if milestone else None
            dated = (
                milestone is not None
                and (wanted_ms is not None or not milestone)
                and wanted_ms != match.milestone_id
            )
            differs = (
                moved
                or recoded
                or dated
                or bool(custom)
                or any(getattr(match, k) != v for k, v in values.items())
            )
            row.action = "update" if differs else "same"
        if row.action in ("new", "update"):
            missing = _missing(match if row.action == "update" else None, values)
            if missing:
                row.action, row.errors = "error", missing
        if row.included and at not in left_out and path and root is None:
            named = [" ".join(p.split()) for p in path.split(">") if p.strip()]
            for n in range(1, min(len(named), content.SECTION_DEPTH_MAX) + 1):
                parts = tuple(x.casefold() for x in named[:n])
                wanted.append(parts)
                shown.setdefault(parts, content.PATH_SEP.join(named[:n]))
        rows.append(row)
    rows.sort(key=lambda r: r.row)
    return _Plan(
        rows=rows,
        suite=suite,
        root=root,
        paths=paths,
        mapped=mapped,
        new_sections=[shown[p] for p in dict.fromkeys(wanted) if p not in known],
    )


def _steps_of(values: dict[str, Any]) -> int:
    steps = values.get("steps_list")
    if isinstance(steps, list) and steps:
        return len(steps)
    return len(content.split_numbered(values.get("steps"))) or (1 if values.get("steps") else 0)


@router.post("/testcases/import/preview", response_model=PreviewOut)
def preview(body: ImportIn, principal: CurrentPrincipal, session: SessionDep) -> PreviewOut:
    """Step 4 of the import: each case of the sheet and what would happen to it. Read only."""
    bp = tc.project_for(session, principal, body.business_project_id, need="tests.import")
    plan = _plan(session, principal, bp, body.sheet, lock=False)
    counts = {a: 0 for a in ("new", "update", "same", "skip", "error")}
    for r in plan.rows:
        counts[r.action] += 1
    can_approve = (
        approval.may_approve_suite(session, principal, plan.suite)
        if plan.suite
        else approval.may_approve(principal, bp.id)
    )
    return PreviewOut(
        rows=[
            RowOut(
                row=r.row,
                title=r.title,
                section=r.section,
                action=r.action,
                errors=r.errors,
                key=content.key("case", r.case.id) if r.case else None,
                steps=_steps_of(r.values),
                type=r.values.get("type"),
                priority=r.values.get("priority"),
            )
            for r in plan.rows[:ROWS_SHOWN]
        ],
        counts=counts,
        new_sections=plan.new_sections,
        dropped_steps=plan.mapped.dropped_steps,
        unknown=plan.mapped.unknown,
        can_approve=can_approve,
        suite=plan.suite.name if plan.suite else (body.sheet.suite_name or body.sheet.name),
    )


@router.post("/testcases/import/run", response_model=DoneOut)
def run(body: ImportIn, principal: CurrentPrincipal, session: SessionDep) -> DoneOut:
    """The import itself, all or nothing: a case left ticked that is in error refuses the
    whole import (BRD R17), and any failure writes nothing."""
    bp = tc.project_for(session, principal, body.business_project_id, need="tests.import")
    sheet = body.sheet
    plan = _plan(session, principal, bp, sheet, lock=True)
    left_out = set(sheet.skip_rows)
    chosen = [r for r in plan.rows if r.row not in left_out]
    bad = [r for r in chosen if r.action == "error"]
    if bad:
        raise HTTPException(
            422, f"còn {len(bad)} ca lỗi đang được chọn (dòng {bad[0].row}): bỏ chọn hoặc sửa file"
        )
    todo = [r for r in chosen if r.included]
    if not todo:
        raise HTTPException(422, "không có ca nào để import")
    made_suite = plan.suite is None
    suite = plan.suite
    if suite is None:
        top = session.scalar(
            select(func.max(TestSuite.position)).where(TestSuite.business_project_id == bp.id)
        )
        suite = TestSuite(
            business_project_id=bp.id,
            name=" ".join((sheet.suite_name or sheet.name).split())[: tc.NAME_MAX] or "Testcase",
            position=int(top or 0) + 1,
            created_by=principal.user_id,
        )
        session.add(suite)
        session.flush()
    if body.source_url:
        suite.source_url = body.source_url.strip()
        suite.source_sheet = sheet.name
    suite.updated_by = principal.user_id
    had_sections = set(
        session.scalars(select(TestSection.id).where(TestSection.suite_id == suite.id))
    )
    folders: dict[tuple[int | None, str], int] = {}
    milestones = {
        fold(name): ms_id
        for ms_id, name in session.execute(
            select(TestMilestone.id, TestMilestone.name)
            .where(TestMilestone.business_project_id.in_(tc.projects_of(session, suite)))
            .order_by(TestMilestone.id)
        )
    }
    case_fields = tf.rows(session, suite.business_project_id, "case")
    field_by_key = {f.key: f for f in case_fields}
    rule = approval.approval_on(session, suite.business_project_id)
    approver = approval.may_approve_suite(session, principal, suite)
    if sheet.status == "approved" and not approver:
        raise HTTPException(
            403, "cần quyền duyệt (tests.approve) để import ca ở trạng thái Đã duyệt"
        )
    taken = {
        c for c in session.scalars(select(TestCase.code).where(TestCase.suite_id == suite.id)) if c
    }
    position = tc.next_position(session, suite.id)
    before: dict[int, int] = {}
    created: list[TestCase] = []
    touched: list[int] = []
    updated = unchanged = 0
    try:
        for r in todo:
            values = dict(r.values)
            imported = {
                k: tf.coerce(session, field_by_key[k], v)
                for k, v in r.custom.items()
                if k in field_by_key
            }
            if plan.root is not None:
                values["section_id"] = plan.root.id
            elif r.path is not None:
                values["section_id"] = content.section_for_path(session, suite.id, r.path, folders)
            if r.milestone is not None:
                found = milestones.get(fold(r.milestone)) if r.milestone else None
                if found is not None or not r.milestone:
                    values["milestone_id"] = found
            case = r.case if r.action in ("update", "same") else None
            if case is not None:
                if r.code and (r.code not in taken or case.code == r.code):
                    values["code"] = r.code
                    taken.add(r.code)
                if imported:
                    merged = dict(case.custom or {})
                    for k, v in imported.items():
                        if v is None:
                            merged.pop(k, None)
                        else:
                            merged[k] = v
                    values["custom"] = merged
                if rule:
                    _guard(
                        session,
                        principal,
                        suite,
                        values,
                        current=case,
                        rule=rule,
                        approver=approver,
                    )
                was = case.revision
                if tc.change(session, case, values, user_id=principal.user_id, via="import"):
                    before[case.id] = was
                    touched.append(case.id)
                    updated += 1
                else:
                    unchanged += 1
                continue
            if r.code and r.code not in taken:
                values["code"] = r.code
                taken.add(r.code)
            values["status"] = sheet.status
            values["custom"] = {k: v for k, v in imported.items() if v is not None}
            if rule:
                _guard(session, principal, suite, values, rule=rule, approver=approver)
            created.append(
                tc.create(
                    session,
                    suite,
                    values,
                    user_id=principal.user_id,
                    source="import",
                    position=position,
                    flush=False,
                    fields=case_fields,
                )
            )
            position += 1
        session.flush()
    except tc.FieldError as exc:
        session.rollback()
        raise HTTPException(422, str(exc)) from None
    new_sections = sorted(
        set(session.scalars(select(TestSection.id).where(TestSection.suite_id == suite.id)))
        - had_sections
    )
    file = (body.file_name or sheet.name).strip()[:200]
    op = tb.new_op(
        session,
        bp_id=bp.id,
        user_id=principal.user_id,
        kind="import",
        summary=f"Import {file}: +{len(created)} mới, {updated} cập nhật",
        before=before,
        created_ids=[c.id for c in created],
    )
    if op is not None:
        op.extra = {
            "sections": new_sections,
            "file": file,
            **({"suite_id": suite.id} if made_suite else {}),
        }
    audit(
        session,
        principal.user_id,
        "testcase.import",
        f"test_suite:{suite.id}",
        sheet=sheet.name,
        file=file,
        created=len(created),
        updated=updated,
        sections=len(new_sections),
        duplicates=sheet.duplicates,
        source=bool(body.source_url),
    )
    session.commit()
    return DoneOut(
        suite_id=suite.id,
        name=suite.name,
        created=len(created),
        updated=updated,
        unchanged=unchanged,
        skipped=len(plan.rows) - len(todo),
        sections=len(new_sections),
        op_id=op.id if op is not None else None,
        case_ids=[*(c.id for c in created), *touched][:500],
    )


# -- the OMICX sheet -------------------------------------------------------------------------------


class ExportIn(BaseModel):
    """The cases ticked, or those of the place looked at (`suite_id`, `section_id`)."""

    business_project_id: int
    ids: list[int] | None = Field(default=None, max_length=EXPORT_MAX)
    suite_id: int | None = None
    section_id: int | None = None
    format: Literal["omicx", "omicx-xlsx", "xlsx", "csv", "testrail"] = "omicx"
    shape: Literal["steps", "text"] = "steps"


@router.post("/testcases/export")
def export(body: ExportIn, principal: CurrentPrincipal, session: SessionDep) -> Response:
    """A file of chosen cases (docs/specs/30b §11.6): the OMICX sheet's 18 columns as .csv or
    .xlsx, or one of the older formats. Archived and obsolete cases are left out unless ticked."""
    bp = tc.project_for(session, principal, body.business_project_id)
    tc.guard_export(principal, [bp.id])
    suites = {s.id: s for s in _project_suites(session, bp.id)}
    query = select(TestCase).where(TestCase.suite_id.in_(suites or {0}))
    if body.ids is not None:
        query = query.where(TestCase.id.in_(body.ids or [0]))
    else:
        query = query.where(TestCase.status != "obsolete", TestCase.archived_at.is_(None))
        if body.suite_id is not None:
            query = query.where(TestCase.suite_id == body.suite_id)
        if body.section_id is not None:
            section = session.get(TestSection, body.section_id)
            if section is None or section.suite_id not in suites:
                raise HTTPException(404, "section không thuộc dự án này")
            query = query.where(TestCase.section_id.in_(tc.section_scope(session, section)))
    ordered = query.order_by(TestCase.suite_id, TestCase.position, TestCase.id)
    cases = list(session.scalars(ordered.limit(EXPORT_MAX + 1)))
    if len(cases) > EXPORT_MAX:
        raise HTTPException(413, f"quá {EXPORT_MAX} ca: xuất theo từng bộ")
    by_suite: dict[int, list[TestCase]] = {}
    for c in cases:
        by_suite.setdefault(c.suite_id, []).append(c)
    groups: list[tuple[str, list[Any]]] = [
        (s.name, by_suite[s.id]) for s in suites.values() if s.id in by_suite
    ]
    ctx = sheets.context_for(session, cases)
    ctx.people = {
        **ctx.people,
        **reports.names(session, [u for c in cases for u in (c.created_by, c.updated_by)]),
    }
    only = suites.get(body.suite_id) if body.suite_id is not None else None
    name = f"Testcase {only.name if only else bp.name}"
    if body.format in ("omicx", "omicx-xlsx"):
        fmt = "csv" if body.format == "omicx" else "xlsx"
        return _file(sheets.write_omicx(groups, ctx, shape=body.shape, fmt=fmt), name, fmt)
    data = (
        sheets.write_testrail(groups, ctx)
        if body.format == "testrail"
        else sheets.write_csv(groups, None, ctx)
        if body.format == "csv"
        else sheets.write_xlsx(groups, None, ctx)
    )
    return _file(data, name, body.format)
