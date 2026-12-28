"""docs/specs/38 §12 (phản ánh #12, #13, đợt 2): an uploaded document is approved with the import
it came in, and the file given is the file kept."""

import hashlib
import io
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.routers.docstudio import _documents_follow
from app.api.security import load_principal
from app.config import Settings
from app.docstudio import shelf
from app.docstudio.docx import to_docx
from app.models import BizDoc, BizImport, BizSettings, BizSource, BizSourceVersion, BizVersion
from tests.api.conftest import FakeQueue, World, grant
from tests.api.test_docstudio import give
from tests.api.test_docstudio_sources import run_plain, send
from tests.api.test_project_docs import _pdf
from tests.docstudio.test_word_pictures import p, pic, t, word

pytestmark = pytest.mark.integration
API = "/api/v1/docstudio"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def bp(world: World, db_session: Session) -> int:
    bp_id = world.project.business_project_id
    assert bp_id is not None
    for person in (world.an, world.binh):
        grant(db_session, person, bp_id)
    keys = ("use", "draft", "source_add", "source_edit", "node_add", "import_delete")
    give(db_session, world.an, {f"docstudio.{k}": "all" for k in keys})
    db_session.commit()
    return bp_id


def upload(
    client: TestClient, bp: int, by: dict[str, str], name: str, data: bytes, **at: Any
) -> Any:
    got = client.post(
        f"{API}/{bp}/sources/upload",
        params={"type": "doc", "filename": name, **at},
        content=data,
        headers=by,
    )
    assert got.status_code == 201, got.text
    return got.json()


def approved_docs(client: TestClient, bp: int, by: dict[str, str]) -> list[dict[str, Any]]:
    return list(client.get(f"{API}/{bp}/docs?status=approved", headers=by).json())


def versions(db: Session, bp: int) -> int:
    db.expire_all()
    return int(
        db.scalar(
            select(func.count()).select_from(BizVersion).where(BizVersion.business_project_id == bp)
        )
        or 0
    )


