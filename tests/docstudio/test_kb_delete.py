"""Several items out of the knowledge at once, and what a source put there (docs/specs/35 §12.9)."""

from typing import Any

from app.docstudio import kb


def _items() -> list[dict[str, Any]]:
    return [
        kb.make_item(kind="module", key="tk", title="Tài khoản", source={"name": "a.md"}),
        kb.make_item(kind="function", key="tk/dn", title="Đăng nhập", source={"name": "a.md"}),
        kb.make_item(
            kind="rule", key="tk/dn/r-r1", title="Khoá", code="R1", source={"name": "a.md"}
        ),
        kb.make_item(kind="rule", key="tk/dn/r-r2", title="Mở", code="R2", source={"name": "b.md"}),
        kb.make_item(kind="function", key="tk/quen", title="Quên", source={"name": "a.md"}),
    ]


def test_a_place_that_still_holds_something_stays() -> None:
    left, gone = kb.without(_items(), ["tk", "tk/dn", "tk/dn/r-r1", "tk/quen", "khong-co"])
    assert [i["key"] for i in gone] == ["tk/dn/r-r1", "tk/quen"]
    assert [i["key"] for i in left] == ["tk", "tk/dn", "tk/dn/r-r2"]


def test_everything_named_goes_with_its_places() -> None:
    left, gone = kb.without(_items(), [i["key"] for i in _items()])
    assert left == [] and len(gone) == 5


def test_what_a_source_put_under_a_place() -> None:
    items = _items()
    assert kb.from_source(items, "a.md", "tk/dn") == ["tk/dn", "tk/dn/r-r1"]
    assert kb.from_source(items, "b.md", None) == ["tk/dn/r-r2"]
    assert kb.from_source(items, "", None) == [] and kb.from_source(items, "a.md", "t") == []
