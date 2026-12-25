from datetime import UTC, datetime
from typing import Any

from app.docstudio import approval, gate, kb

ITEMS = [
    kb.make_item(kind="module", key="tk", title="Tài khoản"),
    kb.make_item(kind="function", key="tk/dn", title="Đăng nhập"),
    kb.make_item(kind="rule", key="tk/dn/r-r1", title="Khoá", code="R1"),
    kb.make_item(kind="rule", key="tk/dn/r-r2", title="Mở", code="R2"),
    kb.make_item(kind="function", key="tk/quen", title="Quên mật khẩu"),
]


def _case(number: int, *refs: str, **said: Any) -> dict[str, Any]:
    step = {"action": "Sai 5 lần", "expected": "Khoá"}
    return {"id": number, "title": "Khoá", "steps": [step], "refs": list(refs), **said}


def _codes(
    cases: list[dict[str, Any]], review: dict[int, Any] | None = None, **over: Any
) -> list[str]:
    states = {c["id"]: gate.case_state(c, (review or {}).get(c["id"], {}), None) for c in cases}
    asked: dict[str, Any] = {"stale": False, "body": None, "items": ITEMS, "scope": ["tk/dn"]}
    found = gate.blockers("testcases", cases=cases, states=states, **(asked | over))
    return [b["code"] for b in found]


def test_a_complete_set_has_nothing_open() -> None:
    cases = [_case(1, "tk/dn/r-r1"), _case(2, "tk/dn/r-r2")]
    assert _codes(cases) == []
    assert _codes(cases, stale=True) == ["stale"]


def test_each_thing_left_open_is_named() -> None:
    asks = _case(1, "tk/dn/r-r1", test_data="SĐT <cần bổ sung: đầu số nào>")
    assert _codes([asks]) == ["questions", "uncovered"]
    both = ["tk/dn/r-r1", "tk/dn/r-r2"]
    assert _codes([_case(1, *both, steps=[])]) == ["incomplete"]
    assert _codes([_case(1, *both, steps=[{"action": "Mở", "expected": " "}])]) == ["incomplete"]
    assert gate.questions("# BRD\n<Cần bổ sung> và <cần bổ sung: x>", []) == 2


def test_a_remark_holds_until_the_case_changes_or_it_is_settled() -> None:
    case = _case(1, "tk/dn/r-r1", "tk/dn/r-r2")
    told = {"verdict": "fix", "digest": gate.digest(case), "notes": []}
    assert _codes([case], {1: told}) == ["review"]
    fixed = {**case, "title": "Khoá sau 5 lần"}
    assert _codes([fixed], {1: told}) == []
    assert gate.case_state(fixed, told, None)["again"] is True
    note = {"id": 1, "text": "Thiếu lần 6", "done": False}
    assert _codes([case], {1: {"notes": [note]}}) == ["review"]
    assert _codes([case], {1: {"notes": [{**note, "done": True}]}}) == []


def test_what_a_person_changed_is_told_from_the_model() -> None:
    first = gate.origin([_case(1, "tk/dn/r-r1")])
    same = gate.case_state(_case(1, "dh/r-r1"), {}, first)  # only its rule moved
    assert (same["edited"], same["added"]) == (False, False)
    assert gate.case_state(_case(1, title="Khác"), {}, first)["edited"] is True
    assert gate.case_state(_case(2), {}, first)["added"] is True
    assert gate.case_state(_case(2), {}, None)["added"] is False


def test_a_case_names_a_rule_not_the_function_that_has_some() -> None:
    assert gate.places_with_rules(ITEMS) == {"tk", "tk/dn"}


def test_working_days_skip_the_weekend() -> None:
    friday = datetime(2026, 12, 25, 3, 0, tzinfo=UTC)
    after = approval.workdays_after(friday, 2, "Asia/Ho_Chi_Minh")
    assert after.astimezone(UTC) == datetime(2026, 12, 29, 3, 0, tzinfo=UTC)
