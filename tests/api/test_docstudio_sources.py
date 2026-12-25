"""DocStudio's source library end to end (docs/specs/35 §10): tree, sources with versions, one
push into the approver's hands, the version it becomes, watched pages, who may do what."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.docstudio import jobs, reading
from app.models import (
    BizImport,
    BizNode,
    BizSource,
    BizSourceVersion,
    ProjectGrant,
    UserNotification,
)
from app.review.providers.fake import FakeLLMProvider
from tests.api.conftest import FakeQueue, World, grant
from tests.api.test_docstudio import give
from tests.docstudio.test_word_pictures import p, pic, t, word

pytestmark = pytest.mark.integration
API = "/api/v1/docstudio"
SURE = {"confirm": "true"}  # docs/specs/38 §3
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def bp(world: World) -> int:
    assert world.project.business_project_id is not None
    return world.project.business_project_id


@pytest.fixture
def an(world: World, as_user: Any, db_session: Session, bp: int) -> dict[str, str]:
    grant(db_session, world.an, bp)
    parts = ("node_add", "node_edit", "node_delete", "source_add", "source_edit", "source_delete")
    keys = ("use", "import_delete", *parts)
    give(db_session, world.an, {f"docstudio.{k}": "all" for k in keys})
    db_session.commit()
    return dict(as_user(world.an))


@pytest.fixture
def admin(world: World, as_user: Any) -> dict[str, str]:
    return dict(as_user(world.admin))


def run(db: Session, import_id: int, *answers: Any) -> tuple[str, FakeLLMProvider]:
    row = db.get(BizImport, import_id)
    assert row is not None
    left = list(answers)
    model = FakeLLMProvider(responder=lambda p: left.pop(0) if len(left) > 1 else left[0])
    status = jobs.run_import(
        db,
        import_id,
        row.requested_at,
        web=lambda url: ("", ""),
        gitlab=lambda conn: None,  # type: ignore[arg-type,return-value]
        provider=lambda: model,
        over_budget=lambda: False,
        audit_cost=lambda cost, name: None,
    )
    db.expire_all()
    return status, model


def run_plain(db: Session, import_id: int) -> str:
    """A push without the model: whatever asks for one fails the test."""
    row = db.get(BizImport, import_id)
    assert row is not None

    def no_model() -> Any:
        raise AssertionError("a model was asked")

    def no_cost(cost: float, name: str) -> None:
        raise AssertionError("a model was paid")

    status = jobs.run_import(
        db,
        import_id,
        row.requested_at,
        web=lambda url: ("", ""),
        gitlab=lambda conn: None,  # type: ignore[arg-type,return-value]
        provider=no_model,
        over_budget=lambda: True,  # a budget used up is no reason: nothing is spent
        audit_cost=no_cost,
    )
    db.expire_all()
    return status


def send(client: TestClient, import_id: int, by: dict[str, str]) -> int:
    return int(client.post(f"{API}/imports/{import_id}/submit", headers=by).status_code)


def read(db: Session, version_id: int, text: str) -> str:
    out = reading.run_source(
        db,
        version_id,
        read=lambda bp_id, kind, meta: reading.Read(text=text, title="Quy định", meta=meta),
    )
    db.expire_all()
    return out


def rule(body: str, n: int = 1, label: str = "new") -> dict[str, Any]:
    return {
        "source_n": n,
        "kind": "rule",
        "module": "Account",
        "function": "Login",
        "code": "R1",
        "title": "Khoá tài khoản",
        "body": body,
        "label": label,
    }


def test_from_sources_to_the_knowledge(
    client: TestClient,
    db_session: Session,
    queue: FakeQueue,
    bp: int,
    an: dict[str, str],
    admin: dict[str, str],
) -> None:
    def tree() -> dict[str, Any]:
        got = client.get(f"{API}/{bp}/tree", headers=an)
        assert got.status_code == 200, got.text
        return dict(got.json())

    module = client.post(f"{API}/{bp}/nodes", json={"name": "Tài khoản"}, headers=an)
    assert module.status_code == 201, module.text
    again = client.post(f"{API}/{bp}/nodes", json={"name": "tài khoản"}, headers=an)
    assert again.status_code == 409
    function = client.post(
        f"{API}/{bp}/nodes",
        json={"name": "Đăng nhập", "parent_id": module.json()["id"]},
        headers=an,
    ).json()
    assert function["key"] == "tai-khoan/dang-nhap"

    place = {"place": "node", "node_id": function["id"]}
    text = client.post(
        f"{API}/{bp}/sources",
        json={**place, "type": "doc", "text": "Sai 5 lần thì khoá 15 phút"},
        headers=an,
    )
    assert text.status_code == 201, text.text
    source = text.json()
    assert source["status"] == "new" and source["number"] == 1
    shot = client.post(
        f"{API}/{bp}/sources/upload",
        params={**place, "type": "ui", "filename": "login.png", "env": "staging"},
        content=PNG,
        headers=an,
    )
    assert shot.status_code == 422  # a screen says which page it is
    shot = client.post(
        f"{API}/{bp}/sources/upload",
        params={
            **place,
            "type": "ui",
            "filename": "login.png",
            "env": "staging",
            "url": "https://x.vn/login",
        },
        content=PNG,
        headers=an,
    )
    assert shot.status_code == 201, shot.text
    picture = client.get(f"{API}/source-versions/{shot.json()['version_id']}/image", headers=an)
    assert picture.content == PNG
    now = tree()
    assert [n["counts"]["pending"] for n in now["nodes"]] == [2, 2] and now["common"]["total"] == 0

    made = client.post(
        f"{API}/{bp}/push",
        json={"place": "node", "node_id": module.json()["id"], "ai": True},
        headers=an,
    )
    assert made.status_code == 201, made.text
    assert made.json()["taken"] == 2 and made.json()["left"] == 0
    import_id = made.json()["import_id"]
    assert queue.jobs[-1][0] == "app.docstudio.jobs.import_job"
    assert tree()["nodes"][0]["counts"]["working"] == 2
    # Being worked on: neither replaced, moved nor deleted, nor pushed twice.
    assert (
        client.delete(f"{API}/sources/{source['id']}", params=SURE, headers=an).status_code == 409
    )
    moved = client.post(f"{API}/sources/{source['id']}/move", json={"place": "common"}, headers=an)
    assert moved.status_code == 409
    nothing = client.post(f"{API}/{bp}/push", json={**place, "ai": True}, headers=an)
    assert nothing.status_code == 422

    status, model = run(db_session, import_id, {"summary": "s", "items": [rule("Khoá 15 phút")]})
    assert status == "ready"  # §38.6: the importer looks first
    assert model.repo_calls and "https://x.vn/login" in model.repo_calls[0]["prompt"].user
    got = client.get(f"{API}/imports/{import_id}", headers=an).json()
    assert [i["key"] for i in got["items"]] == ["tai-khoan/dang-nhap/r-r1"]
    assert got["items"][0]["decision"] == "approve" and got["can_decide"] is False
    assert client.get(f"{API}/sources/{source['id']}", headers=an).json()["status"] == "review"
    early = client.post(f"{API}/imports/{import_id}/approve", json={}, headers=admin)
    assert early.status_code == 409  # nobody sent it yet
    assert send(client, import_id, an) == 200
    denied = client.post(f"{API}/imports/{import_id}/approve", json={}, headers=an)
    assert denied.status_code == 403
    done = client.post(f"{API}/imports/{import_id}/approve", json={}, headers=admin)
    assert done.status_code == 200, done.text
    row = client.get(f"{API}/sources/{source['id']}", headers=an).json()
    assert row["status"] == "in_kb" and row["kb_version"] == 1
    items = {i["key"]: i for i in client.get(f"{API}/{bp}/kb", headers=an).json()["items"]}
    assert items["tai-khoan"]["title"] == "Tài khoản"  # the tree's names
    assert items["tai-khoan/dang-nhap"]["title"] == "Đăng nhập"
    renamed = client.patch(f"{API}/nodes/{function['id']}", json={"name": "Khác"}, headers=an)
    assert renamed.status_code == 409  # the knowledge holds it now

    # A new version waits again; the old one can still be read. It contradicts the knowledge.
    fresh = client.post(
        f"{API}/sources/{source['id']}/versions", json={"text": "Không bao giờ khoá"}, headers=an
    )
    assert fresh.status_code == 201 and fresh.json()["status"] == "new"
    detail = client.get(f"{API}/sources/{source['id']}", headers=an).json()
    assert [v["number"] for v in detail["versions"]] == [2, 1]
    old = client.get(f"{API}/source-versions/{detail['versions'][1]['id']}", headers=an).json()
    assert old["text"].startswith("Sai 5 lần") and old["kb_version"] == 1
    second = client.post(f"{API}/{bp}/push", json={**place, "ai": True}, headers=an).json()
    answer = {"summary": "s", "items": [rule("Không khoá", label="conflict")]}
    assert run(db_session, second["import_id"], answer)[0] == "ready"
    assert send(client, second["import_id"], an) == 200
    blocked = client.post(f"{API}/imports/{second['import_id']}/approve", json={}, headers=admin)
    assert blocked.status_code == 422  # a conflict is settled one by one
    dropped = client.post(f"{API}/imports/{second['import_id']}/discard", params=SURE, headers=an)
    assert dropped.status_code == 200, dropped.text
    assert client.get(f"{API}/sources/{source['id']}", headers=an).json()["status"] == "new"

    # Deleted: hidden, what the knowledge took from it stays.
    gone = client.delete(f"{API}/sources/{shot.json()['id']}", params=SURE, headers=an)
    assert gone.status_code == 204
    listed = client.get(f"{API}/{bp}/sources", params=place, headers=an).json()
    assert [s["id"] for s in listed] == [source["id"]]
    assert client.get(f"{API}/{bp}/kb", headers=an).json()["version"] == 1

    # §12.9: with `items`, what the source put in the knowledge goes with it, as a new version.
    with_items = f"{API}/sources/{source['id']}?items=true&confirm=true"
    assert client.delete(with_items, headers=an).status_code == 403  # no docstudio.kb_delete
    assert client.delete(with_items, headers=admin).status_code == 204
    assert client.get(f"{API}/{bp}/sources", params=place, headers=an).json() == []


def test_a_failed_push_runs_again_only_on_the_same_sources(
    client: TestClient, db_session: Session, bp: int, an: dict[str, str]
) -> None:
    body = {"place": "common", "type": "doc", "text": "Múi giờ +7"}
    source = client.post(f"{API}/{bp}/sources", json=body, headers=an).json()
    made = client.post(f"{API}/{bp}/push", json={"place": "common", "ai": True}, headers=an).json()
    assert run(db_session, made["import_id"], "hỏng")[0] == "failed"
    row = client.get(f"{API}/sources/{source['id']}", headers=an).json()
    assert row["status"] == "new" and "bị lỗi" in row["error"]
    retry = f"{API}/imports/{made['import_id']}/retry"
    assert client.post(retry, headers=an).status_code == 200
    answer = {"summary": "s", "items": [{**rule("Giờ Việt Nam"), "function": ""}]}
    assert run(db_session, made["import_id"], "hỏng")[0] == "failed"
    client.post(f"{API}/sources/{source['id']}/versions", json={"text": "Múi giờ +8"}, headers=an)
    assert client.post(retry, headers=an).status_code == 409
    again = client.post(f"{API}/{bp}/push", json={"place": "common", "ai": True}, headers=an).json()
    assert run(db_session, again["import_id"], answer)[0] == "ready"
    got = client.get(f"{API}/imports/{again['import_id']}", headers=an).json()
    assert [i["key"] for i in got["items"]] == ["chung-toan-du-an/chung/r-r1"]


def test_a_source_not_read_does_not_count_as_in_the_knowledge(
    client: TestClient,
    world: World,
    db_session: Session,
    bp: int,
    an: dict[str, str],
    admin: dict[str, str],
) -> None:
    url = f"{API}/{bp}/sources"
    text = client.post(url, json={"place": "common", "type": "doc", "text": "A"}, headers=an).json()
    code = client.post(
        url,
        json={"place": "common", "type": "code", "project_id": world.project.id, "path": "src"},
        headers=an,
    ).json()
    version = db_session.get(BizSourceVersion, code["version_id"])
    assert version is not None
    version.state, version.meta = "ready", {**version.meta, "commit": "a" * 40, "files": ["x.py"]}
    db_session.commit()
    made = client.post(f"{API}/{bp}/push", json={"place": "common", "ai": True}, headers=an).json()
    assert made["taken"] == 2
    world.project.allow_external_llm = False  # forbidden since: its code is not sent
    db_session.commit()
    answer = {"summary": "s", "items": [{**rule("Giờ Việt Nam"), "function": ""}]}
    assert run(db_session, made["import_id"], answer)[0] == "ready"
    assert send(client, made["import_id"], an) == 200
    done = client.post(f"{API}/imports/{made['import_id']}/approve", json={}, headers=admin)
    assert done.status_code == 200, done.text
    states = {s["id"]: s["status"] for s in client.get(f"{url}?place=common", headers=an).json()}
    assert states == {text["id"]: "in_kb", code["id"]: "new"}


def test_an_unplaced_source_is_suggested_a_place(
    client: TestClient, db_session: Session, queue: FakeQueue, bp: int, an: dict[str, str]
) -> None:
    body = {"type": "doc", "text": "Đơn hàng huỷ trong 24 giờ", "suggest": True}
    source = client.post(f"{API}/{bp}/sources", json=body, headers=an).json()
    assert source["place"] == "inbox" and source["suggestion"] == {"status": "queued"}
    assert queue.jobs[-1][0] == "app.docstudio.reading.source_job"
    answer = {"target": "new", "module": "Đơn hàng", "function": "Huỷ đơn", "reason": "Nói về huỷ"}
    model = FakeLLMProvider(responder=lambda p: answer)

    def suggest(row: BizSource, version: BizSourceVersion, text: str) -> None:
        reading.suggest_place(
            db_session,
            row,
            version,
            text,
            provider=lambda: model,
            allowed=lambda bp_id: True,
            over_budget=lambda: False,
            audit_cost=lambda cost, name: None,
        )

    def unread(bp_id: int, kind: str, meta: dict[str, Any]) -> reading.Read:
        raise AssertionError("already read")

    assert reading.run_source(db_session, source["version_id"], read=unread, suggest=suggest)
    db_session.expire_all()
    row = client.get(f"{API}/sources/{source['id']}", headers=an).json()
    assert row["suggestion"]["status"] == "ready" and row["suggestion"]["function"] == "Huỷ đơn"
    assert "Đơn hàng huỷ" in model.prompts[0].user
    moved = client.post(
        f"{API}/sources/{source['id']}/move",
        json={"module": "Đơn hàng", "function": "Huỷ đơn"},
        headers=an,
    )
    assert moved.status_code == 200, moved.text
    node = db_session.get(BizNode, moved.json()["node_id"])
    assert node is not None and node.key == "don-hang/huy-don" and node.parent_id is not None
    # A node with a source inside stays; an empty one goes.
    assert (
        client.delete(f"{API}/nodes/{node.parent_id}", params=SURE, headers=an).status_code == 409
    )
    client.delete(f"{API}/sources/{source['id']}", params=SURE, headers=an)
    assert (
        client.delete(f"{API}/nodes/{node.parent_id}", params=SURE, headers=an).status_code == 204
    )
    db_session.expire_all()
    kept = db_session.get(BizSource, source["id"])
    assert kept is not None and kept.deleted_at is not None


def test_several_nodes_go_together_or_not_at_all(
    client: TestClient,
    world: World,
    as_user: Any,
    db_session: Session,
    bp: int,
    an: dict[str, str],
) -> None:
    def node(name: str, parent: int | None = None) -> int:
        got = client.post(f"{API}/{bp}/nodes", json={"name": name, "parent_id": parent}, headers=an)
        assert got.status_code == 201, got.text
        return int(got.json()["id"])

    orders, stock, other = node("Đơn hàng"), node("Kho hàng"), node("Khác")
    cancel = node("Huỷ đơn", orders)
    body = {"place": "node", "node_id": cancel, "type": "doc", "name": "Huỷ", "text": "Huỷ 24h"}
    source = client.post(f"{API}/{bp}/sources", json=body, headers=an).json()["id"]
    # Somebody who may delete nodes, not sources.
    grant(db_session, world.binh, bp)
    give(db_session, world.binh, {"docstudio.use": "all", "docstudio.node_delete": "all"})
    db_session.commit()
    binh = as_user(world.binh)
    url = f"{API}/{bp}/nodes/delete?confirm=true"
    ids = [orders, stock, cancel]

    refused = client.post(url, json={"ids": ids}, headers=an)
    assert refused.status_code == 409 and "1 nguồn" in refused.text
    refused = client.post(url, json={"ids": ids, "sources": 1}, headers=binh)
    assert refused.status_code == 403 and "docstudio.source_delete" in refused.text
    assert client.post(url, json={"ids": [stock, 999_999]}, headers=an).status_code == 409
    # Only what was shown: a function or a source that came meanwhile stops it.
    assert client.post(url, json={"ids": [orders], "sources": 1}, headers=an).status_code == 409
    assert client.post(url, json={"ids": ids, "sources": 2}, headers=an).status_code == 409
    assert client.post(url, json={"ids": []}, headers=an).status_code == 422
    left = {n["id"] for n in client.get(f"{API}/{bp}/tree", headers=an).json()["nodes"]}
    assert left == {orders, stock, other, cancel}

    import_id = client.post(f"{API}/{bp}/push", json={**body, "ai": True}, headers=an).json()[
        "import_id"
    ]
    working = client.post(url, json={"ids": ids, "sources": 1}, headers=an)
    assert working.status_code == 409 and "đang được xử lý" in working.text
    dropped = client.post(f"{API}/imports/{import_id}/discard", params=SURE, headers=an)
    assert dropped.status_code == 200, dropped.text
    done = client.post(url, json={"ids": ids, "sources": 1}, headers=an)
    assert done.status_code == 200, done.text
    assert done.json() == {"nodes": 3, "sources": 1}
    left = {n["id"] for n in client.get(f"{API}/{bp}/tree", headers=an).json()["nodes"]}
    assert left == {other}
    db_session.expire_all()
    kept = db_session.get(BizSource, source)
    assert kept is not None and kept.deleted_at is not None and kept.place == "inbox"
    assert client.post(url, json={"ids": [other]}, headers=binh).status_code == 200


def test_several_sources_go_together_or_not_at_all(
    client: TestClient,
    world: World,
    as_user: Any,
    db_session: Session,
    bp: int,
    an: dict[str, str],
) -> None:
    def source(name: str, place: str) -> int:
        body = {"place": place, "type": "doc", "name": name, "text": name}
        got = client.post(f"{API}/{bp}/sources", json=body, headers=an)
        assert got.status_code == 201, got.text
        return int(got.json()["id"])

    one, two, held = source("A", "inbox"), source("B", "inbox"), source("C", "common")
    pushed = client.post(f"{API}/{bp}/push", json={"place": "common", "ai": True}, headers=an)
    assert pushed.status_code == 201, pushed.text
    grant(db_session, world.binh, bp)
    give(db_session, world.binh, {"docstudio.use": "all"})
    db_session.commit()
    url = f"{API}/{bp}/sources/delete?confirm=true"
    refused = client.post(url, json={"ids": [one]}, headers=as_user(world.binh))
    assert refused.status_code == 403 and "docstudio.source_delete" in refused.text
    refused = client.post(url, json={"ids": [one, held]}, headers=an)
    assert refused.status_code == 409 and "đang được xử lý" in refused.text
    assert client.post(url, json={"ids": [one, 999_999]}, headers=an).status_code == 409
    inbox = f"{API}/{bp}/sources?place=inbox"
    assert {s["id"] for s in client.get(inbox, headers=an).json()} == {one, two}
    assert client.post(url, json={"ids": [one, two, two]}, headers=an).status_code == 204
    assert client.get(inbox, headers=an).json() == []
    db_session.expire_all()
    kept = db_session.get(BizSource, one)
    assert kept is not None and kept.deleted_at is not None


def test_watched_page_tells_once(
    client: TestClient, world: World, db_session: Session, bp: int, an: dict[str, str]
) -> None:
    body = {"place": "common", "type": "web", "url": "https://luat.vn/nd-1", "watch": True}
    made = client.post(f"{API}/{bp}/sources", json=body, headers=an)
    assert made.status_code == 201, made.text
    source = made.json()
    assert source["status"] == "working"
    assert read(db_session, source["version_id"], "Điều 1") == "ready"
    row = client.get(f"{API}/sources/{source['id']}", headers=an).json()
    assert row["name"] == "Quy định" and row["status"] == "new"
    now = datetime.now(UTC)
    assert reading.due_pages(db_session, now) == []
    later = now + timedelta(days=1)
    assert reading.due_pages(db_session, later) == [source["id"]]
    same = reading.check_page(db_session, source["id"], lambda u: ("", "Điều  1\n"), later)
    assert same == "same"
    changed = reading.check_page(db_session, source["id"], lambda u: ("", "Điều 2"), later)
    assert changed == "changed" and reading.due_pages(db_session, later + timedelta(days=2)) == []
    told = db_session.scalars(
        select(UserNotification).where(UserNotification.kind == "docstudio.page_changed")
    ).all()
    assert [n.user_id for n in told] == [world.an.id]
    fresh = client.post(f"{API}/sources/{source['id']}/reread", headers=an)
    assert fresh.status_code == 201 and fresh.json()["changed_at"] is None
    assert fresh.json()["number"] == 2 and fresh.json()["status"] == "working"


def test_refusals(
    client: TestClient,
    world: World,
    as_user: Any,
    db_session: Session,
    bp: int,
    an: dict[str, str],
    admin: dict[str, str],
) -> None:
    source = client.post(f"{API}/{bp}/sources", json={"type": "doc", "text": "x"}, headers=an)
    # The world gives everyone a view grant: take the outsider's away first.
    db_session.execute(
        delete(ProjectGrant).where(
            ProjectGrant.business_project_id == bp, ProjectGrant.user_id == world.outsider.id
        )
    )
    db_session.commit()
    outsider = dict(as_user(world.outsider))
    source_id = source.json()["id"]
    assert client.get(f"{API}/{bp}/tree", headers=outsider).status_code == 404
    assert client.get(f"{API}/sources/{source_id}", headers=outsider).status_code == 404
    version_id = source.json()["version_id"]
    assert client.get(f"{API}/source-versions/{version_id}", headers=outsider).status_code == 404
    bad: list[dict[str, Any]] = [
        {"type": "mockup", "url": "https://zeplin.io/x"},
        {"type": "web", "url": "ftp://x"},
        {"type": "web", "url": "https://www.figma.com/file/AbCdEfGhIj123/x"},
        {"type": "web", "url": "https://raw.githubusercontent.com/o/r/main/a.py"},
        {"type": "code", "project_id": world.project.id, "ref": "../../12"},
        {"type": "image"},
        {"type": "doc", "text": "  "},
        {"type": "doc", "text": "x", "place": "node"},
    ]
    for body in bad:
        got = client.post(f"{API}/{bp}/sources", json=body, headers=an)
        assert got.status_code == 422, (body, got.text)
    # AGENTS.md: a repo keeping its code from outside LLMs is no source.
    code = {"type": "code", "project_id": world.project.id, "path": "src", "place": "common"}
    kept = client.post(f"{API}/{bp}/sources", json=code, headers=an)
    assert kept.status_code == 201, kept.text
    world.project.allow_external_llm = False
    db_session.commit()
    assert client.post(f"{API}/{bp}/sources", json=code, headers=an).status_code == 422
    stored = db_session.get(BizSourceVersion, kept.json()["version_id"])
    assert stored is not None and stored.text is None


def test_without_ai_a_source_goes_in_whole_and_no_model_is_asked(
    client: TestClient,
    db_session: Session,
    queue: FakeQueue,
    bp: int,
    an: dict[str, str],
    admin: dict[str, str],
) -> None:
    """docs/specs/35 §12: the model reads only when the person chose it."""
    module = client.post(f"{API}/{bp}/nodes", json={"name": "Tài khoản"}, headers=an).json()
    place = {"place": "node", "node_id": module["id"]}
    body = {**place, "type": "doc", "name": "Quy định khoá", "text": "Sai 5 lần thì khoá"}
    text = client.post(f"{API}/{bp}/sources", json=body, headers=an)
    assert text.status_code == 201, text.text
    shot = client.post(
        f"{API}/{bp}/sources/upload",
        params={**place, "type": "image", "filename": "a.png"},
        content=PNG,
        headers=an,
    )
    assert shot.status_code == 201, shot.text
    db_session.commit()

    made = client.post(f"{API}/{bp}/push", json=place, headers=an)
    assert made.status_code == 201, made.text
    assert made.json()["taken"] == 2 and made.json()["held"] == 0  # the picture as it is too
    import_id = made.json()["import_id"]
    assert run_plain(db_session, import_id) == "ready"
    got = client.get(f"{API}/imports/{import_id}", headers=an).json()
    assert got["ai"] is False
    assert got["model"] is None and not got["cost_usd"]
    by = {i["title"]: i for i in got["items"]}
    assert set(by) == {"Quy định khoá", "a.png"}
    assert by["Quy định khoá"]["key"] == "tai-khoan/chung/r-quy-dinh-khoa"
    assert by["Quy định khoá"]["body"] == "Sai 5 lần thì khoá"
    assert by["a.png"]["original"]["kind"] == "image" and by["a.png"]["label"] == "new"
    # §38.6: a whole file is no rule until somebody names it or cuts it.
    one = by["Quy định khoá"]
    assert one["held"] == "whole" and by["a.png"]["held"] is None
    assert send(client, import_id, an) == 422
    item = f"{API}/imports/{import_id}/items/{one['id']}"
    renamed = client.patch(item, json={"title": "Khoá sau 5 lần sai"}, headers=an)
    assert renamed.status_code == 200, renamed.text
    assert send(client, import_id, an) == 200
    assert client.patch(item, json={"title": "Khác"}, headers=an).status_code == 403
    done = client.post(f"{API}/imports/{import_id}/approve", json={}, headers=admin)
    assert done.status_code == 200, done.text
    row = client.get(f"{API}/sources/{text.json()['id']}", headers=an).json()
    assert row["status"] == "in_kb"
    only = client.post(f"{API}/{bp}/push", json=place, headers=an)
    assert only.status_code == 422  # everything here is in the knowledge


def test_a_word_file_goes_in_as_it_was_given(
    client: TestClient,
    db_session: Session,
    world: World,
    as_user: Any,
    bp: int,
    an: dict[str, str],
    admin: dict[str, str],
) -> None:
    """docs/specs/35 §12.12: the whole text, its pictures and the file itself, with no model."""
    module = client.post(f"{API}/{bp}/nodes", json={"name": "Tài khoản"}, headers=an).json()
    place = {"place": "node", "node_id": module["id"]}
    rules = "".join(t(f"Quy tắc {n}: nội dung đủ dài để vượt giới hạn một mục") for n in range(300))
    data = word(t("Mở đầu") + p(pic("r1")) + rules + t("DÒNG CUỐI"), {"a.png": PNG})
    made = client.post(
        f"{API}/{bp}/sources/upload",
        params={**place, "type": "doc", "filename": "Đặc tả.docx"},
        content=data,
        headers=an,
    )
    assert made.status_code == 201, made.text
    source = made.json()
    pushed = client.post(f"{API}/{bp}/push", json=place, headers=an).json()
    assert run_plain(db_session, pushed["import_id"]) == "ready"
    assert send(client, pushed["import_id"], an) == 422  # nothing in it to cut it by
    whole = client.get(f"{API}/imports/{pushed['import_id']}", headers=an).json()["items"][0]
    assert whole["held"] == "whole"
    lines = list(range(21, whole["at"]["lines"][1], 20))
    at = f"{API}/imports/{pushed['import_id']}/items/{whole['id']}/cut"
    cut = client.post(at, json={"lines": lines}, headers=an)
    assert cut.status_code == 200, cut.text
    assert not [i for i in cut.json()["items"] if i["held"]]
    assert send(client, pushed["import_id"], an) == 200
    done = client.post(f"{API}/imports/{pushed['import_id']}/approve", json={}, headers=admin)
    assert done.status_code == 200, done.text
    held = client.get(f"{API}/{bp}/kb", headers=an).json()
    made_rules = [i for i in held["items"] if i["kind"] == "rule"]
    assert len(made_rules) == len(lines) + 1
    item = next(i for i in made_rules if not i["original"]["whole"])  # the one with the picture
    assert item["original"]["version"] == source["version_id"]
    at = f"{API}/source-versions/{item['original']['version']}"
    text = client.get(at, headers=an).json()["text"]
    assert "![Ảnh 1](asset:1)" in text and text.endswith("DÒNG CUỐI")
    shown = client.get(f"{at}/assets/1", headers=an)
    assert shown.content == PNG and shown.headers["content-type"] == "image/png"
    file = client.get(f"{at}/original", headers=an)
    assert file.content == data and "attachment" in file.headers["content-disposition"]
    assert client.get(f"{at}/assets/2", headers=an).status_code == 404
    edit = {"version": held["version"], "key": item["key"], "title": item["title"], "body": "khác"}
    give(db_session, world.an, {"docstudio.kb_edit": "all"})
    db_session.commit()
    assert client.patch(f"{API}/{bp}/kb/items", json=edit, headers=an).status_code == 422
    # The source deleted, what the knowledge holds of it is still read there, by who may.
    assert (
        client.delete(f"{API}/sources/{source['id']}", params=SURE, headers=an).status_code == 204
    )
    assert client.get(at, headers=an).status_code == 200
    assert client.get(f"{at}/assets/1", headers=an).status_code == 200


def test_a_deleted_source_never_put_in_is_not_read(
    client: TestClient, bp: int, an: dict[str, str]
) -> None:
    made = client.post(
        f"{API}/{bp}/sources/upload",
        params={"type": "doc", "filename": "a.md"},
        content=b"# Nham file",
        headers=an,
    ).json()
    at = f"{API}/source-versions/{made['version_id']}"
    assert client.get(f"{at}/original", headers=an).content == b"# Nham file"
    assert client.delete(f"{API}/sources/{made['id']}", params=SURE, headers=an).status_code == 204
    assert client.get(at, headers=an).status_code == 404
    assert client.get(f"{at}/original", headers=an).status_code == 404


def test_a_place_is_suggested_only_when_asked(
    client: TestClient, queue: FakeQueue, bp: int, an: dict[str, str]
) -> None:
    before = len(queue.jobs)
    made = client.post(f"{API}/{bp}/sources", json={"type": "doc", "text": "Huỷ đơn"}, headers=an)
    assert made.status_code == 201, made.text
    source = made.json()
    assert source["place"] == "inbox" and source["suggestion"] is None
    assert len(queue.jobs) == before  # its text is here: nothing to read, nothing to ask
    asked = client.post(f"{API}/sources/{source['id']}/suggest", headers=an)
    assert asked.status_code == 202, asked.text
    assert asked.json()["suggestion"] == {"status": "queued"}
    assert queue.jobs[-1][0] == "app.docstudio.reading.source_job"
    twice = client.post(f"{API}/sources/{source['id']}/suggest", headers=an)
    assert twice.status_code == 409


def test_a_document_is_cut_by_its_headings(
    client: TestClient, db_session: Session, bp: int, an: dict[str, str]
) -> None:
    """docs/specs/35 §12.6: each part a source at its function, the whole kept and not pushed."""
    module = client.post(f"{API}/{bp}/nodes", json={"name": "Tài khoản"}, headers=an).json()
    login = client.post(
        f"{API}/{bp}/nodes", json={"name": "Đăng nhập", "parent_id": module["id"]}, headers=an
    ).json()
    text = "# Đặc tả\n\n## Đăng nhập\nSai 5 lần thì khoá\n\n## Quên mật khẩu\nGửi mã qua email\n"
    whole = client.post(
        f"{API}/{bp}/sources",
        json={"place": "node", "node_id": module["id"], "type": "doc", "name": "SRS", "text": text},
        headers=an,
    )
    assert whole.status_code == 201, whole.text
    at = f"{API}/sources/{whole.json()['id']}"
    found = client.get(f"{at}/parts", headers=an)
    assert found.status_code == 200, found.text
    assert found.json()["module_id"] == module["id"]
    assert [(p["heading"], p["node_id"]) for p in found.json()["parts"]] == [
        ("Đăng nhập", login["id"]),
        ("Quên mật khẩu", None),
    ]
    db_session.commit()
    bad = client.post(f"{at}/split", json={"parts": [{"n": 3, "place": "common"}]}, headers=an)
    assert bad.status_code == 422
    made = client.post(
        f"{at}/split",
        json={
            "module_id": module["id"],
            "parts": [
                {"n": 1, "place": "node", "node_id": login["id"]},
                {"n": 2, "place": "new", "name": "Quên mật khẩu"},
            ],
        },
        headers=an,
    )
    assert made.status_code == 200, made.text
    names = [s["name"] for s in made.json()]
    assert names == ["SRS · Phần 1/2: Đăng nhập", "SRS · Phần 2/2: Quên mật khẩu"]
    assert {s["status"] for s in made.json()} == {"new"}
    assert client.get(at, headers=an).json()["status"] == "split"
    tree = client.get(f"{API}/{bp}/tree", headers=an).json()
    assert "tai-khoan/quen-mat-khau" in {n["key"] for n in tree["nodes"]}
    counts = next(n["counts"] for n in tree["nodes"] if n["id"] == module["id"])
    assert counts["total"] == 3 and counts["ready"] == 2  # the whole is kept, not pushed
    assert (
        client.post(
            f"{at}/split", json={"parts": [{"n": 1, "place": "common"}]}, headers=an
        ).status_code
        == 409
    )
    again = client.get(f"{at}/parts", headers=an)
    assert again.status_code == 409


def test_the_pictures_of_a_part_stay_with_the_whole(
    client: TestClient, bp: int, an: dict[str, str]
) -> None:
    """docs/specs/35 §12.6, §12.12: also for a part cut again."""
    module = client.post(f"{API}/{bp}/nodes", json={"name": "Tài khoản"}, headers=an).json()
    text = "".join(t(x) for x in ("# Một", "a", "# Hai", "## Ba", "b"))
    data = word(text + p(pic("r1")) + t("## Bốn") + p(pic("r2")), {"a.png": PNG, "b.png": PNG})
    made = client.post(
        f"{API}/{bp}/sources/upload",
        params={
            "place": "node",
            "node_id": module["id"],
            "type": "doc",
            "filename": "a.docx",
        },
        content=data,
        headers=an,
    )
    assert made.status_code == 201, made.text

    def cut(source_id: int, n: int) -> dict[str, Any]:
        out = client.post(
            f"{API}/sources/{source_id}/split",
            json={"module_id": module["id"], "parts": [{"n": n, "place": "common"}]},
            headers=an,
        )
        assert out.status_code == 200, out.text
        return dict(out.json()[0])

    second = cut(made.json()["id"], 2)
    last = cut(second["id"], 2)
    at = f"{API}/source-versions/{last['version_id']}"
    assert "![Ảnh 2](asset:2)" in client.get(at, headers=an).json()["text"]
    assert client.get(f"{at}/assets/2", headers=an).content == PNG
    assert client.get(f"{at}/original", headers=an).status_code == 404  # the whole has it


BRD = """# BRD Bảng giá

