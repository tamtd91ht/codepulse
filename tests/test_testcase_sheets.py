"""Testcase sheets and matching (docs/specs/30 §4, §5, §8.1, §9): header guessing, row mapping,
values, xlsx/csv in and out, globs, the review's testing hint."""

import io

import pytest
from openpyxl import Workbook, load_workbook

from app.models import TestCase, TestField
from app.review.testing_hint import is_logic, is_test
from app.review.testing_hint import testing_hint as hint_of
from app.testcases import sheets
from app.testcases.impact import Changed, glob_match, match


def _sheet(rows: list[list[str]]) -> sheets.Sheet:
    return sheets.guess(sheets.Sheet(name="Đăng nhập", rows=rows))


def test_header_found_below_a_title_and_columns_guessed() -> None:
    s = _sheet(
        [
            ["BỘ TESTCASE ĐĂNG NHẬP", "", "", "", "", "", "", ""],
            ["", "", "", "", "", "", "", ""],
            [
                "STT",
                "Mã TC",
                "Chức năng",
                "Mô tả testcase",
                "Điều kiện tiên quyết",
                "Các bước thực hiện",
                "Kết quả mong đợi",
                "Kết quả thực tế",
                "Độ ưu tiên",
                "Jira",
            ],
        ]
    )
    assert s.header_row == 2
    assert s.mapping == {
        "code": 1,
        "section": 2,
        "title": 3,
        "preconditions": 4,
        "steps": 5,
        "expected": 6,
        "priority": 8,
        "jira_keys": 9,
    }


@pytest.mark.parametrize(
    ("header", "field"),
    [
        ("Test Case ID", "code"),
        ("Test case", "title"),
        ("Expected Result", "expected"),
        ("Pre-condition", "preconditions"),
        ("Test Steps", "steps"),
        ("Test data", "test_data"),
        ("Priority", "priority"),
        ("Loại", "kind"),
        ("Nhãn", "tags"),
        ("Bộ testcase", None),
        ("Vùng code", "code_paths"),
        ("Automation", "kind"),
        ("Ghi chú", "notes"),
        ("Màn hình", "section"),
        ("Trạng thái", None),
        ("Người test", None),
        ("Actual result", None),
        ("ID", "case_id"),
        ("Mã gốc", "code"),
        ("Section", "section"),
        ("Template", "template"),
        ("Type", "type"),
        ("Estimate", "estimate"),
        ("References", "refs"),
        ("Milestone", "milestone"),
        ("Steps (Step)", "step_content"),
        ("Steps (Expected Result)", "step_expected"),
        ("Expected Result", "expected"),
    ],
)
def test_header_words(header: str, field: str | None) -> None:
    assert sheets.field_of(header) == field


def test_rows_become_cases_with_merged_sections_and_values() -> None:
    rows = [
        ["ID", "Chức năng", "Tiêu đề", "Các bước", "Kết quả mong đợi", "Ưu tiên", "Loại", "Jira"],
        ["", "Đăng nhập", "", "", "", "", "", ""],  # a group row
        ["TC1", "", "Đăng nhập đúng", "1. Nhập\n2. Bấm", "Vào trang chủ", "Cao", "Auto", "OMX-12"],
        ["TC2", "", "Sai mật khẩu", "1. Nhập sai", "Báo lỗi", "P0", "Smoke", "xem OMX-13, OMX-12"],
        ["", "", "", "", "chỉ có kết quả", "", "", ""],  # no title: skipped
        ["", "Quên mật khẩu", "Gửi mail", "", "", "thấp", "", ""],
    ]
    mapping = sheets.guess(sheets.Sheet("x", rows)).mapping
    out = sheets.to_cases(rows, 0, mapping)
    assert out.skipped == 1
    assert [c["section"] for c in out.cases] == ["Đăng nhập", "Đăng nhập", "Quên mật khẩu"]
    first, second, third = out.cases
    assert first["code"] == "TC1" and first["priority"] == "high" and first["kind"] == "automated"
    assert first["steps"] == "1. Nhập\n2. Bấm" and first["jira_keys"] == ["OMX-12"]
    assert second["priority"] == "critical" and second["tags"] == ["Smoke"]
    assert second["type"] == "smoke"  # "Loại" holding a TestRail type sets it too
    assert second["kind"] == "manual" and second["jira_keys"] == ["OMX-13", "OMX-12"]
    assert third["priority"] == "low"


