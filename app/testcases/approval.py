"""Deleting and approving test cases (docs/specs/30 §15.9, 30a G7).

`tests.delete` guards deleting cases, suites and sections; `tests.approve` guards the "approved"
status while the dự án's `require_approval` is on. Every write path calls `check_delete` before a
delete and `guard_status` before a case's status or content changes.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.security import Principal
from app.models import TestCase, TestCaseReview, TestProjectSettings, TestSuite
from app.testcases import service as tc

APPROVED = "approved"
REVIEW = "review"


def may_delete(principal: Principal, bp_id: int | None) -> bool:
    return tc.may_view(principal, bp_id) and tc._scoped(principal, "tests.delete", bp_id)


def may_approve(principal: Principal, bp_id: int | None) -> bool:
    return tc.may_view(principal, bp_id) and tc._scoped(principal, "tests.approve", bp_id)


def check_delete(principal: Principal, bp_id: int | None) -> None:
    """403 unless `principal` may delete cases, suites, sections of dự án `bp_id`."""
    if not may_delete(principal, bp_id):
        raise HTTPException(403, "bạn không có quyền xoá testcase (tests.delete)")


def may_delete_suite(principal: Principal, suite: TestSuite, key: str = "tests.delete") -> bool:
    """Delete a suite (tests.suite_delete), its sections (tests.section_delete) or its cases
    (tests.delete; docs/specs/21 §18.3.8): `key` in its home dự án only
    (docs/specs/30 §3.1 "chỉ dự án gốc xoá được bộ", and as documents, spec 29 §17 "Ai xoá: chỉ
    dự án gốc"): a dự án the suite is shared with stops the share instead."""
    return tc.may(principal, key, suite.business_project_id)


def check_delete_suite(
    session: Session, principal: Principal, suite: TestSuite, key: str = "tests.delete"
) -> None:
    """403 unless `may_delete_suite`; says so when only a shared dự án would have allowed it."""
    if may_delete_suite(principal, suite, key):
        return
    if any(tc.may(principal, key, bp) for bp in tc.projects_of(session, suite)):
        raise HTTPException(403, f"chỉ dự án gốc của bộ testcase mới xoá được ({key})")
    if key != "tests.delete":
        raise tc.denied(key)
    check_delete(principal, suite.business_project_id)


def approval_on(session: Session, bp_id: int | None) -> bool:
    if bp_id is None:
        return False
    return bool(
        session.scalar(
            select(TestProjectSettings.require_approval).where(
                TestProjectSettings.business_project_id == bp_id
            )
        )
    )


def guard_status(
    session: Session,
    principal: Principal,
    bp_id: int | None,
    *,
    before: str | None,
    wanted: str | None,
    content_changed: bool,
    rule: bool | None = None,
    approver: bool | None = None,
    suite: TestSuite | None = None,
) -> str | None:
    """The status a case ends with after a change, under the dự án's approval rule.

    `before`: its status now (None for a new case); `wanted`: the status asked (None: unchanged);
    `content_changed`: anything but the status changes. With approval off: `wanted` as asked.
    With it on: asking for "approved" needs tests.approve (403), and an approved case whose content
    changes goes back to "review" unless the one changing it may approve and asked to keep it.
    Returns the status to store (None: leave it). `rule` (`approval_on`) and `approver`
    (`may_approve_suite`): already known by a caller checking many cases (an import); None: read
    here. Who approves is one rule everywhere (2026-12-18): tests.approve in any dự án of the
    case's suite (`may_approve_suite`, as POST /approve), so pass `suite`; without it, the dự án
    `bp_id` alone."""
    if not (approval_on(session, bp_id) if rule is None else rule):
        return wanted
    if approver is None:
        approver = (
            may_approve_suite(session, principal, suite)
            if suite is not None
            else may_approve(principal, bp_id)
        )
    if wanted == APPROVED and before != APPROVED and not approver:
        raise HTTPException(403, "testcase cần người duyệt (tests.approve) mới đặt được Đã duyệt")
    if content_changed and before == APPROVED and wanted in (None, APPROVED):
        if wanted == APPROVED and approver:
            return APPROVED
        return REVIEW
    return wanted


def may_approve_suite(session: Session, principal: Principal, suite: TestSuite) -> bool:
    """`tests.approve` in one of the dự án the suite belongs to (home or shared with)."""
    return any(may_approve(principal, bp) for bp in tc.projects_of(session, suite))


def review(
    session: Session,
    case: TestCase,
    *,
    decision: str,
    comment: str | None,
    user_id: int | None,
    status: str,
) -> None:
    """Record one approval step about the case's current revision, then move it to `status`
    through the normal revision path (its history shows the change)."""
    session.add(
        TestCaseReview(
            case_id=case.id,
            decision=decision,
            comment=comment,
            revision=case.revision,
            user_id=user_id,
        )
    )
    tc.change(session, case, {"status": status}, user_id=user_id, via="editor")
