"""DocStudio end to end (docs/specs/35): import -> review -> approve into a version, rollback,
QA cannot approve, a BRD and test cases from the knowledge, export, test cases into Testcase,
the merge request of automation scripts, traceability flagging what needs writing again."""

import io
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.routers import docstudio as router_module
from app.collector.gitlab.client import GitLabError
from app.docstudio import jobs
from app.models import (
    BizDoc,
    BizImport,
    BizImportImage,
    PermissionSet,
    PermissionSetItem,
    ProjectGrant,
    TestCase,
    UserPermissionSet,
)
from app.review.providers.fake import FakeLLMProvider
from app.testcases import service as tc_service
from tests.api.conftest import FakeQueue, World, grant

pytestmark = pytest.mark.integration
API = "/api/v1/docstudio"
SURE = {"confirm": "true"}  # docs/specs/38 §3


def give(db: Session, user: Any, items: dict[str, str]) -> None:
    row = PermissionSet(name=f"DocStudio {user.full_name} {len(items)}", builtin=False)
    db.add(row)
    db.flush()
    db.add_all(PermissionSetItem(set_id=row.id, permission=k, scope=v) for k, v in items.items())
    db.add(UserPermissionSet(user_id=user.id, set_id=row.id))
    db.flush()


def items_answer(body: str = "Sai 5 lần thì khoá 15 phút") -> dict[str, Any]:
    return {
        "summary": "Đăng nhập",
        "items": [
            {"kind": "module", "module": "Tài khoản", "title": "Tài khoản", "label": "new"},
            {
                "kind": "function",
                "module": "Tài khoản",
                "title": "Đăng nhập",
                "body": "Đăng nhập bằng email",
                "label": "new",
            },
            {
                "kind": "rule",
                "module": "Tài khoản",
                "function": "Đăng nhập",
                "code": "R1",
                "title": "Khoá tài khoản",
                "body": body,
                "label": "new",
                "source_name": "brd.docx",
                "source_where": "mục 3",
            },
        ],
    }


def approve_doc(client: TestClient, by: dict[str, str], who: dict[str, str], doc_id: int) -> Any:
    """`by` sends it, `who` approves what was read: the document's current content hash, with a
    reason for what is still open (docs/specs/38 §5)."""
    client.post(f"{API}/docs/{doc_id}/submit", headers=by)
    seen = client.get(f"{API}/docs/{doc_id}", headers=who).json()
    said = {"content_hash": seen["content_hash"], "reason": "Chấp nhận phần còn thiếu"}
    return client.post(f"{API}/docs/{doc_id}/approve", json=said, headers=who)


def run_import(db: Session, import_id: int, answer: dict[str, Any]) -> str:
    row = db.get(BizImport, import_id)
    assert row is not None
    status = jobs.run_import(
        db,
        import_id,
        row.requested_at,
        web=lambda url: ("Trang", "nội dung"),
        gitlab=lambda conn: None,  # type: ignore[arg-type,return-value]
        provider=lambda: FakeLLMProvider(responder=lambda p: answer, cost_usd=0.01),
        over_budget=lambda: False,
        audit_cost=lambda cost, model: None,
    )
    db.expire_all()
    return status


def run_doc(db: Session, doc_id: int, answer: dict[str, Any]) -> str:
    doc = db.get(BizDoc, doc_id)
    assert doc is not None
    status = jobs.run_doc(
        db,
        doc_id,
        doc.requested_at,
        provider=lambda: FakeLLMProvider(responder=lambda p: answer, cost_usd=0.01),
        over_budget=lambda: False,
        audit_cost=lambda cost, model: None,
    )
    db.expire_all()
    return status


def imported(
    client: TestClient, db: Session, who: dict[str, str], bp: int, answer: dict[str, Any]
) -> dict[str, Any]:
    made = client.post(
        f"{API}/{bp}/imports",
        json={"files": [{"name": "brd.txt", "kind": "txt", "size": 10, "text": "BRD gốc"}]},
        headers=who,
    )
    assert made.status_code == 201, made.text
    assert run_import(db, made.json()["id"], answer) == "ready"
    out = client.get(f"{API}/imports/{made.json()['id']}", headers=who).json()
    assert out["status"] == "ready"
    return dict(out)