def test_without_a_title_column_import_is_refused() -> None:
    with pytest.raises(sheets.SheetError):
        sheets.to_cases([["a", "b"]], -1, {"code": 0})


def test_xlsx_with_links_and_csv_with_bom() -> None:
    book = Workbook()
    ws = book.active
    assert ws is not None
    ws.title = "Thanh toán"
    ws.append(["Mã", "Tiêu đề", "Kết quả mong đợi"])
    ws.append(["TC-1", "Thanh toán thẻ", "Thành công"])
    ws["B2"].hyperlink = "https://wiki.example.org/pay"
    buf = io.BytesIO()
    book.save(buf)
    [sheet] = sheets.read_file("tc.xlsx", buf.getvalue())
    assert sheet.name == "Thanh toán"
    assert sheet.rows[1][1] == "[Thanh toán thẻ](https://wiki.example.org/pay)"

    data = "Mã;Tiêu đề;Kết quả mong đợi\nTC-1;Hoàn tiền;OK\n".encode("utf-8-sig")
    [csv_sheet] = sheets.read_file("tc.csv", data)
    assert sheets.guess(csv_sheet).mapping == {"code": 0, "title": 1, "expected": 2}
    assert csv_sheet.rows[1] == ["TC-1", "Hoàn tiền", "OK"]

    with pytest.raises(sheets.SheetError):
        sheets.read_file("tc.pdf", b"%PDF")


CTX = sheets.Context(paths={1: "Auth", 2: "Auth > Web"})


def _case(**kw: object) -> TestCase:
    base: dict[str, object] = {
        "id": 1,
        "suite_id": 1,
        "code": "TC-1",
        "title": "Đăng nhập",
        "section_id": 1,
        "template": "text",
        "steps_list": [],
        "type": "functional",
        "priority": "high",
        "kind": "manual",
        "status": "approved",
        "tags": ["smoke"],
        "jira_keys": [],
        "code_paths": [],
    }
    base.update(kw)
    return TestCase(**base)


def test_export_round_trips_and_never_writes_a_formula() -> None:
    cases = [_case(steps='=HYPERLINK("x")', expected="- vào trang chủ")]
    data = sheets.write_xlsx([("Đăng/nhập", cases)], {1: "!7: Jira OMX-1"}, CTX)
    book = load_workbook(io.BytesIO(data))
    ws = book.worksheets[0]
    assert ws.title == "Đăng nhập"
    head = [c.value for c in ws[1]]
    assert head[:4] == ["ID", "Mã gốc", "Thư mục", "Tiêu đề"] and "Kết quả thực tế" in head
    row = dict(zip(head, [c.value for c in ws[2]], strict=True))
    # Written as text, never as a formula.
    steps_col = head.index("Các bước") + 1
    assert row["Các bước"] == '=HYPERLINK("x")' and ws.cell(2, steps_col).data_type == "s"
    assert row["ID"] == "C1" and row["Mã gốc"] == "TC-1" and row["Thư mục"] == "Auth"
    assert row["Kết quả mong đợi"] == "- vào trang chủ"
    assert row["Ưu tiên"] == "Cao" and row["Lý do cần test lại"] == "!7: Jira OMX-1"
    csv_data = sheets.write_csv([("Auth", cases)], None, CTX)
    assert csv_data.startswith("﻿".encode()) and b"'=HYPERLINK" in csv_data
    trail = sheets.write_testrail([("Auth", cases)], CTX)
    assert b"'=HYPERLINK" in trail


