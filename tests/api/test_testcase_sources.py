"""docs/specs/30 §16: test cases written from DocStudio: choosing, who may, the sources kept on
each case, the flag when one changes, and clearing it."""

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.docstudio import kb
from app.models import (
    BizDoc,
    PermissionSet,
    PermissionSetItem,
    TestAiRun,
    TestCaseSource,
    UserPermissionSet,
)
from app.review.providers.fake import FakeLLMProvider
from app.testcases import ai
from tests.api.conftest import FakeQueue, World, grant

pytestmark = pytest.mark.integration
API = "/api/v1"
ROLES_GIVE_SETS = False  # the rights are given by hand below
BRD = "# BRD\n\n## Phạm vi\nWeb.\n\n## Quy tắc\nSai 5 lần thì khoá.\n"
RULE = "tai-khoan/dang-nhap/r-r1"


def _items(body: str) -> list[dict[str, Any]]:
    return [
        kb.make_item(kind="module", key="tai-khoan", title="Tài khoản"),
        kb.make_item(kind="function", key="tai-khoan/dang-nhap", title="Đăng nhập"),
        kb.make_item(kind="rule", key=RULE, title="Khoá", body=body, code="R1"),
    ]


def _doc(db: Session, bp: int, **values: Any) -> BizDoc:
    row = BizDoc(
        business_project_id=bp,
        **{
            "kind": "brd",
            "title": "BRD Đăng nhập",
            "status": "approved",
            "body": BRD,
            "requested_at": datetime.now(UTC),
            **values,
        },
    )
    db.add(row)
    db.flush()
    return row


def _case(title: str, **extra: Any) -> dict[str, Any]:
    return {
        "title": title,
        "priority": "high",
        "steps_list": [{"content": "Nhập sai", "expected": "Báo lỗi"}],
        **extra,
    }


def _run(db: Session, run_id: int, cases: list[dict[str, Any]]) -> str:
    row = db.get(TestAiRun, run_id)
    assert row is not None
    provider = FakeLLMProvider(responder=lambda p: {"summary": "ok", "cases": cases}, cost_usd=0.01)
    status = ai.run(
        db,
        run_id,
        row.requested_at,
        web=lambda url: ("Trang", "nội dung"),
        gitlab=lambda conn: None,  # type: ignore[arg-type,return-value]
        provider=lambda: provider,
        over_budget=lambda: False,
        audit_cost=lambda cost, model: None,
    )
    assert status == "ready"
    db.expire_all()
    return provider.prompts[0].user


