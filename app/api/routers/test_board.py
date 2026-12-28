"""The three-pane Testcase tab (docs/specs/30b): the tree of suites and sections of a dự án with
its counts and results, archiving cases and bringing them back, and a copy of a case.

Who: reading as the case list (`tests.view`); archiving, restoring and copying: `tests.edit` on
every suite touched, as a bulk edit. Nothing here deletes.
"""

import copy
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_session
from app.api.routers.project_docs import _iso
from app.api.routers.testcases import CaseOut, _project_suites, case_outs
from app.api.security import CurrentPrincipal
from app.models import TestRun
from app.testcases import board
from app.testcases import bulk as tb
from app.testcases import service as tc

router = APIRouter(tags=["testcases"])
SessionDep = Annotated[Session, Depends(get_session)]


class TreeSection(BaseModel):
    id: int
    parent_id: int | None
    name: str
    depth: int
    path: str
    cases: int  # directly inside
    total: int  # with every section below
    tally: dict[str, int]  # {result: cases}, with those below


class TreeSuite(BaseModel):
    id: int
    name: str
    home: bool  # of this dự án (else shared with it)
    archived: bool
    total: int
    loose: int  # cases in no section
    tally: dict[str, int]
    sections: list[TreeSection]


class TreeOut(BaseModel):
    suites: list[TreeSuite]
    total: int
    tally: dict[str, int]
    archived: int  # archived cases
    docstudio: int  # cases in use made from DocStudio
    run_id: int | None  # the run the tally is read from; None: the last result in any run
    can_edit: bool


@router.get("/testcases/tree", response_model=TreeOut)
def tree(
    principal: CurrentPrincipal,
    session: SessionDep,
    business_project_id: int,
    run_id: int | None = None,
    archived: bool = False,
) -> TreeOut:
    """Every suite of the dự án with its sections in reading order. Counts are of the cases in
    use, or with `archived` of the archived ones. `tally` is by result: the one each case last
    had, or with `run_id` that of its test in the run (cases not in the run are in no tally)."""
    bp = tc.project_for(session, principal, business_project_id)
    if run_id is not None:
        run = session.get(TestRun, run_id)
        if run is None or run.business_project_id != bp.id:
            raise HTTPException(404, "test run không thuộc dự án này")
    got = board.tree(
        session, _project_suites(session, bp.id), bp_id=bp.id, run_id=run_id, archived=archived
    )
    suites = [
        TreeSuite(
            id=s.id,
            name=s.name,
            home=s.business_project_id == bp.id,
            archived=s.archived_at is not None,
            total=got.of_suite[s.id].total,
            loose=got.loose[s.id],
            tally=dict(got.of_suite[s.id].tally),
            sections=[
                TreeSection(
                    id=section.id,
                    parent_id=section.parent_id,
                    name=section.name,
                    depth=depth,
                    path=path,
                    cases=got.of_section[section.id].cases,
                    total=got.of_section[section.id].total,
                    tally=dict(got.of_section[section.id].tally),
                )
                for section, depth, path in got.sections[s.id]
            ],
        )
        for s in got.suites
    ]
    tally: dict[str, int] = {}
    for suite in suites:
        for state, n in suite.tally.items():
            tally[state] = tally.get(state, 0) + n
    return TreeOut(
        suites=suites,
        total=sum(s.total for s in suites),
        tally=tally,
        archived=got.archived,
        docstudio=got.docstudio,
        run_id=run_id,
        can_edit=tc.may_edit(principal, bp.id),
    )


class ArchiveIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    archived: bool = True  # false: bring them back


class ArchiveOut(BaseModel):
    changed: int
    unchanged: int
    at: str | None = None


@router.post("/testcases/archive", response_model=ArchiveOut)
def archive(body: ArchiveIn, principal: CurrentPrincipal, session: SessionDep) -> ArchiveOut:
    """30b §4: "Lưu trữ" / "Khôi phục". An archived case leaves the lists, the counts and the
    choice of a new run; its key, section, content, revisions and results stay, and a test of it
    in an open run can still be given a result."""
    ids = list(dict.fromkeys(body.ids))
    cases, _suites = tb._locked_cases(session, principal, ids, delete=False, section=False)
    changed = board.archive(session, principal, cases, on=body.archived)
    session.commit()
    at = next((c.archived_at for c in cases if c.archived_at is not None), None)
    return ArchiveOut(changed=changed, unchanged=len(cases) - changed, at=_iso(at))


@router.post("/testcases/{case_id:int}/duplicate", response_model=CaseOut, status_code=201)
def duplicate(case_id: int, principal: CurrentPrincipal, session: SessionDep) -> CaseOut:
    """A copy next to the case: a new key, the same content, a draft made by hand; no result,
    no history, and not the sheet code or automation ID that name the first one."""
    case, suite = tc.case_for(session, principal, case_id, edit=True)
    values = {
        k: copy.deepcopy(v)
        for k, v in tc.snapshot(case).items()
        if k not in ("code", "automation_id", "status")
    }
    values["title"] = f"{case.title[: tc.TITLE_MAX - 10]} (bản sao)"
    values["status"] = "draft"
    try:
        values = tc.check_refs(session, suite, values, lenient=True)
        made = tc.create(session, suite, values, user_id=principal.user_id, source="manual")
    except tc.FieldError as exc:
        raise HTTPException(422, str(exc)) from None
    session.commit()
    return case_outs(session, [made])[0]
