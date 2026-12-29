"""The four-step import and the OMICX sheet (docs/specs/30b §11): what a preview says, the three
ways to treat a case already there, an import that is all or nothing, its undo, and a sheet
written out then read back."""

import csv
import io
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.testcases import service as tc
from app.testcases import sheets
from tests.api.conftest import World

API = "/api/v1"
HEAD = list(sheets.OMICX_COLUMNS)
# "Steps (Step)" is written Steps_Step.
_AT = {"_".join(h.replace("(", "").replace(")", "").split()): i for i, h in enumerate(HEAD)}


def _bp(world: World) -> int:
    bp = world.project.business_project_id
    assert bp is not None
    return bp


def _post(client: TestClient, h: dict[str, str], path: str, body: dict[str, Any]) -> Any:
    got = client.post(f"{API}{path}", json=body, headers=h)
    assert got.status_code in (200, 201), got.text
    return got.json()


def _get(client: TestClient, h: dict[str, str], path: str, **params: Any) -> Any:
    got = client.get(f"{API}{path}", params=params, headers=h)
    assert got.status_code == 200, got.text
    return got.json()


def _line(**cells: str) -> list[str]:
    row = [""] * len(HEAD)
    for name, value in cells.items():
        row[_AT[name]] = value
    return row


def _csv(rows: list[list[str]]) -> bytes:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def _read(client: TestClient, h: dict[str, str], bp: int, data: bytes) -> dict[str, Any]:
    got = client.post(
        f"{API}/testcases/import/read-file",
        params={"business_project_id": bp, "filename": "omicx.csv"},
        content=data,
        headers=h,
    )
    assert got.status_code == 200, got.text
    [sheet] = got.json()["sheets"]
    return dict(sheet)


def _body(bp: int, sheet: dict[str, Any], **more: Any) -> dict[str, Any]:
    kept = {k: sheet[k] for k in ("name", "header_row", "mapping", "rows")}
    return {"business_project_id": bp, "file_name": "omicx.csv", "sheet": {**kept, **more}}


def _cases(client: TestClient, h: dict[str, str], bp: int, suite_id: int) -> list[dict[str, Any]]:
    listed = _get(client, h, "/testcases", business_project_id=bp, suite_id=suite_id, limit=500)
    return list(listed["items"])


def _seed(client: TestClient, h: dict[str, str], bp: int, name: str) -> dict[str, Any]:
    """A suite with section "Cũ" holding three cases."""
    suite = _post(client, h, "/testcases/suites", {"business_project_id": bp, "name": name})
    old = _post(client, h, "/testcases/sections", {"suite_id": suite["id"], "name": "Cũ"})
    made = [
        _post(
            client,
            h,
            "/testcases",
            {
                "suite_id": suite["id"],
                "section_id": old["id"],
                "title": f"Ca cũ {n}",
                "steps": "Mở trang",
                "expected": "Thấy trang",
            },
        )
        for n in (1, 2, 3)
    ]
    return {"suite": suite, "section": old, "cases": made}


SIMPLE = {"case_id": 0, "section": 1, "title": 2, "steps": 3, "expected": 4}


def _six(seed: dict[str, Any]) -> dict[str, Any]:
    """Three cases already there (one by its key, two by section and title) and three new."""
    first = seed["cases"][0]
    rows = [
        ["ID", "Section", "Title", "Steps", "Expected Result"],
        [first["key"], "Cũ", "Ca cũ 1 đổi tên", "Mở trang", "Kết quả mới"],
        ["", "Cũ", "Ca cũ 2", "Mở trang", "Kết quả mới"],
        ["", "cũ", "ca cũ 3", "Mở trang", "Kết quả mới"],
        ["", "Mới > Sâu", "Ca mới 1", "Mở trang", "Thấy trang"],
        ["", "Mới > Sâu", "Ca mới 2", "Mở trang", "Thấy trang"],
        ["", "Mới", "Ca mới 3", "Mở trang", "Thấy trang"],
    ]
    return {"name": "Sheet1", "header_row": 0, "mapping": SIMPLE, "rows": rows}


