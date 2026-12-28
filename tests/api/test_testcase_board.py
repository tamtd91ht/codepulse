"""The three-pane Testcase tab (docs/specs/30b): the tree with its counts and results, the
result of a case read from its tests, archiving, whom a case is given to and what it refers
to, the order of the list, and a copy of a case."""

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import TestCase
from tests.api.conftest import World

API = "/api/v1"


def _bp(world: World) -> int:
    bp = world.project.business_project_id
    assert bp is not None
    return bp


def _post(client: TestClient, h: dict[str, str], path: str, body: dict[str, Any]) -> Any:
    got = client.post(f"{API}{path}", json=body, headers=h)
    assert got.status_code in (200, 201), got.text
    return got.json()


def _get(client: TestClient, h: dict[str, str], path: str, **params: Any) -> Any:
    got = client.get(f"{API}{path}", params=params, headers=h)
    assert got.status_code == 200, got.text
    return got.json()


def _keys(listed: Any) -> list[int]:
    return [c["id"] for c in listed["items"]]


def _made(client: TestClient, h: dict[str, str], bp: int) -> dict[str, Any]:
    """One suite: section A holding one case, A > B holding two, and one case in no section."""
    suite = _post(client, h, "/testcases/suites", {"business_project_id": bp, "name": "Tài khoản"})
    a = _post(client, h, "/testcases/sections", {"suite_id": suite["id"], "name": "01 - A"})
    b = _post(
        client,
        h,
        "/testcases/sections",
        {"suite_id": suite["id"], "parent_id": a["id"], "name": "01.1 - B"},
    )

    def case(title: str, section: int | None, **more: Any) -> Any:
        body = {"suite_id": suite["id"], "title": title, "section_id": section, **more}
        return _post(client, h, "/testcases", body)

    return {
        "suite": suite,
        "a": a,
        "b": b,
        "c1": case("Đăng nhập đúng", a["id"], priority="low"),
        "c2": case("Sai mật khẩu", b["id"], priority="critical"),
        "c3": case("Khoá sau 5 lần", b["id"], priority="high"),
        "c4": case("Đăng xuất", None),
    }


def _record(client: TestClient, h: dict[str, str], run_id: int, results: dict[int, str]) -> None:
    for test in _get(client, h, f"/testcases/runs/{run_id}/tests")["items"]:
        status = results.get(test["case_id"])
        if status:
            body = {"status": status, "comment": "ghi từ test"}
            _post(client, h, f"/testcases/tests/{test['id']}/results", body)


