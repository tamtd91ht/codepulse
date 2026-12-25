"""AI help on test cases: only proposals, on the case the model read (docs/specs/38 §5.1)."""

import json
from typing import Any

import pytest

from app.docstudio import assist, gate


def case(number: int, title: str = "", refs: tuple[str, ...] = ("a/r-1",)) -> dict[str, Any]:
    steps = [{"action": "Mở", "expected": "Thấy"}]
    return {
        "id": number,
        "title": title or f"Ca {number}",
        "category": "functional",
        "priority": "medium",
        "preconditions": "",
        "test_data": "",
        "steps": steps,
        "refs": list(refs),
    }


def test_read_keeps_what_was_asked_for() -> None:
    cases = [case(1), case(2)]
    said = {
        "proposals": [
            {"op": "add", "title": "Lạ", "refs": ["a/r-1"], "reason": "không được nhờ"},
            {"op": "change", "case": 1, "title": "Rõ hơn", "reason": "mơ hồ"},
            {"op": "drop", "case": 1, "reason": "hai lần một ca"},
            {"op": "change", "case": 2, "reason": "không đổi gì"},
            {"op": "drop", "case": 9, "reason": "không có"},
        ]
    }
    [only] = assist.read(said, "review", cases, {"a/r-1"})
    assert (only["op"], only["case_id"], only["case"]["title"]) == ("change", 1, "Rõ hơn")
    assert only["case"]["steps"] == cases[0]["steps"]  # left out: kept
    assert only["base"] == gate.digest(cases[0])
    bad = {"proposals": [{"op": "add", "title": "X", "refs": ["bịa"], "reason": ""}]}
    assert assist.read(bad, "missing", cases, {"a/r-1"}) == []
    with pytest.raises(ValueError):
        assist.read({}, "missing", cases, set())


def test_a_case_changed_by_hand_is_kept_when_its_rule_changes() -> None:
    cases = [case(1), case(2), case(3, refs=("a/r-2",))]
    first = gate.origin(cases)
    cases[1]["title"] = "Sửa tay"
    again, mine = assist.affected(cases, {"a/r-1"}, first)
    assert [c["id"] for c in again] == [1] and [c["id"] for c in mine] == [2]
    [look] = assist.to_look_at(mine, 60, assist.BY_HAND)
    assert (look["id"], look["op"], look["case"]) == (61, "keep", None)


def test_apply_is_all_or_nothing_and_never_gives_a_number_twice() -> None:
    cases = [case(1), case(2), case(5, refs=("a/r-2",))]
    result = {"cases": cases, "last_id": 7, "origin": gate.origin(cases)}
    said = {
        "proposals": [
            {"op": "change", "case": 1, "title": "Mới", "reason": ""},
            {"op": "drop", "case": 2, "reason": ""},
            {**case(0, "Thêm"), "op": "add", "reason": ""},
        ]
    }
    asked = assist.read(said, "regen", cases, {"a/r-1"})
    after, clash = assist.apply(result, asked, {1, 2, 3}, 160)
    assert not clash
    assert [(c["id"], c["title"]) for c in after["cases"]] == [(1, "Mới"), (8, "Thêm"), (5, "Ca 5")]
    assert after["last_id"] == 8
    states = [gate.case_state(c, {}, after["origin"]) for c in after["cases"]]
    assert not any(s["edited"] or s["added"] for s in states)
    assert len(assist.apply(result, asked, {3}, 160)[0]["cases"]) == 4
    moved_on = {**result, "cases": [{**cases[0], "title": "Người sửa"}, *cases[1:]]}
    same, clash = assist.apply(moved_on, asked, {1, 3}, 160)
    assert clash == ["TC-1"] and same is moved_on
    relinked = {**result, "cases": [{**cases[0], "refs": ["a/r-9"]}, *cases[1:]]}
    assert assist.apply(relinked, asked, {1}, 160)[1] == ["TC-1"]  # a link is a change too
    with pytest.raises(ValueError):
        assist.apply(result, asked, {3}, 3)


def test_a_rewrite_changes_words_only_and_the_prompt_holds_whole_cases() -> None:
    cases = [case(1), case(2)]
    said = {"op": "change", "case": 1, "title": "Rõ", "refs": ["a/r-2"], "reason": ""}
    [p] = assist.read({"proposals": [said]}, "rewrite", cases, {"a/r-1", "a/r-2"})
    assert p["case"]["refs"] == ["a/r-1"]
    room = len(json.dumps(cases[0], ensure_ascii=False, indent=1)) + 10
    assert assist.fitting(cases, room) == cases[:1]


def test_an_answer_takes_the_place_of_its_question_only() -> None:
    asked = {**case(1), "test_data": "SĐT <cần bổ sung:  đầu số nào> và <cần bổ sung: mấy số>"}
    asked["steps"] = [{"action": "Nhập <cần bổ sung: đầu số nào>", "expected": "Được"}]
    assert gate.open_questions(None, [asked]) == [(1, "đầu số nào"), (1, "mấy số")]
    done = gate.answered_case(asked, "đầu số nào", r"09\1")
    assert done["test_data"] == r"SĐT 09\1 và <cần bổ sung: mấy số>"
    assert done["steps"][0]["action"] == r"Nhập 09\1"
    assert gate.open_questions("Hạn <cần bổ sung>", []) == [(None, "")]
