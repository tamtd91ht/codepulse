"""What the three-pane Testcase tab reads and does (docs/specs/30b): the result a case last had
(in every run, or in the one run looked at), where a case came from, the tree of suites and
sections of a dự án with its counts, and archiving.

A result belongs to a test of a run, never to a case: the "result of a case" is read from its
tests. Archiving hides a case and deletes nothing.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, Subquery, case, exists, func, select
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.security import Principal
from app.models import TestCase, TestCaseSource, TestRun, TestRunTest, TestSection, TestSuite
from app.testcases import content

ORIGINS = ("docstudio", "import", "ai", "manual")
SORTS = ("section", "priority", "code")
NOT_RUN = ""  # in the tally of one run: the case has no test in it


def latest(suite_ids: list[int], run_id: int | None, bp_id: int) -> Subquery:
    """One row a case: the test that says its result. `run_id` None: the test last given a
    result, in any run of dự án `bp_id`; else its test in that run (the one last given a result
    when a case with parameters has several), untested ones included. A suite shared with
    another dự án never shows that one's runs."""
    mine = select(TestCase.id).where(TestCase.suite_id.in_(suite_ids or [0]))
    order = (TestRunTest.tested_at.desc().nulls_last(), TestRunTest.id.desc())
    found = select(
        TestRunTest.case_id.label("case_id"),
        TestRunTest.id.label("test_id"),
        TestRunTest.run_id.label("run_id"),
        TestRunTest.status.label("status"),
        TestRunTest.tested_at.label("tested_at"),
        func.row_number().over(partition_by=TestRunTest.case_id, order_by=order).label("n"),
    ).where(
        TestRunTest.case_id.in_(mine),
        TestRunTest.run_id.in_(select(TestRun.id).where(TestRun.business_project_id == bp_id)),
    )
    if run_id is None:
        found = found.where(TestRunTest.status != "untested")
    else:
        found = found.where(TestRunTest.run_id == run_id)
    ranked = found.subquery("ranked")
    return select(ranked).where(ranked.c.n == 1).subquery("latest")


def from_docstudio() -> ColumnElement[bool]:
    """The case was made from DocStudio: it has a source there (docs/specs/30 §16)."""
    return exists(
        select(TestCaseSource.id).where(
            TestCaseSource.case_id == TestCase.id, TestCaseSource.kind.in_(("biz_doc", "kb"))
        )
    )


def origin_is(origin: str) -> ColumnElement[bool]:
    if origin == "docstudio":
        return from_docstudio()
    return (TestCase.source == origin) & ~from_docstudio()


def results(
    session: Session, cases: list[TestCase], run_id: int | None, bp_id: int
) -> dict[int, dict[str, Any]]:
    """{case id: its result} for the cases shown: status, the test, the run and when."""
    if not cases:
        return {}
    got = latest(sorted({c.suite_id for c in cases}), run_id, bp_id)
    rows = session.execute(
        select(got.c.case_id, got.c.test_id, got.c.run_id, got.c.status, got.c.tested_at, TestRun)
        .join(TestRun, TestRun.id == got.c.run_id)
        .where(got.c.case_id.in_([c.id for c in cases]))
    ).all()
    return {
        r.case_id: {
            "status": r.status,
            "test_id": r.test_id,
            "test_key": content.key("test", r.test_id),
            "run_id": r.run_id,
            "run_key": content.key("run", r.run_id),
            "run_name": r.TestRun.name,
            "tested_at": r.tested_at,
        }
        for r in rows
    }


def docstudio_ids(session: Session, case_ids: list[int]) -> set[int]:
    if not case_ids:
        return set()
    return set(
        session.scalars(
            select(TestCaseSource.case_id)
            .where(TestCaseSource.case_id.in_(case_ids), TestCaseSource.kind.in_(("biz_doc", "kb")))
            .distinct()
        )
    )


def order_by(session: Session, suite_ids: list[int], sort: str) -> list[Any]:
    """`section`: the suites as listed, then the sections in reading order, then the order
    kept by hand; `priority`: critical first; `code`: by key."""
    if sort == "code":
        return [TestCase.id]
    if sort == "priority":
        rank = case(
            {"critical": 0, "high": 1, "medium": 2, "low": 3}, value=TestCase.priority, else_=9
        )
        return [rank, TestCase.id]
    place = {
        s.id: n
        for n, (s, _depth) in enumerate(
            content.tree_order(content.section_rows(session, suite_ids)), start=1
        )
    }
    by_section = case(place, value=TestCase.section_id, else_=0) if place else TestCase.section_id
    # The suites as the tree lists them (by hand, then by name), not by id.
    listed = session.scalars(
        select(TestSuite.id)
        .where(TestSuite.id.in_(suite_ids or [0]))
        .order_by(TestSuite.position, TestSuite.name, TestSuite.id)
    )
    places = {i: n for n, i in enumerate(listed, start=1)}
    by_suite = case(places, value=TestCase.suite_id, else_=0) if places else TestCase.suite_id
    return [by_suite, by_section, TestCase.position, TestCase.id]


