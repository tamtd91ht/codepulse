"""Changes of the knowledge gathered into one version (docs/specs/38 §4)."""

from datetime import UTC, datetime
from itertools import pairwise
from typing import Any

import pytest

from app.docstudio import changes, kb, trash


def _items() -> list[dict[str, Any]]:
    return [
        kb.make_item(kind="module", key="tk", title="Tài khoản"),
        kb.make_item(kind="function", key="tk/dn", title="Đăng nhập"),
        kb.make_item(kind="rule", key="tk/dn/r-r1", title="Khoá", body="5 lần", code="R1"),
        kb.make_item(kind="function", key="tk/quen", title="Quên"),
        kb.make_item(kind="module", key="dh", title="Đơn hàng"),
    ]


def _keys(items: list[dict[str, Any]]) -> set[str]:
    return {i["key"] for i in items}


def test_many_steps_become_one_version() -> None:
    items = _items()
    steps, _ = changes.add_rule(items, [], "tk/dn", code="R2", title="Mở", body="15 phút")
    steps, _ = changes.edit(items, steps, "tk/dn/r-r1", title="Khoá", body="3 lần", code="R1")
    steps, _ = changes.remove(items, steps, ["tk/quen"])
    assert changes.summary(steps) == "+1 / ~1 / -1"
    done = changes.apply(items, steps)
    assert _keys(done.items) == {"tk", "tk/dn", "tk/dn/r-r1", "tk/dn/r-r2", "dh"}
    assert kb.by_key(done.items)["tk/dn/r-r1"]["body"] == "3 lần"
    assert [i["key"] for i in done.removed] == ["tk/quen"] and done.moved == {}


def test_steps_on_one_item_fold_and_undo_themselves() -> None:
    items = _items()
    steps, new = changes.add_rule(items, [], "tk/dn", code="R2", title="Mở", body="a")
    steps, _ = changes.edit(items, steps, new["key"], title="Mở", body="b", code="R2")
    assert len(steps) == 1 and steps[0]["before"] is None
    assert changes.remove(items, steps, [new["key"]])[0] == []
    steps, _ = changes.edit(items, [], "tk/dn/r-r1", title="Khoá", body="3 lần", code="R1")
    assert changes.edit(items, steps, "tk/dn/r-r1", title="Khoá", body="5 lần", code="R1")[0] == []


def test_a_function_moves_with_what_is_inside() -> None:
    items = _items()
    steps, moved = changes.move(items, [], ["tk/dn", "tk/dn/r-r1"], "dh")
    assert moved == {"tk/dn": "dh/dn", "tk/dn/r-r1": "dh/dn/r-r1"}
    done = changes.apply(items, steps)
    assert done.moved == moved and done.removed == []
    assert kb.by_key(done.items)["dh/dn/r-r1"]["parent"] == "dh/dn"
    assert changes.move(items, steps, ["dh/dn"], "tk")[0] == []  # and back again


def test_a_rule_moves_to_the_shared_part_and_never_onto_another() -> None:
    items = _items()
    _, moved = changes.move(items, [], ["tk/dn/r-r1"], "dh")
    assert moved == {"tk/dn/r-r1": "dh/chung/r-r1"}
    items.append(kb.make_item(kind="rule", key="tk/quen/r-r1", title="Link", code="R1"))
    with pytest.raises(kb.Taken):
        changes.move(items, [], ["tk/dn/r-r1"], "tk/quen")
    with pytest.raises(changes.NotAllowed):
        changes.move(items, [], ["tk"], "dh")


def test_another_code_is_another_key() -> None:
    items = _items()
    steps, new = changes.edit(items, [], "tk/dn/r-r1", title="Khoá", body="5 lần", code="AC-1")
    assert (new["key"], new["code"]) == ("tk/dn/r-ac-1", "AC-1")
    assert changes.apply(items, steps).moved == {"tk/dn/r-r1": "tk/dn/r-ac-1"}


def test_what_moved_on_meanwhile_is_named_not_overwritten() -> None:
    items = _items()
    steps, _ = changes.edit(items, [], "tk/dn/r-r1", title="Khoá", body="3 lần", code="R1")
    theirs, _ = kb.edit_item(items, "tk/dn/r-r1", title="Khoá", body="9 lần")
    with pytest.raises(changes.Conflict) as hit:
        changes.apply(theirs, steps)
    assert hit.value.args[0] == {"tk/dn/r-r1": "Khoá"}
    # Something new in a place that goes, and a key somebody else has taken.
    steps, _ = changes.remove(items, [], ["tk/quen"])
    theirs, _ = kb.add_rule(items, "tk/quen", code="R7", title="Mới", body="")
    with pytest.raises(changes.Conflict):
        changes.apply(theirs, steps)
    steps, _ = changes.add_rule(items, [], "tk/quen", code="R7", title="Của tôi", body="")
    with pytest.raises(changes.Conflict):
        changes.apply(theirs, steps)


