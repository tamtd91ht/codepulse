"""The knowledge base's pure parts (docs/specs/35 §3, §4): keys, labels, applying, comparing."""

from typing import Any

import pytest

from app.docstudio import kb


def item(key: str, title: str, body: str = "", kind: str = "rule") -> dict[str, Any]:
    return kb.make_item(kind=kind, key=key, title=title, body=body)


def proposal(key: str, title: str, body: str, **extra: Any) -> dict[str, Any]:
    p = item(key, title, body)
    p.update({"id": extra.pop("id", 1), "label": "new", "matches": None, "decision": None})
    p.update(extra)
    return p


def test_slug_folds_vietnamese() -> None:
    assert kb.slug("Đăng nhập bằng OTP") == "dang-nhap-bang-otp"
    assert kb.slug("  !!! ") == "muc"


def test_item_key_uses_rule_code_when_it_looks_like_one() -> None:
    assert kb.item_key("Tài khoản", "Đăng nhập", "R1") == "tai-khoan/dang-nhap/r-r1"
    assert kb.item_key("Tài khoản", "Đăng nhập", "AC-2") == "tai-khoan/dang-nhap/r-ac-2"
    # Not a code: the title gives the key.
    assert (
        kb.item_key("TK", "ĐN", "Mật khẩu tối thiểu 8 ký tự")
        == "tk/dn/r-mat-khau-toi-thieu-8-ky-tu"
    )
    assert kb.item_key("TK") == "tk"


def test_hash_follows_content_only() -> None:
    a = item("m/f/r-r1", "R1", "body")
    b = item("m/f/r-r1", "R1", "body ")
    c = item("m/f/r-r1", "R1", "other")
    assert a["hash"] == b["hash"] != c["hash"]
    assert a["parent"] == "m/f"


def test_save_order_and_parents_are_filled() -> None:
    out = kb.ordered(kb.with_parents([item("m/f/r-r1", "R1")]))
    assert [i["key"] for i in out] == ["m", "m/f", "m/f/r-r1"]
    assert [i["kind"] for i in out] == ["module", "function", "rule"]


def test_settle_labels_corrects_the_ai() -> None:
    kb_items = [item("m/f/r-r1", "R1", "old")]
    same = proposal("m/f/r-r1", "R1", "old", id=1, label="new")
    changed = proposal("m/f/r-r1", "R1", "new text", id=2, label="new")
    bogus = proposal("m/f/r-r9", "R9", "x", id=3, label="changed", matches="nope")
    conflict = proposal("m/f/r-r1", "R1", "contrary", id=4, label="conflict")
    kb.settle_labels([same, changed, bogus, conflict], kb_items)
    assert same["label"] == "duplicate"
    assert changed["label"] == "changed"
    assert bogus["label"] == "new" and bogus["matches"] is None
    assert conflict["label"] == "conflict"
    assert changed["existing"]["body"] == "old"


def test_a_match_of_another_kind_is_ignored() -> None:
    kb_items = [item("m", "Module", kind="module")]
    rule = proposal("m/f/r-r1", "R1", "x", label="changed", matches="m")
    kb.settle_labels([rule], kb_items)
    assert rule["matches"] is None and rule["label"] == "new"


def test_apply_takes_only_approved_and_resolves_conflicts() -> None:
    kb_items = [item("m/f/r-r1", "R1", "old")]
    take = proposal("m/f/r-r2", "R2", "two", id=1, decision="approve")
    skip = proposal("m/f/r-r3", "R3", "three", id=2, decision="skip")
    keep = proposal(
        "m/f/r-r1",
        "R1",
        "contrary",
        id=3,
        decision="approve",
        label="conflict",
        resolution="keep_old",
    )
    out, changed = kb.apply(kb_items, [take, skip, keep])
    keys = kb.by_key(out)
    assert set(keys) == {"m/f/r-r1", "m/f/r-r2"}
    assert keys["m/f/r-r1"]["body"] == "old"
    assert changed == 1

    edited = proposal(
        "m/f/r-r1",
        "R1",
        "contrary",
        id=4,
        decision="approve",
        label="conflict",
        resolution="edited",
        edited_body="merged",
    )
    out, changed = kb.apply(kb_items, [edited])
    assert kb.by_key(out)["m/f/r-r1"]["body"] == "merged" and changed == 1


def test_apply_refuses_an_unresolved_conflict() -> None:
    p = proposal("m/f/r-r1", "R1", "x", decision="approve", label="conflict")
    with pytest.raises(ValueError):
        kb.apply([], [p])


def test_apply_a_duplicate_only_updates_the_source() -> None:
    old = item("m/f/r-r1", "R1", "same")
    p = proposal(
        "m/f/r-r1",
        "R1",
        "same",
        decision="approve",
        label="duplicate",
        source={"name": "new.docx", "where": "p.2"},
    )
    out, changed = kb.apply([old], [p])
    assert changed == 0
    assert kb.by_key(out)["m/f/r-r1"]["source"]["name"] == "new.docx"


def test_compare_two_versions() -> None:
    a = [item("m", "M", kind="module"), item("m/f/r-r1", "R1", "a"), item("m/f/r-r2", "R2")]
    b = [item("m", "M", kind="module"), item("m/f/r-r1", "R1", "b"), item("m/f/r-r3", "R3")]
    out = kb.compare(a, b)
    assert (out.added, out.removed, out.changed) == (1, 1, 1)
    assert {c.key: c.change for c in out.changes} == {
        "m/f/r-r1": "changed",
        "m/f/r-r2": "removed",
        "m/f/r-r3": "added",
    }


