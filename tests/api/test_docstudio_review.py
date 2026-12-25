"""Approving DocStudio documents and reviewing test cases (docs/specs/38 §5)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.docstudio import approval, kb
from app.models import AuditLog, BizDoc, UserNotification
from tests.api.conftest import World, grant
from tests.api.test_docstudio import SURE, approve_doc, give

pytestmark = pytest.mark.integration

API = "/api/v1/docstudio"
RULE = "tai-khoan/dang-nhap/r-r1"
OTHER = "tai-khoan/dang-nhap/r-r2"


@pytest.fixture
def made(db_session: Session, world: World) -> BizDoc:
    bp = world.project.business_project_id
    assert bp is not None
    grant(db_session, world.an, bp)
    give(db_session, world.an, {"docstudio.use": "all", "docstudio.draft": "all"})
    grant(db_session, world.binh, bp)
    give(db_session, world.binh, {"docstudio.doc_approve": "all"})
    place = "tai-khoan/dang-nhap"
    items = [
        kb.make_item(kind="module", key="tai-khoan", title="Tài khoản"),
        kb.make_item(kind="function", key=place, title="Đăng nhập"),
        kb.make_item(kind="rule", key=RULE, title="Khoá", code="R1"),
        kb.make_item(kind="rule", key=OTHER, title="Mở", code="R2"),
    ]
    kb.save_version(db_session, bp, items, user_id=world.an.id, note="v1")
    hashes = {i["key"]: i["hash"] for i in items}
    step = {"action": "Sai 5 lần", "expected": "Khoá"}
    case = {"id": 1, "title": "Khoá", "category": "negative", "priority": "high"}
    doc = BizDoc(
        business_project_id=bp,
        kind="testcases",
        title="Đăng nhập",
        status="draft",
        scope=[place],
        refs={RULE: hashes[RULE]},
        result={"cases": [{**case, "steps": [step], "refs": [RULE]}]},
        requested_by=world.an.id,
        requested_at=datetime.now(UTC),
    )
    db_session.add(doc)
    db_session.commit()
    return doc


def _bell(db: Session, user_id: int) -> list[str]:
    rows = select(UserNotification.kind).where(UserNotification.user_id == user_id)
    return list(db.scalars(rows.order_by(UserNotification.id)))


def test_sent_to_a_named_approver_and_blocked_until_a_reason(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an, binh = as_user(world.an), as_user(world.binh)
    at, bp = f"{API}/docs/{made.id}", made.business_project_id
    names = {p["id"] for p in client.get(f"{API}/{bp}/approvers", headers=an).json()}
    assert world.binh.id in names and world.an.id not in names
    seen = client.get(at, headers=binh).json()
    assert seen["can_approve"] is False  # a draft is not approved
    said = {"content_hash": seen["content_hash"]}
    assert client.post(f"{at}/approve", json=said, headers=binh).status_code == 409
    wrong = client.post(f"{at}/submit", json={"approver_id": world.an.id}, headers=an)
    assert wrong.status_code == 422
    sent = client.post(f"{at}/submit", json={"approver_id": world.binh.id}, headers=an)
    assert sent.status_code == 200 and sent.json()["approver"], sent.text
    assert [b["code"] for b in sent.json()["blockers"]] == ["uncovered"]
    assert _bell(db_session, world.binh.id)[-1:] == ["docstudio.review"]
    refused = client.post(f"{at}/approve", json=said, headers=binh)
    assert refused.status_code == 409 and "R2" in refused.json()["detail"]
    done = client.post(f"{at}/approve", json={**said, "reason": "R2 kiểm tay"}, headers=binh)
    assert done.status_code == 200 and done.json()["override_note"] == "R2 kiểm tay", done.text
    assert _bell(db_session, world.an.id)[-1:] == ["docstudio.decided"]
    log = select(AuditLog).where(AuditLog.action == "docstudio.doc.approve")
    assert "uncovered" in str(db_session.scalars(log).one().details)


def test_nobody_approves_their_own_unless_the_project_says_so(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an, admin = as_user(world.an), as_user(world.admin)
    give(db_session, world.an, {"docstudio.doc_approve": "all"})
    db_session.commit()
    at, bp = f"{API}/docs/{made.id}", made.business_project_id
    sent = client.post(f"{at}/submit", headers=an).json()
    assert sent["own"] is True and sent["can_approve"] is False
    said = {"content_hash": sent["content_hash"], "reason": "Đủ rồi"}
    assert client.post(f"{at}/approve", json=said, headers=an).status_code == 403
    setup = {"self_approve": True, "remind_days": 3}
    assert client.put(f"{API}/{bp}/settings", json=setup, headers=an).status_code == 403
    assert client.put(f"{API}/{bp}/settings", json=setup, headers=admin).status_code == 200
    assert client.get(f"{API}/{bp}/settings", headers=an).json()["remind_days"] == 3
    assert client.post(f"{at}/approve", json=said, headers=an).status_code == 200


def test_cases_are_edited_and_reviewed_one_by_one(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an, binh = as_user(world.an), as_user(world.binh)
    at = f"{API}/docs/{made.id}"
    doc = client.get(at, headers=an).json()
    assert {r["key"] for r in doc["rules"]} == {RULE, OTHER} == set(doc["scope_rules"])
    cases = doc["result"]["cases"]
    more = {**cases[0], "id": doc["next_case_id"], "title": "Mở", "refs": [OTHER]}
    wide = {**more, "refs": ["tai-khoan/dang-nhap"]}
    assert client.patch(at, json={"cases": [*cases, wide]}, headers=an).status_code == 422
    saved = client.patch(at, json={"cases": [*cases, more]}, headers=an).json()
    assert saved["blockers"] == [] and saved["next_case_id"] == 3
    # The number of a case dropped is not given to another.
    assert client.patch(at, json={"cases": cases}, headers=an).json()["next_case_id"] == 3
    edits = select(AuditLog).where(AuditLog.action == "docstudio.doc.edit")
    assert len(list(db_session.scalars(edits))) == 1  # one sitting

    judge = f"{at}/cases/1/review"
    assert client.post(judge, json={"verdict": "fix"}, headers=an).status_code == 403
    before = client.get(at, headers=binh).json()["content_hash"]
    assert client.post(judge, json={}, headers=binh).status_code == 422
    # A verdict is on the words that were read.
    fix = {"verdict": "fix", "note": "Lần 6?", "step": 1, "digest": "cũ"}
    assert client.post(judge, json=fix, headers=binh).status_code == 409
    fix["digest"] = client.get(at, headers=binh).json()["case_info"]["1"]["digest"]
    told = client.post(judge, json=fix, headers=binh)
    assert told.status_code == 200, told.text
    info = told.json()["case_info"]["1"]
    assert info["verdict"] == "fix" and info["notes"][0]["text"] == "Lần 6?"
    assert info["notes"][0]["by"] and told.json()["content_hash"] == before
    assert "review" in {b["code"] for b in told.json()["blockers"]}
    settled = client.post(judge, json={"note_id": 1}, headers=an).json()
    assert settled["case_info"]["1"]["notes"][0]["done"] is True
    cases[0]["title"] = "Khoá sau 5 lần"
    again = client.patch(at, json={"cases": cases}, headers=an).json()
    assert again["case_info"]["1"]["again"] is True
    assert "review" not in {b["code"] for b in again["blockers"]}
    assert client.post(f"{at}/cases/9/review", json={"note": "x"}, headers=binh).status_code == 404


def test_the_approver_is_asked_again_after_the_days_set(
    world: World, db_session: Session, made: BizDoc
) -> None:
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)  # a Wednesday
    made.status, made.submitted_by, made.submitted_at = "review", world.an.id, now
    made.approver_id = world.binh.id
    db_session.commit()
    settings = get_settings()
    assert approval.remind(db_session, settings, now + timedelta(days=1)) == 0
    late = now + timedelta(days=2, minutes=1)
    assert approval.remind(db_session, settings, late) == 1
    assert approval.remind(db_session, settings, late) == 0  # not at every tick
    assert _bell(db_session, world.binh.id) == ["docstudio.review"]


def _revision(client: TestClient, by: dict[str, str], who: dict[str, str], of: int) -> int:
    made = client.post(f"{API}/docs/{of}/clone", headers=by).json()["id"]
    assert approve_doc(client, by, who, made).status_code == 200
    return int(made)


def test_a_revision_gone_never_brings_back_what_was_replaced_twice(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an, admin, first = as_user(world.an), as_user(world.admin), made.id
    assert approve_doc(client, an, admin, first).status_code == 200

    def holds() -> set[int]:
        db_session.expire_all()
        live = select(BizDoc.id).where(BizDoc.status == "approved", BizDoc.replaced_by.is_(None))
        return set(db_session.scalars(live))

    def drop(doc_id: int) -> None:
        gone = client.delete(f"{API}/docs/{doc_id}", params=SURE, headers=admin)
        assert gone.status_code == 204, gone.text

    second = _revision(client, an, admin, first)
    third = _revision(client, an, admin, second)
    assert holds() == {third}
    drop(second)
    assert holds() == {third}
    drop(third)
    assert holds() == {first}
    # The one it was made from goes while the revision is open: it replaces the one before.
    fourth = _revision(client, an, admin, first)
    fifth = client.post(f"{API}/docs/{fourth}/clone", headers=an).json()["id"]
    drop(fourth)
    assert approve_doc(client, an, admin, fifth).status_code == 200
    assert holds() == {fifth}


def test_whoever_wrote_any_of_it_does_not_approve_it(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an, binh = as_user(world.an), as_user(world.binh)
    give(db_session, world.binh, {"docstudio.draft": "all", "docstudio.doc_approve": "all"})
    db_session.commit()
    at = f"{API}/docs/{made.id}"
    assert client.patch(at, json={"title": "Của Bình"}, headers=binh).status_code == 200
    assert client.patch(at, json={"title": "Dấu phẩy"}, headers=an).status_code == 200
    assert approve_doc(client, an, binh, made.id).status_code == 403


def test_an_undo_keeps_the_set_stale_until_it_is_checked(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an = as_user(world.an)
    at = f"{API}/docs/{made.id}"
    items = kb.current_items(db_session, made.business_project_id)
    new, _ = kb.edit_item(items, RULE, title="Khoá", body="3 lần")
    kb.save_version(db_session, made.business_project_id, new, user_id=world.an.id, note="v2")
    db_session.commit()
    cases = client.get(at, headers=an).json()["result"]["cases"]
    other = {**cases[0], "id": 2, "refs": [OTHER]}
    assert client.patch(at, json={"cases": [other]}, headers=an).json()["stale"] is False
    back = client.patch(at, json={"cases": [*cases, other]}, headers=an).json()
    assert back["stale"] is True and back["blockers"][0]["code"] == "stale"
    said = {"content_hash": back["content_hash"]}
    done = client.post(f"{at}/checked", json=said, headers=an)
    assert done.status_code == 200 and done.json()["stale"] is False, done.text
    lost = {**other, "steps": [{"action": "", "expected": "Mở"}]}
    assert client.patch(at, json={"cases": [lost]}, headers=an).status_code == 422
