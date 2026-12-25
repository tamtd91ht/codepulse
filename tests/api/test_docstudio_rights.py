"""docs/specs/21 §18.3.7: each content of DocStudio is added, changed and deleted with a right of
its own; items of the knowledge and comments can be changed and deleted (35 §3.1)."""

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.docstudio import kb
from app.models import AuditLog, BizDoc, BizDocComment, BizNode, BizVersion
from tests.api.conftest import World, grant
from tests.api.test_docstudio import give, imported, items_answer

pytestmark = pytest.mark.integration
API = "/api/v1/docstudio"
SURE = {"confirm": "true"}  # docs/specs/38 §3
MODULE, FUNCTION = "tai-khoan", "tai-khoan/dang-nhap"
RULE = f"{FUNCTION}/r-r1"


@pytest.fixture
def bp(world: World, db_session: Session) -> int:
    bp_id = world.project.business_project_id
    assert bp_id is not None
    for person in (world.an, world.binh):
        grant(db_session, person, bp_id)
    items = [
        kb.make_item(kind="module", key=MODULE, title="Tài khoản"),
        kb.make_item(kind="function", key=FUNCTION, title="Đăng nhập"),
        kb.make_item(kind="rule", key=RULE, title="Khoá", body="Sai 5 lần", code="R1"),
        kb.make_item(kind="module", key="don-hang", title="Đơn hàng"),
    ]
    kb.save_version(db_session, bp_id, items, user_id=None, note="v1")
    db_session.commit()
    return bp_id


