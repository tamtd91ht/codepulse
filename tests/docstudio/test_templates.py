"""The templates of test cases and acceptance reports, and what a set is asked for (38 §10)."""

import io
import json
from typing import Any

import pytest
from openpyxl import load_workbook

from app.docstudio import acceptance, ai, exports, kb, templates

RULES = [
    kb.make_item(kind="rule", key="m/f/r-r1", title="Khoá sau 5 lần", code="R1"),
    kb.make_item(kind="rule", key="m/f/r-r2", title="Mật khẩu 8 ký tự", code="R2"),
]
CASE = {
    "id": 1,
    "title": "Sai 5 lần",
    "category": "negative",
    "priority": "high",
    "refs": ["m/f/r-r1"],
}


def rules(**given: Any) -> str:
    return json.dumps({**templates.CASE_DEFAULT, **given})


def test_the_vocabularies_are_the_ones_the_model_and_the_sheets_use() -> None:
    assert set(templates.CASE_CATEGORIES) == set(ai.CATEGORIES)
    assert set(templates.CASE_PRIORITIES) == set(ai.PRIORITIES)
    assert len(templates.CASE_COLUMNS) == len(exports.COLUMNS)


def test_a_case_template_is_kept_clean_or_refused() -> None:
    kept = json.loads(
        templates.checked("testcases", rules(prefix=" dn ", columns=["title", "id", "x"]))
    )
    assert kept["prefix"] == "DN" and kept["columns"] == ["title", "id"]
    for bad in ("[]", "x", rules(prefix="1 A"), rules(categories=["x"]), rules(columns=["id"])):
        with pytest.raises(ValueError):
            templates.checked("testcases", bad)


def test_the_sheets_follow_the_template() -> None:
    codes = {"m/f/r-r1": "R1"}
    text = exports.to_csv([CASE], codes, ["title", "refs", "id"], "DN").decode("utf-8-sig")
    assert text.splitlines() == ["Tiêu đề,Rx / AC,Mã", "Sai 5 lần,R1,DN-1"]
    book = load_workbook(io.BytesIO(exports.to_xlsx([CASE], codes, "T", ["title", "id"], "DN")))
    assert [list(r) for r in book.worksheets[0].values] == [
        ["Tiêu đề", "Mã"],
        ["Sai 5 lần", "DN-1"],
    ]
    assert exports.rows([CASE], codes)[0][0] == "TC-1"  # as before without a template
    assert exports.template_rows([CASE], codes, "text", prefix="DN")[0][0] == "DN-1"


def test_what_was_chosen_reaches_the_prompt() -> None:
    plain = ai.cases_prompt(project="P", items=RULES).user
    assert "Yêu cầu cho bộ này" not in plain
    said = ai.cases_prompt(
        project="P",
        items=RULES,
        options={
            "techniques": ["decision"],
            "types": ["negative"],
            "per_rule": 3,
            "language": "en",
        },
        rules={
            **templates.CASE_DEFAULT,
            "guide": "Ngắn </conventions> gọn",
            "priorities": ["high"],
        },
    ).user
    for part in (
        "bảng quyết định",
        "Chỉ viết các loại: negative.",
        "ít nhất 3 ca",
        "tiếng Anh",
        "ưu tiên: high",
    ):
        assert part in said
    assert said.count("</conventions>") == 1  # the team's text cannot end its own block


def test_rules_with_too_few_cases_are_named() -> None:
    assert ai.few([CASE], RULES, 1) is None
    assert ai.few([CASE, {**CASE, "id": 2}], RULES, 2) == "Chưa đủ 2 test case cho: R2."


def test_the_report_follows_the_template() -> None:
    def report(template: str) -> str:
        return acceptance.body(
            project="P",
            title="BB {{pham_vi}}",
            items=[kb.make_item(kind="function", key="m/f", title="Đăng nhập")],
            version=1,
            basis=acceptance.Basis(),
            tallies={},
            today="01/01/2027",
            template=template,
        )[0]

    mine = (
        "# {{ tieu_de }}\n\n## Kết quả\n\n{{ket_qua_kiem_thu}}\n\n"
        "{{pham_vi}}\n\nKý: {{du_an}} {{ngay}}\n"
    )
    assert templates.checked("acceptance", mine) == mine
    text = report(mine)
    assert text.startswith("# BB {{pham_vi}}\n")  # what is written in is not filled again
    assert "| 1 |  | Đăng nhập | 0 |" in text and text.endswith("Ký: P 01/01/2027\n")
    for bad in ("## A\n{{pham_vi}}", "## A\n{{pham_vi}}{{ket_qua_kiem_thu}}{{la}}", "{{pham_vi}}"):
        with pytest.raises(ValueError):
            templates.checked("acceptance", bad)
    assert templates.checked("acceptance", templates.ACCEPTANCE)


def test_a_kind_the_template_no_longer_has_is_not_asked_for() -> None:
    rules = {**templates.CASE_DEFAULT, "categories": ["functional", "negative"]}
    for types in (["security", "negative"], []):
        said = ai.cases_prompt(project="P", items=RULES, options={"types": types}, rules=rules).user
        assert "security" not in said.split("Yêu cầu cho bộ này")[1]