def test_the_tree_and_the_list_read_a_case_result_from_its_tests(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp, admin = _bp(world), as_user(world.admin)
    m = _made(client, admin, bp)
    c1, c2, c3, c4 = (m[k]["id"] for k in ("c1", "c2", "c3", "c4"))
    first = _post(
        client,
        admin,
        "/testcases/runs",
        {"business_project_id": bp, "name": "Sprint 1", "selection": {"case_ids": [c1, c2]}},
    )
    _record(client, admin, first["id"], {c1: "passed", c2: "failed"})

    tree = _get(client, admin, "/testcases/tree", business_project_id=bp)
    suite = next(s for s in tree["suites"] if s["id"] == m["suite"]["id"])
    assert (suite["total"], suite["loose"]) == (4, 1)
    a, b = suite["sections"]
    assert (a["name"], a["depth"], a["cases"], a["total"]) == ("01 - A", 0, 1, 3)
    assert (b["parent_id"], b["cases"], b["total"]) == (a["id"], 2, 2)
    assert a["tally"] == {"passed": 1, "failed": 1, "untested": 1}
    assert b["tally"] == {"failed": 1, "untested": 1}
    assert suite["tally"] == {"passed": 1, "failed": 1, "untested": 2}

    # The list: the result each case last had, with the run it was in; filtered by it.
    listed = _get(client, admin, "/testcases", business_project_id=bp, suite_id=m["suite"]["id"])
    by_id = {c["id"]: c for c in listed["items"]}
    assert by_id[c2]["result"]["status"] == "failed"
    assert by_id[c2]["result"]["run_key"] == f"R{first['id']}"
    assert by_id[c2]["result"]["run_name"] == "Sprint 1" and by_id[c3]["result"] is None
    scope = {"business_project_id": bp, "suite_id": m["suite"]["id"]}
    assert _keys(_get(client, admin, "/testcases", **scope, result="failed")) == [c2]
    assert set(_keys(_get(client, admin, "/testcases", **scope, result="untested"))) == {c3, c4}

    # A later run changes what a case "last had"; the first run still says what it said.
    second = _post(
        client,
        admin,
        "/testcases/runs",
        {"business_project_id": bp, "name": "Sprint 2", "selection": {"case_ids": [c2, c3]}},
    )
    _record(client, admin, second["id"], {c2: "passed"})
    assert _keys(_get(client, admin, "/testcases", **scope, result="failed")) == []
    in_first = _get(client, admin, "/testcases", **scope, run_id=first["id"])
    by_id = {c["id"]: c for c in in_first["items"]}
    assert by_id[c2]["result"]["status"] == "failed" and by_id[c3]["result"] is None
    in_second = _get(client, admin, "/testcases", **scope, run_id=second["id"], result="untested")
    assert _keys(in_second) == [c3]  # in the run, not run yet; c4 is not in it at all
    of_run = _get(client, admin, "/testcases/tree", business_project_id=bp, run_id=second["id"])
    suite = next(s for s in of_run["suites"] if s["id"] == m["suite"]["id"])
    assert suite["tally"] == {"passed": 1, "untested": 1} and suite["total"] == 4
    other = client.get(
        f"{API}/testcases/tree", params={"business_project_id": bp, "run_id": 0}, headers=admin
    )
    assert other.status_code == 404


def test_archiving_hides_a_case_and_keeps_everything_of_it(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp, admin, an = _bp(world), as_user(world.admin), as_user(world.an)
    m = _made(client, admin, bp)
    c1, c2 = m["c1"]["id"], m["c2"]["id"]
    scope = {"business_project_id": bp, "suite_id": m["suite"]["id"]}
    run = _post(
        client,
        admin,
        "/testcases/runs",
        {"business_project_id": bp, "selection": {"case_ids": [c1, c2]}},
    )
    _record(client, admin, run["id"], {c1: "passed"})
    before = _get(client, admin, "/testcases/stats", business_project_id=bp)["total"]

    # Who may only read does not archive.
    refused = client.post(f"{API}/testcases/archive", json={"ids": [c1]}, headers=an)
    assert refused.status_code in (403, 404)
    got = _post(client, admin, "/testcases/archive", {"ids": [c1, c1]})
    assert (got["changed"], got["unchanged"]) == (1, 0)
    assert _post(client, admin, "/testcases/archive", {"ids": [c1]})["changed"] == 0

    assert c1 not in _keys(_get(client, admin, "/testcases", **scope))
    assert c1 not in _keys(_get(client, admin, "/testcases", **scope, q="Đăng nhập đúng"))
    kept = _get(client, admin, "/testcases", **scope, archived=True)
    assert _keys(kept) == [c1] and kept["items"][0]["archived_at"]
    assert kept["items"][0]["key"] == f"C{c1}" and kept["items"][0]["result"]["status"] == "passed"
    tree = _get(client, admin, "/testcases/tree", business_project_id=bp)
    suite = next(s for s in tree["suites"] if s["id"] == m["suite"]["id"])
    assert suite["total"] == 3 and tree["archived"] == 1
    assert suite["sections"][0]["cases"] == 0  # section A held only this case
    archived = _get(client, admin, "/testcases/tree", business_project_id=bp, archived=True)
    assert next(s for s in archived["suites"] if s["id"] == m["suite"]["id"])["total"] == 1
    assert _get(client, admin, "/testcases/stats", business_project_id=bp)["total"] == before - 1

    # Not for a new run; its test in the open run stays and still takes a result.
    none = client.post(
        f"{API}/testcases/runs",
        json={"business_project_id": bp, "selection": {"case_ids": [c1]}},
        headers=admin,
    )
    assert none.status_code == 422
    tests = _get(client, admin, f"/testcases/runs/{run['id']}/tests")["items"]
    assert {t["case_id"] for t in tests} == {c1, c2}
    _record(client, admin, run["id"], {c1: "failed"})

    # A section never takes an archived case with it: it looks empty, and is not deleted.
    kept_in = client.delete(f"{API}/testcases/sections/{m['a']['id']}", headers=admin)
    assert kept_in.status_code == 409 and "đã lưu trữ" in kept_in.json()["detail"]
    db_session.expire_all()
    assert db_session.get(TestCase, c1) is not None

    # Back as it was: the same key, section and revision, with the results of its tests.
    back = _post(client, admin, "/testcases/archive", {"ids": [c1], "archived": False})
    assert back["changed"] == 1
    again = {c["id"]: c for c in _get(client, admin, "/testcases", **scope)["items"]}[c1]
    assert again["archived_at"] is None and again["section_id"] == m["a"]["id"]
    assert again["revision"] == m["c1"]["revision"] and again["result"]["status"] == "failed"
    db_session.expire_all()
    row = db_session.get(TestCase, c1)
    assert row is not None and row.archived_at is None and row.archived_by is None


def test_a_case_is_given_to_someone_refers_to_rules_and_is_listed_in_order(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp, admin = _bp(world), as_user(world.admin)
    m = _made(client, admin, bp)
    c1, c2, c3, c4 = (m[k]["id"] for k in ("c1", "c2", "c3", "c4"))
    scope = {"business_project_id": bp, "suite_id": m["suite"]["id"]}

    one = f"{API}/testcases/{c1}"
    patched = client.patch(
        one,
        json={"revision": 1, "refs": ["AC1", "ac1", "OMI-123"], "assigned_to": world.an.id},
        headers=admin,
    )
    assert patched.status_code == 200, patched.text
    got = patched.json()
    assert got["refs"] == ["AC1", "OMI-123"] and got["assignee"]["id"] == world.an.id
    assert got["origin"] == "manual" and got["revision"] == 2
    gone = client.patch(one, json={"revision": 2, "assigned_to": 10**9}, headers=admin)
    assert gone.status_code == 422
    assert _keys(_get(client, admin, "/testcases", **scope, q="ac1")) == [c1]
    assert _keys(_get(client, admin, "/testcases", **scope, assigned_to=world.an.id)) == [c1]
    assert set(_keys(_get(client, admin, "/testcases", **scope, assigned_to=0))) == {c2, c3, c4}
    assert len(_keys(_get(client, admin, "/testcases", **scope, origin="manual"))) == 4
    assert _keys(_get(client, admin, "/testcases", **scope, origin="docstudio")) == []

    # Given to one person at once, and taken back with the undo of the bulk change.
    many = _post(
        client,
        admin,
        "/testcases/bulk",
        {"ids": [c1, c2, c3], "action": "assign", "assigned_to": world.binh.id},
    )
    assert many["changed"] == 3 and many["batch_id"]
    assert set(_keys(_get(client, admin, "/testcases", **scope, assigned_to=world.binh.id))) == {
        c1,
        c2,
        c3,
    }
    _post(client, admin, f"/testcases/bulk-ops/{many['batch_id']}/undo", {})
    assert _keys(_get(client, admin, "/testcases", **scope, assigned_to=world.an.id)) == [c1]
    nobody = _post(client, admin, "/testcases/bulk", {"ids": [c1], "action": "assign"})
    assert nobody["changed"] == 1

    # The order: sections in reading order (loose cases first), by priority, by key.
    assert _keys(_get(client, admin, "/testcases", **scope, sort="section")) == [c4, c1, c2, c3]
    # No order asked for: the one the list always had (as the cases were made).
    assert _keys(_get(client, admin, "/testcases", **scope)) == [c1, c2, c3, c4]
    assert _keys(_get(client, admin, "/testcases", **scope, sort="priority")) == [c2, c3, c4, c1]
    assert _keys(_get(client, admin, "/testcases", **scope, sort="code")) == [c1, c2, c3, c4]

    # A copy: a new key, the same content and place, a draft with no result.
    copy = _post(client, admin, f"/testcases/{c2}/duplicate", {})
    assert copy["id"] not in (c1, c2, c3, c4) and copy["key"] == f"C{copy['id']}"
    assert copy["title"] == "Sai mật khẩu (bản sao)" and copy["section_id"] == m["b"]["id"]
    assert (copy["status"], copy["priority"], copy["result"]) == ("draft", "critical", None)