def test_export_then_import_keeps_every_field() -> None:
    case = _case(
        steps="1. Mở\n2. Bấm",
        expected="Vào",
        kind="automated",
        automation="tests/test_login.py::test_ok",
        tags=["smoke", "regression"],
        jira_keys=["OMX-1"],
        code_paths=["src/auth/**"],
        type="security",
        estimate_s=5400,
    )
    for data, read in (
        (sheets.write_xlsx([("Auth", [case])], {1: "!7"}, CTX), sheets.read_xlsx),
        (sheets.write_csv([("Auth", [case])], {1: "!7"}, CTX), sheets.read_csv),
    ):
        [back] = read(data)
        sheets.guess(back)
        [got] = sheets.to_cases(back.rows, back.header_row, back.mapping).cases
        assert got["title"] == "Đăng nhập" and got["section"] == "Auth" and got["code"] == "TC-1"
        assert got["case_id"] == 1 and got["template"] == "text"
        assert got["type"] == "security" and got["estimate_s"] == 5400
        assert got["tags"] == ["smoke", "regression"] and got["kind"] == "automated"
        assert got["automation"] == "tests/test_login.py::test_ok"
        assert got["jira_keys"] == ["OMX-1"] and got["code_paths"] == ["src/auth/**"]
        assert got["priority"] == "high" and got["steps"] == "1. Mở\n2. Bấm"


def test_a_partial_sheet_sets_only_its_columns() -> None:
    rows = [["Mã", "Tiêu đề"], ["TC-1", "Đăng nhập"]]
    [got] = sheets.to_cases(rows, 0, {"code": 0, "title": 1}).cases
    assert got == {"code": "TC-1", "title": "Đăng nhập"}


STEPS = [
    {"content": "Mở trang\nđăng nhập", "expected": "Hiện form"},
    {"content": "Nhập email", "expected": ""},
    {"content": "Bấm Đăng nhập", "expected": "Vào trang chủ"},
]


def test_steps_template_round_trips_through_every_format() -> None:
    case = _case(template="steps", steps_list=STEPS, section_id=2, steps="cũ", expected="cũ")
    xlsx, csv_ = sheets.write_xlsx([("A", [case])], None, CTX), sheets.write_csv([("A", [case])])
    trail = sheets.write_testrail([("A", [case])], CTX)
    for data, read in ((xlsx, sheets.read_xlsx), (csv_, sheets.read_csv), (trail, sheets.read_csv)):
        [back] = read(data)
        sheets.guess(back)
        [got] = sheets.to_cases(back.rows, back.header_row, back.mapping).cases
        assert got["template"] == "steps" and got["steps_list"] == STEPS
        assert "steps" not in got and "expected" not in got  # the text fields are left alone
    [back] = sheets.read_csv(trail)
    assert back.rows[0] == list(sheets.TESTRAIL_COLUMNS)
    assert len(back.rows) == 4  # header + one row per step (multi-row)
    assert back.rows[1][:4] == ["C1", "Đăng nhập", "Auth > Web", "Test Case (Steps)"]
    assert back.rows[2][:12] == [""] * 12 and back.rows[2][12] == "Nhập email"


def test_testrail_csv_import_with_sections_and_continued_steps() -> None:
    rows = [
        list(sheets.TESTRAIL_COLUMNS),
        [
            "",
            "Đăng nhập",
            "Auth > Web",
            "Test Case (Steps)",
            "Smoke & Sanity",
            "Critical",
            "1h 30m",
            "OMX-1, OMX-2",
            "Sprint 1",
            "Có tài khoản",
            "",
            "",
            "Mở trang",
            "Hiện form",
        ],
        ["", "", "", "", "", "", "", "", "", "", "", "", "Bấm nút", "Vào"],
        [
            "C42",
            "Đăng xuất",
            "Auth",
            "Test Case (Text)",
            "Functional",
            "Low",
            "5",
            "",
            "",
            "",
            "1. Bấm\n2. Xác nhận",
            "1. Hỏi lại\n2. Ra trang đăng nhập",
            "",
            "",
        ],
    ]
    sheet = sheets.guess(sheets.Sheet("tr", rows))
    first, second = sheets.to_cases(sheet.rows, sheet.header_row, sheet.mapping).cases
    assert first["section"] == "Auth > Web" and first["type"] == "smoke"
    assert first["priority"] == "critical" and first["estimate_s"] == 5400
    assert first["jira_keys"] == ["OMX-1", "OMX-2"] and first["milestone"] == "Sprint 1"
    assert first["steps_list"] == [
        {"content": "Mở trang", "expected": "Hiện form"},
        {"content": "Bấm nút", "expected": "Vào"},
    ]
    # Template "text" given: numbered texts stay text.
    assert second["case_id"] == 42 and second["template"] == "text"
    assert second["steps"] == "1. Bấm\n2. Xác nhận" and second["estimate_s"] == 300


