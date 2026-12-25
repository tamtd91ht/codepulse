"""docs/specs/38 §9: what was deleted comes back within 30 days."""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.docstudio import kb
from app.models import BizDoc, BizSource, BizSourceVersion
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
    db_session.rollback()  # as the end of a refused request does; here the session is shared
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
    give(db_session, world.an, {"docstudio.doc_delete": "all", "docstudio.draft": "all"})
    db_session.commit()
    assert client.post(url, json={"docs": [doc.id]}, headers=an).status_code == 204
    assert client.post(url, json={"sources": [recent.id]}, headers=admin).status_code == 204
    db_session.expire_all()
    assert (doc.status, doc.approved_by, recent.deleted_at) == ("draft", None, None)
    after = client.get(f"{API}/{bp}/trash", headers=an).json()
    assert after["docs"] == [] and after["sources"] == []


def test_a_revision_does_not_come_back_beside_another(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    admin, now = as_user(world.admin), datetime.now(UTC)

    def made(**given: Any) -> BizDoc:
        row = BizDoc(
            business_project_id=bp,
            title="Bộ",
            body="# BRD",
            requested_at=now,
            **{"kind": "brd", "status": "draft", **given},
        )
        db_session.add(row)
        db_session.flush()
        return row

    base = made(status="approved")
    first = made(revision_of=base.id)
    db_session.commit()
    assert client.delete(f"{API}/docs/{first.id}", params=SURE, headers=admin).status_code == 204
    second = made(revision_of=base.id)
    db_session.commit()
    url = f"{API}/{bp}/trash/restore"
    refused = client.post(url, json={"docs": [first.id]}, headers=admin)
    assert refused.status_code == 409 and f"#{second.id}" in refused.json()["detail"]
    second.status, base.replaced_by = "approved", second.id
    db_session.commit()
    assert client.post(url, json={"docs": [first.id]}, headers=admin).status_code == 204
    db_session.expire_all()
    assert (first.status, first.revision_of) == ("draft", None)  # it replaces nothing any more


def test_a_source_whose_items_went_is_put_in_again(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    source = BizSource(
        business_project_id=bp,
        place="common",
        type="doc",
        name="Không còn mục nào",
        deleted_at=datetime.now(UTC),
    )
    db_session.add(source)
    db_session.flush()
    version = BizSourceVersion(source_id=source.id, number=1, state="ready", kb_version=1)
    db_session.add(version)
    db_session.commit()
    url = f"{API}/{bp}/trash/restore"
    done = client.post(url, json={"sources": [source.id]}, headers=as_user(world.admin))
    assert done.status_code == 204, done.text
    db_session.expire_all()
    assert version.kb_version is None
