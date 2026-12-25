"""AI proposals on test cases and the questions of a document (docs/specs/38 §5.1)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.docstudio import jobs, kb
from app.models import BizCaseRun, BizDoc, UserNotification
from app.review.providers.fake import FakeLLMProvider
from tests.api.conftest import World
from tests.api.test_docstudio import give
from tests.api.test_docstudio_review import API, OTHER, RULE, made

__all__ = ["made"]
pytestmark = pytest.mark.integration


def run(db: Session, run_id: int, proposals: list[dict[str, Any]]) -> str:
    db.expire_all()
    row = db.get(BizCaseRun, run_id)
    assert row is not None
    return jobs.run_assist(
        db,
        run_id,
        row.requested_at,
        provider=lambda: FakeLLMProvider(lambda _: {"proposals": proposals}),
        over_budget=lambda: False,
        audit_cost=lambda cost, model: None,
    )


def test_what_the_ai_proposes_waits_for_a_person(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an = as_user(world.an)
    at = f"{API}/docs/{made.id}"
    assert client.post(f"{at}/assist", json={"kind": "missing"}, headers=an).status_code == 403
    give(db_session, world.an, {"docstudio.generate_tests": "all"})
    db_session.commit()
    asked = client.post(f"{at}/assist", json={"kind": "missing"}, headers=an)
    assert asked.status_code == 202, asked.text
    assert asked.json()["rules"] == [OTHER]  # the one without a case
    again = client.post(f"{at}/assist", json={"kind": "missing"}, headers=an)
    assert again.status_code == 409
    step = [{"action": "Chờ 15 phút", "expected": "Mở lại"}]
    new: dict[str, Any] = {
        "title": "Mở khoá",
        "category": "functional",
        "steps": step,
        "refs": [OTHER],
    }
    said = [{"op": "add", "reason": "R2 chưa có ca", **new}, {"op": "drop", "case": 1}]
    assert run(db_session, asked.json()["id"], said) == "ready"

    seen = client.get(at, headers=an).json()
    assert len(seen["result"]["cases"]) == 1  # nothing in the set yet
    shown = client.get(f"{at}/assist", headers=an).json()
    assert [(p["op"], p["state"]) for p in shown["proposals"]] == [("add", "open")]
    decide = f"{at}/assist/{shown['id']}/decide"
    old = {"accept": [1], "content_hash": "cũ"}
    assert client.post(decide, json=old, headers=an).status_code == 409
    yes = {"accept": [1], "content_hash": seen["content_hash"]}
    done = client.post(decide, json=yes, headers=an)
    assert done.status_code == 200, done.text
    assert [c["id"] for c in done.json()["result"]["cases"]] == [1, 2]
    assert client.get(f"{at}/assist", headers=an).json() is None


def test_a_changed_rule_leaves_what_a_person_wrote_to_be_looked_at(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an, bp = as_user(world.an), made.business_project_id
    give(db_session, world.an, {"docstudio.generate_tests": "all"})
    at = f"{API}/docs/{made.id}"
    items = kb.current_items(db_session, bp)
    db_session.commit()
    nothing = client.post(f"{at}/assist", json={"kind": "regen"}, headers=an)
    assert nothing.status_code == 409
    new, _ = kb.edit_item(items, RULE, title="Khoá", body="3 lần")
    kb.save_version(db_session, bp, new, user_id=world.an.id, note="v2")
    db_session.commit()
    asked = client.post(f"{at}/assist", json={"kind": "regen"}, headers=an)
    assert asked.status_code == 202, asked.text
    # The set has no trace of a model's words: every case counts as a person's.
    assert run(db_session, asked.json()["id"], []) == "ready"
    shown = client.get(f"{at}/assist", headers=an).json()
    assert [(p["op"], p["case_id"]) for p in shown["proposals"]] == [("keep", 1)]
    seen = client.get(at, headers=an).json()
    assert seen["stale"] is True
    yes = {"accept": [shown["proposals"][0]["id"]], "content_hash": seen["content_hash"]}
    done = client.post(f"{at}/assist/{shown['id']}/decide", json=yes, headers=an)
    assert done.status_code == 200, done.text
    assert done.json()["stale"] is False
    assert done.json()["result"]["cases"] == seen["result"]["cases"]


def test_a_question_goes_to_somebody_and_its_answer_into_the_case(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an, binh = as_user(world.an), as_user(world.binh)
    at = f"{API}/docs/{made.id}"
    [case] = client.get(at, headers=an).json()["result"]["cases"]
    case["test_data"] = "SĐT <cần bổ sung: đầu số nào>"
    assert client.patch(at, json={"cases": [case]}, headers=an).status_code == 200
    q = {"case_id": 1, "text": "đầu số nào"}
    reply = {**q, "answer": "09"}
    # Not given to them yet.
    assert client.post(f"{at}/questions/answer", json=reply, headers=binh).status_code == 403
    lost = {"case_id": 1, "text": "khác", "assignee_id": world.binh.id}
    assert client.post(f"{at}/questions", json=lost, headers=an).status_code == 409
    to = {**q, "assignee_id": world.binh.id}
    asked = client.post(f"{at}/questions", json=to, headers=an)
    assert asked.status_code == 200, asked.text
    [one] = asked.json()["questions"]
    assert one["assignee_id"] == world.binh.id and one["open"]
    told = select(UserNotification.user_id).where(UserNotification.kind == "docstudio.question")
    assert list(db_session.scalars(told)) == [world.binh.id]
    done = client.post(f"{at}/questions/answer", json=reply, headers=binh)
    assert done.status_code == 200, done.text
    assert done.json()["result"]["cases"][0]["test_data"] == "SĐT 09"
    [closed] = client.get(f"{at}/questions", headers=an).json()["questions"]
    assert closed["answer"] == "09" and not closed["open"]
    db_session.expire_all()
    # Answering is not writing: the one asked may still approve.
    assert world.binh.id not in made.writers


def test_a_rule_changed_while_the_ai_wrote_leaves_the_set_stale(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an, bp = as_user(world.an), made.business_project_id
    give(db_session, world.an, {"docstudio.generate_tests": "all"})
    db_session.commit()
    at = f"{API}/docs/{made.id}"
    asked = client.post(f"{at}/assist", json={"kind": "missing"}, headers=an).json()
    step = [{"action": "Chờ", "expected": "Mở"}]
    new = {"title": "Mở khoá", "category": "functional", "steps": step, "refs": [OTHER]}
    assert run(db_session, asked["id"], [{"op": "add", "reason": "", **new}]) == "ready"
    items = kb.current_items(db_session, bp)
    later, _ = kb.edit_item(items, OTHER, title="Mở", body="sau 30 phút")
    kb.save_version(db_session, bp, later, user_id=world.an.id, note="v2")
    db_session.commit()
    yes = {"accept": [1], "content_hash": client.get(at, headers=an).json()["content_hash"]}
    done = client.post(f"{at}/assist/{asked['id']}/decide", json=yes, headers=an)
    assert done.status_code == 200, done.text
    assert done.json()["stale"] is True and done.json()["stale_keys"] == [OTHER]


def test_a_question_filled_while_writing_is_closed_and_an_undo_opens_it(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an = as_user(world.an)
    at = f"{API}/docs/{made.id}"
    [case] = client.get(at, headers=an).json()["result"]["cases"]
    open_ = {**case, "test_data": "<cần bổ sung: số nào>"}
    client.patch(at, json={"cases": [open_]}, headers=an)
    to = {"case_id": 1, "text": "số nào", "assignee_id": world.binh.id}
    [q] = client.post(f"{at}/questions", json=to, headers=an).json()["questions"]
    client.patch(at, json={"cases": [{**case, "test_data": "09"}]}, headers=an)
    [q] = client.get(f"{at}/questions", headers=an).json()["questions"]
    assert not q["open"] and q["answer"] is None
    client.patch(at, json={"cases": [open_]}, headers=an)
    [q] = client.get(f"{at}/questions", headers=an).json()["questions"]
    assert q["open"] and q["assignee_id"] == world.binh.id
    # No tasks in CodePulse and Jira not set up: said so, nothing made.
    task = client.post(f"{at}/questions/{q['id']}/task", headers=an)
    assert task.status_code == 409, task.text