def test_numbered_steps_and_results_of_the_same_count_become_steps() -> None:
    rows = [
        ["Tiêu đề", "Các bước", "Kết quả mong đợi"],
        ["A", "1. Mở\n2. Bấm", "1. Hiện form\n2. Vào"],
        ["B", "1. Mở\n2. Bấm", "Vào"],
    ]
    a, b = sheets.to_cases(rows, 0, {"title": 0, "steps": 1, "expected": 2}).cases
    assert a["template"] == "steps" and a["steps_list"] == [
        {"content": "Mở", "expected": "Hiện form"},
        {"content": "Bấm", "expected": "Vào"},
    ]
    assert "template" not in b and b["steps"] == "1. Mở\n2. Bấm"


def test_case_fields_steps_and_estimate() -> None:
    from app.testcases import content
    from app.testcases import service as tc

    assert content.parse_estimate("1h 30m") == 5400 and content.parse_estimate("45") == 2700
    assert content.format_estimate(5430) == "1h 30m 30s"
    assert tc.clean({"title": "a", "estimate": "2m"})["estimate_s"] == 120
    assert tc.clean({"title": "a", "estimate": ""})["estimate_s"] is None
    with pytest.raises(tc.FieldError):
        tc.clean({"title": "a", "estimate": "sớm thôi"})
    got = tc.clean(
        {"title": "a", "steps_list": [{"content": " x ", "expected": None}, {}, {"shared": 3}]}
    )
    assert got["steps_list"] == [{"content": "x", "expected": ""}, {"shared": 3}]
    for bad in ("x", [1], [{"content": "a" * 5001}], [{"content": "a"}] * 101, [{"shared": 0}]):
        with pytest.raises(tc.FieldError):
            tc.clean({"title": "a", "steps_list": bad})
    with pytest.raises(tc.FieldError):
        tc.clean({"title": "a", "type": "nope"})
    steps_case = _case(template="steps", steps_list=[])
    assert tc.problems(steps_case) == ["thiếu các bước"]
    steps_case.steps_list = [{"content": "a", "expected": ""}]
    assert tc.problems(steps_case) == ["thiếu kết quả mong đợi"]
    steps_case.steps_list = [{"content": "a", "expected": ""}, {"shared": 9}]
    assert tc.problems(steps_case) == []


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("30 giây", 30),
        ("30 giay", 30),
        ("30s", 30),
        ("45 sec", 45),
        ("5 phút", 300),
        ("5 phut", 300),
        ("5ph", 300),
        ("5 min", 300),
        ("2 giờ", 7200),
        ("2 gio", 7200),
        ("1 hr", 3600),
        ("1h 30m 15s", 5415),
        ("1,5h", 5400),
        ("1:30", 5400),
        ("10", 600),
        ("5 apples", None),
        ("2 days", None),
        ("1h trở lên", None),
        ("abc", None),
        ("0", None),
    ],
)
def test_parse_estimate_units(text: str, seconds: int | None) -> None:
    from app.testcases import content

    assert content.parse_estimate(text) == seconds


def test_import_template_files_read_back() -> None:
    for fmt, read in (("xlsx", sheets.read_xlsx), ("testrail", sheets.read_csv)):
        [back] = read(sheets.template_file(fmt))
        sheets.guess(back)
        cases = sheets.to_cases(back.rows, back.header_row, back.mapping).cases
        assert [c["title"] for c in cases] == [
            "Đăng nhập với tài khoản hợp lệ",
            "Đăng nhập sai mật khẩu",
        ]
        assert cases[0]["template"] == "steps" and len(cases[0]["steps_list"]) == 3
        assert cases[0]["section"] == "Đăng nhập > Web" and "case_id" not in cases[0]


def test_control_characters_and_wild_globs() -> None:
    from app.testcases import service as tc

    assert tc.clean({"title": "a\x01b\x00"})["title"] == "ab"
    with pytest.raises(tc.FieldError):
        tc.globs(["*a" * 13])
    assert tc.globs(["./src/***/x", ".github/**"]) == ["src/**/x", ".github/**"]


