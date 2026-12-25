"""docs/specs/38 §3: nothing goes without being asked about, with what rests on it."""

from fastapi.testclient import TestClient

from app.api.main import app
from app.docstudio import impact, kb


def items() -> list[dict[str, object]]:
    def item(kind: str, key: str, title: str, body: str = "") -> dict[str, object]:
        code = title if kind == "rule" else None
        return kb.make_item(kind=kind, key=key, title=title, body=body, code=code)

    return [
        item("module", "a", "A"),
        item("function", "a/x", "X"),
        item("rule", "a/x/r-r1", "R1"),
        item("rule", "a/x/r-r2", "R2"),
        item("module", "ab", "AB"),
        item("rule", "ab/chung/r-r1", "R1"),
    ]


DOCS = [
    {
        "id": 1,
        "kind": "testcases",
        "title": "Bộ X",
        "status": "approved",
        "refs": {"a/x": "h", "a/x/r-r1": "h"},
        "cases": [{"refs": ["a/x/r-r1"]}, {"refs": ["a/x"]}, {"refs": ["khac"]}],
    },
    {"id": 2, "kind": "brd", "title": "BRD AB", "status": "draft", "refs": {"ab": "h"}},
]


def test_a_place_counts_with_what_is_inside_it() -> None:
    hit = impact.of(impact.under(items(), ["a", "a/x/r-r1"]), DOCS)
    assert (hit.modules, hit.functions, hit.rules) == (1, 1, 2)
    assert [(d.id, d.cases) for d in hit.docs] == [(1, 2)] and hit.cases == 2


def test_going_back_names_what_is_lost_or_changes() -> None:
    now = items()
    then = [i for i in now if i["key"] != "a/x/r-r2"]
    then[0] = kb.make_item(kind="module", key="a", title="A cũ")
    then.append(kb.make_item(kind="module", key="c", title="C"))
    fresh = {i["key"]: str(i["hash"]) for i in now}
    docs = [
        {**DOCS[0], "refs": {"a/x/r-r2": fresh["a/x/r-r2"]}, "cases": []},
        {**DOCS[1], "refs": {"a": str(then[0]["hash"])}},  # written from then: current again
    ]
    out = impact.rolled_back(now, then, docs)
    assert out.names == ["A", "R2 · R2"] and out.restored == 1
    assert [d.id for d in out.docs] == [1]


def test_every_deletion_asks_to_be_confirmed() -> None:
    """Whatever the object: without the flag the answer is 400, before anything is looked at."""
    asked = 0
    client = TestClient(app)
    for path, methods in app.openapi()["paths"].items():
        if "/docstudio" not in path:
            continue
        for method in methods:
            if method != "delete" and not path.endswith(("/delete", "/discard", "/rollback")):
                continue
            url = path.replace("{kind}", "brd")
            for name in ("bp_id", "doc_id", "comment_id", "import_id", "image_id"):
                url = url.replace("{" + name + "}", "1")
            for name in ("node_id", "source_id", "target_id", "changeset_id"):
                url = url.replace("{" + name + "}", "1")
            assert "{" not in url, path
            assert client.request(method.upper(), url).status_code == 400, path
            asked += 1
    assert asked >= 14
