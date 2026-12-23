"""The source library's own logic (docs/specs/35 §10): the status of a source, what one push
takes, how long texts are cut, where items may go, reading Figma, HTML mockups and code."""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.assistant import importers
from app.collector.gitlab.client import GitLabError
from app.docs.synthesis import LinkError
from app.docstudio import ai, figma, kb, library, push, reading
from app.models import BizSource, BizSourceVersion

NOW = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)


def version(**values: Any) -> BizSourceVersion:
    base = {"id": 1, "number": 1, "state": "ready", "meta": {}, "chars": 10, "created_at": NOW}
    return BizSourceVersion(**{**base, **values})


@pytest.mark.parametrize(
    ("values", "imported", "expected"),
    [
        ({"state": "queued"}, None, "working"),
        ({"state": "queued", "created_at": NOW - timedelta(hours=1)}, None, "unreadable"),
        ({"state": "failed"}, None, "unreadable"),
        ({}, None, "new"),
        ({}, "queued", "working"),
        ({}, "writing", "working"),
        ({}, "ready", "review"),
        ({}, "review", "review"),
        ({}, "failed", "new"),
        ({"kb_version": 3}, "applied", "in_kb"),
    ],
)
def test_status(values: dict[str, Any], imported: str | None, expected: str) -> None:
    assert library.status_of(version(**values), imported, NOW) == expected


def test_split_keeps_every_word_and_the_estimate_holds() -> None:
    text = "\n\n".join(f"Đoạn {i} " + "chữ " * 200 for i in range(400))
    parts = library.split(text)
    assert "".join(parts) == text
    assert all(len(p) <= library.PIECE_CHARS for p in parts)
    assert len(parts) <= library.pieces(len(text))
    assert len(library.split("x" * 50_000)) == 3
    assert library.split("ngắn") == ["ngắn"] and library.split("") == []


def entry(source_id: int, chars: int = 100, image: bool = False) -> library.Entry:
    meta = {"mime": "image/png"} if image else {}
    source = BizSource(id=source_id, name=f"s{source_id}", type="doc", place="common")
    return library.Entry(source, version(id=source_id, chars=chars, meta=meta), None)


def test_choose_takes_the_oldest_that_fit() -> None:
    taken, batches = library.choose([entry(i) for i in range(30, 0, -1)])
    assert [e.source.id for e in taken] == list(range(1, 21)) and batches == 1
    # A long one is taken alone at least; what follows only while the calls last.
    taken, batches = library.choose([entry(1, 400_000), entry(2, 400_000), entry(3, 100)])
    assert [e.source.id for e in taken] == [1, 3] and batches <= library.MAX_BATCHES
    taken, batches = library.choose([entry(i, image=True) for i in range(1, 8)])
    assert len(taken) == 7 and batches == 2


def test_real_batches_never_exceed_the_estimate() -> None:
    place = ai.Place("tai-khoan", "Tài khoản")
    sizes = [130_000, 59_000, 100, 200, 61_000]
    entries = [entry(i, n) for i, n in enumerate(sizes, 1)]
    _taken, estimate = library.choose(entries)
    items = [push.Item(i, "doc", f"s{i}", None, {}, place, "a" * n) for i, n in enumerate(sizes, 1)]
    calls = push.batches(items)
    assert len(calls) <= estimate
    assert all(sum(len(p.text) for p in c) <= library.BATCH_CHARS for c in calls)
    assert sum(len(p.text) for c in calls for p in c) == sum(sizes)


FUNCTION = ai.Place("tai-khoan", "Tài khoản", "tai-khoan/dang-nhap", "Đăng nhập")
MODULE = ai.Place("tai-khoan", "Tài khoản")
COMMON = ai.Place(kb.COMMON_KEY, kb.COMMON_TITLE)


def raw(n: int, **values: Any) -> dict[str, Any]:
    base = {"source_n": n, "kind": "rule", "module": "Account", "title": "Khoá", "label": "new"}
    return {**base, **values}


