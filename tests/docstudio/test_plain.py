"""DocStudio without a model (docs/specs/35 §12): a source as one item, a template filled from
the knowledge, an empty case a rule."""

from typing import Any

from app.docstudio import ai, kb, plain, templates
from app.docstudio.push import Item

LOGIN = ai.Place("tai-khoan", "Tài khoản", "tai-khoan/dang-nhap", "Đăng nhập")


def source(n: int, name: str, text: str = "", kind: str = "doc", **more: Any) -> Item:
    return Item(
        version_id=n, type=kind, name=name, note=None, meta={}, place=LOGIN, text=text, **more
    )


def rule(code: str, title: str, body: str = "") -> dict[str, Any]:
    key = f"tai-khoan/dang-nhap/{kb.rule_part(code)}"
    return kb.make_item(kind="rule", key=key, title=title, body=body, code=code)


def test_a_source_goes_in_whole_at_its_place() -> None:
    items, warnings, left = plain.items_of([source(1, "Quy định khoá", "Sai 5 lần thì khoá")])
    assert left == set() and warnings == []
    (item,) = items
    assert item["key"] == "tai-khoan/dang-nhap/r-quy-dinh-khoa" and item["kind"] == "rule"
    assert item["body"] == "Sai 5 lần thì khoá" and item["source"]["where"] == plain.WHOLE
    assert item["label"] == "new" and item["decision"] is None and item["id"] == 1


def test_what_needs_a_model_is_left_out_and_said() -> None:
    sources = [
        source(1, "repo", "def f(): ...", kind="code"),
        source(2, "Ảnh", shot=object()),
        source(3, "Trống"),
        source(4, "Lỗi", "x", error="không đọc được"),
        source(5, "Dài", "a" * (kb.BODY_MAX + 10)),
        source(6, "dài", "khác"),
    ]
    items, warnings, left = plain.items_of(sources)
    assert left == {1, 2, 3, 4, 6}  # the last one has the name of another at the same place
    assert [i["title"] for i in items] == ["Dài"] and len(items[0]["body"]) == kb.BODY_MAX
    said = " | ".join(warnings)
    assert "mã nguồn không được chép vào kho" in said and "ảnh cần AI" in said
    assert "không đọc được" in said and "chỉ giữ" in said and "trùng tên" in said
    assert not any("def f()" in str(i) for i in items)  # no code in the knowledge


def test_the_template_is_filled_from_the_knowledge() -> None:
    function = kb.make_item(kind="function", key="tai-khoan/dang-nhap", title="Đăng nhập")
    locked = rule("R1", "Khoá tài khoản", "Sai 5 lần | khoá\n15 phút")
    items = [function, locked, rule("AC-1", "Mở")]
    module = kb.make_item(kind="module", key="tai-khoan", title="Tài khoản")
    body, warnings = plain.doc_body(templates.BRD, [module, *items], [], ["tai-khoan/dang-nhap"])
    assert body.startswith("# BRD - Đăng nhập\n")  # what was chosen, not the parents it came with
    assert "- **Trong phạm vi:** Đăng nhập" in body
    assert "| R1 | Khoá tài khoản: Sai 5 lần \\| khoá 15 phút |  |" in body
    assert "| AC-1 | Mở |  |" in body and "| R1 | | |" not in body
    assert "| US-1 | | | |" in body  # what the knowledge does not hold stays to be written
    assert templates.missing_sections(templates.BRD, body) == []
    assert "2 dòng lấy từ kho" in warnings[0]
    srs, _ = plain.doc_body(templates.SRS, items, [])
    assert "| FR-1 | Khoá tài khoản: Sai 5 lần \\| khoá 15 phút |  |  |  | R1 |" in srs
    assert "| FR-2 | Mở |  |  |  | AC-1 |" in srs


def test_a_template_without_rule_tables_stays_as_it_is() -> None:
    body, warnings = plain.doc_body("# Tự do\n\n## Ghi chú\n- a\n", [rule("R1", "x")], [])
    assert body == "# Tự do\n\n## Ghi chú\n- a\n" and "không có bảng quy tắc" in warnings[0]


def test_one_empty_case_a_rule() -> None:
    module = kb.make_item(kind="module", key="tai-khoan", title="Tài khoản")
    made, warnings = plain.cases([module, rule("R1", "Khoá tài khoản"), rule("R2", "Mở khoá")])
    assert [c["refs"] for c in made] == [["tai-khoan/dang-nhap/r-r1"], ["tai-khoan/dang-nhap/r-r2"]]
    assert made[0]["title"] == "R1 - Kiểm tra: Khoá tài khoản" and made[0]["steps"] == []
    valid = {"tai-khoan/dang-nhap/r-r1", "tai-khoan/dang-nhap/r-r2"}
    assert all(ai.clean_case(c, valid, c["id"]) == c for c in made)  # as an edited case is kept
    assert "không dùng AI" in warnings[0]
    many, said = plain.cases([rule(f"R{n}", f"Quy tắc {n}") for n in range(1, ai.MAX_CASES + 5)])
    assert len(many) == ai.MAX_CASES and "Chỉ tạo" in said[-1]


def test_a_name_is_text_and_another_table_is_left_alone() -> None:
    function = kb.make_item(
        kind="function", key="bao-cao/doanh-thu", title="Báo cáo\\Doanh thu \\1"
    )
    one = kb.make_item(kind="rule", key="bao-cao/doanh-thu/r-r1", title="a \\| b", code="R1")
    template = (
        "# BRD - <tên>\n\n## 7. Quy tắc nghiệp vụ\n| STT | Nội dung |\n|---|---|\n| 1 | |\n\n"
        "| Mã | Quy tắc |\n|---|---|\n| R1 | |\n\n| Mã | Quy tắc |\n|---|---|\n| Rx | |\n"
    )
    body, _ = plain.doc_body(template, [function, one], [], ["bao-cao/doanh-thu"])
    assert body.startswith("# BRD - Báo cáo\\Doanh thu \\1\n")
    assert "| 1 | |" in body  # no column for a rule's text: not ours to fill
    assert "| R1 | a \\\\\\| b |" in body and "| Rx | |" in body  # once a section, escaped