def approve_all(
    client: TestClient, who: dict[str, str], approver: dict[str, str], row: dict[str, Any]
) -> dict[str, Any]:
    picks = [{"id": i["id"], "decision": "approve"} for i in row["items"]]
    assert (
        client.patch(
            f"{API}/imports/{row['id']}/items", json={"items": picks}, headers=who
        ).status_code
        == 200
    )
    assert client.post(f"{API}/imports/{row['id']}/submit", headers=who).status_code == 200
    done = client.post(f"{API}/imports/{row['id']}/approve", json={}, headers=approver)
    assert done.status_code == 200, done.text
    return dict(done.json())


@pytest.fixture
def qa(db_session: Session, world: World) -> Any:
    bp = world.project.business_project_id
    grant(db_session, world.an, bp)
    # docstudio.use as it was before docs/specs/21 §18 split generating and drafts off it.
    give(
        db_session,
        world.an,
        {
            "docstudio.use": "all",
            "docstudio.generate": "all",
            "docstudio.generate_tests": "all",
            "docstudio.draft": "all",
            "docstudio.doc_delete": "all",
            "docstudio.import_delete": "all",
        },
    )
    return world.an


def test_import_review_approve_versions_and_rollback(
    client: TestClient, world: World, as_user: Any, db_session: Session, queue: FakeQueue, qa: Any
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    an, admin = as_user(qa), as_user(world.admin)
    row = imported(client, db_session, an, bp, items_answer())
    assert queue.jobs[-1][0] == "app.docstudio.jobs.import_job"
    keys = [i["key"] for i in row["items"]]
    assert "tai-khoan/dang-nhap/r-r1" in keys
    assert {i["label"] for i in row["items"]} == {"new"}

    # QA picks and sends; QA cannot approve.
    picks = [{"id": i["id"], "decision": "approve"} for i in row["items"]]
    client.patch(f"{API}/imports/{row['id']}/items", json={"items": picks}, headers=an)
    assert client.post(f"{API}/imports/{row['id']}/submit", headers=an).status_code == 200
    denied = client.post(f"{API}/imports/{row['id']}/approve", json={}, headers=an)
    assert denied.status_code == 403
    done = client.post(f"{API}/imports/{row['id']}/approve", json={"note": "v1"}, headers=admin)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "applied" and done.json()["applied_version"] == 1

    got = client.get(f"{API}/{bp}/kb", headers=an).json()
    assert got["version"] == 1 and len(got["items"]) == 3
    rule = next(i for i in got["items"] if i["kind"] == "rule")
    assert rule["code"] == "R1" and rule["source"]["name"] == "brd.docx"

    # A second import changing R1: labelled changed against the knowledge.
    second = imported(client, db_session, an, bp, items_answer("Sai 3 lần thì khoá 30 phút"))
    labels = {i["key"]: i["label"] for i in second["items"]}
    assert labels["tai-khoan/dang-nhap/r-r1"] == "changed"
    assert labels["tai-khoan"] == "duplicate"
    approve_all(client, an, admin, second)
    compared = client.get(f"{API}/{bp}/kb/compare?a=1&b=2", headers=an).json()
    assert compared["changed"] == 1 and compared["added"] == 0

    # Rollback: approver only, a new version holding version 1's items.
    assert (
        client.post(
            f"{API}/{bp}/kb/rollback", params=SURE, json={"version": 1}, headers=an
        ).status_code
        == 403
    )
    back = client.post(f"{API}/{bp}/kb/rollback", params=SURE, json={"version": 1}, headers=admin)
    assert back.status_code == 201, back.text
    assert back.json()["number"] == 3 and back.json()["rollback_of"] == 1
    now = client.get(f"{API}/{bp}/kb", headers=an).json()
    assert "15 phút" in next(i for i in now["items"] if i["kind"] == "rule")["body"]
    versions = client.get(f"{API}/{bp}/kb/versions", headers=an).json()
    assert [v["number"] for v in versions] == [3, 2, 1]


def test_an_import_is_settled_a_module_at_a_time(
    client: TestClient, world: World, as_user: Any, db_session: Session, qa: Any
) -> None:
    """docs/specs/35 §12.5: one module goes in, another is sent back, and the import is done
    only when none is left."""
    bp = world.project.business_project_id
    assert bp is not None
    an, admin = as_user(qa), as_user(world.admin)
    answer = items_answer()
    answer["items"] += [
        {"kind": "module", "module": "Báo cáo", "title": "Báo cáo", "label": "new"},
        {
            "kind": "function",
            "module": "Báo cáo",
            "title": "Doanh thu",
            "body": "Xem doanh thu",
            "label": "new",
        },
    ]
    row = imported(client, db_session, an, bp, answer)
    at = f"{API}/imports/{row['id']}"
    picks = [{"id": i["id"], "decision": "approve"} for i in row["items"]]
    client.patch(f"{at}/items", json={"items": picks}, headers=an)
    assert client.post(f"{at}/submit", headers=an).status_code == 200

    one = client.post(f"{at}/approve", json={"modules": ["tai-khoan"]}, headers=admin)
    assert one.status_code == 200, one.text
    assert one.json()["status"] == "review" and one.json()["applied_version"] == 1
    assert one.json()["packages"] == {"total": 2, "applied": 1, "returned": 0}
    got = client.get(f"{API}/{bp}/kb", headers=an).json()
    assert {i["key"].split("/")[0] for i in got["items"]} == {"tai-khoan"}
    # What is in the knowledge is no longer picked, and not approved twice.
    done_id = next(i["id"] for i in one.json()["items"] if i["key"] == "tai-khoan")
    again = client.patch(
        f"{at}/items", json={"items": [{"id": done_id, "decision": "skip"}]}, headers=admin
    )
    assert again.status_code == 409
    assert (
        client.post(f"{at}/approve", json={"modules": ["tai-khoan"]}, headers=admin).status_code
        == 422
    )

    back = client.post(
        f"{at}/return", json={"modules": ["bao-cao"], "note": "thiếu"}, headers=admin
    )
    assert back.status_code == 200, back.text
    assert back.json()["status"] == "ready"  # nothing left to decide: the importer's again
    assert back.json()["packages"] == {"total": 2, "applied": 1, "returned": 1}
    assert client.post(f"{at}/submit", headers=an).status_code == 200
    last = client.post(f"{at}/approve", json={}, headers=admin)
    assert last.status_code == 200, last.text
    assert last.json()["status"] == "applied" and last.json()["applied_version"] == 2
    got = client.get(f"{API}/{bp}/kb", headers=an).json()
    assert {i["key"].split("/")[0] for i in got["items"]} == {"tai-khoan", "bao-cao"}


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def test_screenshots_as_import_sources(
    client: TestClient, world: World, as_user: Any, db_session: Session, qa: Any
) -> None:
    """docstudio.use is enough (no docs.edit); the model reads them; they go with the import."""
    bp = world.project.business_project_id
    assert bp is not None
    an, binh = as_user(qa), as_user(world.binh)
    url = f"{API}/{bp}/images"
    assert client.post(url, content=b"not an image", headers=an).status_code == 422
    assert client.post(url, content=PNG, headers=binh).status_code == 403
    first = client.post(url, params={"filename": "man-hinh.png"}, content=PNG, headers=an)
    assert first.status_code == 201, first.text
    shot = first.json()
    assert shot["name"] == "man-hinh.png" and shot["mime"] == "image/png"
    second = client.post(url, content=PNG, headers=an).json()
    assert second["name"].startswith("Ảnh chụp")
    # Someone else's screenshot cannot be attached, nor one uploaded for another dự án.
    other = client.post(url, content=PNG, headers=as_user(world.admin)).json()
    stolen = client.post(f"{API}/{bp}/imports", json={"image_ids": [other["id"]]}, headers=an)
    assert stolen.status_code == 422
    # Not sent yet: only its uploader sees it; taken back, it is gone.
    assert client.get(f"{API}/images/{shot['id']}", headers=an).content == PNG
    assert client.get(f"{API}/images/{shot['id']}", headers=binh).status_code == 404
    assert client.delete(f"{API}/images/{second['id']}", params=SURE, headers=an).status_code == 204

    made = client.post(f"{API}/{bp}/imports", json={"image_ids": [shot["id"]]}, headers=an)
    assert made.status_code == 201, made.text
    again = client.post(f"{API}/{bp}/imports", json={"image_ids": [shot["id"]]}, headers=an)
    assert again.status_code == 422  # one import per screenshot
    row = db_session.get(BizImport, made.json()["id"])
    assert row is not None
    model = FakeLLMProvider(responder=lambda p: items_answer(), cost_usd=0.01)
    status = jobs.run_import(
        db_session,
        row.id,
        row.requested_at,
        web=lambda u: ("", ""),
        gitlab=lambda conn: None,  # type: ignore[arg-type,return-value]
        provider=lambda: model,
        over_budget=lambda: False,
        audit_cost=lambda cost, name: None,
    )
    db_session.expire_all()
    assert status == "ready"
    assert model.repo_calls and model.repo_calls[0]["tools"] == ["Read"]
    out = client.get(f"{API}/imports/{row.id}", headers=an).json()
    assert [s["name"] for s in out["sources"]] == ["man-hinh.png"]
    # Sent: the import keeps only the name, nobody fetches the bytes any more.
    assert client.get(f"{API}/images/{shot['id']}", headers=an).status_code == 404
    assert (
        client.post(f"{API}/imports/{row.id}/discard", params=SURE, headers=an).status_code == 200
    )
    assert db_session.scalar(select(BizImportImage).where(BizImportImage.id == shot["id"])) is None


def test_several_imports_are_dropped_together_or_not_at_all(
    client: TestClient, world: World, as_user: Any, db_session: Session, qa: Any
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    an, admin = as_user(qa), as_user(world.admin)
    done = imported(client, db_session, an, bp, items_answer())
    approve_all(client, an, admin, done)
    one, two = (imported(client, db_session, an, bp, items_answer())["id"] for _ in range(2))
    listed = f"{API}/{bp}/imports"
    seen = {i["id"]: i["can_discard"] for i in client.get(listed, headers=an).json()}
    assert seen == {done["id"]: True, one: True, two: True}  # §12.9

    grant(db_session, world.binh, bp)
    give(db_session, world.binh, {"docstudio.use": "all", "docstudio.import_delete": "all"})
    db_session.commit()
    url = f"{listed}/discard?confirm=true"
    assert client.post(url, json={"ids": [one]}, headers=as_user(world.binh)).status_code == 403
    assert client.post(url, json={"ids": [one, 999_999]}, headers=an).status_code == 409
    assert len(client.get(listed, headers=an).json()) == 3
    assert client.post(url, json={"ids": [one, two, two]}, headers=an).status_code == 204
    assert client.post(url, json={"ids": [one]}, headers=an).status_code == 409  # gone already
    assert [i["id"] for i in client.get(listed, headers=an).json()] == [done["id"]]

    # §12.9: one already in the knowledge leaves the list too; what it added goes only on
    # request, as a new version, and needs the right to delete from the knowledge.
    kept = client.get(f"{API}/{bp}/kb", headers=an).json()
    assert kept["items"] and client.get(listed, headers=an).json()[0]["can_discard"]
    with_items = {"ids": [done["id"]], "items": True}
    assert client.post(url, json=with_items, headers=an).status_code == 403
    assert client.post(url, json=with_items, headers=admin).status_code == 204
    after = client.get(f"{API}/{bp}/kb", headers=an).json()
    assert after["items"] == [] and after["version"] == kept["version"] + 1
    assert client.get(listed, headers=an).json() == []


def test_conflict_needs_a_resolution(
    client: TestClient, world: World, as_user: Any, db_session: Session, qa: Any
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    an, admin = as_user(qa), as_user(world.admin)
    approve_all(client, an, admin, imported(client, db_session, an, bp, items_answer()))
    answer = items_answer("Không bao giờ khoá")
    answer["items"][2]["label"] = "conflict"
    row = imported(client, db_session, an, bp, answer)
    rule = next(i for i in row["items"] if i["kind"] == "rule")
    assert rule["label"] == "conflict" and rule["existing"]["body"].startswith("Sai 5")
    client.patch(
        f"{API}/imports/{row['id']}/items",
        json={"items": [{"id": rule["id"], "decision": "approve"}]},
        headers=an,
    )
    client.post(f"{API}/imports/{row['id']}/submit", headers=an)
    refused = client.post(f"{API}/imports/{row['id']}/approve", json={}, headers=admin)
    assert refused.status_code == 422
    client.patch(
        f"{API}/imports/{row['id']}/items",
        json={"items": [{"id": rule["id"], "resolution": "edited", "body": "Khoá sau 4 lần"}]},
        headers=admin,
    )
    done = client.post(f"{API}/imports/{row['id']}/approve", json={}, headers=admin)
    assert done.status_code == 200, done.text
    kb_now = client.get(f"{API}/{bp}/kb", headers=an).json()["items"]
    assert next(i for i in kb_now if i["kind"] == "rule")["body"] == "Khoá sau 4 lần"


def test_brd_testcases_testcase_module_and_trace(
    client: TestClient, world: World, as_user: Any, db_session: Session, qa: Any
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    an, admin = as_user(qa), as_user(world.admin)
    approve_all(client, an, admin, imported(client, db_session, an, bp, items_answer()))

    # docs/specs/35 §12: without the model, the template filled from the knowledge, at once.
    plain = client.post(
        f"{API}/{bp}/docs", json={"kind": "brd", "scope": ["tai-khoan"]}, headers=an
    )
    assert plain.status_code == 201, plain.text
    frame = plain.json()
    assert frame["status"] == "draft" and frame["by_ai"] is False and frame["model"] is None
    assert "| R1 |" in frame["body"] and "tai-khoan/dang-nhap/r-r1" in frame["refs"]
    empty = client.post(f"{API}/{bp}/docs", json={"kind": "testcases"}, headers=an).json()
    assert empty["status"] == "draft" and empty["result"]["cases"][0]["steps"] == []
    again = client.post(f"{API}/docs/{frame['id']}/regenerate", headers=an)
    assert again.status_code == 201 and again.json()["by_ai"] is False
    # §12.3: to the approver and back. Nothing changes under the approver's eyes.
    doc = f"{API}/docs/{frame['id']}"
    sent = client.post(f"{doc}/submit", headers=an)
    assert sent.status_code == 200 and sent.json()["status"] == "review", sent.text
    assert sent.json()["submitted_by"] and sent.json()["can_discard"] is False
    assert (
        client.delete(doc, params=SURE, headers=an).status_code == 409
    )  # not from under the approver
    assert client.get(f"{API}/{bp}/docs?status=nope", headers=an).status_code == 422
    assert client.patch(doc, json={"title": "Khác"}, headers=an).status_code == 409
    assert (
        client.post(f"{doc}/return", json={"note": "Thiếu luồng lỗi"}, headers=an).status_code
        == 403
    )
    assert client.post(f"{doc}/return", json={"note": ""}, headers=admin).status_code == 422
    back = client.post(f"{doc}/return", json={"note": "Thiếu luồng lỗi"}, headers=admin)
    assert back.status_code == 200, back.text
    assert back.json()["returned_by"]  # named, whoever they are to the document
    assert back.json()["status"] == "returned" and back.json()["return_note"] == "Thiếu luồng lỗi"
    fixed = client.patch(doc, json={"title": "BRD Tài khoản"}, headers=an)
    assert fixed.status_code == 200 and fixed.json()["status"] == "draft"
    assert client.post(f"{doc}/submit", headers=an).json()["status"] == "review"
    assert client.post(f"{doc}/withdraw", headers=an).json()["status"] == "draft"
    assert client.post(f"{doc}/withdraw", headers=an).status_code == 409
    assert client.post(f"{doc}/clone", headers=an).status_code == 409  # only of an approved one
    assert client.post(f"{doc}/submit", headers=an).status_code == 200
    assert approve_doc(client, an, admin, frame["id"]).status_code == 200
    copy = client.post(f"{doc}/clone", headers=an)
    assert copy.status_code == 201, copy.text
    assert copy.json()["status"] == "draft" and copy.json()["title"] == "BRD Tài khoản (bản sửa)"
    assert copy.json()["body"] == client.get(doc, headers=an).json()["body"]
    assert client.get(doc, headers=an).json()["status"] == "approved"  # the original stays
    only = client.get(f"{API}/{bp}/docs?status=approved", headers=an).json()
    assert [d["id"] for d in only] == [frame["id"]]  # the library asks for these alone
    for made_plain in (frame["id"], empty["id"], again.json()["id"], copy.json()["id"]):
        assert (
            client.delete(f"{API}/docs/{made_plain}", params=SURE, headers=admin).status_code == 204
        )

    made = client.post(
        f"{API}/{bp}/docs", json={"kind": "brd", "scope": ["tai-khoan"], "ai": True}, headers=an
    )
    assert made.status_code == 201, made.text
    brd_id = made.json()["id"]
    body = (
        "# BRD\n\n## 1. Mục đích\nKhoá tài khoản (R1).\n\n## 6. Acceptance Criteria\nAC-1 theo R1."
    )
    assert run_doc(db_session, brd_id, {"title": "BRD Đăng nhập", "body": body}) == "draft"
    brd = client.get(f"{API}/docs/{brd_id}", headers=an).json()
    assert brd["status"] == "draft" and brd["title"] == "BRD Đăng nhập"
    assert any("Thiếu mục của mẫu" in w for w in brd["warnings"])
    assert "tai-khoan/dang-nhap/r-r1" in brd["refs"]
    assert approve_doc(client, an, an, brd_id).status_code == 403
    assert client.post(f"{API}/docs/{brd_id}/withdraw", headers=an).status_code == 200
    # Edited after the approver read it: refused, the approver must look again.
    seen = client.get(f"{API}/docs/{brd_id}", headers=admin).json()["content_hash"]
    edited = client.patch(f"{API}/docs/{brd_id}", json={"body": body + "\nThêm."}, headers=an)
    assert edited.status_code == 200, edited.text
    # §12.13: a draft saved over one that somebody saved meanwhile is refused, nothing lost.
    stale = client.patch(
        f"{API}/docs/{brd_id}", json={"body": "# Cũ", "base_hash": seen}, headers=an
    )
    assert stale.status_code == 409
    now = client.get(f"{API}/docs/{brd_id}", headers=an).json()
    assert now["body"].endswith("Thêm.")
    again = client.patch(
        f"{API}/docs/{brd_id}",
        json={"title": "BRD sửa", "body": now["body"], "base_hash": now["content_hash"]},
        headers=an,
    )
    assert again.status_code == 200, again.text
    assert (again.json()["title"], again.json()["status"]) == ("BRD sửa", "draft")
    # Approved while it was being edited: the save says so instead of undoing it.
    now = again.json()
    assert approve_doc(client, an, admin, brd_id).status_code == 200
    patch = {"body": "# Đè", "base_hash": now["content_hash"], "base_status": "draft"}
    assert client.patch(f"{API}/docs/{brd_id}", json=patch, headers=an).status_code == 409
    # docs/specs/38 §5: an approved document is changed through a revision only.
    seen_ok = patch | {"body": now["body"], "base_status": "approved"}
    assert client.patch(f"{API}/docs/{brd_id}", json=seen_ok, headers=an).status_code == 409
    late = client.post(f"{API}/docs/{brd_id}/approve", json={"content_hash": seen}, headers=admin)
    assert late.status_code == 409
    docx = client.get(f"{API}/docs/{brd_id}/export?format=docx", headers=an)
    assert docx.status_code == 200
    assert "word/document.xml" in zipfile.ZipFile(io.BytesIO(docx.content)).namelist()

    made = client.post(
        f"{API}/{bp}/docs", json={"kind": "testcases", "parent_id": brd_id, "ai": True}, headers=an
    )
    tc_id = made.json()["id"]
    cases = {
        "cases": [
            {
                "title": "Khoá sau 5 lần sai",
                "category": "negative",
                "priority": "high",
                "steps": [{"action": "Sai 5 lần", "expected": "Khoá 15 phút"}],
                "refs": ["tai-khoan/dang-nhap/r-r1"],
            }
        ]
    }
    assert run_doc(db_session, tc_id, cases) == "draft"
    assert approve_doc(client, an, admin, tc_id).status_code == 200
    csv = client.get(f"{API}/docs/{tc_id}/export?format=csv", headers=an)
    assert csv.status_code == 200 and "R1" in csv.content.decode("utf-8-sig")

    pushed = client.post(f"{API}/docs/{tc_id}/testcases", json={}, headers=admin)
    assert pushed.status_code == 200, pushed.text
    ids = pushed.json()["case_ids"]
    case = db_session.get(TestCase, ids[0])
    assert case is not None and case.source == "ai" and case.status == "approved"
    assert "rx:R1" in case.tags and case.type == "functional"
    assert client.post(f"{API}/docs/{tc_id}/testcases", json={}, headers=admin).status_code == 409

    # §12.7: the set changes, is approved again and goes over the case it made.
    doc_cases = client.get(f"{API}/docs/{tc_id}", headers=an).json()["result"]["cases"]
    doc_cases[0]["title"] = "Khoá sau 5 lần sai liên tiếp"
    old_id = tc_id
    revision = client.post(f"{API}/docs/{old_id}/clone", headers=an).json()
    tc_id = revision["id"]
    assert revision["revision_of"] == old_id
    # One revision at a time: asked again, the one open is given.
    assert client.post(f"{API}/docs/{old_id}/clone", headers=an).json()["id"] == tc_id
    changed = client.patch(f"{API}/docs/{tc_id}", json={"cases": doc_cases}, headers=an)
    assert changed.status_code == 200, changed.text
    sync = f"{API}/docs/{tc_id}/testcases/sync"
    assert client.post(sync, json={}, headers=admin).status_code == 409  # a draft again
    assert approve_doc(client, an, admin, tc_id).status_code == 200
    replaced = client.get(f"{API}/docs/{old_id}", headers=admin).json()
    assert (replaced["status"], replaced["replaced_by"]) == ("approved", tc_id)
    assert not replaced["can_sync"] and not replaced["can_clone"]
    old_sync = f"{API}/docs/{old_id}/testcases/sync"
    assert client.post(old_sync, json={}, headers=admin).status_code == 409
    synced = client.post(sync, json={}, headers=admin)
    assert synced.status_code == 200, synced.text
    told = synced.json()
    assert (told["updated"], told["added"], told["same"], told["conflicts"]) == (1, 0, 0, [])
    assert told["doc"]["case_ids"] == ids
    db_session.expire_all()
    case = db_session.get(TestCase, ids[0])
    assert case is not None and case.title == "Khoá sau 5 lần sai liên tiếp"
    assert client.post(sync, json={}, headers=admin).json()["same"] == 1
    # Somebody changes the case by hand in Testcase: it is left as it is, unless asked.
    tc_service.record(db_session, case, user_id=None, via="editor")
    case.title = "Sửa tay"
    db_session.commit()
    kept = client.post(sync, json={}, headers=admin).json()
    assert kept["updated"] == 0 and len(kept["conflicts"]) == 1
    over = client.post(sync, json={"overwrite": True}, headers=admin).json()
    assert over["updated"] == 1 and over["conflicts"] == []

    # §12.8: the acceptance report rests on the approved documents and the cases in Testcase.
    report = client.post(
        f"{API}/{bp}/docs", json={"kind": "acceptance", "scope": ["tai-khoan"]}, headers=an
    )
    assert report.status_code == 201, report.text
    told = report.json()
    assert told["status"] == "draft" and told["by_ai"] is False
    assert told["title"] == "Biên bản nghiệm thu - Tài khoản"
    assert f"BRD #{brd_id}" in told["body"] and f"Test case #{tc_id}" in told["body"]
    assert "| Đăng nhập | 1 | 0 | 0 | 0 | 1 |" in told["body"]  # one case, never run
    docx = client.get(f"{API}/docs/{told['id']}/export?format=docx", headers=an)
    assert docx.status_code == 200
    assert client.delete(f"{API}/docs/{told['id']}", params=SURE, headers=admin).status_code == 204

    # The rule changes: the BRD and the test cases need writing again.
    approve_all(
        client, an, admin, imported(client, db_session, an, bp, items_answer("Khoá sau 3 lần"))
    )
    listed = {d["id"]: d for d in client.get(f"{API}/{bp}/docs", headers=an).json()}
    assert listed[brd_id]["stale"] and listed[tc_id]["stale"]
    matrix = client.get(f"{API}/{bp}/trace", headers=an).json()
    row = next(r for r in matrix["rows"] if r["key"] == "tai-khoan/dang-nhap/r-r1")
    assert row["brd"][0]["stale"] and row["testcases"][0]["cases"] == 1
    assert matrix["covered"] == 1 and matrix["stale_docs"] == 2


class FakeHost:
    def __init__(self, fail_mr: bool = False) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.branches: set[str] = set()
        self.fail_mr = fail_mr

    def __enter__(self) -> "FakeHost":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def create_branch(self, project_id: int, name: str, ref: str) -> None:
        self.calls.append(("branch", (name, ref)))
        if name in self.branches:
            raise GitLabError("POST branches -> HTTP 400", 400)
        self.branches.add(name)

    def commit_files(
        self, project_id: int, branch: str, message: str, files: dict[str, str], *, fresh: bool
    ) -> str:
        self.calls.append(("commit", (branch, sorted(files), fresh)))
        return "abc"

    def create_merge_request(
        self, project_id: int, source: str, target: str, title: str, description: str
    ) -> str:
        self.calls.append(("mr", (source, target)))
        if self.fail_mr:
            raise GitLabError("POST merge_requests -> HTTP 500", 500)
        return "https://git.example/mr/1"

    def find_merge_request(self, project_id: int, source: str, target: str) -> str:
        return ""


def test_automation_target_and_merge_request(
    client: TestClient,
    world: World,
    as_user: Any,
    db_session: Session,
    qa: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    an, admin = as_user(qa), as_user(world.admin)
    target = client.post(
        f"{API}/targets",
        json={
            "business_project_id": bp,
            "project_id": world.project.id,
            "name": "E2E",
            "framework": "playwright_ts",
            "command": "automation:generate",
            "target_branch": "main",
            "folder": "e2e/",
        },
        headers=admin,
    )
    assert target.status_code == 201, target.text
    assert target.json()["folder"] == "e2e"
    assert client.post(
        f"{API}/targets", json={**target.json(), "business_project_id": bp}, headers=an
    ).status_code in (403, 422)

    doc = BizDoc(
        business_project_id=bp,
        kind="automation",
        title="Automation đăng nhập",
        status="approved",
        target_id=target.json()["id"],
        result={
            "files": [
                {"path": "e2e/login.spec.ts", "content": "test()", "size": 6},
                {"path": "src/evil.ts", "content": "x", "size": 1},
            ]
        },
        refs={},
        requested_at=datetime.now().astimezone(),
    )
    db_session.add(doc)
    db_session.flush()
    host = FakeHost(fail_mr=True)
    monkeypatch.setattr(router_module, "make_client", lambda *a, **k: host)
    assert client.post(f"{API}/docs/{doc.id}/merge-request", headers=an).status_code == 403
    # The host fails after the branch was made: the branch is kept, a retry goes on from it.
    failed = client.post(f"{API}/docs/{doc.id}/merge-request", headers=admin)
    assert failed.status_code == 502
    branch = host.calls[0][1][0]
    assert branch.startswith("docstudio/") and branch != "main"
    assert host.calls[1] == ("commit", (branch, ["e2e/login.spec.ts"], True))
    host.fail_mr = False
    host.calls.clear()
    made = client.post(f"{API}/docs/{doc.id}/merge-request", headers=admin)
    assert made.status_code == 200, made.text
    assert made.json()["mr_url"] == "https://git.example/mr/1"
    assert made.json()["mr_branch"] == branch
    assert host.calls[1] == ("commit", (branch, ["e2e/login.spec.ts"], False))
    assert host.calls[2] == ("mr", (branch, "main"))
    assert client.post(f"{API}/docs/{doc.id}/merge-request", headers=admin).status_code == 409


def test_outsider_sees_nothing(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = world.project.business_project_id
    # The world gives everyone a view grant: take the outsider's away first.
    db_session.execute(
        delete(ProjectGrant).where(
            ProjectGrant.business_project_id == bp, ProjectGrant.user_id == world.outsider.id
        )
    )
    db_session.commit()
    out = as_user(world.outsider)
    assert client.get(f"{API}/{bp}/kb", headers=out).status_code == 404
    assert (
        client.post(f"{API}/{bp}/imports", json={"urls": ["https://a.b"]}, headers=out).status_code
        == 404
    )
    listed = client.get(f"{API}/projects", headers=out).json()
    assert all(p["id"] != bp for p in listed["projects"])
    assert db_session.scalars(select(BizImport)).first() is None


def test_old_screenshots_are_purged(db_session: Session, world: World) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    now = datetime(2026, 12, 18, 9, tzinfo=UTC)

    def image(created: datetime, import_id: int | None = None) -> BizImportImage:
        row = BizImportImage(
            business_project_id=bp,
            uploaded_by=None,
            import_id=import_id,
            name="x.png",
            mime="image/png",
            size=len(PNG),
            data=PNG,
            created_at=created,
        )
        db_session.add(row)
        return row

    failed = BizImport(
        business_project_id=bp,
        status="failed",
        input={},
        requested_at=now - timedelta(days=9),
        finished_at=now - timedelta(days=8),
    )
    db_session.add(failed)
    db_session.flush()
    old = image(now - timedelta(days=2))
    fresh = image(now - timedelta(hours=2))
    of_failed = image(now - timedelta(days=9), failed.id)
    db_session.flush()
    ids = (old.id, fresh.id, of_failed.id)
    assert jobs.drop_images(db_session, now) == 2
    left = db_session.scalars(select(BizImportImage.id).where(BizImportImage.id.in_(ids)))
    assert list(left) == [fresh.id]