@pytest.mark.parametrize(
    ("pattern", "path", "hit"),
    [
        ("src/payment/**", "src/payment/a/b.ts", True),
        ("src/payment/**", "src/pay/a.ts", False),
        ("src/payment/", "src/payment/x.py", True),
        ("checkout*.ts", "web/app/checkout-page.ts", True),
        ("**/refund.py", "app/billing/refund.py", True),
        ("app/*.py", "app/billing/refund.py", False),
        ("", "a.py", False),
    ],
)
def test_globs(pattern: str, path: str, hit: bool) -> None:
    assert glob_match(pattern, path) is hit


def test_match_by_jira_glob_and_automation() -> None:
    cases = [
        _case(id=1, jira_keys=["OMX-1"]),
        _case(id=2, code_paths=["src/payment/**"]),
        _case(id=3, automation="tests/test_refund.py::test_full"),
        _case(id=4, code_paths=["src/other/**"]),
    ]
    found = match(
        cases,
        ["OMX-1"],
        [Changed("src/payment/card.ts", 10, 2), Changed("tests/test_refund.py", 5, 0)],
    )
    assert set(found) == {1, 2, 3}
    assert found[1] == ["Jira OMX-1"]
    assert found[2] == ["src/payment/card.ts khớp src/payment/**"]
    assert found[3] == ["đổi file test tests/test_refund.py"]


def _diff(n: int) -> str:
    return f"@@ -0,0 +1,{n} @@\n" + "".join(f"+line {i}\n" for i in range(n))


def test_testing_hint() -> None:
    assert is_test("tests/api/test_x.py") and is_test("web/a.test.tsx") and is_test("FooTest.java")
    assert is_logic("app/billing/refund.py") and not is_logic("migrations/versions/x.py")
    assert not is_logic("README.md") and not is_logic("web/next.config.js")

    block, info = hint_of([{"new_path": "app/billing/refund.py", "diff": _diff(30)}])
    assert "GỢI Ý KIỂM THỬ" in block and "app/billing/refund.py (+30)" in block
    assert info == {"source_files": 1, "test_files": 0, "added": 30, "hinted": True}

    with_test = [
        {"new_path": "app/billing/refund.py", "diff": _diff(30)},
        {"new_path": "tests/test_refund.py", "diff": _diff(10)},
    ]
    assert hint_of(with_test)[0] == ""
    assert hint_of([{"new_path": "app/a.py", "diff": _diff(5)}])[0] == ""  # too small
    assert hint_of([{"new_path": "docs/a.md", "diff": _diff(50)}])[0] == ""


def test_a_custom_field_header_is_never_a_formula() -> None:
    # A field named like a formula before names were checked (or written straight to the DB).
    field = TestField(key="evil", name='=HYPERLINK("http://x")', type="text")
    ctx = sheets.Context(paths=CTX.paths, fields=[field])
    case = _case(custom={"evil": "v"})
    book = load_workbook(io.BytesIO(sheets.write_xlsx([("A", [case])], None, ctx)))
    ws = book.worksheets[0]
    head = [c.value for c in ws[1]]
    col = head.index('=HYPERLINK("http://x")') + 1
    assert all(c.data_type == "s" for c in ws[1]) and ws.cell(1, col).data_type == "s"
    csv_data = sheets.write_csv([("A", [case])], None, ctx).decode("utf-8-sig")
    header = csv_data.splitlines()[0]
    assert "'=HYPERLINK" in header and ',"=HYPERLINK' not in header