def test_items_stay_where_their_source_was_put() -> None:
    answer = {
        "summary": "x",
        "items": [
            raw(1, function="Login", code="R1", body="Sai 5 lần"),
            raw(1, kind="module", title="Account"),
            raw(1, kind="function", title="Login", body="Mô tả"),
            raw(2, function="Quên mật khẩu", code="R2", body="Gửi OTP"),
            raw(2, code="R3", body="Của cả module"),
            raw(3, code="R4", body="Múi giờ +7", matches="tai-khoan/dang-nhap/r-r1"),
        ],
    }
    given = [(FUNCTION, "a.docx"), (MODULE, "b.docx"), (COMMON, "c.docx")]
    items = {i["key"]: i for i in ai.read_import(answer, given).items}
    assert set(items) == {
        "tai-khoan/dang-nhap/r-r1",
        "tai-khoan/dang-nhap",
        "tai-khoan/quen-mat-khau",  # only spoken of: added under its name
        "tai-khoan/quen-mat-khau/r-r2",
        "tai-khoan/chung/r-r3",
        "chung-toan-du-an/chung/r-r4",
    }
    assert items["tai-khoan/dang-nhap"]["title"] == "Đăng nhập"  # the tree's name, not the AI's
    assert items["tai-khoan/dang-nhap/r-r1"]["source"]["name"] == "a.docx"
    shared = items["chung-toan-du-an/chung/r-r4"]
    assert shared["matches"] is None and "tai-khoan/dang-nhap/r-r1" in shared["reason"]


def test_a_duplicate_takes_its_text_from_the_knowledge() -> None:
    def item(key: str, title: str, body: str, kind: str = "rule") -> dict[str, Any]:
        return kb.make_item(kind=kind, key=key, title=title, body=body)

    known = kb.by_key(
        [
            item("tai-khoan/dang-nhap", "Đăng nhập", "Mô tả", "function"),
            item("tai-khoan/dang-nhap/r-r1", "Khoá tài khoản", "Sai 5 lần thì khoá"),
            item("tai-khoan/dang-nhap/r-r2", "OTP", "OTP 6 số"),
            item("chung-toan-du-an/chung/r-r9", "Múi giờ", "Múi giờ +7"),
        ]
    )
    answer = {
        "summary": "x",
        "items": [
            raw(1, title="Khoá", label="duplicate", matches="tai-khoan/dang-nhap/r-r1"),
            raw(1, kind="function", title="Login"),  # a heading never empties the description
            raw(1, code="R2", title="OTP", label="changed", matches="tai-khoan/dang-nhap/r-r2"),
            raw(1, code="R9", label="duplicate", matches="chung-toan-du-an/chung/r-r9"),
            raw(1, code="R7", title="Lạ", label="duplicate", matches="khong/co"),
        ],
    }
    read = ai.read_import(answer, [(FUNCTION, "a.docx")], known)
    kb.settle_labels(read.items, list(known.values()))
    items = {i["key"]: i for i in read.items}
    lock = items["tai-khoan/dang-nhap/r-r1"]
    assert (lock["label"], lock["title"]) == ("duplicate", "Khoá tài khoản")
    assert lock["body"] == "Sai 5 lần thì khoá"
    assert items["tai-khoan/dang-nhap"]["body"] == "Mô tả"
    otp = items["tai-khoan/dang-nhap/r-r2"]
    assert (otp["label"], otp["body"]) == ("duplicate", "OTP 6 số")
    # Another place's rule: proposed here with its text, that place is not written.
    shared = items["tai-khoan/dang-nhap/r-r9"]
    assert (shared["label"], shared["body"], shared["matches"]) == ("new", "Múi giờ +7", None)
    lost = items["tai-khoan/dang-nhap/r-r7"]
    assert (lost["label"], lost["body"], lost["decision"]) == ("new", "", "skip")
    assert len(read.warnings) == 2 and "OTP" in read.warnings[0] and "Lạ" in read.warnings[1]