def test_a_brd_of_an_import_is_approved_with_the_import(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    """#13: marked as a BRD when it is added, hung at a function; the import approved, it is an
    approved document of the library at that function, with nothing more to press."""
    an, admin = as_user(world.an), as_user(world.admin)
    module = client.post(f"{API}/{bp}/nodes", json={"name": "Tài khoản"}, headers=an).json()
    function = client.post(
        f"{API}/{bp}/nodes", json={"name": "Đăng nhập", "parent_id": module["id"]}, headers=an
    ).json()
    place = {"place": "node", "node_id": function["id"]}
    file = to_docx("Sai 5 lần thì khoá 15 phút", "BRD")
    brd = upload(client, bp, an, "BRD đăng nhập.docx", file, **place)
    note = upload(client, bp, an, "Ghi chú họp.md", b"Hop ngay 3: chot khoa 15 phut", **place)
    made = client.post(
        f"{API}/sources/{brd['id']}/document", json={"kind": "brd", "submit": True}, headers=an
    )
    assert made.status_code == 201, made.text
    doc = made.json()
    assert doc["status"] == "review"
    before = versions(db_session, bp)  # adding to the library made no version of the knowledge

    pushed = client.post(f"{API}/{bp}/push", json=place, headers=an)
    assert pushed.status_code == 201, pushed.text
    import_id = pushed.json()["import_id"]
    at = f"{API}/imports/{import_id}"
    assert approved_docs(client, bp, an) == []  # queued: nothing in the library
    assert run_plain(db_session, import_id) == "ready"
    seen = client.get(at, headers=an).json()
    by_source = {s["source_id"]: s["documents"] for s in seen["documents"]}
    assert [d["status"] for d in by_source[brd["id"]]] == ["review"]
    assert by_source[note["id"]] == []  # a source of the knowledge only
    for n, item in enumerate(seen["items"]):
        if item.get("held"):  # 38 §6: a whole file is named before it goes in
            named = client.patch(f"{at}/items/{item['id']}", json={"title": f"Mục {n}"}, headers=an)
            assert named.status_code == 200, named.text
    assert approved_docs(client, bp, an) == []  # preview
    assert send(client, import_id, an) == 200
    assert approved_docs(client, bp, an) == []  # waiting for the approver
    # Somebody without the right to approve the import changes nothing.
    assert client.post(f"{at}/approve", json={}, headers=an).status_code == 403
    db_session.rollback()
    assert approved_docs(client, bp, an) == []

    done = client.post(f"{at}/approve", json={}, headers=admin)
    assert done.status_code == 200, done.text
    after = {s["source_id"]: s["documents"] for s in done.json()["documents"]}
    assert [(d["id"], d["status"]) for d in after[brd["id"]]] == [(doc["id"], "approved")]
    assert after[note["id"]] == []
    (listed,) = approved_docs(client, bp, an)
    assert (listed["id"], listed["kind"], listed["imported"]) == (doc["id"], "brd", True)
    assert listed["scope"] == [function["key"]] and listed["approved_by"]
    assert listed["base_version"] == done.json()["applied_version"]
    assert versions(db_session, bp) == before + 1  # the import's own, and no other
    # The file is the file given; the source left as a source is no document.
    assert client.get(f"{API}/docs/{doc['id']}/export?format=docx", headers=an).content == file
    row = client.get(f"{API}/sources/{note['id']}", headers=an).json()
    assert row["status"] == "in_kb" and row["documents"] == []
    # Added afterwards by hand: sent to the approver, and the knowledge is not touched.
    later = client.post(
        f"{API}/sources/{note['id']}/document", json={"kind": "srs", "submit": True}, headers=an
    )
    assert later.status_code == 201 and later.json()["status"] == "review"
    assert versions(db_session, bp) == before + 1
    assert len(approved_docs(client, bp, an)) == 1


def _taken(
    db: Session, world: World, bp: int, *, status: str = "review", at: int | None = None
) -> tuple[BizImport, BizSource, BizSourceVersion, BizDoc]:
    """An import that just went into the knowledge, holding one uploaded file that An sent to be
    approved as a BRD."""
    now = datetime.now(UTC)
    row = BizImport(
        business_project_id=bp,
        status="applied",
        input={},
        applied_version=4,
        requested_by=world.an.id,
        requested_at=now,
    )
    source = BizSource(business_project_id=bp, place="common", type="doc", name="BRD.docx")
    db.add_all([row, source])
    db.flush()
    version = BizSourceVersion(
        source_id=source.id,
        number=1,
        state="ready",
        text="# BRD",
        chars=5,
        import_id=row.id,
        created_by=world.an.id,
    )
    db.add(version)
    db.flush()
    row.items = went_in(version)
    doc = shelf.draft(
        db, source, version, "# BRD", kind="brd", title=None, scope=[], base=None, by=world.an.id
    )
    doc.status = status
    doc.submitted_by = world.an.id if status == "review" else None
    db.flush()
    return row, source, version, doc


def went_in(version: BizSourceVersion) -> list[dict[str, Any]]:
    """What an import holds of a file once approved: one item of it, put into the knowledge."""
    return [{"decision": "approve", "stage": "applied", "source": {"version": version.id}}]


def test_only_who_may_approve_the_document_approves_it_with_the_import(
    world: World, db_session: Session, settings: Settings, bp: int
) -> None:
    """The approval of documents is not walked around: without the right, or of one's own file,
    the document goes on waiting; a draft was sent to nobody and stays one."""

    def follow(user: Any, row: BizImport) -> None:
        _documents_follow(db_session, settings, load_principal(db_session, user.id, settings), row)
        db_session.flush()

    # Bình approves imports, not documents.
    give(db_session, world.binh, {"docstudio.use": "all", "docstudio.approve": "all"})
    row, _, _, doc = _taken(db_session, world, bp)
    follow(world.binh, row)
    assert doc.status == "review" and doc.approved_by is None
    # With the right to approve documents, somebody else's file is approved.
    give(db_session, world.binh, {"docstudio.doc_approve": "all"})
    follow(world.binh, row)
    db_session.refresh(doc)
    assert [doc.status, doc.approved_by, doc.base_version] == ["approved", world.binh.id, 4]
    # An holds both rights and uploaded the file: not their own, unless the dự án lets them.
    give(db_session, world.an, {"docstudio.approve": "all", "docstudio.doc_approve": "all"})
    row, _, _, own = _taken(db_session, world, bp)
    follow(world.an, row)
    assert own.status == "review"
    db_session.merge(BizSettings(business_project_id=bp, self_approve=True))
    db_session.flush()
    follow(world.an, row)
    assert (own.status, own.approved_by) == ("approved", world.an.id)
    # A draft is nobody's to approve yet.
    row, _, _, kept = _taken(db_session, world, bp, status="draft")
    follow(world.binh, row)
    assert kept.status == "draft"
    # A file of which nothing was put into the knowledge was approved by nobody.
    row, _, file, left = _taken(db_session, world, bp)
    row.items = [{**went_in(file)[0], "decision": "skip"}]
    follow(world.binh, row)
    assert left.status == "review"


def test_the_newer_file_of_an_approved_document_takes_its_place_with_its_import(
    world: World, db_session: Session, settings: Settings, bp: int
) -> None:
    """1.4.5: "Thay bản mới" on a file that is a document. Until its import is approved the
    library holds the approved file; then the new one stands in its place."""
    give(db_session, world.binh, {"docstudio.approve": "all", "docstudio.doc_approve": "all"})
    binh = load_principal(db_session, world.binh.id, settings)
    row, source, first, old = _taken(db_session, world, bp)
    _documents_follow(db_session, settings, binh, row)
    assert old.status == "approved"
    # A new file is uploaded: it is a version of the source, and no document of the library.
    second = BizSourceVersion(
        source_id=source.id,
        number=2,
        state="ready",
        text="# BRD 2",
        chars=7,
        created_by=world.an.id,
    )
    db_session.add(second)
    db_session.flush()
    held = shelf.standing(db_session, source.id)
    assert [(d.id, d.source_version_id) for d in held] == [(old.id, first.id)]
    # Its import goes into the knowledge.
    again = BizImport(
        business_project_id=bp,
        status="applied",
        input={},
        applied_version=5,
        requested_by=world.an.id,
        requested_at=datetime.now(UTC),
    )
    db_session.add(again)
    db_session.flush()
    second.import_id, again.items = again.id, went_in(second)
    _documents_follow(db_session, settings, binh, again)
    db_session.flush()
    (new,) = shelf.standing(db_session, source.id)
    assert (new.source_version_id, new.status, new.kind) == (second.id, "approved", "brd")
    assert (new.revision_of, old.replaced_by, new.title) == (old.id, new.id, old.title)
    assert new.base_version == 5 and new.requested_by == world.an.id
    # Approved by somebody who may not approve documents, it would have waited instead.
    third = BizSourceVersion(
        source_id=source.id,
        number=3,
        state="ready",
        text="# BRD 3",
        chars=7,
        created_by=world.an.id,
    )
    last = BizImport(
        business_project_id=bp,
        status="applied",
        input={},
        applied_version=6,
        requested_by=world.an.id,
        requested_at=datetime.now(UTC),
    )
    db_session.add_all([third, last])
    db_session.flush()
    third.import_id, last.items = last.id, went_in(third)
    give(db_session, world.an, {"docstudio.approve": "all"})
    _documents_follow(db_session, settings, load_principal(db_session, world.an.id, settings), last)
    db_session.flush()
    waiting = db_session.scalar(select(BizDoc).where(BizDoc.source_version_id == third.id))
    assert waiting is not None and waiting.status == "review"
    assert new.replaced_by is None  # what is approved holds until the new one is approved
    # While that one waits, a still newer file makes no second document of the kind.
    fourth = BizSourceVersion(
        source_id=source.id,
        number=4,
        state="ready",
        text="# BRD 4",
        chars=7,
        created_by=world.an.id,
    )
    more = BizImport(
        business_project_id=bp,
        status="applied",
        input={},
        applied_version=7,
        requested_by=world.an.id,
        requested_at=datetime.now(UTC),
    )
    db_session.add_all([fourth, more])
    db_session.flush()
    fourth.import_id, more.items = more.id, went_in(fourth)
    _documents_follow(db_session, settings, binh, more)
    db_session.flush()
    assert db_session.scalar(select(BizDoc).where(BizDoc.source_version_id == fourth.id)) is None
    assert waiting.status == "review" and new.replaced_by is None


# -- #12: the file given is the file kept -------------------------------------------------------


def _sheet() -> bytes:
    book = Workbook()
    sheet = book.create_sheet("Quy tắc", 0)
    sheet.append(["Mã", "Quy tắc"])
    sheet.append(["R1", "Sai 5 lần thì khoá"])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_every_kind_of_file_comes_back_byte_for_byte(
    client: TestClient, world: World, as_user: Any, queue: FakeQueue, bp: int
) -> None:
    an = as_user(world.an)
    shots = {f"{n}.png": PNG + bytes([n]) for n in (1, 2, 3)}
    table = f"<w:tbl><w:tr><w:tc>{t('Mã')}</w:tc><w:tc>{t('Quy tắc')}</w:tc></w:tr></w:tbl>"
    body = t("Sơ đồ") + p(pic("r1")) + table + p(pic("r2")) + t("Mockup") + p(pic("r3"))
    files = {
        "BRD có hình.docx": word(body, shots),
        "BRD.pdf": _pdf("Sai 5 lan thi khoa"),
        "Bang gia.xlsx": _sheet(),
        "Ghi chu.md": "# Ghi chú\n\n- Sai 5 lần thì khoá\n".encode(),
        "Ghi chu.txt": "Dòng 1\n  Dòng 2 thụt vào\n".encode(),
    }
    before = len(queue.jobs)
    for name, data in files.items():
        source = upload(client, bp, an, name, data)
        at = f"{API}/source-versions/{source['version_id']}"
        seen = client.get(at, headers=an).json()
        assert seen["meta"]["original"] is True and seen["meta"]["size"] == len(data), name
        assert seen["meta"]["sha256"] == hashlib.sha256(data).hexdigest(), name
        got = client.get(f"{at}/original", headers=an)
        assert got.status_code == 200 and got.content == data, name
        assert got.headers["content-disposition"].startswith("attachment"), name
        if name.endswith(".docx"):  # the three pictures and the table, in the order of the file
            text = seen["text"]
            marks = [text.index(f"asset:{n}") for n in (1, 2, 3)]
            assert marks == sorted(marks) and marks[0] < text.index("| Mã |") < marks[1]
            for n, shot in enumerate(shots.values(), start=1):
                assert client.get(f"{at}/assets/{n}", headers=an).content == shot
        if name.endswith(".pdf"):  # the file itself in the browser's reader
            shown = client.get(f"{at}/original?view=true", headers=an)
            assert shown.content == data
            assert shown.headers["content-disposition"].startswith("inline")
        if name.endswith((".md", ".txt")):  # word for word
            assert seen["text"] == data.decode().strip(), name
    # No place was asked of a model, so nothing was queued for one.
    assert not [j for j in queue.jobs[before:] if j[0] == "app.docstudio.reading.source_job"]


def test_a_new_file_keeps_the_one_before_and_ends_the_warning(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    """A file uploaded before originals were kept has its text only; "Thay bản mới" gives the
    source a file, and the version before stays in its history."""
    an = as_user(world.an)
    source = BizSource(business_project_id=bp, place="common", type="doc", name="BRD cũ.docx")
    db_session.add(source)
    db_session.flush()
    db_session.add(
        BizSourceVersion(
            source_id=source.id,
            number=1,
            state="ready",
            text="# BRD",
            chars=5,
            meta={"file": "BRD cũ.docx"},
        )
    )
    db_session.commit()
    listed = client.get(f"{API}/{bp}/library/text-only", headers=an).json()
    assert [s["id"] for s in listed] == [source.id]
    first = to_docx("Bản có hình", "BRD")
    one = client.post(
        f"{API}/sources/{source.id}/versions/upload?filename=BRD.docx", content=first, headers=an
    )
    assert one.status_code == 201, one.text
    assert client.get(f"{API}/{bp}/library/text-only", headers=an).json() == []
    row = client.get(f"{API}/sources/{source.id}", headers=an).json()
    assert row["no_original"] is False and [v["number"] for v in row["versions"]] == [2, 1]
    second = to_docx("Bản sửa", "BRD")
    two = client.post(
        f"{API}/sources/{source.id}/versions/upload?filename=BRD.docx", content=second, headers=an
    )
    assert two.status_code == 201, two.text
    at = f"{API}/source-versions"
    assert client.get(f"{at}/{one.json()['version_id']}/original", headers=an).content == first
    assert client.get(f"{at}/{two.json()['version_id']}/original", headers=an).content == second


def test_a_file_too_large_or_of_another_kind_is_refused_with_the_reason(
    client: TestClient, world: World, as_user: Any, bp: int
) -> None:
    an = as_user(world.an)
    at = f"{API}/{bp}/sources/upload"
    large = client.post(
        at,
        params={"type": "doc", "filename": "Lớn.md"},
        content=b"a" * (10 * 1024 * 1024 + 1),
        headers=an,
    )
    assert large.status_code == 413
    assert "Lớn.md" in large.json()["detail"] and "10 MB" in large.json()["detail"]
    wrong = client.post(
        at, params={"type": "doc", "filename": "chay.exe"}, content=b"MZ", headers=an
    )
    assert wrong.status_code == 422 and ".docx" in wrong.json()["detail"]