## Tạo bảng giá

| Mã | Quy tắc |
|---|---|
| R1 | Tên là duy nhất |
| R2 | Giá lớn hơn 0 |
"""


def test_a_document_is_previewed_corrected_and_its_new_version_compared(
    client: TestClient,
    db_session: Session,
    bp: int,
    an: dict[str, str],
    admin: dict[str, str],
) -> None:
    """docs/specs/38 §6: cut by its structure, corrected before it is sent, one version of the
    knowledge; then what the next version of the file drops."""
    module = client.post(f"{API}/{bp}/nodes", json={"name": "Bảng giá"}, headers=an).json()
    place = {"place": "node", "node_id": module["id"]}
    body = {**place, "type": "doc", "name": "BRD Bảng giá", "text": BRD}
    source = client.post(f"{API}/{bp}/sources", json=body, headers=an).json()

    def pushed() -> dict[str, Any]:
        made = client.post(f"{API}/{bp}/push", json=place, headers=an).json()
        assert run_plain(db_session, made["import_id"]) == "ready"
        return dict(client.get(f"{API}/imports/{made['import_id']}", headers=an).json())

    first = pushed()
    by = {i["code"]: i for i in first["items"] if i["kind"] == "rule"}
    assert set(by) == {"R1", "R2"} and not any(i["held"] for i in by.values())
    at = f"{API}/imports/{first['id']}"
    moved = client.post(
        f"{at}/items/move",
        json={"ids": [by["R2"]["id"]], "module": "bang-gia", "function": "Sửa bảng giá"},
        headers=an,
    )
    assert moved.status_code == 200, moved.text
    fixed = {"title": "Tên không trùng", "code": "R9"}
    done = client.patch(f"{at}/items/{by['R1']['id']}", json=fixed, headers=an)
    assert done.status_code == 200, done.text
    taken = client.patch(f"{at}/items/999", json={"title": "x"}, headers=an)
    assert taken.status_code == 422
    assert send(client, first["id"], an) == 200
    assert client.post(f"{at}/approve", json={}, headers=admin).status_code == 200
    held = client.get(f"{API}/{bp}/kb", headers=an).json()
    keys = {i["key"]: i for i in held["items"]}
    assert held["version"] == 1
    assert keys["bang-gia/sua-bang-gia/r-r2"]["source"]["line"] == 8
    assert keys["bang-gia/sua-bang-gia"]["title"] == "Sửa bảng giá"

    fresh = {"text": BRD.replace("| R2 | Giá lớn hơn 0 |\n", "")}
    client.post(f"{API}/sources/{source['id']}/versions", json=fresh, headers=an)
    second = pushed()
    lost = {i["code"]: i for i in second["items"] if i["label"] == "gone"}
    assert set(lost) == {"R2"} and lost["R2"]["decision"] == "skip"
    again = next(i for i in second["items"] if i["code"] == "R9")
    assert again["label"] == "duplicate" and again["title"] == "Tên không trùng"
    at = f"{API}/imports/{second['id']}"
    picks = {"items": [{"id": lost["R2"]["id"], "decision": "approve"}]}
    assert client.patch(f"{at}/items", json=picks, headers=an).status_code == 200
    assert send(client, second["id"], an) == 200
    assert client.post(f"{at}/approve", json={}, headers=admin).status_code == 200
    now = {i["key"] for i in client.get(f"{API}/{bp}/kb", headers=an).json()["items"]}
    assert "bang-gia/sua-bang-gia/r-r2" not in now

    # What was dropped is still in the history when asked for.
    third = client.post(f"{API}/{bp}/sources", json={**body, "name": "B"}, headers=an)
    assert third.status_code == 201
    last = pushed()
    client.post(f"{API}/imports/{last['id']}/discard", params=SURE, headers=an)
    listed = client.get(f"{API}/{bp}/imports", headers=an).json()
    assert [i["id"] for i in listed] == [second["id"], first["id"]]
    gone = client.get(f"{API}/{bp}/imports", params={"gone": True}, headers=an).json()
    assert [i["id"] for i in gone] == [last["id"]]
