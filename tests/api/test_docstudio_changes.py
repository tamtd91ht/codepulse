"""docs/specs/38 §4: changes of the knowledge are gathered, sent once and become one version."""

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.docstudio import kb
from app.models import BizDoc, BizNode, BizVersion
from tests.api.conftest import World, grant
from tests.api.test_docstudio import give

pytestmark = pytest.mark.integration
API = "/api/v1/docstudio"
SURE = {"confirm": "true"}
MODULE, FUNCTION = "tai-khoan", "tai-khoan/dang-nhap"
RULE = f"{FUNCTION}/r-r1"


@pytest.fixture
def bp(world: World, db_session: Session) -> int:
    bp_id = world.project.business_project_id
    assert bp_id is not None
    for person in (world.an, world.binh):
        grant(db_session, person, bp_id)
    give(db_session, world.an, {"docstudio.use": "all"})
    items = [
        kb.make_item(kind="module", key=MODULE, title="Tài khoản"),
        kb.make_item(kind="function", key=FUNCTION, title="Đăng nhập"),
        kb.make_item(kind="rule", key=RULE, title="Khoá", body="Sai 5 lần", code="R1"),
        kb.make_item(kind="module", key="don-hang", title="Đơn hàng"),
    ]
    kb.save_version(db_session, bp_id, items, user_id=None, note="v1")
    db_session.commit()
    return bp_id


def _version(session: Session, bp_id: int) -> int | None:
    return session.scalar(
        select(BizVersion.number)
        .where(BizVersion.business_project_id == bp_id)
        .order_by(BizVersion.number.desc())
        .limit(1)
    )