def test_a_place_is_added_once() -> None:
    items = _items()
    steps, module = changes.add_place(items, [], title="Kho hàng", parent=None)
    steps, function = changes.add_place(items, steps, title="Nhập kho", parent=module["key"])
    assert function["key"] == "kho-hang/nhap-kho"
    with pytest.raises(kb.Taken):
        changes.add_place(items, steps, title="Nhập kho", parent=module["key"])
    with pytest.raises(changes.NotAllowed):
        changes.add_place(items, steps, title="Chung", parent=module["key"])


def test_a_place_gone_meanwhile_is_a_conflict_not_made_again() -> None:
    items = _items()
    steps, _ = changes.add_rule(items, [], "tk/dn", code="R9", title="Mới", body="")
    theirs, _ = kb.remove_item(items, "tk/dn")
    with pytest.raises(changes.Conflict):
        changes.apply(theirs, steps)
    # The shared part of a module, or of the whole dự án, is made when needed.
    for place in ("dh", kb.COMMON_KEY):
        steps, _ = changes.add_rule(items, [], place, code="R9", title="Mới", body="")
        assert len(changes.apply(items, steps).items) == len(items) + 1


def test_a_code_taken_meanwhile_under_another_key_is_a_conflict() -> None:
    items = _items()
    steps, _ = changes.add_rule(items, [], "tk/dn", code="R5", title="Của tôi", body="")
    theirs = [*items, kb.make_item(kind="rule", key="tk/dn/r-cu", title="Của họ", code="R5")]
    with pytest.raises(changes.Conflict):
        changes.apply(theirs, steps)


def test_where_an_item_is_from_stays_as_it_is_now() -> None:
    items = _items()
    steps, _ = changes.move(items, [], ["tk/dn/r-r1"], "dh")
    theirs = [
        {**i, "source": {"name": "moi.docx", "where": ""}} if i["key"] == "tk/dn/r-r1" else i
        for i in items
    ]
    done = kb.by_key(changes.apply(theirs, steps).items)
    assert done["dh/chung/r-r1"]["source"]["name"] == "moi.docx"


def test_one_change_is_dropped_the_others_stay() -> None:
    items = _items()
    steps, _ = changes.edit(items, [], "tk/dn/r-r1", title="Khoá", body="3 lần", code="R1")
    steps, _ = changes.remove(items, steps, ["tk/quen"])
    theirs, _ = kb.edit_item(items, "tk/dn/r-r1", title="Khoá", body="9 lần")
    left = changes.drop(theirs, steps, ["tk/dn/r-r1"])
    assert [i["key"] for i in changes.apply(theirs, left).removed] == ["tk/quen"]
    # A place added goes with the rules put in it; a move with all it took along.
    steps, module = changes.add_place(items, [], title="Kho", parent=None)
    steps, _ = changes.add_rule(items, steps, module["key"], code="R1", title="Tồn", body="")
    assert changes.drop(items, steps, [module["key"]]) == []
    steps, _ = changes.move(items, [], ["tk/dn"], "dh")
    assert changes.drop(items, steps, ["tk/dn"]) == []
    # A kept item keeps its place.
    steps, _ = changes.remove(items, [], ["tk"])
    left = changes.drop(items, steps, ["tk/dn/r-r1"])
    assert [i["key"] for i in changes.apply(items, left).removed] == ["tk/quen"]


def test_places_hold_only_what_they_can() -> None:
    items = _items()
    with pytest.raises(changes.NotAllowed):
        changes.add_rule(items, [], "tk/dn/r-r1", code="R2", title="Trong quy tắc", body="")
    with pytest.raises(changes.NotAllowed):
        changes.add_place(items, [], title="Hàm", parent=kb.COMMON_KEY)
    with pytest.raises(changes.NotAllowed):
        changes.move(items, [], ["tk/dn"], "tk")


def test_priority_and_order_are_kept_and_no_document_goes_stale() -> None:
    items = [*_items(), kb.make_item(kind="rule", key="tk/dn/r-r2", title="Mở", code="R2")]
    steps = changes.set_priority(items, [], ["tk/dn", "tk/dn/r-r1"], "high")
    assert [s["after"]["key"] for s in steps if s["after"]] == ["tk/dn/r-r1"]
    steps = changes.reorder(items, steps, ["tk/dn/r-r2", "tk/dn/r-r1"])
    steps = changes.reorder(items, steps, ["tk", "dh"])
    done = changes.apply(items, steps).items
    assert [i["key"] for i in done if i["kind"] != "function"] == [
        "tk",
        "dh",
        "tk/dn/r-r2",
        "tk/dn/r-r1",
    ]
    assert {i["key"]: i["hash"] for i in done} == {i["key"]: i["hash"] for i in items}
    # An edit of the text, by hand or by an import, leaves both.
    more, _ = changes.edit(done, [], "tk/dn/r-r1", title="Khoá", body="3 lần", code="R1")
    assert more[0]["after"] and more[0]["after"]["priority"] == "high"
    said = {**kb.make_item(kind="rule", key="tk/dn/r-r1", title="Khoá", body="2"), "label": "new"}
    after, _ = kb.apply(done, [{**said, "decision": "approve"}])
    assert kb.by_key(after)["tk/dn/r-r1"]["priority"] == "high"
    with pytest.raises(changes.NotAllowed):
        changes.reorder(items, [], ["tk/dn/r-r1"])
    # Undone by hand, nothing is left to approve.
    assert changes.set_priority(items, steps[:1], ["tk/dn/r-r1"], None) == []