def test_a_text_from_the_knowledge_never_mixes_with_a_source() -> None:
    def item(key: str, body: str) -> dict[str, Any]:
        return kb.make_item(kind="rule", key=key, title=key, body=body)

    lock = "tai-khoan/dang-nhap/r-r1"
    known = kb.by_key([item(lock, "Sai 5 lần"), item("chung-toan-du-an/chung/r-r1", "Múi giờ +7")])

    def read(*items: dict[str, Any], place: ai.Place = FUNCTION) -> list[dict[str, Any]]:
        return ai.read_import({"summary": "", "items": list(items)}, [(place, "a")], known).items

    # The same code in another place: this place's rule keeps its own text.
    other = raw(1, code="R1", label="duplicate", matches="chung-toan-du-an/chung/r-r1")
    (kept,) = read(other)
    assert (kept["key"], kept["body"]) == (lock, "Sai 5 lần")
    # Two parts, one with the new text and one that only names the rule, in either order.
    said = raw(1, code="R1", body="Sai 3 lần", label="changed", matches=lock)
    named = raw(1, code="R1", label="duplicate", matches=lock)
    for parts in ((said, named), (named, said)):
        found: dict[str, dict[str, Any]] = {}
        for part in parts:
            assert push.merge(found, read(part)) == []
        items = list(found.values())
        kb.settle_labels(items, list(known.values()))
        assert [(i["body"], i["label"]) for i in items] == [("Sai 3 lần", "changed")]
        assert "filled" not in items[0]
    # Named only at first, its text in a later part: no longer left out.
    lost = raw(1, code="R8", label="duplicate", matches="khong/co")
    found = {}
    push.merge(found, read(lost))
    push.merge(found, read(raw(1, code="R8", body="Mới")))
    assert [(i["body"], i["decision"]) for i in found.values()] == [("Mới", None)]
    # A rule found under its own function adds no function of another name.
    alias = {**named, "function": "Login"}
    assert [i["key"] for i in read(alias, place=MODULE)] == [lock]


def test_a_function_only_spoken_of_keeps_its_name() -> None:
    answer = {"summary": "", "items": [raw(1, function="Tạo đơn hàng", code="R1", body="x")]}
    read = ai.read_import(answer, [(MODULE, "a")], {})
    names = {i["key"]: (i["kind"], i["title"]) for i in read.items}
    assert names["tai-khoan/tao-don-hang"] == ("function", "Tạo đơn hàng")
    # Put in a function by the user: the tree names it, not the model.
    login = {"summary": "", "items": [raw(1, function="Login", code="R1", body="x")]}
    keys = [i["key"] for i in ai.read_import(login, [(FUNCTION, "a")], {}).items]
    assert keys == ["tai-khoan/dang-nhap/r-r1"]


def test_merge_keeps_both_texts_and_says_so() -> None:
    def read(body: str, label: str = "new") -> list[dict[str, Any]]:
        answer = {"summary": "", "items": [raw(1, code="R1", body=body, label=label)]}
        return ai.read_import(answer, [(FUNCTION, "a")]).items

    found: dict[str, dict[str, Any]] = {}
    assert push.merge(found, read("Sai 5 lần")) == []
    assert push.merge(found, read("Sai 5 lần")) == []
    assert len(push.merge(found, read("Sai 3 lần", "conflict"))) == 1
    item = found["tai-khoan/dang-nhap/r-r1"]
    assert "Sai 5 lần" in item["body"] and "Sai 3 lần" in item["body"]
    assert item["label"] == "conflict"


def test_inherited_rules() -> None:
    def item(kind: str, key: str) -> dict[str, Any]:
        return kb.make_item(kind=kind, key=key, title=key)

    items = kb.with_parents(
        [
            item("rule", "tai-khoan/dang-nhap/r-r1"),
            item("rule", "tai-khoan/chung/r-r2"),
            item("rule", "chung-toan-du-an/chung/r-r3"),
            item("rule", "don-hang/chung/r-r4"),
        ]
    )
    keys = {i["key"] for i in kb.inherited(items, ["tai-khoan/dang-nhap"]) if i["kind"] == "rule"}
    assert keys == {"tai-khoan/chung/r-r2", "chung-toan-du-an/chung/r-r3"}
    assert kb.inherited(items, []) == [] and kb.inherited(items, ["khong-co"]) == []
    titles = {i["key"]: i["title"] for i in items}
    assert titles["chung-toan-du-an"] == "Chung toàn dự án" and titles["tai-khoan/chung"] == "Chung"
    prompt = ai.cases_prompt(project="P", items=[items[0]], shared=[items[1]])
    assert "tai-khoan/chung/r-r2" in prompt.user