def test_many_changes_become_one_version_once_approved(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    an, binh, admin = as_user(world.an), as_user(world.binh), as_user(world.admin)
    digest = {i["key"]: i["hash"] for i in kb.current_items(db_session, bp)}
    doc = BizDoc(
        business_project_id=bp,
        kind="testcases",
        title="Bộ đăng nhập",
        status="approved",
        scope=[FUNCTION],
        refs={RULE: digest[RULE]},
        result={"cases": [{"id": 1, "title": "Khoá", "refs": [RULE]}]},
        requested_at=datetime.now(UTC),
    )
    db_session.add(doc)
    db_session.commit()
    steps = f"{API}/{bp}/changeset/steps"
    add = {"op": "add_rule", "parent": FUNCTION, "code": "R2", "title": "Mở", "body": "15 phút"}
    assert client.post(steps, json={"rev": 0, **add}, headers=binh).status_code == 403
    made = client.post(steps, json={"rev": 0, **add}, headers=an)
    assert made.status_code == 200, made.text
    row = made.json()
    assert (row["rev"], row["key"], row["summary"]) == (1, f"{FUNCTION}/r-r2", "+1 / ~0 / -0")
    # Changed in another window since: refused, nothing is lost silently.
    assert client.post(steps, json={"rev": 0, **add}, headers=an).status_code == 409
    move = {"id": row["id"], "rev": 1, "op": "move", "keys": [FUNCTION], "parent": "don-hang"}
    row = client.post(steps, json=move, headers=an).json()
    assert row["count"] == 3
    # The effect is that of the item as the draft has it, on documents that know the old key.
    ask = {"keys": ["don-hang/dang-nhap"], "draft": True}
    hit = client.post(f"{API}/{bp}/kb/impact", json=ask, headers=an).json()
    assert (hit["functions"], hit["rules"], hit["cases"]) == (1, 2, 1)
    ask["keys"] = [MODULE]
    assert client.post(f"{API}/{bp}/kb/impact", json=ask, headers=an).json()["docs"] == []
    one = f"{API}/changesets/{row['id']}"
    assert client.get(one, headers=binh).status_code == 404  # a draft is its author's
    row = client.post(f"{one}/undo", json={"rev": 2}, headers=an).json()
    assert row["count"] == 1
    row = client.post(f"{one}/undo", json={"rev": 3}, headers=an).json()
    assert row["count"] == 3 and _version(db_session, bp) == 1

    sent = client.post(f"{one}/submit", json={"rev": 4, "note": "Sau BA review"}, headers=an)
    assert sent.status_code == 200 and sent.json()["status"] == "review", sent.text
    assert client.post(f"{one}/approve", json={"rev": 4}, headers=an).status_code == 403
    done = client.post(f"{one}/approve", json={"rev": 4}, headers=admin)
    assert done.status_code == 200 and done.json()["applied_version"] == 2, done.text
    held = client.get(f"{API}/{bp}/kb", headers=an).json()
    assert held["note"] == "+1 / ~2 / -0: Sau BA review"
    assert {"don-hang/dang-nhap/r-r1", "don-hang/dang-nhap/r-r2"} <= {
        i["key"] for i in held["items"]
    }
    # What rested on the moved items still finds them, and is not out of date.
    db_session.expire_all()
    assert doc.refs == {"don-hang/dang-nhap/r-r1": digest[RULE]}
    assert doc.scope == ["don-hang/dang-nhap"] and doc.result is not None
    assert doc.result["cases"][0]["refs"] == ["don-hang/dang-nhap/r-r1"]
    keys = set(db_session.scalars(select(BizNode.key)))
    assert "don-hang/dang-nhap" in keys and FUNCTION not in keys
    assert client.get(f"{API}/{bp}/changeset", headers=an).json() is None
    # Going back takes the move back too, with everything that names the item.
    back = f"{API}/{bp}/kb/rollback"
    said = client.post(back, params=SURE, json={"version": 1, "seen": 2}, headers=admin)
    assert said.status_code == 201, said.text
    db_session.expire_all()
    assert doc.refs == {RULE: digest[RULE]} and doc.scope == [FUNCTION]
    assert FUNCTION in set(db_session.scalars(select(BizNode.key)))


def test_what_changed_meanwhile_is_named_and_a_return_says_why(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    an, admin = as_user(world.an), as_user(world.admin)
    steps = f"{API}/{bp}/changeset/steps"
    edit = {"rev": 0, "op": "edit", "keys": [RULE], "code": "R1", "title": "Khoá", "body": "3 lần"}
    row = client.post(steps, json=edit, headers=an).json()
    one = f"{API}/changesets/{row['id']}"
    client.post(f"{one}/submit", json={"rev": 1}, headers=an)
    assert client.post(f"{one}/return", json={"rev": 1}, headers=admin).status_code == 422
    why = {"rev": 1, "note": "Thiếu nguồn"}
    back = client.post(f"{one}/return", json=why, headers=admin).json()
    assert (back["status"], back["decision_note"]) == ("returned", "Thiếu nguồn")
    # Worked on again, it is the author's own until it is sent once more.
    again = {**edit, "id": row["id"], "rev": 1, "body": "4 lần"}
    assert client.post(steps, json=again, headers=an).json()["status"] == "open"
    assert client.get(one, headers=admin).status_code == 404
    client.post(f"{one}/submit", json={"rev": 2}, headers=an)
    theirs = {"version": 1, "key": RULE, "title": "Khoá", "body": "9 lần"}
    assert client.patch(f"{API}/{bp}/kb/items", json=theirs, headers=admin).status_code == 200
    late = client.post(f"{one}/approve", json={"rev": 2}, headers=admin)
    assert late.status_code == 409 and "Khoá" in late.text
    hit = client.get(one, headers=admin).json()
    assert (hit["conflicts"], hit["conflict_keys"]) == (["Khoá"], [RULE])
    assert _version(db_session, bp) == 2
    assert client.post(f"{one}/discard", params=SURE, headers=admin).status_code == 403
    assert client.post(f"{one}/discard", headers=an).status_code == 400
    assert client.post(f"{one}/discard", params=SURE, headers=an).status_code == 204


def test_taking_out_many_of_ones_own_needs_a_reason(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    admin = as_user(world.admin)
    items = kb.current_items(db_session, bp)
    for n in range(2, 12):
        items, _ = kb.add_rule(items, FUNCTION, code=f"R{n}", title=f"Quy tắc {n}", body="")
    kb.save_version(db_session, bp, items, user_id=None, note="v2")
    db_session.commit()
    gone = {"rev": 0, "op": "remove", "keys": [FUNCTION]}
    row = client.post(f"{API}/{bp}/changeset/steps", json=gone, headers=admin).json()
    assert row["removed"] == 12
    one = f"{API}/changesets/{row['id']}"
    client.post(f"{one}/submit", json={"rev": 1}, headers=admin)
    assert client.post(f"{one}/approve", json={"rev": 1}, headers=admin).status_code == 422
    said = {"rev": 1, "note": "Bỏ tính năng"}
    assert client.post(f"{one}/approve", json=said, headers=admin).status_code == 200