def test_ordering_and_editing_the_same_place_do_not_clash() -> None:
    items = _items()
    order = changes.reorder(items, [], ["tk/quen", "tk/dn"])
    edited, _ = changes.edit(items, [], "tk", title="Người dùng", body="", code=None)
    done = changes.apply(changes.apply(items, order).items, edited).items
    assert kb.by_key(done)["tk"]["title"] == "Người dùng"
    assert kb.by_key(done)["tk"]["order"] == ["quen", "dn"]
    # Taking the order back leaves what was changed inside.
    both, _ = changes.edit(items, order, "tk/dn", title="Vào", body="", code=None)
    assert [s["after"]["key"] for s in changes.drop(items, both, ["tk"]) if s["after"]] == ["tk/dn"]


def test_what_went_comes_back_with_its_place() -> None:
    then = _items()
    steps, _ = changes.remove(then, [], ["tk"])
    now = changes.apply(then, steps).items
    back, came = changes.restore(now, [], then, ["tk/dn/r-r1"])
    assert [i["key"] for i in came] == ["tk", "tk/dn", "tk/dn/r-r1"]
    assert _keys(changes.apply(now, back).items) == {"dh", "tk", "tk/dn", "tk/dn/r-r1"}
    with pytest.raises(changes.NotAllowed):
        changes.restore(now, back, then, ["tk/dn/r-r1"])


def _versions(*all_keys: tuple[str, ...]) -> tuple[list[trash.Version], set[str]]:
    kinds = ("module", "function", "rule")
    out = []
    for n, (old, new) in enumerate(pairwise(all_keys), start=2):
        lost = {
            k: {"kind": kinds[k.count("/")], "code": None, "title": k} for k in set(old) - set(new)
        }
        came = set(new) - set(old)
        out.append(trash.Version(n, datetime(2026, 12, n, tzinfo=UTC), n, lost, came))
    return out, set(all_keys[-1])


def test_the_trash_is_what_went_not_what_moved() -> None:
    versions, now = _versions(
        ("a", "a/x", "a/x/r1", "a/x/r2", "b"),
        ("a", "a/x", "a/x/r1", "b", "b/y"),
        ("b", "b/y"),
        ("b", "b/z"),
    )
    found = trash.gone(versions, now, [(4, {"b/y": "b/z"})])
    assert [(g.key, g.version, g.inside, g.by) for g in found] == [
        ("a", 2, 2, 3),
        ("a/x/r2", 1, 0, 2),
    ]


def test_moves_are_followed_in_their_order() -> None:
    def left(moves: trash.Moves, *keys: tuple[str, ...]) -> list[tuple[str, int]]:
        versions, now = _versions(*keys)
        return [(g.key, g.version) for g in trash.gone(versions, now, moves)]

    twice: trash.Moves = [(2, {"a": "b"}), (3, {"b": "c"})]
    assert left(twice, ("a",), ("b",), ("c",)) == []
    assert left(twice, ("a",), ("b",), ("c",), ("a",)) == []  # a rollback put it back
    assert left(twice, ("a",), ("b",), ("c",), ()) == [("c", 3)]  # once, where it was last
    # The key was given to another item, which is the one deleted.
    assert left([(2, {"a": "b"})], ("a",), ("b",), ("a", "b"), ("b",)) == [("a", 3)]


def test_what_moved_out_of_a_place_does_not_come_back_with_it() -> None:
    then = _items()
    moved, _ = changes.move(then, [], ["tk/dn/r-r1"], "dh")
    now = changes.apply(then, changes.remove(then, moved, ["tk/dn"])[0]).items
    _, came = changes.restore(now, [], then, ["tk/dn"], {"tk/dn/r-r1"})
    assert "tk/dn/r-r1" not in [i["key"] for i in came] and came


def test_two_people_weighing_the_same_rule_is_a_conflict() -> None:
    items = _items()
    high = changes.set_priority(items, [], ["tk/dn/r-r1"], "high")
    low = changes.set_priority(items, [], ["tk/dn/r-r1"], "low")
    now = changes.apply(items, high).items
    assert changes.apply(now, high).items  # the same said twice
    with pytest.raises(changes.Conflict):
        changes.apply(now, low)