def test_bdd_charter_and_params_round_trip() -> None:
    """§15.16: the template, the BDD text, the charter and the parameter table (JSON) go out and
    come back."""
    outline = (
        "Scenario Outline: OTP\n  When nhập <phone>\n  Then vào\n  Examples:\n"
        "    | phone |\n    | 0901  |"
    )
    bdd = _case(template="bdd", bdd=outline, params={"columns": ["phone"], "rows": [["0901"]]})
    explore = _case(id=2, title="Khám phá", template="exploratory", charter="Tìm lỗi giỏ hàng")
    text = _case(id=3, title="SĐT {{phone}}", params={"columns": ["phone"], "rows": [["1"], ["2"]]})
    for data, read in (
        (sheets.write_xlsx([("Auth", [bdd, explore, text])], None, CTX), sheets.read_xlsx),
        (sheets.write_csv([("Auth", [bdd, explore, text])], None, CTX), sheets.read_csv),
    ):
        [back] = read(data)
        sheets.guess(back)
        assert {"bdd", "charter", "params"} <= set(back.mapping)
        one, two, three = sheets.to_cases(back.rows, back.header_row, back.mapping).cases
        assert one["template"] == "bdd" and one["bdd"] == outline
        assert one["params"] == {"columns": ["phone"], "rows": [["0901"]]}
        assert two["template"] == "exploratory" and two["charter"] == "Tìm lỗi giỏ hàng"
        assert two["params"] == {} and two["bdd"] is None
        assert three["params"] == {"columns": ["phone"], "rows": [["1"], ["2"]]}
    # A cell that is not a table, or a variable without its column: the row is skipped.
    rows = [
        ["Tiêu đề", "Tham số (JSON)"],
        ["A", "không phải JSON"],
        ["B {{x}}", '{"columns": ["y"], "rows": [["1"]]}'],
    ]
    got = sheets.to_cases(rows, 0, {"title": 0, "params": 1})
    assert got.cases == [] and got.skipped == 2


# -- the OMICX sheet and the four-step import (docs/specs/30b §11) ---------------------------------


def test_the_omicx_sheet_has_the_columns_docstudio_writes() -> None:
    from app.docstudio import exports

    assert sheets.OMICX_COLUMNS == exports.TEMPLATE_COLUMNS and len(sheets.OMICX_COLUMNS) == 18


def test_every_column_of_the_omicx_sheet_is_matched_or_knowingly_left_out() -> None:
    s = sheets.guess(sheets.Sheet("x", [list(sheets.OMICX_COLUMNS), ["C1"] + [""] * 17]))
    assert s.header_row == 0
    assert s.mapping == {
        "case_id": 0,
        "section": 1,
        "refs": 2,
        "title": 4,
        "preconditions": 5,
        "priority": 8,
        "steps": 9,
        "expected": 10,
        "step_content": 11,
        "step_expected": 12,
        "type": 15,
    }
    rest = [h for i, h in enumerate(sheets.OMICX_COLUMNS) if i not in s.mapping.values()]
    assert rest and all(sheets.left_out(h) for h in rest)
    assert not sheets.left_out("Cột lạ của tôi")


@pytest.mark.parametrize("shape", ["steps", "text"])
@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_the_omicx_sheet_comes_back_as_it_went_out(shape: str, fmt: str) -> None:
    by_steps = _case(template="steps", steps_list=STEPS, section_id=2, priority="critical")
    by_steps.refs, by_steps.jira_keys = ["R8", "AC1"], ["OMX-7"]
    by_text = _case(steps="1. Mở\n2. Bấm", expected="1. Thấy form\n2. Vào", type="security")
    by_text.id, by_text.title = 2, "=1+1 không phải công thức"
    data = sheets.write_omicx([("Auth", [by_steps, by_text])], CTX, shape=shape, fmt=fmt)
    if fmt == "csv":
        assert data.startswith(b"\xef\xbb\xbf")  # a BOM: Excel reads the accents
        assert b"'=1+1" in data  # never a formula
    [back] = (sheets.read_csv if fmt == "csv" else sheets.read_xlsx)(data)
    sheets.guess(back)
    assert back.rows[0] == list(sheets.OMICX_COLUMNS)
    got = sheets.to_cases(back.rows, back.header_row, back.mapping, template=shape)
    assert not got.bad and not got.unknown and len(got.cases) == 2
    first, second = got.cases
    assert first["case_id"] == 1 and first["section"] == "Auth > Web"
    assert first["refs"] == ["R8", "AC1"] and first["jira_keys"] == ["OMX-7"]
    assert first["priority"] == "critical" and second["type"] == "security"
    assert second["title"] == "=1+1 không phải công thức"
    if shape == "steps":
        assert first["template"] == "steps" and first["steps_list"] == STEPS
        assert [s["content"] for s in second["steps_list"]] == ["Mở", "Bấm"]
        assert [s["expected"] for s in second["steps_list"]] == ["Thấy form", "Vào"]
    else:
        assert first["template"] == "text" and "Nhập email" in first["steps"]
        assert second["steps"] == "1. Mở\n2. Bấm"