def test_an_omicx_file_goes_through_the_four_steps(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp, admin, an = _bp(world), as_user(world.admin), as_user(world.an)
    suite = _post(client, admin, "/testcases/suites", {"business_project_id": bp, "name": "Nhập"})
    deep = "Thêm mới > Validate"
    data = _csv(
        [
            HEAD,
            _line(
                ID="TC-1",
                Section=deep,
                References="R8, OMX-12",
                Title="Đăng nhập đúng",
                Priority="Critical",
                Steps_Step="1. Mở trang",
                Steps_Expected_Result="Hiện form",
                Type="Functional",
                Created_By="Ai đó",
            ),
            _line(Steps_Step="2. Nhập mật khẩu"),
            _line(Steps_Step="3. Bấm Đăng nhập", Steps_Expected_Result="Vào trang chủ"),
            _line(
                Section=f"{deep} > Sâu",
                Title="Sai mật khẩu",
                Priority="High",
                Steps_Step="1. Nhập sai",
                Steps_Expected_Result="Báo lỗi",
            ),
            _line(Section=deep, Title="Thiếu kết quả", Steps_Step="1. Mở trang"),
            _line(Priority="High"),
        ]
    )
    # Step 1 and 2: the file is read (accents and all), every column is matched or known.
    sheet = _read(client, admin, bp, data)
    assert sheet["encoding"] == "utf-8" and sheet["delimiter"] == ","
    assert sheet["rows"][1][HEAD.index("Title")] == "Đăng nhập đúng"
    matched = set(sheet["mapping"].values()) | set(sheet["left_out"])
    assert matched == set(range(len(HEAD)))
    assert sheet["left_out"] == [3, 6, 7, 13, 14, 16, 17]
    db_session.commit()

    # Step 4: what would happen, and nothing written yet.
    body = _body(bp, sheet, suite_id=suite["id"], template="steps")
    refused = client.post(f"{API}/testcases/import/preview", json=body, headers=an)
    assert refused.status_code in (403, 404)
    seen = _post(client, admin, "/testcases/import/preview", body)
    assert [(r["row"], r["action"]) for r in seen["rows"]] == [
        (2, "new"),
        (5, "new"),
        (6, "error"),
        (7, "error"),
    ]
    assert seen["rows"][0]["steps"] == 3 and seen["rows"][0]["priority"] == "critical"
    assert seen["rows"][2]["errors"] == ["thiếu kết quả mong đợi"]
    assert seen["rows"][3]["errors"] == ["thiếu tiêu đề"]
    assert seen["counts"] == {"new": 2, "update": 0, "same": 0, "skip": 0, "error": 2}
    assert seen["new_sections"] == ["Thêm mới", deep, f"{deep} > Sâu"]
    assert _cases(client, admin, bp, suite["id"]) == []

    # A case in error still ticked: the whole import is refused, nothing made.
    locked = client.post(f"{API}/testcases/import/run", json=body, headers=admin)
    assert locked.status_code == 422 and "ca lỗi" in locked.json()["detail"]
    assert _cases(client, admin, bp, suite["id"]) == []
    tree = _get(client, admin, "/testcases/tree", business_project_id=bp)
    assert next(s for s in tree["suites"] if s["id"] == suite["id"])["sections"] == []

    # Unticked: the rest goes in, as drafts made by an import, in sections made on the way.
    done = _post(
        client,
        admin,
        "/testcases/import/run",
        {**body, "sheet": {**body["sheet"], "skip_rows": [6, 7]}},
    )
    assert (done["created"], done["updated"], done["sections"]) == (2, 0, 3)
    assert done["op_id"] and len(done["case_ids"]) == 2
    made = {c["title"]: c for c in _cases(client, admin, bp, suite["id"])}
    one = made["Đăng nhập đúng"]
    assert one["status"] == "draft" and one["origin"] == "import" and one["template"] == "steps"
    assert one["refs"] == ["R8"] and one["jira_keys"] == ["OMX-12"]
    assert one["code"] == "TC-1" and one["priority"] == "critical"
    tree = _get(client, admin, "/testcases/tree", business_project_id=bp)
    paths = [
        s["path"] for s in next(x for x in tree["suites"] if x["id"] == suite["id"])["sections"]
    ]
    assert paths == ["Thêm mới", deep, f"{deep} > Sâu"]
    detail = _get(client, admin, f"/testcases/{one['id']}")
    assert [s["content"] for s in detail["steps_list"]] == [
        "Mở trang",
        "Nhập mật khẩu",
        "Bấm Đăng nhập",
    ]


@pytest.mark.parametrize(
    ("policy", "counts", "total", "changed"),
    [
        ("update", {"new": 3, "update": 3, "same": 0, "skip": 0, "error": 0}, 6, 3),
        ("skip", {"new": 3, "update": 0, "same": 0, "skip": 3, "error": 0}, 6, 0),
        ("create", {"new": 6, "update": 0, "same": 0, "skip": 0, "error": 0}, 9, 0),
    ],
)
def test_a_case_already_there_is_updated_skipped_or_made_again(
    client: TestClient,
    world: World,
    as_user: Any,
    policy: str,
    counts: dict[str, int],
    total: int,
    changed: int,
) -> None:
    bp, admin = _bp(world), as_user(world.admin)
    seed = _seed(client, admin, bp, f"Trùng {policy}")
    suite_id = seed["suite"]["id"]
    body = _body(bp, _six(seed), suite_id=suite_id, template="text", duplicates=policy)
    seen = _post(client, admin, "/testcases/import/preview", body)
    assert seen["counts"] == counts
    assert [r["key"] for r in seen["rows"][:3]] == [c["key"] for c in seed["cases"]]
    done = _post(client, admin, "/testcases/import/run", body)
    assert (done["created"], done["updated"]) == (counts["new"], counts["update"])
    after = _cases(client, admin, bp, suite_id)
    assert len(after) == total
    old = {c["id"]: c for c in after if c["id"] in {x["id"] for x in seed["cases"]}}
    assert len(old) == 3  # the cases there keep their keys whatever the policy
    assert sum(1 for c in old.values() if c["revision"] > 1) == changed
    if policy == "update":
        assert old[seed["cases"][0]["id"]]["title"] == "Ca cũ 1 đổi tên"
    # The same sheet again: with "update" nothing differs any more.
    if policy == "update":
        again = _post(client, admin, "/testcases/import/preview", body)
        assert again["counts"]["same"] == 6 and again["counts"]["new"] == 0


def test_an_import_that_fails_midway_writes_nothing(
    client: TestClient,
    world: World,
    as_user: Any,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bp, admin = _bp(world), as_user(world.admin)
    seed = _seed(client, admin, bp, "Giữa chừng")
    suite_id = seed["suite"]["id"]
    db_session.commit()
    real, calls = tc.create, {"n": 0}

    def breaks(*args: Any, **kw: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            raise tc.FieldError("hỏng giữa chừng")
        return real(*args, **kw)

    monkeypatch.setattr(tc, "create", breaks)
    body = _body(bp, _six(seed), suite_id=suite_id, template="text")
    failed = client.post(f"{API}/testcases/import/run", json=body, headers=admin)
    assert failed.status_code == 422 and "hỏng giữa chừng" in failed.json()["detail"]
    monkeypatch.setattr(tc, "create", real)
    after = _cases(client, admin, bp, suite_id)
    assert len(after) == 3 and all(c["revision"] == 1 for c in after)
    tree = _get(client, admin, "/testcases/tree", business_project_id=bp)
    sections = next(s for s in tree["suites"] if s["id"] == suite_id)["sections"]
    assert [s["path"] for s in sections] == ["Cũ"]


def test_an_import_is_undone_and_its_keys_are_not_given_again(
    client: TestClient, world: World, as_user: Any
) -> None:
    bp, admin = _bp(world), as_user(world.admin)
    seed = _seed(client, admin, bp, "Hoàn tác")
    suite_id = seed["suite"]["id"]
    body = _body(bp, _six(seed), suite_id=suite_id, template="text")
    done = _post(client, admin, "/testcases/import/run", body)
    assert (done["created"], done["updated"], done["sections"]) == (3, 3, 2)
    after = {c["title"]: c for c in _cases(client, admin, bp, suite_id)}
    held = after["Ca mới 3"]["id"]
    # One of the new cases is already in a test run: the undo leaves it (and its section).
    _post(
        client,
        admin,
        "/testcases/runs",
        {"business_project_id": bp, "selection": {"case_ids": [held]}},
    )
    undone = _post(client, admin, f"/testcases/bulk-ops/{done['op_id']}/undo", {})
    assert (undone["restored"], undone["deleted"]) == (3, 2)
    [skipped] = undone["skipped"]
    assert skipped["case_id"] == held and "test run" in skipped["reason"]
    back = {c["id"]: c for c in _cases(client, admin, bp, suite_id)}
    assert set(back) == {c["id"] for c in seed["cases"]} | {held}
    for c in seed["cases"]:
        assert back[c["id"]]["title"] == c["title"]
    assert _get(client, admin, f"/testcases/{seed['cases'][1]['id']}")["expected"] == "Thấy trang"
    tree = _get(client, admin, "/testcases/tree", business_project_id=bp)
    sections = next(s for s in tree["suites"] if s["id"] == suite_id)["sections"]
    assert [s["path"] for s in sections] == ["Cũ", "Mới"]  # "Mới > Sâu" went with its cases
    twice = client.post(f"{API}/testcases/bulk-ops/{done['op_id']}/undo", headers=admin)
    assert twice.status_code == 409
    # A key taken back is never given to another case.
    fresh = _post(client, admin, "/testcases", {"suite_id": suite_id, "title": "Ca sau hoàn tác"})
    assert fresh["id"] > max(done["case_ids"])


def test_a_sheet_written_out_is_read_back_without_a_column_in_error(
    client: TestClient, world: World, as_user: Any
) -> None:
    bp, admin = _bp(world), as_user(world.admin)
    seed = _seed(client, admin, bp, "Vòng khép kín")
    suite_id = seed["suite"]["id"]
    _post(
        client,
        admin,
        "/testcases",
        {
            "suite_id": suite_id,
            "section_id": seed["section"]["id"],
            "title": "=SUM(1) có bước",
            "template": "steps",
            "steps_list": [
                {"content": "Mở trang", "expected": "Hiện form"},
                {"content": "Bấm nút", "expected": "Xong"},
            ],
        },
    )
    for fmt, shape in (("omicx", "steps"), ("omicx", "text"), ("omicx-xlsx", "steps")):
        out = client.post(
            f"{API}/testcases/export",
            json={"business_project_id": bp, "suite_id": suite_id, "format": fmt, "shape": shape},
            headers=admin,
        )
        assert out.status_code == 200, out.text
        name = "back.csv" if fmt == "omicx" else "back.xlsx"
        if fmt == "omicx":
            assert out.content.startswith(b"\xef\xbb\xbf") and b"'=SUM(1)" in out.content
        read = client.post(
            f"{API}/testcases/import/read-file",
            params={"business_project_id": bp, "filename": name},
            content=out.content,
            headers=admin,
        )
        assert read.status_code == 200, read.text
        [sheet] = read.json()["sheets"]
        assert sheet["rows"][0] == HEAD
        assert set(sheet["mapping"].values()) | set(sheet["left_out"]) == set(range(len(HEAD)))
        body = _body(bp, sheet, suite_id=suite_id, template=shape)
        seen = _post(client, admin, "/testcases/import/preview", body)
        assert seen["counts"]["error"] == 0 and seen["counts"]["new"] == 0, seen
        assert len(seen["rows"]) == 4 and seen["unknown"] == {} and seen["new_sections"] == []
        assert {r["title"] for r in seen["rows"]} >= {"=SUM(1) có bước", "Ca cũ 1"}
    # Only the ticked cases.
    one = seed["cases"][0]["id"]
    ticked = client.post(
        f"{API}/testcases/export",
        json={"business_project_id": bp, "ids": [one], "format": "omicx"},
        headers=admin,
    )
    assert ticked.status_code == 200
    [only] = sheets.read_csv(ticked.content)
    assert len(only.rows) == 2 and only.rows[1][0] == f"C{one}"
