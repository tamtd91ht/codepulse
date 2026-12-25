"""DocStudio without a model (docs/specs/35 §12): a source as one item, a template filled from
the knowledge, an empty case a rule."""

from typing import Any

import pytest

from app.docstudio import ai, kb, originals, plain, templates
from app.docstudio.push import Item

LOGIN = ai.Place("tai-khoan", "Tài khoản", "tai-khoan/dang-nhap", "Đăng nhập")


def source(n: int, name: str, text: str = "", kind: str = "doc", **more: Any) -> Item:
    given = {"note": None, "meta": {}, "digest": f"d{n}", **more}
    return Item(version_id=n, type=kind, name=name, place=LOGIN, text=text, **given)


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
        source(3, "Trống"),
        source(4, "Lỗi", "x", error="không đọc được"),
        source(5, "Dài", "a" * (kb.BODY_MAX + 10)),
        source(6, "dài", "khác"),
    ]
    items, warnings, left = plain.items_of(sources)
    assert left == {1, 3, 4, 6}  # the last one has the name of another at the same place
    assert [i["title"] for i in items] == ["Dài"]
    said = " | ".join(warnings)
    assert "mã nguồn không được chép vào kho" in said
    assert "không đọc được" in said and "trùng tên" in said and "Dài" not in said
    assert not any("def f()" in str(i) for i in items)  # no code in the knowledge


def test_a_source_stays_as_it_was_given() -> None:
    """§12.12: nothing of a long text or a picture is lost; the item points at the original."""
    long = "a" * (kb.BODY_MAX + 10)
    marked = "Trước\n\n![Ảnh 1](asset:1)\n\nSau"
    sources = [
        source(1, "Dài", long),
        source(2, "Ảnh chụp", shot=object(), note="Màn đăng nhập"),
        source(3, "Có ảnh", marked, meta={"missed": 2}),
        source(4, "Ngắn", "Sai 5 lần thì khoá"),
    ]
    items, warnings, left = plain.items_of(sources)
    assert left == set()
    by = {i["title"]: i for i in items}
    assert by["Dài"]["body"].endswith("…") and len(by["Dài"]["body"]) == kb.BODY_MAX
    assert by["Dài"]["original"] == {"version": 1, "digest": "d1", "kind": "text", "whole": False}
    assert by["Ảnh chụp"]["original"]["kind"] == "image"
    assert by["Ảnh chụp"]["body"] == "Màn đăng nhập"
    assert by["Có ảnh"]["body"] == "Trước\n\n[Ảnh 1]\n\nSau"
    assert by["Có ảnh"]["original"]["whole"] is False
    assert by["Ngắn"]["original"]["whole"] is True
    assert len(warnings) == 1 and "2 hình" in warnings[0]


def test_the_original_tells_a_change_past_the_excerpt() -> None:
    long = "a" * (kb.BODY_MAX + 10)
    (old,), _, _ = plain.items_of([source(1, "Dài", long, digest="x")])
    (same,), _, _ = plain.items_of([source(2, "Dài", long, digest="x")])
    (other,), _, _ = plain.items_of([source(3, "Dài", long + "b", digest="y")])
    assert old["body"] == other["body"]
    assert old["hash"] == same["hash"] != other["hash"]


def test_the_original_goes_through_an_approval_and_an_edit() -> None:
    long = "a" * (kb.BODY_MAX + 10)
    made, _, _ = plain.items_of([source(1, "Dài", long), source(2, "Ngắn", "Khoá sau 5 lần")])
    picked = [{**i, "decision": "approve"} for i in made]
    items, changed = kb.apply([], picked)
    assert changed == 2 and all(i["original"]["version"] in (1, 2) for i in items)
    assert not any("hash" not in i or "decision" in i for i in items)
    whole, short = (next(i for i in items if i["title"] == t) for t in ("Dài", "Ngắn"))
    with pytest.raises(kb.Original):
        kb.edit_item(items, whole["key"], title="Dài", body="khác")
    _, renamed = kb.edit_item(items, whole["key"], title="Tên mới", body=whole["body"])
    assert renamed["original"] == whole["original"]
    _, corrected = kb.edit_item(items, short["key"], title="Ngắn", body="Khoá sau 3 lần")
    assert "original" not in corrected and corrected["body"] == "Khoá sau 3 lần"
    # What was put in before originals were kept takes the pointer once it is put in again.
    before = kb.make_item(kind="rule", key=short["key"], title="Ngắn", body="Khoá sau 5 lần")
    again, changed = kb.apply([before], [p for p in picked if p["title"] == "Ngắn"])
    assert changed == 0 and again[0]["original"]["version"] == 2


def test_an_ai_import_saying_it_is_there_already_keeps_the_original() -> None:
    marked = "Trước\n\n![Ảnh 1](asset:1)\n\nSau"
    made, _, _ = plain.items_of([source(1, "Đặc tả", marked)])
    items, _ = kb.apply([], [{**made[0], "decision": "approve"}])
    answer = {
        "items": [
            {"kind": "rule", "title": "Đặc tả", "body": "", "label": "duplicate", "source": 1}
        ]
    }
    read = ai.read_import(answer, [(LOGIN, "Đặc tả")], kb.by_key(items))
    kb.settle_labels(read.items, items)
    said = [i for i in read.items if i["kind"] == "rule"]
    assert [i["label"] for i in said] == ["duplicate"]
    after, changed = kb.apply(items, [{**i, "decision": "approve"} for i in said])
    assert changed == 0
    kept = next(i for i in after if i["kind"] == "rule")
    assert kept["original"]["version"] == 1 and kept["hash"] == items[0]["hash"]


def test_the_note_of_a_picture_is_its_own() -> None:
    def shot(note: str) -> dict[str, Any]:
        (item,), _, _ = plain.items_of([source(1, "Ảnh", shot=object(), note=note, digest="x")])
        return item

    assert shot("cũ")["hash"] != shot("mới")["hash"]
    items, _ = kb.apply([], [{**shot("cũ"), "decision": "approve"}])
    _, edited = kb.edit_item(items, items[0]["key"], title="Ảnh", body="Ghi chú mới")
    assert edited["body"] == "Ghi chú mới" and edited["original"]["kind"] == "image"


def test_pictures_are_only_named_outside_the_original() -> None:
    text = "![Sơ đồ](asset:12) và ![x](https://a.vn/b.png)"
    assert originals.unmark(text) == "[Sơ đồ] và ![x](https://a.vn/b.png)"
    assert originals.pictures_in(text + " ![y](asset:3)") == [3, 12]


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