def test_a_csv_is_read_with_or_without_a_bom_and_in_the_encoding_chosen() -> None:
    text = "Tiêu đề;Kết quả mong đợi\nĐăng nhập bằng mật khẩu đúng;Vào được trang chủ\n"
    for data in (text.encode("utf-8"), text.encode("utf-8-sig"), text.encode("utf-16")):
        [got] = sheets.read_csv(data)
        assert got.rows[1] == ["Đăng nhập bằng mật khẩu đúng", "Vào được trang chủ"]
        assert got.delimiter == ";" and got.encoding in ("utf-8", "utf-16")
    old = "Tên;Giá\nCà phê;Tô\n".encode("cp1258")  # a file saved by an old Excel
    [auto] = sheets.read_csv(old)
    assert auto.encoding == "cp1258" and auto.rows[1] == ["Cà phê", "Tô"]
    [forced] = sheets.read_csv(text.encode("utf-8"), delimiter=",")
    assert len(forced.rows[0]) == 1  # the wrong separator shows at once
    with pytest.raises(sheets.SheetError):
        sheets.read_csv(old, encoding="utf-8")
    with pytest.raises(sheets.SheetError):
        sheets.read_csv(old, encoding="koi8-r")


def test_both_layouts_give_the_same_cases_and_steps() -> None:
    head = ["ID", "Title", "Steps", "Expected Result", "Steps (Step)", "Steps (Expected Result)"]
    a_row_a_step = [
        head,
        ["", "Đăng nhập", "", "", "1. Mở trang", "Hiện form"],
        ["", "", "", "", "2. Nhập mật khẩu", ""],
        ["", "", "", "", "3. Bấm Đăng nhập", "Vào trang chủ"],
        ["", "Đăng xuất", "", "", "1. Bấm Đăng xuất", "Về trang đăng nhập"],
    ]
    steps = "1. Mở trang\n2. Nhập mật khẩu\n3. Bấm Đăng nhập"
    a_row_a_case = [
        head,
        ["", "Đăng nhập", steps, "Vào trang chủ", "", ""],
        ["", "Đăng xuất", "1. Bấm Đăng xuất", "Về trang đăng nhập", "", ""],
    ]
    for rows in (a_row_a_step, a_row_a_case):
        mapping = sheets.guess(sheets.Sheet("x", rows)).mapping
        got = sheets.to_cases(rows, 0, mapping, template="steps")
        assert [c["title"] for c in got.cases] == ["Đăng nhập", "Đăng xuất"]
        assert [len(c["steps_list"]) for c in got.cases] == [3, 1]
        assert got.cases[0]["steps_list"][0]["content"] == "Mở trang"
    assert got.rows == [2, 3]
    # BRD R14: as text, the step rows that follow a case are left out and counted.
    mapping = sheets.guess(sheets.Sheet("x", a_row_a_step)).mapping
    text = sheets.to_cases(a_row_a_step, 0, mapping, template="text")
    assert text.dropped_steps == 2 and text.rows == [2, 5]
    assert text.cases[0]["template"] == "text" and text.cases[0]["steps"] == "Mở trang"


def test_rows_left_out_say_why_and_unknown_words_are_listed() -> None:
    rows = [
        ["Title", "Priority", "Type", "Expected Result"],
        ["Một", "P0", "Chức năng", "ok"],
        ["", "High", "", "không có tiêu đề"],
        ["Hai", "Gấp lắm", "Kiểu lạ", "ok"],
        ["Ba", "", "", "ok"],
    ]
    mapping = {"title": 0, "priority": 1, "type": 2, "expected": 3}
    got = sheets.to_cases(rows, 0, mapping)
    assert got.bad == [(3, "thiếu tiêu đề")] and got.rows == [2, 4, 5]
    assert got.unknown == {"priority": ["Gấp lắm"], "type": ["Kiểu lạ"]}
    assert [c["priority"] for c in got.cases] == ["critical", "medium", "medium"]
    chosen = sheets.to_cases(
        rows, 0, mapping, words={"priority": {"gấp lắm": "high"}, "type": {"Kiểu lạ": "smoke"}}
    )
    assert not chosen.unknown
    assert chosen.cases[1]["priority"] == "high" and chosen.cases[1]["type"] == "smoke"
