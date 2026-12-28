"""The matrix and the numbers counted from it (docs/specs/38 §7)."""

import csv
import io
from typing import Any

from app.docstudio import exports, kb, trace

PLACE = "tai-khoan/dang-nhap"


def _items() -> list[dict[str, Any]]:
    return [
        kb.make_item(kind="module", key="tai-khoan", title="Tài khoản"),
        kb.make_item(kind="function", key=PLACE, title="Đăng nhập"),
        kb.make_item(kind="rule", key=f"{PLACE}/r-r1", title="Khoá", code="R1"),
        kb.make_item(kind="rule", key=f"{PLACE}/r-ac-1", title="Mở", code="AC-1"),
        kb.make_item(kind="function", key="tai-khoan/dang-xuat", title="Đăng xuất"),
    ]


def _set(items: list[dict[str, Any]], *cases: list[str]) -> dict[str, Any]:
    keys = {r for refs in cases for r in refs}
    return {
        "id": 3,
        "kind": "testcases",
        "title": "Bộ",
        "status": "draft",
        "refs": {i["key"]: i["hash"] for i in items if i["key"] in keys},
        "cases": [{"id": n, "refs": refs} for n, refs in enumerate(cases, start=1)],
    }


def test_a_place_counts_the_cases_inside_it_each_once() -> None:
    items = _items()
    r1, ac = f"{PLACE}/r-r1", f"{PLACE}/r-ac-1"
    rows = {r["key"]: r for r in trace.matrix(items, [_set(items, [r1], [r1, ac], [ac])])}
    assert [rows[k]["cases"] for k in ("tai-khoan", PLACE, r1, ac)] == [3, 3, 2, 2]
    assert rows["tai-khoan"]["testcases"][0]["cases"] == 3
    assert rows["tai-khoan"]["covered"] == rows["tai-khoan"]["rules"] == 2
    assert rows["tai-khoan"]["linked"] is None and rows["tai-khoan/dang-xuat"]["cases"] == 0


def test_the_totals_are_the_rows_shown() -> None:
    items = _items()
    rows = trace.matrix(items, [_set(items, [f"{PLACE}/r-r1"])])
    totals = trace.totals(rows)
    assert (totals["rules"], totals["covered"], totals["gaps"]) == (2, 1, 1)
    assert (totals["ac"], totals["ac_covered"], totals["gaps_ac"]) == (1, 0, 1)
    assert (totals["functions"], totals["no_testcases"], totals["no_brd"]) == (2, 1, 2)
    assert [r["code"] for r in trace.select(rows, show="gaps")] == ["AC-1"]
    assert trace.totals(rows, "khac")["rules"] == 0
    assert [r["title"] for r in rows] == ["Tài khoản", "Đăng nhập", "Mở", "Khoá", "Đăng xuất"]


def test_cases_of_testcase_cover_and_bring_results() -> None:
    items = _items()
    r1 = f"{PLACE}/r-r1"
    linked = [
        {"id": 9, "refs": [r1, "bo-roi"], "status": "failed", "bugs": ["AB-1"]},
        {"id": 10, "refs": [r1], "status": "passed", "bugs": []},
    ]
    rows = {r["key"]: r for r in trace.matrix(items, [], linked)}
    top = rows["tai-khoan"]
    assert (top["linked"], top["results"], top["bugs"]) == (2, {"failed": 1, "passed": 1}, ["AB-1"])
    assert rows[r1]["covered"] == 1 and trace.SHOWS["bugs"](top)


def test_a_changed_rule_marks_its_places_too() -> None:
    items = _items()
    doc = _set(items, [f"{PLACE}/r-r1"])
    doc["refs"][f"{PLACE}/r-r1"] = "cu"
    rows = {r["key"]: r for r in trace.matrix(items, [doc])}
    assert rows["tai-khoan"]["testcases"][0]["stale"]
    assert trace.touches(doc, "tai-khoan") and not trace.touches(doc, "khac")


def test_no_cell_of_a_table_runs() -> None:
    said = exports.table(("Tên", "Số"), [["=1\u0007+1", 2]], "Bảng", "csv").decode("utf-8-sig")
    assert list(csv.reader(io.StringIO(said))) == [["Tên", "Số"], ["'=1+1", "2"]]
    assert exports.table(("Tên",), [["=1\u0007+1"]], "Bảng", "xlsx").startswith(b"PK")


def test_a_document_on_a_deleted_rule_is_marked_where_the_rule_was() -> None:
    items = _items()
    doc = _set(items, [f"{PLACE}/r-ac-1"]) | {"kind": "srs", "cases": []}
    doc["refs"][f"{PLACE}/r-r1"] = "x"
    rows = {r["key"]: r for r in trace.matrix([i for i in items if i["code"] != "R1"], [doc])}
    assert rows[PLACE]["srs"][0]["stale"] and not rows[f"{PLACE}/r-ac-1"]["srs"][0]["stale"]
    doc["refs"] = {f"{PLACE}/r-r1": "x"}  # nothing else: it is still found
    rows = {r["key"]: r for r in trace.matrix([i for i in items if i["code"] != "R1"], [doc])}
    assert rows[PLACE]["srs"][0]["stale"]


def test_shared_rules_are_in_no_function() -> None:
    shared = f"tai-khoan/{kb.SHARED}"
    items = [*_items(), kb.make_item(kind="function", key=shared, title="Chung")]
    totals = trace.totals(trace.matrix(items, []))
    assert (totals["functions"], totals["no_brd"]) == (2, 2)


def test_an_upload_at_a_module_does_not_stand_for_its_functions() -> None:
    """38 §12: a BRD uploaded and hung at a module is a document of the module; each function
    under it still lacks one. Hung at a function, it is that function's."""
    items = _items()
    brd = {"id": 7, "kind": "brd", "title": "BRD", "status": "approved", "refs": {}, "cases": []}
    rows = {r["key"]: r for r in trace.matrix(items, [brd | {"places": ["tai-khoan"]}])}
    assert rows["tai-khoan"]["brd"] and not rows[PLACE]["brd"]
    assert trace.totals(list(rows.values()))["no_brd"] == 2
    rows = {r["key"]: r for r in trace.matrix(items, [brd | {"places": [PLACE]}])}
    assert rows[PLACE]["brd"] and rows["tai-khoan"]["brd"]
    assert not rows["tai-khoan/dang-xuat"]["brd"]
    assert trace.totals(list(rows.values()))["no_brd"] == 1
