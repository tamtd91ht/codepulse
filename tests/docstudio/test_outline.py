"""Import without a model (docs/specs/38 §6): a document cut by its own structure, the preview a
person corrects, and what is kept out of the knowledge."""

import time
from typing import Any

import pytest

from app.docstudio import ai, kb, outline, plain, preview
from app.docstudio.push import Item, fitting, strays

MODULE = ai.Place("bang-gia", "Bảng giá")
SIGN_UP = ai.Place("tai-khoan", "Tài khoản", "tai-khoan/luong-dang-ky", "Luồng đăng ký")
BRD = """# BRD Quản lý bảng giá

Tài liệu mô tả bảng giá.

## 1. Lịch sử thay đổi

| Phiên bản | Ngày |
|---|---|
| 1.0 | 01/09 |

## 2. Tạo bảng giá

### 2.1 Mô tả

Người dùng tạo bảng giá mới.

![Ảnh 1](asset:1)

### 2.2 Quy tắc nghiệp vụ

| Mã | Quy tắc | Ghi chú |
|---|---|---|
| R1 | Tên bảng giá là duy nhất | Không phân biệt hoa thường |
| R2 | Giá lớn hơn 0 | |

### 2.3 Acceptance Criteria

- AC-1: Tạo thành công thì hiện thông báo
- AC-2: Trùng tên thì báo lỗi
"""


def source(name: str, text: str, place: ai.Place = MODULE, n: int = 1) -> Item:
    return Item(
        version_id=n, type="doc", name=name, note=None, meta={}, place=place, text=text, digest="d"
    )


def made(name: str = "BRD.docx", text: str = BRD, place: ai.Place = MODULE) -> list[dict[str, Any]]:
    items, _, _ = plain.items_of([source(name, text, place)])
    kb.settle_labels(items, [])
    for item in items:
        item["decision"] = item["decision"] or "approve"
    return items