def test_the_knowledge_near_a_place_is_sent_in_full() -> None:
    rows = [
        kb.make_item(kind="rule", key="a/x/r-r1", title="R1", body="gần"),
        kb.make_item(kind="rule", key="a/y/r-r2", title="R2", body="cùng module"),
        kb.make_item(kind="rule", key="b/z/r-r3", title="R3", body="xa"),
    ]
    near, far = ai.split_knowledge(kb.with_parents(rows), ["a/x"])
    assert {"a/x/r-r1", "a/y/r-r2"} <= {i["key"] for i in near}
    assert [i["body"] for i in far] == [""] * len(far) and "b/z/r-r3" in {i["key"] for i in far}


def test_place_answers() -> None:
    keys = {"tai-khoan", "tai-khoan/dang-nhap"}
    exact = ai.read_place({"target": "existing", "key": "tai-khoan", "reason": "r"}, keys)
    assert exact is not None and exact["key"] == "tai-khoan"
    named = ai.read_place(
        {"target": "new", "module": "Tài khoản", "function": "Đăng nhập", "reason": ""}, keys
    )
    assert named is not None and named["key"] == "tai-khoan/dang-nhap"
    new = ai.read_place({"target": "new", "module": "Đơn hàng", "reason": ""}, keys)
    assert new is not None and new["key"] is None and new["module"] == "Đơn hàng"
    common = ai.read_place({"target": "common", "reason": ""}, keys)
    assert common is not None and common["place"] == "common"
    assert ai.read_place({"target": "existing", "key": "khac", "reason": ""}, keys) is None
    assert ai.read_place("?", keys) is None


# -- Figma ----------------------------------------------------------------------------------------

LINK = "https://www.figma.com/design/AbCdEfGhIj123/Dang-nhap?node-id=1-2&t=x"
FRAME = {
    "type": "FRAME",
    "name": "Đăng nhập",
    "children": [
        {"type": "TEXT", "name": "t", "characters": "Sai quá 5 lần\nkhoá 15 phút"},
        {"type": "TEXT", "name": "h", "characters": "ẩn", "visible": False},
        {"type": "FRAME", "name": "Nút", "children": [{"type": "TEXT", "characters": "Gửi"}]},
    ],
}


def test_figma_links() -> None:
    assert figma.parse(LINK) == ("AbCdEfGhIj123", "1:2")
    assert figma.parse("https://figma.com/file/AbCdEfGhIj123") == ("AbCdEfGhIj123", None)
    for bad in (
        "http://figma.com/file/AbCdEfGhIj123",
        "https://figma.com.evil.vn/file/AbCdEfGhIj123",
        "https://www.figma.com/community/x",
    ):
        assert figma.parse(bad) is None


def test_figma_reads_words_and_waits_when_busy() -> None:
    calls: list[httpx.Request] = []
    waits: list[float] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "3"})
        return httpx.Response(200, json={"name": "App", "nodes": {"1:2": {"document": FRAME}}})

    title, text = figma.fetch(
        LINK, "tok", transport=httpx.MockTransport(answer), sleep=waits.append
    )
    assert title == "App · Đăng nhập" and waits == [3.0]
    assert "Sai quá 5 lần khoá 15 phút" in text and "- Gửi" in text and "ẩn" not in text
    assert calls[0].headers["X-Figma-Token"] == "tok" and calls[0].url.host == "api.figma.com"


@pytest.mark.parametrize(("status", "words"), [(403, "token"), (404, "không thấy"), (500, "bận")])
def test_figma_errors(status: int, words: str) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(status))
    with pytest.raises(figma.FigmaError, match=words):
        figma.fetch(LINK, "tok", transport=transport, sleep=lambda s: None)
    with pytest.raises(figma.FigmaError, match="FIGMA_TOKEN"):
        figma.fetch(LINK, "")


# -- files and code -------------------------------------------------------------------------------


def test_html_mockup_keeps_forms() -> None:
    page = (
        b"<html><title>Dang nhap</title><header>Logo</header><script>x()</script>"
        b"<form><p>Email</p><input placeholder='Nhap email'><button>Gui</button></form></html>"
    )
    title, text = importers.from_html(page)
    assert title == "Dang nhap" and "Nhap email" in text and "Gui" in text and "Logo" in text
    assert "x()" not in text


