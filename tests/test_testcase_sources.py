"""docs/specs/30 §16: the sources of AI test cases, without a database."""

from app.docs.synthesis import Fetched
from app.docstudio import kb
from app.testcases import ai, sources

BRD = """# BRD Đăng nhập

Mở đầu.

## Phạm vi
Web.

## Quy tắc
R1 khoá 5 lần.

### Ngoại lệ
Admin.
"""


def test_outline_skips_the_title_and_pick_keeps_order() -> None:
    paths = [s["path"] for s in sources.outline(BRD)]
    assert paths == ["BRD Đăng nhập > Phạm vi", "BRD Đăng nhập > Quy tắc"]
    text, missing = sources.pick(BRD, [paths[1], paths[0], "Không có"])
    assert text.index("Phạm vi") < text.index("Quy tắc") and "Ngoại lệ" in text
    assert "Mở đầu" not in text and missing == ["Không có"]
    assert sources.pick(BRD, []) == (BRD.strip(), [])
    nested = "BRD Đăng nhập > Quy tắc > Ngoại lệ"
    assert sources.pick(BRD, [paths[1], nested])[0].count("Ngoại lệ") == 1
    assert sources.outline("chỉ có chữ") == []


def _items(body: str = "5 lần") -> list[dict[str, object]]:
    return [
        kb.make_item(kind="module", key="tk", title="Tài khoản"),
        kb.make_item(kind="function", key="tk/dn", title="Đăng nhập"),
        kb.make_item(kind="rule", key="tk/dn/r-r1", title="Khoá", body=body, code="R1"),
        kb.make_item(kind="module", key="tk2", title="Khác"),
    ]


def test_scope_digest_follows_what_is_under_the_item() -> None:
    before = sources.scope_digest(_items(), "tk/dn")
    assert before and before == sources.scope_digest(_items(), "tk/dn")
    assert before != sources.scope_digest(_items("3 lần"), "tk/dn")
    assert sources.scope_digest(_items(), "tk2") == sources.scope_digest(_items("3 lần"), "tk2")
    assert sources.scope_digest(_items(), "khong-co") is None


def test_numbers_match_the_prompt_and_cuts_are_said() -> None:
    fetched = [
        Fetched(url="", name="hỏng", error="trống"),
        Fetched(url="", name="A", title="A", text="a", origin={"kind": "biz_doc", "id": 1}),
        Fetched(url="", name="B", title="B", text="b", truncated=True),
    ]
    facts = sources.numbered(fetched)
    assert [f.get("n") for f in facts] == [None, 1, 2]
    assert facts[1]["origin"] == {"kind": "biz_doc", "id": 1} and "origin" not in facts[2]
    prompt = ai.generate_prompt(
        project="P", suite="S", sources=fetched, existing=[], count=1, instruction=None
    ).user
    assert '<source n="1" name="A"' in prompt and '<source n="2" name="B"' in prompt
    warning = sources.cut_warning(fetched)
    assert warning and "B" in warning
    assert sources.cut_warning(fetched[:2]) is None


def test_proposals_cite_only_what_was_shown() -> None:
    case = {
        "title": "Kiểm tra khoá",
        "priority": "high",
        "steps_list": [{"content": "Sai 5 lần", "expected": "Khoá"}],
        "sources": [2, 9, "x", 2],
        "refs": ["`tk/dn/r-r1`", "bịa"],
    }
    [got] = ai.proposed([case], 5, sources={1, 2}, refs={"tk/dn/r-r1"})
    assert got["sources"] == [2] and got["refs"] == ["tk/dn/r-r1"]
    [plain] = ai.proposed([case], 5)
    assert "sources" not in plain and "refs" not in plain