def rules(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {i["code"] or i["title"]: i for i in items if i["kind"] == "rule"}


def test_a_brd_is_cut_into_its_rules() -> None:
    items = made()
    by = rules(items)
    assert {"R1", "R2", "AC-1", "AC-2", "Mô tả"} <= set(by)
    assert by["R1"]["key"] == "bang-gia/tao-bang-gia/r-r1"
    assert "Không phân biệt hoa thường" in by["R1"]["body"]
    assert by["AC-2"]["body"] == "Trùng tên thì báo lỗi"
    assert by["R1"]["source"]["line"] == 23 and "dòng 23" in by["R1"]["source"]["where"]
    # The picture stays with its part, at its lines of the source.
    assert by["Mô tả"]["original"]["lines"] == [15, 17] and not by["Mô tả"]["original"]["whole"]
    assert by["Lịch sử thay đổi"]["decision"] == "skip"
    assert "BRD.docx" not in by and not preview.waiting(items, False)


def test_no_word_is_left_out() -> None:
    covered = {n for p in outline.read(BRD) for n in range(p.first, p.last + 1)}
    for n, line in enumerate(BRD.split("\n"), start=1):
        plain_line = not line.strip() or line.startswith(
            ("# ", "## 2", "### 2", "## 1", "|---", "| Mã")
        )
        assert plain_line or n in covered, line


@pytest.mark.parametrize("text", ["Bước 1: mở trang", "HTTP 200: thành công", "Hình 2: màn hình"])
def test_a_numbered_word_is_no_rule(text: str) -> None:
    assert [p.code for p in outline.read(text)] == [None]


def test_code_in_a_fence_is_not_read_as_structure() -> None:
    parts = outline.read("## Ví dụ\n\n```\n# R1: không phải quy tắc\nR2: cũng không\n```")
    assert len(parts) == 1 and parts[0].code is None and "R2: cũng không" in parts[0].text


def test_the_same_code_twice_keeps_both() -> None:
    items = made(text="## A\n\nR1: một\n\n## B\n\nR1: hai", place=SIGN_UP)
    said = [i for i in items if i["kind"] == "rule"]
    assert [i["code"] for i in said] == ["R1", None] and len({i["key"] for i in said}) == 2
    assert [i["body"] for i in said] == ["một", "hai"]


def test_a_file_without_structure_is_held_until_somebody_cuts_it() -> None:
    text = "Khoá sau 5 lần sai.\n\nMở khoá bằng email."
    items = made("Quy định.docx", text)
    (item,) = items
    assert preview.held(item) == "whole" and preview.waiting(items, False) == [item]
    assert preview.waiting(items, True) == []  # a model said so: the approver judges
    cut = preview.cut(items, item["id"], [3], text, [])
    assert [i["body"] for i in cut] == ["Khoá sau 5 lần sai.", "Mở khoá bằng email."]
    assert not preview.waiting(cut, False) and len({i["id"] for i in cut}) == 2
    named = preview.edit(items, item["id"], {"title": "Khoá tài khoản"}, [], {})
    assert not preview.waiting(named, False)


def test_a_long_part_is_held_and_cut_without_losing_a_word() -> None:
    text = "## Mô tả\n\n" + "\n".join(f"Dòng {n} " + "chữ " * 30 for n in range(40))
    items = made(text=text + "\n\n## Khác\n\nngắn")
    long = next(i for i in items if preview.held(i) == "long")
    at = [13, 23, 33]
    parts = preview.cut(items, long["id"], at, text + "\n\n## Khác\n\nngắn", [])
    bodies = [i["body"] for i in parts if i["source"]["line"] < 43]
    assert "\n".join(bodies).split() == "\n".join(text.split("\n")[2:]).split()
    with pytest.raises(preview.NotAllowed):
        preview.cut(items, long["id"], [999], text, [])


def test_an_item_moves_to_another_place() -> None:
    items = made()
    r1 = rules(items)["R1"]
    nodes = {"tai-khoan": "Tài khoản", "tai-khoan/luong-dang-ky": "Luồng đăng ký"}
    given = {"module": "tai-khoan", "function": "tai-khoan/luong-dang-ky", "code": "BR.7"}
    moved = rules(preview.edit(items, r1["id"], given, [], nodes))["BR.7"]
    assert moved["key"] == "tai-khoan/luong-dang-ky/r-br-7" and moved["body"] == r1["body"]
    assert moved["source"]["line"] == 23 and moved["source"]["as"] == r1["key"]
    assert moved["decision"] == "approve"
    # A new place is proposed with it, under the name given.
    fresh = preview.edit(items, r1["id"], {"module": "Ví", "function": "Nạp tiền"}, [], nodes)
    names = {i["key"]: i["title"] for i in fresh if i["kind"] != "rule"}
    assert names["vi"] == "Ví" and names["vi/nap-tien"] == "Nạp tiền"
    with pytest.raises(preview.NotAllowed):  # R2 has that code here
        preview.edit(items, r1["id"], {"code": "R2"}, [], nodes)
    assert rules(items)["R1"]["key"] == "bang-gia/tao-bang-gia/r-r1"  # nothing changed in place


def test_text_with_a_picture_is_not_retyped() -> None:
    items = made()
    with pytest.raises(preview.NotAllowed):
        preview.edit(items, rules(items)["Mô tả"]["id"], {"body": "khác"}, [], {})
    r1 = rules(items)["R1"]
    said = rules(preview.edit(items, r1["id"], {"body": "Tên không trùng"}, [], {}))["R1"]
    assert said["body"] == "Tên không trùng" and said["hash"] != r1["hash"]


def test_a_new_version_says_what_it_dropped() -> None:
    known, _ = kb.apply([], made())
    items, _, _ = plain.items_of(
        [source("BRD.docx", BRD.replace("| R2 | Giá lớn hơn 0 | |\n", ""))]
    )
    kb.settle_labels(items, known)
    (lost,) = kb.gone(items, known, [i["key"] for i in known])
    assert lost["code"] == "R2" and lost["label"] == "gone" and lost["decision"] == "skip"
    assert {i["label"] for i in items if i["kind"] == "rule" and i["decision"] != "skip"} == {
        "duplicate"
    }
    proposals = [*items, {**lost, "id": 99}]
    assert kb.moved_on(proposals, known) == []
    kept, changed = kb.apply(known, proposals)
    assert changed == 0 and "R2" in rules(kept)
    after, changed = kb.apply(known, [{**lost, "id": 99, "decision": "approve"}])
    assert changed == 1 and "R2" not in rules(after) and "R1" in rules(after)


def test_a_source_in_the_wrong_place_is_said() -> None:
    text = BRD + "\nchữ " * 100
    places = [("bang-gia", "Bảng giá"), ("tai-khoan", "Tài khoản")]
    (warning,) = strays([source("BRD_BangGia", text, SIGN_UP)], places)
    assert "Luồng đăng ký" in warning and "chuyển sang “Bảng giá”" in warning
    assert strays([source("BRD_BangGia", text, MODULE)], places) == []
    assert strays([source("Ghi chú", "ngắn", SIGN_UP)], places) == []


def test_codes_in_levels_are_read_whole() -> None:
    parts = outline.read("R1.1: Tên là duy nhất\nR1.2: Giá lớn hơn 0\nR1-R5 áp dụng cho đại lý")
    assert [(p.code, p.title) for p in parts] == [
        ("R1.1", "Tên là duy nhất"),
        ("R1.2", "Giá lớn hơn 0"),
    ]
    assert "R1-R5 áp dụng" in parts[1].text  # speaks of several rules: no rule of its own
    (row,) = outline.read("| Mã | Quy tắc |\n|---|---|\n| FR-1.1 | Đăng nhập |")
    assert row.code == "FR-1.1" and kb.rule_code(row.code) == "FR-1.1"


def test_a_heading_that_says_it_all_is_a_rule() -> None:
    text = "## Khoá sau 5 lần sai\n## Mở khoá\nGửi email\n## 5 lần sai thì khoá\nNhập lại"
    titles = [p.title for p in outline.read(text)]
    assert titles == ["Khoá sau 5 lần sai", "Mở khoá", "5 lần sai thì khoá"]


def test_a_row_without_a_code_keeps_its_columns() -> None:
    parts = outline.read("| Mã | Quy tắc |\n|---|---|\n| R1 | Một |\n| | Tiếp theo |")
    assert [(p.code, p.text) for p in parts] == [("R1", "Một"), (None, "Quy tắc: Tiếp theo")]


@pytest.mark.parametrize(
    "line", ["# a" + " " * 5000 + "b", "R1" + " " * 5000, "| a |\n" + "-" * 9000]
)
def test_a_strange_line_costs_nothing(line: str) -> None:
    began = time.perf_counter()
    outline.read(line)
    assert time.perf_counter() - began < 1


def test_an_edit_never_settles_a_contradiction() -> None:
    known = [
        kb.make_item(kind="rule", key="bang-gia/chung/r-r1", code="R1", title="Tên", body="Cũ")
    ]
    item = {
        **kb.make_item(kind="rule", key="bang-gia/chung/r-r1", code="R1", title="Tên", body="Mới"),
        "id": 1,
        "label": "conflict",
        "matches": "bang-gia/chung/r-r1",
        "decision": "approve",
    }
    (typo,) = preview.edit([item], 1, {"title": "Tên bảng giá"}, known, {})
    assert typo["label"] == "conflict" and typo["matches"] == known[0]["key"]
    recoded = preview.edit([item], 1, {"code": "R8"}, known, {})[-1]
    assert recoded["label"] == "conflict"


def test_the_words_put_in_by_hand_are_measured_too() -> None:
    r1 = rules(made())["R1"]
    assert preview.held({**r1, "resolution": "edited", "edited_body": "x" * 2000}) == "long"


def test_cut_the_same_way_again_it_is_the_same_rules() -> None:
    text = "Khoá sau 5 lần sai.\n\nMở khoá bằng email."
    first = made("Quy định.docx", text)
    known, _ = kb.apply([], preview.cut(first, first[0]["id"], [3], text, []))
    again, _, _ = plain.items_of([source("Quy định.docx", text)])
    kb.settle_labels(again, known)
    items = [
        *again,
        *(
            {**g, "id": 90 + n}
            for n, g in enumerate(kb.gone(again, known, [i["key"] for i in known]))
        ),
    ]
    cut = preview.cut(items, again[0]["id"], [3], text, known)
    assert [i["label"] for i in cut] == ["duplicate", "duplicate"]


def test_a_correction_outlives_the_next_version() -> None:
    items = made()
    r1 = rules(items)["R1"]
    fixed = preview.edit(items, r1["id"], {"code": "R9", "title": "Tên không trùng"}, [], {})
    known, _ = kb.apply([], fixed)
    theirs = {i["key"] for i in known}
    fresh, _, _ = plain.items_of([source("BRD.docx", BRD, n=2)])
    kb.carried(fresh, known, theirs)
    kb.settle_labels(fresh, known)
    assert kb.gone(fresh, known, theirs) == []
    r9 = rules(fresh)["R9"]
    assert r9["label"] == "duplicate" and r9["title"] == "Tên không trùng"
    said, _, _ = plain.items_of([source("BRD.docx", BRD.replace("duy nhất", "bắt buộc"), n=3)])
    kb.carried(said, known, theirs)
    kb.settle_labels(said, known)
    changed = rules(said)["R9"]
    assert changed["label"] == "changed" and "bắt buộc" in changed["body"]


def test_another_picture_is_a_change_and_another_number_is_not() -> None:
    def digest(text: str, images: dict[str, str]) -> str:
        given = source("BRD.docx", text)
        given.meta = {"images": images}
        items, _, _ = plain.items_of([given])
        return str(rules(items)["Mô tả"]["hash"])

    before = digest(BRD, {"1": "aa"})
    assert digest(BRD, {"1": "bb"}) != before
    assert digest(BRD.replace("asset:1", "asset:2"), {"1": "zz", "2": "aa"}) == before


def test_a_long_row_is_cut_at_its_sentences() -> None:
    said = " ".join(f"Câu {n} {'chữ ' * 40}." for n in range(12))
    items = made(text=f"| Mã | Quy tắc |\n|---|---|\n| R1 | {said} |")
    r1 = rules(items)["R1"]
    pieces = preview.units(r1)
    assert preview.held(r1) == "long" and pieces and len(pieces) == 12
    parts = preview.cut(items, r1["id"], [5, 9], "", [])
    rows = [i for i in parts if i["kind"] == "rule"]
    assert " ".join(i["body"] for i in rows).split() == said.split()
    assert rows[0]["key"] == r1["key"] and not preview.waiting(parts, False)


def test_a_source_goes_in_whole_or_waits() -> None:
    def many(version: int, count: int) -> list[dict[str, Any]]:
        origin = {"name": str(version), "version": version}
        return [
            kb.make_item(kind="rule", key=f"m/f/r-{version}-{n}", title="t", source=origin)
            for n in range(count)
        ]

    items = [source("1", "", n=1), source("2", "", n=2), source("3", "", n=3)]
    kept, left = fitting([*many(1, 200), *many(2, 200), *many(3, 50)], items)
    assert left == {2} and len(kept) == 250
