"""docs/specs/38 §9: what was deleted comes back within 30 days."""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.docstudio import kb
from app.models import BizDoc, BizSource
from tests.api.conftest import World
from tests.api.test_docstudio import give
from tests.api.test_docstudio_changes import API, FUNCTION, MODULE, RULE, SURE, bp, pytestmark

__all__ = ["bp", "pytestmark"]


def test_items_come_back_through_a_change_set(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    an, admin = as_user(world.an), as_user(world.admin)
    left = [i for i in kb.current_items(db_session, bp) if not i["key"].startswith(MODULE)]
    kb.save_version(db_session, bp, left, user_id=world.admin.id, note="v2")
    db_session.commit()
    seen = client.get(f"{API}/{bp}/trash", headers=an)
    assert seen.status_code == 200, seen.text
    [gone] = seen.json()["items"]
    assert (gone["key"], gone["version"], gone["inside"]) == (MODULE, 1, 2) and gone["by"]
    steps = f"{API}/{bp}/changeset/steps"
    ask = {"rev": 0, "op": "restore", "version": 1, "keys": [MODULE]}
    assert client.post(steps, json=ask, headers=as_user(world.binh)).status_code == 403
    assert client.post(steps, json={**ask, "version": 9}, headers=an).status_code == 422
    draft = client.post(steps, json=ask, headers=an)
    assert draft.status_code == 200 and draft.json()["summary"] == "+3 / ~0 / -0"
    first = {"id": draft.json()["id"], "rev": 1, "op": "priority", "priority": "high"}
    weighed = client.post(steps, json={**first, "keys": [RULE]}, headers=an)
    assert weighed.status_code == 200, weighed.text
    row = weighed.json()
    url = f"{API}/changesets/{row['id']}"
    sent = client.post(f"{url}/submit", json={"rev": row["rev"]}, headers=an).json()
    done = client.post(f"{url}/approve", json={"rev": sent["rev"]}, headers=admin)
    assert done.status_code == 200, done.text
    db_session.expire_all()
    items = kb.by_key(kb.current_items(db_session, bp))
    assert FUNCTION in items and items[RULE]["priority"] == "high"
    assert client.get(f"{API}/{bp}/trash", headers=an).json()["items"] == []


def test_documents_and_sources_come_back(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    an, admin = as_user(world.an), as_user(world.admin)
    now = datetime.now(UTC)
    doc = BizDoc(
        business_project_id=bp,
        kind="brd",
        title="BRD",
        status="approved",
        body="# BRD",
        requested_at=now,
    )
    recent = BizSource(
        business_project_id=bp, place="inbox", type="doc", name="Mới xoá", deleted_at=now
    )
    old = BizSource(
        business_project_id=bp,
        place="inbox",
        type="doc",
        name="Quá hạn",
        deleted_at=now - timedelta(days=31),
    )
    db_session.add_all([doc, recent, old])
    db_session.commit()
    assert client.delete(f"{API}/docs/{doc.id}", params=SURE, headers=admin).status_code == 204
    seen = client.get(f"{API}/{bp}/trash", headers=an).json()
    assert [d["id"] for d in seen["docs"]] == [doc.id] and seen["docs"][0]["by"]
    assert [s["id"] for s in seen["sources"]] == [recent.id]
    assert not seen["can_docs"]
    url = f"{API}/{bp}/trash/restore"
    assert client.post(url, json={"docs": [doc.id]}, headers=an).status_code == 403
    both = {"docs": [doc.id], "sources": [recent.id, old.id]}
    assert client.post(url, json=both, headers=admin).status_code == 409
    give(db_session, world.an, {"docstudio.doc_delete": "all"})
    db_session.commit()
    assert client.post(url, json={"docs": [doc.id]}, headers=an).status_code == 204
    assert client.post(url, json={"sources": [recent.id]}, headers=admin).status_code == 204
    db_session.expire_all()
    assert (doc.status, doc.approved_by, recent.deleted_at) == ("draft", None, None)
    after = client.get(f"{API}/{bp}/trash", headers=an).json()
    assert after["docs"] == [] and after["sources"] == []
