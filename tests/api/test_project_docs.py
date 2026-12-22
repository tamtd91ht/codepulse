"""Tài liệu dự án (docs/specs/29): who reads and edits, upload of each kind, versions and
conflicts, restore, search, archive and delete."""

import io
import pathlib
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import AuditLog, ProjectDocumentVersion, ProjectGrant
from tests.api.conftest import World, grant

DOC = pathlib.Path("tests/fixtures/docs/rules.doc")


def _pdf(text: str) -> bytes:
    """A one-page PDF with a text layer, written by hand (no extra dependency)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    )
    return out.getvalue()


def _upload(
    client: TestClient, headers: dict[str, str], bp: int, name: str, data: bytes, **q: Any
) -> Any:
    return client.post(
        "/api/v1/docs/upload",
        params={"business_project_id": bp, "filename": name, **q},
        content=data,
        headers={**headers, "Content-Type": "application/octet-stream"},
    )


def test_upload_read_search_and_versions(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    admin, an = as_user(world.admin), as_user(world.an)
    grant(db_session, world.an, bp, "view")
    db_session.commit()

    md = _upload(
        client,
        admin,
        bp,
        "kien-truc.md",
        "# Kiến trúc thanh toán\n\n## Luồng hoàn tiền\nHoàn tiền phải idempotent.".encode(),
        category="architecture",
    )
    assert md.status_code == 201, md.text
    doc = md.json()
    assert doc["title"] == "Kiến trúc thanh toán" and doc["category"] == "architecture"
    assert doc["version"] == 1 and doc["current"]["has_original"] and doc["can_edit"]

    pdf = _upload(client, admin, bp, "runbook.pdf", _pdf("Restart the payment worker"))
    assert pdf.status_code == 201, pdf.text
    assert pdf.json()["current"]["meta"] == {"pages": 1}
    assert "--- Trang 1 ---" in pdf.json()["body"]
    word = _upload(client, admin, bp, "quy-tac.doc", DOC.read_bytes(), category="conventions")
    assert word.status_code == 201, word.text
    assert "tenantId" in word.json()["body"]
    txt = _upload(client, admin, bp, "ghi-chu.txt", b"dong 1\ndong 2")
    assert txt.json()["current"]["meta"] == {"plain": True}

    # A member of the dự án reads, cannot write.
    listed = client.get("/api/v1/docs", params={"business_project_id": bp}, headers=an).json()
    assert listed["can_edit"] is False and len(listed["docs"]) == 4
    assert 0 < listed["coverage"] < 1
    assert client.get(f"/api/v1/docs/{doc['id']}", headers=an).json()["can_edit"] is False
    denied = _upload(client, an, bp, "x.md", b"# x")
    assert denied.status_code == 403
    projects = client.get("/api/v1/docs/projects", headers=an).json()
    assert {p["id"]: p["docs"] for p in projects}[bp] == 4

    # Search: accent-free, best section first, its heading given.
    hits = client.get("/api/v1/docs/search", params={"q": "hoan tien"}, headers=an).json()
    assert hits[0]["document_id"] == doc["id"]
    assert hits[0]["heading"].endswith("Luồng hoàn tiền") and "idempotent" in hits[0]["snippet"]

    # The original, as uploaded; a PDF can be shown inline.
    original = client.get(
        f"/api/v1/docs/{pdf.json()['id']}/versions/1/original", params={"inline": 1}, headers=an
    )
    assert original.status_code == 200 and original.content.startswith(b"%PDF")
    assert original.headers["content-disposition"].startswith("inline")
    download = client.get(f"/api/v1/docs/{doc['id']}/versions/1/original", headers=an)
    assert download.headers["content-disposition"].startswith("attachment")
    assert "sandbox" in download.headers["content-security-policy"]

    # Edits are versions; a stale editor gets 409; the same text makes no new version.
    path = f"/api/v1/docs/{doc['id']}/content"
    v2 = client.put(path, json={"body": "# Kiến trúc\n\nBản 2", "base_version": 1}, headers=admin)
    assert v2.status_code == 200 and v2.json()["version"] == 2
    stale = client.put(path, json={"body": "# x", "base_version": 1}, headers=admin)
    assert stale.status_code == 409
    same = client.put(path, json={"body": "# Kiến trúc\n\nBản 2", "base_version": 2}, headers=admin)
    assert same.json()["version"] == 2
    restored = client.post(f"/api/v1/docs/{doc['id']}/versions/1/restore", headers=admin)
    assert restored.json()["version"] == 3 and "idempotent" in restored.json()["body"]
    versions = client.get(f"/api/v1/docs/{doc['id']}/versions", headers=an).json()
    assert [(v["number"], v["source"]) for v in versions] == [
        (3, "restore"),
        (2, "editor"),
        (1, "upload"),
    ]
    assert versions[0]["has_original"] is True
    old = client.get(f"/api/v1/docs/{doc['id']}/versions/2", headers=an).json()
    assert old["body"] == "# Kiến trúc\n\nBản 2"

    # Rename (search follows), archive, delete.
    client.patch(f"/api/v1/docs/{doc['id']}", json={"title": "Sơ đồ hệ thống"}, headers=admin)
    hits = client.get("/api/v1/docs/search", params={"q": "so do"}, headers=an).json()
    assert hits and hits[0]["document_id"] == doc["id"]
    # A reader may not delete; deleting needs no archiving first (docs/specs/29 §15).
    assert client.delete(f"/api/v1/docs/{doc['id']}", headers=an).status_code == 403
    extra = _upload(client, admin, bp, "nhap-sai.md", b"# Nhap sai\n\nImport nham.").json()
    assert client.delete(f"/api/v1/docs/{extra['id']}", headers=admin).status_code == 204
    assert client.get(f"/api/v1/docs/{extra['id']}", headers=admin).status_code == 404
    client.patch(f"/api/v1/docs/{doc['id']}", json={"archived": True}, headers=admin)
    archived = client.get("/api/v1/docs/search", params={"q": "so do"}, headers=an).json()
    assert doc["id"] not in [h["document_id"] for h in archived]
    assert client.delete(f"/api/v1/docs/{doc['id']}", headers=admin).status_code == 204
    left = db_session.scalars(
        select(ProjectDocumentVersion).where(ProjectDocumentVersion.document_id == doc["id"])
    ).all()
    assert left == []
    actions = {
        a.action for a in db_session.scalars(select(AuditLog).where(AuditLog.action.like("doc.%")))
    }
    assert {"doc.upload", "doc.edit", "doc.restore", "doc.update", "doc.delete"} <= actions


def test_templates_outsiders_and_refusals(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    admin = as_user(world.admin)
    meta = client.get("/api/v1/docs/meta", headers=admin).json()
    assert ".pdf" in meta["kinds"] and len(meta["templates"]) == 8
    tpl = meta["templates"][0]
    created = client.post(
        "/api/v1/docs",
        json={
            "business_project_id": bp,
            "title": tpl["title"],
            "category": tpl["category"],
            "body": tpl["body"],
            "template": tpl["key"],
        },
        headers=admin,
    )
    assert created.status_code == 201, created.text
    assert created.json()["current"]["source"] == "template"
    # Someone outside the dự án: it does not exist for them.
    db_session.execute(
        delete(ProjectGrant).where(
            ProjectGrant.business_project_id == bp, ProjectGrant.user_id == world.outsider.id
        )
    )
    db_session.commit()
    outsider = as_user(world.outsider)
    assert client.get(f"/api/v1/docs/{created.json()['id']}", headers=outsider).status_code == 404
    assert (
        client.get("/api/v1/docs/search", params={"q": "tong quan"}, headers=outsider).json() == []
    )
    assert _upload(client, admin, bp, "a.exe", b"MZ").status_code == 422
    assert _upload(client, admin, bp, "scan.pdf", b"%PDF-1.4 broken").status_code == 422
    assert _upload(client, admin, bp, "empty.md", b"").status_code == 422


def test_one_document_shared_by_several_projects(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """docs/specs/29 §17: an OMICX document made in BE, shared with FE and Mobile."""
    from app.models import BusinessProject

    be = world.project.business_project_id
    assert be is not None
    fe, mobile = BusinessProject(name="OMICX FE"), BusinessProject(name="OMICX Mobile")
    db_session.add_all([fe, mobile])
    db_session.flush()
    # The FE manager runs FE only; the outsider reads FE only.
    for user in (world.manager, world.outsider):
        db_session.execute(
            delete(ProjectGrant).where(
                ProjectGrant.business_project_id == be, ProjectGrant.user_id == user.id
            )
        )
    grant(db_session, world.manager, fe.id, "manage")
    grant(db_session, world.outsider, fe.id, "view")
    db_session.commit()
    admin, manager, outsider = as_user(world.admin), as_user(world.manager), as_user(world.outsider)

    image = client.post(
        "/api/v1/docs/assets",
        params={"business_project_id": be, "filename": "so-do.png"},
        content=b"\x89PNG\r\n\x1a\n" + b"\x00" * 32,
        headers={**admin, "Content-Type": "application/octet-stream"},
    ).json()
    doc = _upload(
        client,
        admin,
        be,
        "omicx.md",
        f"# OMICX\n\nWeb, mobile và API.\n\n{image['markdown']}\n".encode(),
    ).json()
    assert client.get(f"/api/v1/docs/{doc['id']}", headers=outsider).status_code == 404

    shared = client.put(
        f"/api/v1/docs/{doc['id']}/projects",
        json={"project_ids": [fe.id, mobile.id]},
        headers=admin,
    )
    assert shared.status_code == 200, shared.text
    body = shared.json()
    assert body["shared"][0]["id"] == be and body["shared"][0]["home"] is True
    assert {p["id"] for p in body["shared"]} == {be, fe.id, mobile.id} and body["projects"] == 3

    # A reader of FE sees it in FE: list, count, search, its image; not its home.
    seen = client.get(f"/api/v1/docs/{doc['id']}", headers=outsider).json()
    assert [p["id"] for p in seen["shared"]] == [fe.id] and seen["hidden_projects"] == 2
    assert seen["can_edit"] is False and seen["can_delete"] is False
    listed = client.get(
        "/api/v1/docs", params={"business_project_id": fe.id}, headers=outsider
    ).json()
    item = next(d for d in listed["docs"] if d["id"] == doc["id"])
    assert item["shared_from"] and item["projects"] == 3
    rows = {
        p["id"]: p["docs"] for p in client.get("/api/v1/docs/projects", headers=outsider).json()
    }
    assert rows[fe.id] == 1
    hits = client.get("/api/v1/docs/search", params={"q": "omicx"}, headers=outsider).json()
    assert hits and hits[0]["document_id"] == doc["id"] and hits[0]["business_project_id"] == fe.id
    assert client.get(f"/api/v1/docs/assets/{image['id']}", headers=outsider).status_code == 200

    # The FE manager edits it (one text everywhere), may not delete it, may not push it into a
    # dự án they do not run, may drop FE.
    assert seen["current"]["number"] == 1
    saved = client.put(
        f"/api/v1/docs/{doc['id']}/content",
        json={"body": "# OMICX\n\nSửa từ FE.", "base_version": 1},
        headers=manager,
    )
    assert saved.status_code == 200, saved.text
    assert client.delete(f"/api/v1/docs/{doc['id']}", headers=manager).status_code == 403
    other = BusinessProject(name="Khác")
    db_session.add(other)
    db_session.commit()
    pushed = client.put(
        f"/api/v1/docs/{doc['id']}/projects",
        json={"project_ids": [fe.id, other.id]},
        headers=manager,
    )
    assert pushed.status_code == 403
    dropped = client.put(
        f"/api/v1/docs/{doc['id']}/projects", json={"project_ids": []}, headers=manager
    )
    assert dropped.status_code == 200, dropped.text
    # Mobile, which the manager does not see, stayed shared.
    assert client.get(f"/api/v1/docs/{doc['id']}", headers=admin).json()["projects"] == 2
    assert client.get(f"/api/v1/docs/{doc['id']}", headers=outsider).status_code == 404
    assert client.get(f"/api/v1/docs/assets/{image['id']}", headers=outsider).status_code == 404


def test_new_document_for_several_projects_with_code_kinds_and_labels(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """docs/specs/29 §19: a document is made for several dự án at once; its code, kinds and
    labels are optional, shown with it, searchable and changed later."""
    from app.models import BusinessProject

    be = world.project.business_project_id
    assert be is not None
    fe, other = BusinessProject(name="OMICX FE"), BusinessProject(name="Khác")
    db_session.add_all([fe, other])
    db_session.flush()
    db_session.execute(
        delete(ProjectGrant).where(
            ProjectGrant.business_project_id == be, ProjectGrant.user_id == world.manager.id
        )
    )
    grant(db_session, world.manager, fe.id, "manage")
    db_session.commit()
    admin, manager = as_user(world.admin), as_user(world.manager)

    # Nothing optional given: a plain document, as before.
    plain = _upload(client, admin, be, "plain.md", b"# Plain\n\nNoi dung.").json()
    assert plain["code"] is None and plain["doc_types"] == [] and plain["tags"] == []
    assert plain["projects"] == 1 and plain["created_at"] and plain["updated_at"]

    made = client.post(
        "/api/v1/docs",
        json={
            "business_project_id": be,
            "title": "Đặc tả cuộc gọi",
            "body": "# Đặc tả\n\nLuồng gọi ra.",
            "project_ids": [fe.id, be, fe.id],
            "code": " OMICX-SRS-001 ",
            "doc_types": ["SRS", "srs", " Thiết kế "],
            "tags": ["#tổng đài", "callcenter"],
        },
        headers=admin,
    )
    assert made.status_code == 201, made.text
    doc = made.json()
    assert doc["code"] == "OMICX-SRS-001"
    assert doc["doc_types"] == ["SRS", "Thiết kế"] and doc["tags"] == ["tổng đài", "callcenter"]
    assert [p["id"] for p in doc["shared"]] == [be, fe.id] and doc["projects"] == 2
    # A document of FE too: its manager lists it there and finds it by label, kind or code.
    listed = client.get(
        "/api/v1/docs", params={"business_project_id": fe.id}, headers=manager
    ).json()
    item = next(d for d in listed["docs"] if d["id"] == doc["id"])
    assert item["code"] == "OMICX-SRS-001" and item["tags"] == ["tổng đài", "callcenter"]
    for q in ("callcenter", "tong dai", "thiet ke", "OMICX-SRS-001"):
        hits = client.get("/api/v1/docs/search", params={"q": q}, headers=manager).json()
        assert [h["document_id"] for h in hits] == [doc["id"]], q

    # An upload takes the same facts in its query.
    up = _upload(
        client,
        admin,
        be,
        "bien-ban.md",
        b"# Bien ban\n\nHop ngay 3.",
        project_ids=[fe.id],
        code="BB-01",
        doc_types=["Biên bản họp"],
        tags=["sprint 12", "callcenter"],
    )
    assert up.status_code == 201, up.text
    assert up.json()["projects"] == 2 and up.json()["doc_types"] == ["Biên bản họp"]

    # A code is one document's, whatever the letter case; a malformed one is refused.
    taken = _upload(client, admin, be, "x.md", b"# x", code="omicx-srs-001")
    assert taken.status_code == 409, taken.text
    assert _upload(client, admin, be, "x.md", b"# x", code="mã có dấu").status_code == 422
    assert _upload(client, admin, be, "x.md", b"# x", tags=["a" * 41]).status_code == 422
    # Not made for a dự án one does not run, nor one that one does not see.
    pushed = client.post(
        "/api/v1/docs",
        json={"business_project_id": fe.id, "title": "X", "body": "x", "project_ids": [other.id]},
        headers=manager,
    )
    assert pushed.status_code == 404
    grant(db_session, world.manager, other.id, "view")
    db_session.commit()
    pushed = client.post(
        "/api/v1/docs",
        json={"business_project_id": fe.id, "title": "X", "body": "x", "project_ids": [other.id]},
        headers=manager,
    )
    assert pushed.status_code == 403

    # Changed later: what is sent is set, what is left out stays; search follows.
    path = f"/api/v1/docs/{doc['id']}"
    assert client.patch(path, json={"code": "BB-01"}, headers=admin).status_code == 409
    kept = client.patch(path, json={"code": "omicx-srs-001", "pinned": True}, headers=admin)
    assert kept.status_code == 200 and kept.json()["tags"] == ["tổng đài", "callcenter"]
    patched = client.patch(
        path, json={"code": None, "doc_types": [], "tags": ["hotline"]}, headers=manager
    )
    assert patched.status_code == 200, patched.text
    after = client.get(path, headers=admin).json()
    assert after["code"] is None and after["doc_types"] == [] and after["tags"] == ["hotline"]
    assert after["updated_by"]["id"] == world.manager.id
    hits = client.get("/api/v1/docs/search", params={"q": "hotline"}, headers=admin).json()
    assert [h["document_id"] for h in hits] == [doc["id"]]
    gone = client.get("/api/v1/docs/search", params={"q": "tong dai"}, headers=admin).json()
    assert doc["id"] not in [h["document_id"] for h in gone]

    # The boxes suggest what is in use (most used first), then the kinds offered by default.
    labels = client.get("/api/v1/docs/labels", headers=admin).json()
    assert set(labels["tags"]) == {"callcenter", "hotline", "sprint 12"}
    assert labels["doc_types"][0] == "Biên bản họp" and "SRS" in labels["doc_types"]
    assert labels["doc_types"].count("Biên bản họp") == 1


def test_deleting_a_document_needs_docs_delete(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """2026-12-18: deleting cannot be undone, archiving can: DELETE /docs/{id} needs
    docs.delete (split off docs.archive, docs/specs/21 §18.3.8) over the home dự án besides
    docs.edit."""
    from tests.api.test_permission_sets_api import give

    bp = world.project.business_project_id
    assert bp is not None
    made = _upload(client, as_user(world.admin), bp, "ghi-chu.md", b"# Ghi chu\n\nNoi dung.")
    assert made.status_code == 201, made.text
    doc = made.json()
    give(db_session, world, world.binh, {"docs.view": "flag", "docs.edit": "all"})
    binh = as_user(world.binh)
    seen = client.get(f"/api/v1/docs/{doc['id']}", headers=binh).json()
    assert seen["can_edit"] is True and seen["can_delete"] is False
    got = client.delete(f"/api/v1/docs/{doc['id']}", headers=binh)
    assert got.status_code == 403 and "docs.delete" in got.json()["detail"]
    give(db_session, world, world.binh, {"docs.delete": "all"})
    assert client.delete(f"/api/v1/docs/{doc['id']}", headers=binh).status_code == 204
