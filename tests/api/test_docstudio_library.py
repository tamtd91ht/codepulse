"""docs/specs/38 §11: a document there is already is approved into the library like the others."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.docstudio import kb
from app.docstudio.docx import to_docx
from app.models import BizDoc, BizSource, BizSourceVersion
from tests.api.conftest import World, grant
from tests.api.test_docstudio import give

pytestmark = pytest.mark.integration
API = "/api/v1/docstudio"


@pytest.fixture
def bp(world: World, db_session: Session) -> int:
    bp_id = world.project.business_project_id
    assert bp_id is not None
    grant(db_session, world.an, bp_id)
    give(
        db_session,
        world.an,
        {
            f"docstudio.{k}": "all"
            for k in ("use", "draft", "source_add", "source_edit", "node_add")
        },
    )
    db_session.commit()
    return bp_id


def word(text: str) -> bytes:
    return to_docx(f"# Đăng nhập\n\n{text}", "BRD")


def upload(client: TestClient, bp: int, by: dict[str, str], data: bytes, **more: Any) -> Any:
    got = client.post(
        f"{API}/{bp}/sources/upload",
        params={"type": "doc", "filename": "BRD đăng nhập.docx", **more},
        content=data,
        headers=by,
    )
    assert got.status_code == 201, got.text
    return got.json()


def test_an_uploaded_brd_is_approved_into_the_library(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    an, admin = as_user(world.an), as_user(world.admin)
    module = client.post(f"{API}/{bp}/nodes", json={"name": "Tài khoản"}, headers=an).json()
    function = client.post(
        f"{API}/{bp}/nodes", json={"name": "Đăng nhập", "parent_id": module["id"]}, headers=an
    ).json()
    file = word("Sai 5 lần thì khoá")
    source = upload(client, bp, an, file, place="node", node_id=function["id"])
    made = client.post(
        f"{API}/sources/{source['id']}/document",
        json={"kind": "brd", "keep_only": True, "submit": True},
        headers=an,
    )
    assert made.status_code == 201, made.text
    doc = made.json()
    assert (doc["status"], doc["imported"], doc["scope"]) == ("review", True, [function["key"]])
    assert doc["title"] == "BRD đăng nhập" and doc["blockers"] == [] and not doc["can_edit"]
    url = f"{API}/docs/{doc['id']}"
    done = client.post(f"{url}/approve", json={"content_hash": doc["content_hash"]}, headers=admin)
    assert done.status_code == 200, done.text
    listed = client.get(f"{API}/{bp}/docs?status=approved", headers=an).json()
    assert [(d["id"], d["imported"]) for d in listed] == [(doc["id"], True)]
    # The very file comes back, whatever format the link names.
    assert client.get(f"{url}/export?format=docx", headers=an).content == file
    # Kept only: a push has nothing to take.
    row = client.get(f"{API}/sources/{source['id']}", headers=an).json()
    assert row["status"] == "kept" and row["documents"][0]["status"] == "approved"
    push = {"place": "node", "node_id": function["id"]}
    assert client.post(f"{API}/{bp}/push", json=push, headers=an).status_code == 422
    db_session.rollback()
    # Not written here: neither changed, revised nor made again here.
    for path in ("clone", "regenerate"):
        assert client.post(f"{url}/{path}", headers=admin).status_code == 409
        db_session.rollback()
    # Without a place it is still in the library, and can be given one again.
    moved = client.patch(f"{url}/place", json={"scope": []}, headers=an)
    assert moved.status_code == 200 and moved.json()["scope"] == []
    wrong = client.patch(f"{url}/place", json={"scope": ["khong-co"]}, headers=an)
    assert wrong.status_code == 422
    db_session.rollback()
    # Renaming the place takes the document along.
    client.patch(f"{url}/place", json={"scope": [function["key"]]}, headers=an)
    give(db_session, world.an, {"docstudio.node_edit": "all", "docstudio.use": "all"})
    db_session.commit()
    renamed = client.patch(f"{API}/nodes/{module['id']}", json={"name": "Hội viên"}, headers=an)
    assert renamed.status_code == 200, renamed.text
    assert client.get(url, headers=an).json()["scope"] == ["hoi-vien/dang-nhap"]


def test_a_newer_file_takes_the_place_of_the_approved_one(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    an, admin = as_user(world.an), as_user(world.admin)
    source = upload(client, bp, an, word("Bản một"))
    path = f"{API}/sources/{source['id']}/document"

    def approved() -> int:
        doc = client.post(path, json={"kind": "brd", "submit": True}, headers=an)
        assert doc.status_code == 201, doc.text
        got = client.post(
            f"{API}/docs/{doc.json()['id']}/approve",
            json={"content_hash": doc.json()["content_hash"]},
            headers=admin,
        )
        assert got.status_code == 200, got.text
        return int(doc.json()["id"])

    first = approved()
    assert client.post(path, json={"kind": "brd"}, headers=an).status_code == 409  # the same file
    db_session.rollback()
    newer = client.post(
        f"{API}/sources/{source['id']}/versions/upload?filename=BRD.docx",
        content=word("Bản hai"),
        headers=an,
    )
    assert newer.status_code == 201, newer.text
    assert client.get(f"{API}/docs/{first}", headers=an).json()["upload"]["newer"] is True
    second = approved()
    db_session.expire_all()
    old = db_session.get(BizDoc, first)
    assert old is not None and old.replaced_by == second


def test_approved_sources_that_are_no_document_are_listed(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    source = BizSource(business_project_id=bp, place="common", type="doc", name="BRD cũ.docx")
    db_session.add(source)
    db_session.flush()
    db_session.add(
        BizSourceVersion(
            source_id=source.id,
            number=1,
            state="ready",
            kb_version=1,
            text="# BRD",
            chars=5,
            meta={"file": "BRD cũ.docx"},
        )
    )
    db_session.commit()
    an = as_user(world.an)
    url = f"{API}/{bp}/library/sources"
    assert [s["name"] for s in client.get(url, headers=an).json()] == ["BRD cũ.docx"]
    row = client.get(f"{API}/sources/{source.id}", headers=an).json()
    assert row["no_original"] is True  # only its text was kept then
    old = client.get(f"{API}/{bp}/library/text-only", headers=an).json()
    assert [s["id"] for s in old] == [source.id]
    made = client.post(f"{API}/sources/{source.id}/document", json={"kind": "brd"}, headers=an)
    assert made.status_code == 201, made.text
    assert client.get(url, headers=an).json() == []
    got = client.get(f"{API}/docs/{made.json()['id']}/export?format=docx", headers=an)
    assert got.content == b"# BRD"  # no file to give back


def in_knowledge(db: Session, bp: int, name: str) -> None:
    """One rule of the knowledge that says it was read from the source of that name."""
    items = [
        kb.make_item(kind="module", key="chung-toan-du-an", title="Chung toàn dự án"),
        kb.make_item(
            kind="rule",
            key="chung-toan-du-an/r-r1",
            title="Khoá",
            body="Sai 5 lần thì khoá",
            code="R1",
            source={"name": name},
        ),
    ]
    kb.save_version(db, bp, items, user_id=None, note="v1")


def test_a_file_uploaded_again_stays_among_the_approved_sources(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    """An old BRD is uploaded again for its pictures, as the screen asks: the new file waits to go
    into the knowledge, and the BRD is still on the tree to be made a document (phản ánh #13)."""
    source = BizSource(business_project_id=bp, place="common", type="doc", name="BRD cũ.docx")
    db_session.add(source)
    db_session.flush()
    db_session.add(
        BizSourceVersion(
            source_id=source.id,
            number=1,
            state="ready",
            kb_version=3,
            approved_version=3,
            text="# BRD",
            chars=5,
        )
    )
    in_knowledge(db_session, bp, "BRD cũ.docx")
    db_session.commit()
    an = as_user(world.an)
    again = client.post(
        f"{API}/sources/{source.id}/versions/upload",
        params={"filename": "BRD cũ.docx"},
        content=word("Sai 5 lần thì khoá"),
        headers=an,
    )
    assert again.status_code == 201, again.text
    assert again.json()["status"] == "new"  # the new file is not in the knowledge
    (listed,) = client.get(f"{API}/{bp}/library/sources", headers=an).json()
    assert listed["id"] == source.id and listed["kb_version"] == 3
    made = client.post(f"{API}/sources/{source.id}/document", json={"kind": "brd"}, headers=an)
    assert made.status_code == 201, made.text
    assert client.get(f"{API}/{bp}/library/sources", headers=an).json() == []


def test_an_approved_source_moved_stays_among_the_approved_sources(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    """A BRD with one content, approved into the knowledge and then moved, waits to go in again
    where it is now; it was approved all the same, and stays on the tree there (phản ánh #13)."""
    source = BizSource(business_project_id=bp, place="common", type="doc", name="BRD.docx")
    db_session.add(source)
    db_session.flush()
    db_session.add(
        BizSourceVersion(
            source_id=source.id,
            number=1,
            state="ready",
            kb_version=2,
            approved_version=2,
            text="# BRD",
            chars=5,
        )
    )
    in_knowledge(db_session, bp, "BRD.docx")
    db_session.commit()
    an = as_user(world.an)
    moved = client.post(
        f"{API}/sources/{source.id}/move",
        json={"place": "node", "module": "Tài khoản"},
        headers=an,
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["status"] == "new" and moved.json()["kb_version"] is None
    (listed,) = client.get(f"{API}/{bp}/library/sources", headers=an).json()
    assert listed["id"] == source.id and listed["key"] == "tai-khoan"
    assert listed["kb_version"] == 2
    # What it put in the knowledge is taken out: approved once, it is no approved source now.
    kb.save_version(db_session, bp, [], user_id=None, note="v2")
    db_session.commit()
    assert client.get(f"{API}/{bp}/library/sources", headers=an).json() == []


def test_an_upload_is_not_changed_here_and_covers_only_where_it_is_put(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    an, admin = as_user(world.an), as_user(world.admin)
    source = upload(client, bp, an, word("Khoá sau <cần bổ sung: mấy lần>"))
    path = f"{API}/sources/{source['id']}/document"
    doc = client.post(path, json={"kind": "brd"}, headers=an).json()
    url = f"{API}/docs/{doc['id']}"
    assert client.get(f"{url}/questions", headers=an).json()["questions"] == []
    answer = {"case_id": None, "text": "mấy lần", "answer": "5 lần"}
    assert client.post(f"{url}/questions/answer", json=answer, headers=an).status_code == 409
    db_session.rollback()
    row = db_session.get(BizDoc, doc["id"])
    assert row is not None and row.writers == [world.an.id]
    # The source finds its place: the document that hung nowhere follows.
    moved = client.post(
        f"{API}/sources/{source['id']}/move",
        json={"place": "node", "module": "Tài khoản"},
        headers=an,
    )
    assert moved.status_code == 200, moved.text
    assert client.get(url, headers=an).json()["scope"] == ["tai-khoan"]
    # A set of test cases uploaded has none to put into Testcase.
    cases = client.post(path, json={"kind": "testcases", "submit": True}, headers=an).json()
    ok = client.post(
        f"{API}/docs/{cases['id']}/approve",
        json={"content_hash": cases["content_hash"]},
        headers=admin,
    )
    assert ok.status_code == 200, ok.text
    assert (
        client.post(f"{API}/docs/{cases['id']}/testcases", json={}, headers=admin).status_code
        == 409
    )
    db_session.rollback()