def test_cases_from_docstudio_keep_their_sources(
    client: TestClient, world: World, as_user: Any, db_session: Session, queue: FakeQueue
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    admin = as_user(world.admin)
    kb.save_version(db_session, bp, _items("5 lần"), user_id=None, note="v1")
    doc = _doc(db_session, bp, status="draft")
    _doc(db_session, bp, title="Đang viết", status="writing", body=None)
    db_session.commit()
    suite = client.post(
        f"{API}/testcases/suites", json={"business_project_id": bp, "name": "Auth"}, headers=admin
    ).json()

    listed = client.get(
        f"{API}/testcases/ai/studio", params={"business_project_id": bp}, headers=admin
    )
    assert listed.status_code == 200, listed.text
    offer = listed.json()
    assert offer["allowed"] and [d["title"] for d in offer["docs"]] == ["BRD Đăng nhập"]
    assert [i["key"] for i in offer["items"]] == ["tai-khoan", "tai-khoan/dang-nhap"]
    parts = client.get(f"{API}/testcases/ai/studio/{doc.id}/sections", headers=admin).json()
    assert [p["title"] for p in parts] == ["Phạm vi", "Quy tắc"]

    body = {
        "kind": "generate",
        "business_project_id": bp,
        "suite_id": suite["id"],
        "biz_docs": [{"id": doc.id, "sections": [parts[1]["path"]]}],
        "kb_scope": ["tai-khoan"],
        "files": [{"name": "Ghi chú", "kind": "paste", "size": 3, "text": "abc"}],
    }
    missing = client.post(f"{API}/testcases/ai", json={**body, "kb_scope": ["x"]}, headers=admin)
    assert missing.status_code == 422
    made = client.post(f"{API}/testcases/ai", json=body, headers=admin)
    assert made.status_code == 201, made.text
    run_id = made.json()["id"]
    prompt = _run(
        db_session,
        run_id,
        [
            _case("Từ BRD", sources=[1]),
            _case("Từ kho", sources=[2], refs=[RULE]),
            _case("Từ ghi chú", sources=[3]),
            _case("Không rõ"),
        ],
    )
    assert "Sai 5 lần thì khoá" in prompt and "Web." not in prompt and f"`{RULE}`" in prompt
    applied = client.post(
        f"{API}/testcases/ai/{run_id}/apply",
        json={"items": [{"index": i} for i in range(4)]},
        headers=admin,
    )
    assert applied.status_code == 200, applied.text
    brd_case, kb_case, note_case, vague = applied.json()["added"]
    assert not any(c["needs_check"] for c in applied.json()["added"])

    def detail(case: dict[str, Any]) -> dict[str, Any]:
        got = client.get(f"{API}/testcases/{case['id']}", headers=admin)
        assert got.status_code == 200, got.text
        return dict(got.json())

    [source] = detail(brd_case)["sources"]
    assert source["kind"] == "biz_doc" and source["state"] == "same" and source["certain"]
    assert source["href"] == f"/docstudio?project={bp}&doc={doc.id}"
    [source] = detail(kb_case)["sources"]
    assert source["title"] == "Khoá" and source["kind"] == "kb"
    assert detail(note_case)["sources"] == []
    assert [(s["kind"], s["certain"]) for s in detail(vague)["sources"]] == [
        ("biz_doc", False),
        ("kb", False),
    ]

    # Another section changes: the case written from "Quy tắc" stays; its own section flags it.
    doc.body = BRD.replace("Web.", "Web và app.")
    db_session.commit()
    assert detail(brd_case)["needs_check"] is False
    doc.body = BRD.replace("5 lần", "3 lần")
    kb.save_version(db_session, bp, _items("3 lần"), user_id=None, note="v2")
    db_session.commit()
    items = client.get(
        f"{API}/testcases",
        params={"business_project_id": bp, "suite_id": suite["id"]},
        headers=admin,
    ).json()["items"]
    assert {c["title"] for c in items if c["needs_check"]} == {"Từ BRD", "Từ kho", "Không rõ"}

    again = client.get(
        f"{API}/testcases/regression", params={"business_project_id": bp}, headers=admin
    ).json()
    assert again["cases"] == []  # no merge request
    assert {c["case"]["title"] for c in again["sources"]} == {"Từ BRD", "Từ kho", "Không rõ"}
    [why] = [c["reasons"] for c in again["sources"] if c["case"]["title"] == "Từ kho"]
    assert why == ["Quy tắc “Khoá” đã thay đổi"]

    def check(case: dict[str, Any], seen: dict[int, str] | None = None) -> Any:
        shown = {s["id"]: s["seen"] for s in detail(case)["sources"]}
        return client.post(
            f"{API}/testcases/{case['id']}/sources/checked",
            json={"seen": seen if seen is not None else shown},
            headers=admin,
        )

    # What the person saw is not what the source is now: look again.
    old = {s["id"]: "cu:1" for s in detail(kb_case)["sources"]}
    assert check(kb_case, old).status_code == 409
    done = check(kb_case)
    assert done.status_code == 200, done.text
    assert done.json()["needs_check"] is False
    assert done.json()["sources"][0]["checked_by"]["id"] == world.admin.id

    # Gone: flagged until someone looks, then only said.
    doc.status = "discarded"
    db_session.commit()
    gone = detail(brd_case)
    assert gone["needs_check"] and gone["sources"][0]["state"] == "removed"
    assert gone["sources"][0]["href"] is None
    after = check(brd_case).json()
    assert after["needs_check"] is False and after["sources"][0]["state"] == "removed"

    # Checked once when it changed, then gone: flagged again.
    kb.save_version(db_session, bp, [], user_id=None, note="v3")
    db_session.commit()
    assert detail(kb_case)["needs_check"] is True


def test_who_may_read_docstudio_and_the_llm_rule(
    client: TestClient, world: World, as_user: Any, db_session: Session, queue: FakeQueue
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    admin, an = as_user(world.admin), as_user(world.an)
    # A person with the Testcase AI rights and no reading of DocStudio.
    db_session.query(UserPermissionSet).filter_by(user_id=world.an.id).delete()
    rights = PermissionSet(name="Chỉ testcase", builtin=False)
    db_session.add(rights)
    db_session.flush()
    db_session.add_all(
        PermissionSetItem(set_id=rights.id, permission=k, scope=v)
        for k, v in {"tests.view": "flag", "tests.edit": "all", "tests.ai": "all"}.items()
    )
    db_session.add(UserPermissionSet(user_id=world.an.id, set_id=rights.id))
    grant(db_session, world.an, bp)
    kb.save_version(db_session, bp, _items("5 lần"), user_id=None, note="v1")
    doc = _doc(db_session, bp)
    db_session.commit()
    suite = client.post(
        f"{API}/testcases/suites", json={"business_project_id": bp, "name": "Auth"}, headers=admin
    ).json()
    offer = client.get(f"{API}/testcases/ai/studio", params={"business_project_id": bp}, headers=an)
    assert offer.status_code == 200, offer.text
    assert offer.json()["allowed"] is False and offer.json()["docs"] == []
    sections = client.get(f"{API}/testcases/ai/studio/{doc.id}/sections", headers=an)
    assert sections.status_code == 404
    body = {
        "kind": "generate",
        "business_project_id": bp,
        "suite_id": suite["id"],
        "biz_docs": [{"id": doc.id}],
    }
    assert client.post(f"{API}/testcases/ai", json=body, headers=an).status_code == 403

    made = client.post(f"{API}/testcases/ai", json=body, headers=admin).json()
    _run(db_session, made["id"], [_case("Từ BRD", sources=[1])])
    [case] = client.post(
        f"{API}/testcases/ai/{made['id']}/apply", json={"items": [{"index": 0}]}, headers=admin
    ).json()["added"]
    [hidden] = client.get(f"{API}/testcases/{case['id']}", headers=an).json()["sources"]
    assert hidden["title"] is None and hidden["href"] is None
    assert db_session.scalar(select(TestCaseSource.title)) == "BRD Đăng nhập"
    run = client.get(f"{API}/testcases/ai/{made['id']}", headers=an)
    assert run.status_code == 200 and "BRD Đăng nhập" not in run.text
    assert "biz_docs" not in run.json()["input"]

    # Every repo keeps its code from outside LLMs: nothing of the dự án is sent.
    world.project.allow_external_llm = False
    db_session.commit()
    assert client.post(f"{API}/testcases/ai", json=body, headers=admin).status_code == 409


def test_a_set_synced_again_takes_its_sources_along(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    admin = as_user(world.admin)

    def approved(body: str) -> dict[str, Any]:
        head = kb.save_version(db_session, bp, _items(body), user_id=None, note=body)
        return {
            "refs": {i["key"]: i["hash"] for i in head.items if i["key"] == RULE},
            "base_version": head.number,
        }

    case = {"id": 1, "title": "Khoá", "refs": [RULE], "steps": [{"action": "a", "expected": "b"}]}
    doc = _doc(
        db_session, bp, kind="testcases", body=None, result={"cases": [case]}, **approved("5 lần")
    )
    db_session.commit()
    url = f"{API}/docstudio/docs/{doc.id}/testcases"
    pushed = client.post(url, json={}, headers=admin)
    assert pushed.status_code == 200, pushed.text
    [case_id] = pushed.json()["case_ids"]

    def flagged() -> bool:
        got = client.get(f"{API}/testcases/{case_id}", headers=admin).json()
        assert [s["kind"] for s in got["sources"]] == ["biz_doc", "kb"]
        return bool(got["needs_check"])

    assert not flagged()
    fresh = approved("3 lần")
    db_session.commit()
    assert flagged()
    doc.refs, doc.base_version = fresh["refs"], fresh["base_version"]
    db_session.commit()
    synced = client.post(f"{url}/sync", json={}, headers=admin)
    assert synced.status_code == 200, synced.text
    assert not flagged()