def test_descendants_bring_children_and_parents() -> None:
    items = kb.ordered(
        kb.with_parents([item("m/f/r-r1", "R1"), item("m/g/r-r2", "R2"), item("n/h/r-x", "X")])
    )
    picked = [i["key"] for i in kb.descendants(items, ["m/f"])]
    assert picked == ["m", "m/f", "m/f/r-r1"]
    assert [i["key"] for i in kb.descendants(items, ["missing"])] == []


def test_as_markdown_outline() -> None:
    text = kb.as_markdown([item("m", "Module", kind="module"), item("m/r-r1", "R1", "Body")])
    assert "## Module" in text and "### R1" in text and "Body" in text


def test_an_item_is_corrected_under_the_same_key() -> None:
    key = "tai-khoan/dang-nhap/r-r1"
    source = {"name": "BRD.docx", "where": "mục 3"}
    items = [
        kb.make_item(kind="module", key="tai-khoan", title="Tài khoản"),
        kb.make_item(kind="rule", key=key, title="Khoá", body="5 lần", code="R1", source=source),
    ]
    after, item = kb.edit_item(items, key, title="Khoá", body="3 lần")
    assert (item["key"], item["body"], item["code"], item["source"]) == (key, "3 lần", "R1", source)
    assert item["hash"] != items[1]["hash"] and after[0] is items[0] and items[1]["body"] == "5 lần"
    with pytest.raises(kb.Unchanged):
        kb.edit_item(items, key, title=" Khoá ", body="5 lần")
    with pytest.raises(KeyError):
        kb.edit_item(items, "khac", title="x", body="")


def test_an_item_leaves_with_all_that_is_under_it() -> None:
    keys = ["a", "a/b", "a/b/r-r1", "a-b", "a-b/c"]
    items = [kb.make_item(kind="module", key=k, title=k) for k in keys]
    left, gone = kb.remove_item(items, "a")
    assert [i["key"] for i in gone] == keys[:3] and [i["key"] for i in left] == keys[3:]
    with pytest.raises(KeyError):
        kb.remove_item(items, "z")


def test_a_pick_does_not_outlive_the_text_it_was_made_against() -> None:
    def rule(n: int, body: str) -> dict[str, Any]:
        return kb.make_item(kind="rule", key=f"a/b/r-r{n}", title=f"R{n}", body=body, code=f"R{n}")

    seen = [rule(1, "a"), rule(2, "a"), rule(3, "a"), rule(4, "a")]
    picks = [{**rule(n, "import"), "label": "changed", "matches": None} for n in (1, 2, 3, 4, 5)]
    picks[3]["label"] = "conflict"
    kb.settle_labels(picks, seen)
    for p in picks:
        p["decision"] = "approve"
    picks[3]["resolution"] = "take_new"
    assert kb.moved_on(picks, seen) == [] and picks[3]["label"] == "conflict"
    # R1 corrected, R2 deleted, R4 corrected; R3 as it was, R5 new all along.
    moved = kb.moved_on(picks, [rule(1, "tay"), rule(3, "a"), rule(4, "tay")])
    assert [p["title"] for p in moved] == ["R1", "R2", "R4"]
    assert [p["label"] for p in picks] == ["changed", "new", "changed", "conflict", "new"]
    assert [p["decision"] for p in picks] == [None, None, "approve", None, "approve"]
    assert picks[0]["existing"]["body"] == "tay" and picks[3]["resolution"] is None


def test_a_rule_written_by_hand_gets_the_key_an_import_would_give_it() -> None:
    items = [kb.make_item(kind="module", key="a", title="A")]
    after, rule = kb.add_rule(items, "a/b", code="R1", title="Khoá", body="5 lần")
    assert (rule["key"], rule["code"]) == (kb.item_key("a", "b", "R1"), "R1")
    assert rule["source"]["name"] == "Nhập tay" and after[0] is items[0] and len(items) == 1
    # A module's rule and the whole dự án's sit in the shared part; without a code: the title.
    assert kb.add_rule(items, "a", code=None, title="Tiền tệ", body="")[1]["key"] == (
        "a/chung/r-tien-te"
    )
    common = kb.add_rule(items, kb.COMMON_KEY, code=None, title="Tiền tệ", body="")[1]
    assert common["key"] == f"{kb.COMMON_KEY}/{kb.SHARED}/r-tien-te"
    with pytest.raises(kb.Taken) as taken:
        kb.add_rule(after, "a/b", code="r1", title="Khác", body="")
    assert taken.value.args[0] == rule
    # The same name without the code is that rule; with another code it is another one.
    with pytest.raises(kb.Taken):
        kb.add_rule(after, "a/b", code=None, title="khoá", body="")
    assert kb.add_rule(after, "a/b", code="R2", title="Khoá", body="")[1]["code"] == "R2"
    # An import gave a rule its code and kept its key: the code is taken all the same.
    kept = kb.make_item(kind="rule", key="a/b/r-phien", title="Phiên", code="R9")
    with pytest.raises(kb.Taken):
        kb.add_rule([kept], "a/b", code="R9", title="Khác", body="")
    assert kb.add_rule([kept], "a/c", code="R9", title="Khác", body="")[1]["key"] == "a/c/r-r9"