class Git:
    def __init__(self, files: dict[str, str]) -> None:
        self.files = files

    def commit(self, project_id: int, ref: str) -> dict[str, str]:
        if ref != "main":
            raise GitLabError("no", 404)
        return {"id": "a" * 40}

    def tree_paths(self, project_id: int, sha: str, limit: int, under: str = "") -> list[str]:
        return [p for p in self.files if not under or p.startswith(under + "/")]

    def file_capped(self, project_id: int, path: str, ref: str, max_bytes: int) -> str | None:
        assert ref == "a" * 40
        return self.files[path] if len(self.files[path]) <= max_bytes else None


REPO = reading.Repo(None, 7, "g/r", "main")  # type: ignore[arg-type]


def test_code_is_pinned_to_a_commit_and_leaves_secrets_out() -> None:
    git: Any = Git({"src/a.py": "A = 1", "src/.env.py": "K", "src/logo.png": "", "x/b.py": "B"})
    meta = reading.pin_code(git, REPO, {"path": "src"}, [".env*"])
    assert meta["commit"] == "a" * 40 and meta["files"] == ["src/a.py"] and meta["ref"] == "main"
    assert reading.read_code(git, REPO, meta) == "### File `src/a.py`\n\nA = 1"
    with pytest.raises(LinkError, match="nhánh"):
        reading.pin_code(git, REPO, {"path": "src", "ref": "khong-co"}, [])
    with pytest.raises(LinkError, match="không có file"):
        reading.pin_code(git, REPO, {"path": "sr"}, [])
    many: Any = Git({f"src/{i}.py": "x" for i in range(41)})
    with pytest.raises(LinkError, match="41 file"):
        reading.pin_code(many, REPO, {"path": ""}, [])


def test_one_file_and_files_left_out_are_said() -> None:
    git: Any = Git({"a/x.py": "X", "a/big.sql": "x" * 300_000})
    assert reading.pin_code(git, REPO, {"path": "a/x.py"}, [])["files"] == ["a/x.py"]
    meta = reading.pin_code(git, REPO, {"path": "a"}, [])
    assert "X" in reading.read_code(git, REPO, meta) and meta["skipped"] == ["a/big.sql"]


def test_a_conflict_inside_one_answer_is_not_lost() -> None:
    items = [
        raw(1, code="R1", body="Sai 5 lần"),
        raw(1, code="R1", body="Sai 3 lần", label="conflict"),
    ]
    read = ai.read_import({"summary": "", "items": items}, [(FUNCTION, "a")])
    assert read.items[0]["label"] == "conflict" and len(read.warnings) == 1


def test_an_item_of_no_known_source_is_not_filed_by_guessing() -> None:
    lost = raw(9, code="R2", body="?")
    answer = {"summary": "", "items": [raw(1, code="R1", body="x"), lost]}
    read = ai.read_import(answer, [(FUNCTION, "a"), (COMMON, "b")])
    assert len(read.items) == 1 and "không nói rõ" in read.warnings[0]
    assert len(ai.read_import(answer, [(FUNCTION, "a")]).items) == 2  # only one place it can be


def test_links_and_refs() -> None:
    assert reading.is_code_link("https://raw.githubusercontent.com/o/r/main/a.py?x=1")
    assert not reading.is_code_link("https://x.vn/quy-dinh.html")
    assert reading.shown_url("https://x.vn/a?token=abc") == "https://x.vn/a"
    assert reading.clean_ref(" feature/login ") == "feature/login"
    for bad in ("../../12", "a b", "a?x", "-x", "a%2f"):
        with pytest.raises(LinkError):
            reading.clean_ref(bad)


def test_paths_and_digest() -> None:
    assert reading.clean_path("/src/app/") == "src/app" and reading.clean_path("") == ""
    for bad in ("../x", "a//b", "a/./b"):
        with pytest.raises(LinkError):
            reading.clean_path(bad)
    assert reading.digest("a  b\n\nc") == reading.digest("a b c") != reading.digest("a b d")