def test_an_item_is_changed_and_deleted_each_with_its_right(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    url = f"{API}/{bp}/kb/items"
    give(db_session, world.an, {"docstudio.kb_edit": "all"})
    give(db_session, world.binh, {"docstudio.kb_delete": "all"})
    db_session.commit()
    an, binh = as_user(world.an), as_user(world.binh)
    body = {"version": 1, "key": RULE, "title": "Khoá", "body": "Sai 3 lần"}
    assert client.patch(url, json=body, headers=binh).status_code == 403
    assert client.patch(url, json={**body, "key": "khong-co"}, headers=an).status_code == 404
    assert client.patch(url, json={**body, "body": "Sai 5 lần"}, headers=an).status_code == 422
    done = client.patch(url, json=body, headers=an)
    assert done.status_code == 200 and done.json()["number"] == 2, done.text
    # Looking at version 1 still: refused, nothing is overwritten.
    assert client.patch(url, json={**body, "body": "x"}, headers=an).status_code == 409
    named = {"version": 2, "key": MODULE, "title": "Tài khoản người dùng", "body": ""}
    assert client.patch(url, json=named, headers=an).status_code == 200
    node = db_session.scalar(select(BizNode.name).where(BizNode.key == MODULE))
    assert node == "Tài khoản người dùng"

    gone: dict[str, str | int] = {"key": MODULE, "version": 3}
    assert client.delete(url, params={**gone, **SURE}, headers=an).status_code == 403
    assert (
        client.delete(url, params={**gone, **SURE, "version": 1}, headers=binh).status_code == 409
    )
    done = client.delete(url, params={**gone, **SURE}, headers=binh)
    assert done.status_code == 200 and done.json()["number"] == 4, done.text
    assert "2 mục bên trong" in done.json()["note"]
    left = client.get(f"{API}/{bp}/kb", headers=an).json()["items"]
    assert [i["key"] for i in left] == ["don-hang"]
    old = db_session.scalar(select(BizVersion.item_count).where(BizVersion.number == 3))
    assert old == 4  # history kept
    logged = db_session.scalars(select(AuditLog.action).where(AuditLog.action.like("%.kb.%")))
    assert sorted(logged) == ["docstudio.kb.delete", "docstudio.kb.edit", "docstudio.kb.edit"]


def test_a_rule_is_added_by_hand_with_its_own_right(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    url = f"{API}/{bp}/kb/items"
    give(db_session, world.an, {"docstudio.kb_add": "all"})
    give(db_session, world.binh, {"docstudio.kb_edit": "all", "docstudio.kb_delete": "all"})
    db_session.commit()
    an, binh = as_user(world.an), as_user(world.binh)
    ids = {n["key"]: n["id"] for n in client.get(f"{API}/{bp}/tree", headers=an).json()["nodes"]}
    body = {"node_id": ids[FUNCTION], "code": "R2", "title": "Hết phiên", "body": "30 phút"}
    refused = client.post(url, json=body, headers=binh)
    assert refused.status_code == 403 and "docstudio.kb_add" in refused.text
    assert client.post(url, json={**body, "code": "x y"}, headers=an).status_code == 422
    assert client.post(url, json={**body, "title": "  "}, headers=an).status_code == 422
    assert client.post(url, json={**body, "node_id": 999_999}, headers=an).status_code == 409
    done = client.post(url, json=body, headers=an)
    assert done.status_code == 201 and done.json()["number"] == 2, done.text
    # What is there already is never replaced.
    taken = client.post(url, json={**body, "code": "R1", "body": "Sai 1 lần"}, headers=an)
    assert taken.status_code == 409 and "R1 · Khoá" in taken.text
    for node_id in (ids[MODULE], None):
        shared = {"node_id": node_id, "title": "Tiền tệ", "body": "VND"}
        assert client.post(url, json=shared, headers=an).status_code == 201
    items = {i["key"]: i for i in client.get(f"{API}/{bp}/kb", headers=an).json()["items"]}
    assert items[f"{FUNCTION}/r-r2"]["source"]["name"] == "Nhập tay"
    assert items[RULE]["body"] == "Sai 5 lần"
    assert f"{MODULE}/chung/r-tien-te" in items
    assert items[kb.COMMON_KEY]["title"] == "Chung toàn dự án"
    assert f"{kb.COMMON_KEY}/chung/r-tien-te" in items
    # The shared parts are no places of the tree.
    tree = client.get(f"{API}/{bp}/tree", headers=an).json()["nodes"]
    assert {n["key"] for n in tree} == set(ids)


def test_the_first_rule_starts_the_knowledge(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp_id = world.project.business_project_id
    made = client.post(
        f"{API}/{bp_id}/kb/items", json={"title": "Múi giờ"}, headers=as_user(world.admin)
    )
    assert made.status_code == 201 and made.json()["number"] == 1, made.text


def test_an_older_import_does_not_undo_a_correction(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    admin = as_user(world.admin)
    give(db_session, world.an, {"docstudio.use": "all"})
    db_session.commit()
    row = imported(client, db_session, as_user(world.an), bp, items_answer("Sai 9 lần"))
    picks = [{"id": i["id"], "decision": "approve"} for i in row["items"]]
    at = f"{API}/imports/{row['id']}"
    client.patch(f"{at}/items", json={"items": picks}, headers=as_user(world.an))
    assert client.post(f"{at}/submit", headers=as_user(world.an)).status_code == 200
    by_hand = {"version": 1, "key": RULE, "title": "Khoá", "body": "Sai 3 lần"}
    assert client.patch(f"{API}/{bp}/kb/items", json=by_hand, headers=admin).status_code == 200
    refused = client.post(f"{at}/approve", json={}, headers=admin)
    assert refused.status_code == 409 and "chọn lại" in refused.text
    now = client.get(at, headers=admin).json()
    rule = next(i for i in now["items"] if i["key"] == RULE)
    assert now["status"] == "review" and rule["decision"] is None
    assert rule["existing"]["body"] == "Sai 3 lần"
    again = [{"id": rule["id"], "decision": "approve"}]
    client.patch(f"{at}/items", json={"items": again}, headers=admin)
    assert client.post(f"{at}/approve", json={}, headers=admin).status_code == 200


def test_nodes_and_sources_each_need_their_right(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    give(db_session, world.an, {"docstudio.node_add": "all", "docstudio.source_add": "all"})
    db_session.commit()
    an = as_user(world.an)
    node = client.post(f"{API}/{bp}/nodes", json={"name": "Báo cáo"}, headers=an)
    assert node.status_code == 201, node.text
    at = f"{API}/nodes/{node.json()['id']}"
    refused = client.patch(at, json={"name": "Khác"}, headers=an)
    assert refused.status_code == 403 and "docstudio.node_edit" in refused.text
    assert client.delete(at, params=SURE, headers=an).status_code == 403
    source = client.post(
        f"{API}/{bp}/sources", json={"place": "common", "type": "doc", "text": "x"}, headers=an
    )
    assert source.status_code == 201, source.text
    one = f"{API}/sources/{source.json()['id']}"
    assert client.patch(one, json={"name": "y"}, headers=an).status_code == 403
    moved = client.post(f"{one}/move", json={"place": "inbox"}, headers=an)
    assert moved.status_code == 403
    assert client.delete(one, params=SURE, headers=an).status_code == 403
    pushed = client.post(f"{API}/{bp}/push", json={"place": "common", "ai": True}, headers=an)
    assert pushed.status_code == 403

    # The other way round: may change and delete, not add.
    keys = ("node_edit", "node_delete", "source_edit", "source_delete")
    give(db_session, world.binh, {f"docstudio.{k}": "all" for k in keys})
    db_session.commit()
    binh = as_user(world.binh)
    assert client.post(f"{API}/{bp}/nodes", json={"name": "A"}, headers=binh).status_code == 403
    named = client.post(f"{one}/move", json={"place": "node", "module": "Mới"}, headers=binh)
    assert named.status_code == 403 and "docstudio.node_add" in named.text
    there = {"place": "node", "module": "Đơn hàng"}  # in the tree already
    assert client.post(f"{one}/move", json=there, headers=binh).status_code == 200
    assert client.patch(one, json={"name": "y"}, headers=binh).status_code == 200
    assert client.delete(one, params=SURE, headers=binh).status_code == 204
    assert client.patch(at, json={"name": "Thống kê"}, headers=binh).status_code == 200
    assert client.delete(at, params=SURE, headers=binh).status_code == 204


def test_comments_and_documents(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    doc = BizDoc(
        business_project_id=bp,
        kind="brd",
        title="BRD",
        status="draft",
        body="## Mục đích",
        requested_at=datetime.now(UTC),
    )
    db_session.add(doc)
    give(db_session, world.an, {"docstudio.draft": "all"})
    give(db_session, world.binh, {"docstudio.draft": "all", "docstudio.comment_moderate": "all"})
    db_session.commit()
    an, binh = as_user(world.an), as_user(world.binh)
    url = f"{API}/docs/{doc.id}"
    made = client.post(f"{url}/comments", json={"body": "Thiếu"}, headers=an)
    assert made.status_code == 201, made.text
    [mine] = made.json()["comments"]
    assert mine["can_edit"] and mine["can_delete"] and mine["edited_at"] is None
    at = f"{url}/comments/{mine['id']}"
    assert client.patch(at, json={"body": "z"}, headers=binh).status_code == 403
    changed = client.patch(at, json={"body": "Thiếu phạm vi"}, headers=an).json()["comments"][0]
    assert changed["body"] == "Thiếu phạm vi" and changed["edited_at"]
    [seen] = client.get(url, headers=binh).json()["comments"]
    assert not seen["can_edit"] and seen["can_delete"]
    other = client.post(f"{url}/comments", json={"body": "Của Bình"}, headers=binh).json()
    theirs = other["comments"][1]["id"]
    assert client.delete(f"{url}/comments/{theirs}", params=SURE, headers=an).status_code == 403
    elsewhere = f"{API}/docs/{doc.id + 1}/comments/{theirs}"
    assert client.delete(elsewhere, params=SURE, headers=an).status_code == 404
    left = client.delete(at, params=SURE, headers=binh)
    assert left.status_code == 200 and [c["id"] for c in left.json()["comments"]] == [theirs]
    assert db_session.scalars(select(BizDocComment.id)).all() == [theirs]

    assert client.get(url, headers=an).json()["can_discard"] is False
    assert client.delete(url, params=SURE, headers=an).status_code == 403
    give(db_session, world.an, {"docstudio.doc_delete": "all", "docstudio.draft": "all"})
    db_session.commit()
    assert client.delete(url, params=SURE, headers=as_user(world.an)).status_code == 204


def test_the_effect_is_told_before_anything_goes(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    """docs/specs/38 §3: what goes with an item, and the documents resting on it."""
    admin, url = as_user(world.admin), f"{API}/{bp}/kb/impact"
    digest = {i["key"]: i["hash"] for i in kb.current_items(db_session, bp)}
    doc = BizDoc(
        business_project_id=bp,
        kind="testcases",
        title="Bộ đăng nhập",
        status="approved",
        refs={RULE: digest[RULE]},
        result={"cases": [{"id": 1, "title": "Khoá", "refs": [RULE]}]},
        requested_at=datetime.now(UTC),
    )
    db_session.add(doc)
    db_session.commit()
    hit = client.post(url, json={"keys": [MODULE]}, headers=admin).json()
    assert (hit["modules"], hit["functions"], hit["rules"]) == (1, 1, 1)
    assert [(d["id"], d["cases"]) for d in hit["docs"]] == [(doc.id, 1)] and hit["version"] == 1
    assert client.post(url, json={"keys": ["don-hang"]}, headers=admin).json()["docs"] == []

    # A deletion that does not say it was confirmed changes nothing.
    items = f"{API}/{bp}/kb/items"
    gone: dict[str, str | int] = {"key": RULE, "version": 1}
    assert client.delete(items, params=gone, headers=admin).status_code == 400
    assert client.get(f"{API}/{bp}/kb", headers=admin).json()["version"] == 1
    assert client.delete(items, params={**gone, **SURE}, headers=admin).status_code == 200
    back = client.post(url, json={"version": 1}, headers=admin).json()
    assert back["restored"] == 1 and back["docs"] == [] and back["rules"] == 0
    stale = {"version": 1, "seen": 1}
    roll = f"{API}/{bp}/kb/rollback"
    assert client.post(roll, params=SURE, json=stale, headers=admin).status_code == 409
    now = {"version": 1, "seen": back["version"]}
    assert client.post(roll, params=SURE, json=now, headers=admin).status_code == 201