@dataclass
class Node:
    cases: int = 0  # directly inside
    total: int = 0  # with every section below
    tally: Counter[str] = field(default_factory=Counter)  # {status: cases}, with those below


@dataclass
class Tree:
    suites: list[TestSuite]
    sections: dict[int, list[tuple[TestSection, int, str]]]  # suite id: (section, depth, path)
    of_suite: dict[int, Node]
    loose: dict[int, int]  # suite id: cases in no section
    of_section: dict[int, Node]
    archived: int  # archived cases of these suites
    docstudio: int  # cases in use that came from DocStudio


def tree(
    session: Session, suites: list[TestSuite], *, bp_id: int, run_id: int | None, archived: bool
) -> Tree:
    """The suites with their sections and how many cases each holds: in use (neither obsolete
    nor archived), or the archived ones. The tally is by the result of `latest`."""
    ids = [s.id for s in suites]
    got = latest(ids, run_id, bp_id)
    status = func.coalesce(got.c.status, "untested" if run_id is None else NOT_RUN)
    where: list[ColumnElement[bool]] = [TestCase.suite_id.in_(ids or [0])]
    if archived:
        where.append(TestCase.archived_at.is_not(None))
    else:
        where += [TestCase.status != "obsolete", TestCase.archived_at.is_(None)]
    counted = session.execute(
        select(TestCase.suite_id, TestCase.section_id, status, func.count())
        .outerjoin(got, got.c.case_id == TestCase.id)
        .where(*where)
        .group_by(TestCase.suite_id, TestCase.section_id, status)
    ).all()
    rows = content.section_rows(session, ids)
    paths = content.paths_of(rows)
    by_suite: dict[int, list[TestSection]] = {}
    for row in rows:
        by_suite.setdefault(row.suite_id, []).append(row)
    direct: dict[int, Node] = {}
    of_suite = {i: Node() for i in ids}
    loose: dict[int, int] = dict.fromkeys(ids, 0)
    for suite_id, section_id, state, n in counted:
        whole = of_suite[suite_id]
        whole.total += n
        if state != NOT_RUN:
            whole.tally[state] += n
        if section_id is None:
            loose[suite_id] += n
            continue
        node = direct.setdefault(section_id, Node())
        node.cases += n
        if state != NOT_RUN:
            node.tally[state] += n
    sections: dict[int, list[tuple[TestSection, int, str]]] = {}
    of_section: dict[int, Node] = {}
    for suite_id in ids:
        mine = by_suite.get(suite_id, [])
        sections[suite_id] = [(s, d, paths.get(s.id, s.name)) for s, d in content.tree_order(mine)]
        for section in mine:
            node = Node(cases=direct.get(section.id, Node()).cases)
            for below in content.descendants(mine, section.id):
                part = direct.get(below)
                if part is not None:
                    node.total += part.cases
                    node.tally.update(part.tally)
            of_section[section.id] = node
    return Tree(
        suites=suites,
        sections=sections,
        of_suite=of_suite,
        loose=loose,
        of_section=of_section,
        archived=int(
            session.scalar(
                select(func.count())
                .select_from(TestCase)
                .where(TestCase.suite_id.in_(ids or [0]), TestCase.archived_at.is_not(None))
            )
            or 0
        ),
        docstudio=int(
            session.scalar(
                select(func.count())
                .select_from(TestCase)
                .where(
                    TestCase.suite_id.in_(ids or [0]),
                    TestCase.status != "obsolete",
                    TestCase.archived_at.is_(None),
                    from_docstudio(),
                )
            )
            or 0
        ),
    )


def archive(session: Session, principal: Principal, cases: list[TestCase], *, on: bool) -> int:
    """Archive the cases, or bring them back as they were. Nothing else of a case changes: its
    key, section, content, revisions and the results of its tests stay. Returns how many
    changed; the caller has checked the right and locked them, and commits."""
    now = datetime.now(UTC)
    changed = [c for c in cases if (c.archived_at is not None) != on]
    for found in changed:
        found.archived_at = now if on else None
        found.archived_by = principal.user_id if on else None
    if changed:
        audit(
            session,
            principal.user_id,
            "testcase.archive" if on else "testcase.unarchive",
            None,
            ids=[c.id for c in changed][:500],
            count=len(changed),
        )
    return len(changed)
