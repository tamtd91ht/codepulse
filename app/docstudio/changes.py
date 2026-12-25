"""A change set of the knowledge (docs/specs/38 §4): items added, edited, moved and removed by
hand, gathered and sent once, becoming one version. Pure: each step is {before, after}, whole
items, `before` as the knowledge had it, `after` as it will be (None: not there)."""

import json
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from app.docstudio import kb

Item = dict[str, Any]
Steps = list[dict[str, Item | None]]

STEPS_MAX = 2_000  # items one change set may touch
KEEP = "keep"  # a priority not spoken of
SIZE_MAX = 3_000_000  # characters of them, before and after


class Conflict(ValueError):
    """The knowledge moved on under these items: `args[0]` is {key: title}."""


class NotAllowed(ValueError):
    """A step that cannot be; the message is shown to the user."""


@dataclass
class Applied:
    items: list[Item]
    moved: dict[str, str] = field(default_factory=dict)  # old key -> new key
    removed: list[Item] = field(default_factory=list)


def _same(a: Item, b: Item) -> bool:
    return all(a.get(k) == b.get(k) for k in ("key", "hash", "code"))


def _identical(a: Item, b: Item) -> bool:
    return _same(a, b) and all(a.get(k) == b.get(k) for k in kb.OWN)


def overlay(items: list[Item], steps: Steps) -> list[Item]:
    """The knowledge as it would be, conflicts not looked at: what the editor sees."""
    gone = {s["before"]["key"] for s in steps if s["before"]}
    out = {i["key"]: i for i in items if i["key"] not in gone}
    for step in steps:
        if step["after"]:
            out[step["after"]["key"]] = step["after"]
    return kb.ordered(list(out.values()))


def _put(steps: Steps, old: Item | None, new: Item | None) -> Steps:
    """`old` as the editor saw it becomes `new`; steps on the same item fold into one."""
    out = [dict(s) for s in steps]
    if old is not None:
        for n, step in enumerate(out):
            after = step["after"]
            if after is None or after["key"] != old["key"]:
                continue
            before = step["before"]
            if (before is None and new is None) or (before and new and _identical(before, new)):
                del out[n]  # back to where it was
            else:
                step["after"] = new
            return out
    out.append({"before": old, "after": new})
    if len(out) > STEPS_MAX:
        raise NotAllowed(f"một bản thay đổi chứa tối đa {STEPS_MAX} mục: gửi duyệt bản này trước")
    return out


def add_rule(
    items: list[Item],
    steps: Steps,
    place: str,
    *,
    code: str | None,
    title: str,
    body: str,
    priority: str | None = None,
) -> tuple[Steps, Item]:
    now = overlay(items, steps)
    there = kb.by_key(now).get(place)
    if place != kb.COMMON_KEY and (there is None or there["kind"] == "rule"):
        raise NotAllowed("nơi áp dụng không còn trong kho")
    _, new = kb.add_rule(now, place, code=code, title=title, body=body)
    if priority:
        new["priority"] = priority
    return _put(steps, None, new), new


def add_place(
    items: list[Item], steps: Steps, *, title: str, parent: str | None
) -> tuple[Steps, Item]:
    """A module, or a function of the module `parent`."""
    now = kb.by_key(overlay(items, steps))
    last = kb.slug(title)
    if parent == kb.COMMON_KEY or (
        parent is not None and (parent not in now or now[parent]["kind"] != "module")
    ):
        raise NotAllowed("chức năng phải nằm trong một module")
    if last == (kb.COMMON_KEY if parent is None else kb.SHARED):
        raise NotAllowed("tên này dành cho phần quy tắc chung")
    key = f"{parent}/{last}" if parent else last
    if key in now:
        raise kb.Taken(now[key])
    new = kb.make_item(
        kind="function" if parent else "module",
        key=key,
        title=title,
        source={"name": kb.BY_HAND},
    )
    return _put(steps, None, new), new


def edit(
    items: list[Item],
    steps: Steps,
    key: str,
    *,
    title: str,
    body: str,
    code: str | None,
    priority: str | None = KEEP,
) -> tuple[Steps, Item]:
    """Another title, text, code or priority. A rule given another code gets the key that code
    makes, so a later import finds it. KeyError when there is none."""
    now = overlay(items, steps)
    old = kb.by_key(now)[key]
    code = kb.rule_code(code) if old["kind"] == "rule" else None
    try:
        _, new = kb.edit_item(now, key, title=title, body=body)
    except kb.Unchanged:
        if code == old.get("code") and priority in (KEEP, old.get("priority")):
            raise
        new = dict(old)
    if old["kind"] == "rule" and priority != KEEP:
        new = _weighed(new, priority)
    if code != old.get("code"):
        new = {**new, "code": code}
        new = _rekeyed(new, f"{old['parent']}/{kb.rule_part(code or title)}")
        _free(now, new, but={key})
    return _put(steps, old, new), new


def _weighed(item: Item, priority: str | None) -> Item:
    out = {k: v for k, v in item.items() if k != "priority"}
    return {**out, "priority": priority} if priority else out


def set_priority(items: list[Item], steps: Steps, keys: list[str], priority: str | None) -> Steps:
    """The rules among `keys`, all of them or none."""
    known = kb.by_key(overlay(items, steps))
    if not set(keys) <= known.keys():
        raise NotAllowed("có mục không còn trong kho: tải lại rồi chọn lại")
    rules = [known[k] for k in dict.fromkeys(keys) if known[k]["kind"] == "rule"]
    changed = [r for r in rules if r.get("priority") != priority]
    if not changed:
        raise NotAllowed("các quy tắc đã chọn đang có mức ưu tiên này")
    for rule in changed:
        steps = _put(steps, rule, _weighed(rule, priority))
    return steps


def reorder(items: list[Item], steps: Steps, keys: list[str]) -> Steps:
    """Everything directly inside one place, in this order. It is one change, of the place; for
    the modules, one of each that moved."""
    now = overlay(items, steps)
    known = kb.by_key(now)
    parent = keys[0].rsplit("/", 1)[0] if "/" in keys[0] else None
    inside = {i["key"] for i in now if i.get("parent") == parent}
    if len(set(keys)) != len(keys) or set(keys) != inside:
        raise NotAllowed("danh sách vừa thay đổi: tải lại rồi sắp lại")
    if parent is not None:
        if parent not in known:
            raise NotAllowed("nơi này chưa có trong kho: sắp thứ tự sau khi duyệt")
        old = known[parent]
        return _put(steps, old, {**old, "order": [k.rsplit("/", 1)[-1] for k in keys]})
    for n, key in enumerate(keys):
        if known[key].get("pos") != n:
            steps = _put(steps, known[key], {**known[key], "pos": n})
    return steps


def restore(
    items: list[Item],
    steps: Steps,
    then: list[Item],
    keys: list[str],
    elsewhere: Collection[str] = (),
) -> tuple[Steps, list[Item]]:
    """What `then`, an older version, held under these keys comes back, with the places it was in
    when those went too. All of it or none. `elsewhere`: keys of then whose items are in the
    knowledge under another one: they did not go."""
    known = kb.by_key(then)
    if not set(keys) <= known.keys():
        raise NotAllowed("có mục không còn trong thùng rác: tải lại rồi chọn lại")
    now = overlay(items, steps)
    have = {i["key"] for i in now}
    wanted = {
        i["key"]
        for i in then
        if i["key"] not in elsewhere
        and any(i["key"] == k or i["key"].startswith(k + "/") for k in keys)
    }
    for key in keys:
        parent = known[key].get("parent")
        while parent and parent in known and parent not in have:
            wanted.add(parent)
            parent = known[parent].get("parent")
    back = [i for i in kb.ordered(then) if i["key"] in wanted and i["key"] not in have]
    if not back:
        raise NotAllowed("các mục này đã có trong kho hoặc trong bản thay đổi của bạn")
    for item in back:
        _free(now, item, but=set())
        steps = _put(steps, None, item)
        now.append(item)
    return steps, back


def _rekeyed(item: Item, key: str) -> Item:
    return {**item, "key": key, "parent": key.rsplit("/", 1)[0] if "/" in key else None}


def _free(now: list[Item], new: Item, but: set[str]) -> None:
    for old in now:
        if old["key"] in but:
            continue
        same_code = (
            new["kind"] == "rule"
            and old["kind"] == "rule"
            and new.get("code")
            and old.get("parent") == new["parent"]
            and kb.slug(old.get("code") or "") == kb.slug(new["code"])
        )
        if old["key"] == new["key"] or same_code:
            raise kb.Taken(old)


def move(items: list[Item], steps: Steps, keys: list[str], to: str) -> tuple[Steps, dict[str, str]]:
    """Rules under another function or module, functions (with all inside) under another module.
    All of them or none. Returns {old key: new key}."""
    now = overlay(items, steps)
    known = kb.by_key(now)
    if to != kb.COMMON_KEY and (to not in known or known[to]["kind"] == "rule"):
        raise NotAllowed("nơi chuyển tới không còn trong kho")
    # What is inside something else chosen goes along with it.
    chosen = [k for k in dict.fromkeys(keys) if not any(k.startswith(p + "/") for p in keys)]
    moved: dict[str, str] = {}
    for key in chosen:
        if key not in known:
            raise NotAllowed("có mục không còn trong kho: tải lại rồi chọn lại")
        item, last = known[key], key.rsplit("/", 1)[-1]
        if item["kind"] == "module":
            raise NotAllowed("module không chuyển vào mục khác được")
        if item["kind"] == "function":
            if to == kb.COMMON_KEY or known[to]["kind"] != "module":
                raise NotAllowed("chức năng chỉ chuyển sang module khác được")
            if last == kb.SHARED:
                raise NotAllowed("phần quy tắc chung không chuyển nguyên khối được")
            target = f"{to}/{last}"
        else:
            target = f"{to if '/' in to else f'{to}/{kb.SHARED}'}/{last}"
        if target != key:
            moved[key] = target
    if not moved:
        raise NotAllowed("các mục này đã ở đúng nơi đó")
    away = {k for k in known if any(k == m or k.startswith(m + "/") for m in moved)}
    staying = [i for i in now if i["key"] not in away]
    out, every = steps, {}
    for old in kb.ordered([known[k] for k in away]):
        root = next(m for m in moved if old["key"] == m or old["key"].startswith(m + "/"))
        new = _rekeyed(old, moved[root] + old["key"][len(root) :])
        _free(staying, new, but=set())
        staying.append(new)
        every[old["key"]] = new["key"]
    # Two passes: an item may take the key another one is leaving.
    waiting = {old: _rekeyed(known[old], "\0" + new) for old, new in every.items()}
    for old_key, item in waiting.items():
        out = _put(out, known[old_key], item)
    for old_key, item in waiting.items():
        out = _put(out, item, _rekeyed(item, every[old_key]))
    return out, every


def remove(items: list[Item], steps: Steps, keys: list[str]) -> tuple[Steps, list[Item]]:
    """These items with everything inside them, all or none."""
    now = overlay(items, steps)
    if not set(keys) <= {i["key"] for i in now}:
        raise NotAllowed("có mục không còn trong kho: tải lại rồi chọn lại")
    gone = [i for i in now if any(i["key"] == k or i["key"].startswith(k + "/") for k in keys)]
    for item in gone:
        steps = _put(steps, item, None)
    return steps, gone


def drop(items: list[Item], steps: Steps, keys: list[str]) -> Steps:
    """Without the changes made to these items (named by either key), and those that make no sense
    without them: what is inside a place added or moved, the removal of a place around one kept."""
    out = steps
    for key in keys:
        mine = [_keys(s) for s in out if key in _keys(s)]
        roots = {k for ks in mine for k in ks}
        # A place only said differently, or ordered, still holds what is inside it.
        places = {k for ks in mine if len(ks) == 1 or ks[0] != ks[1] for k in ks}
        out = [
            s
            for s in out
            if not any(
                k in roots
                or any(k.startswith(r + "/") for r in places)
                or (s["after"] is None and any(r.startswith(k + "/") for r in roots))
                for k in _keys(s)
            )
        ]
    if len(out) == len(steps):
        raise NotAllowed("thay đổi này không còn trong bản")
    return out


def _keys(step: dict[str, Item | None]) -> list[str]:
    return [i["key"] for i in (step["before"], step["after"]) if i]


def size(steps: Steps) -> int:
    return len(json.dumps(steps, ensure_ascii=False))


def _kept(before: Item | None, after: Item, known: dict[str, Item]) -> Item:
    """Where an item is from may be updated without its words changing: a step that did not
    touch that leaves it as it is now."""
    now = known.get(before["key"]) if before else None
    if before is None or now is None:
        return after
    out = dict(after)
    for part in ("source", "original", *kb.OWN):
        if after.get(part) == before.get(part) and now.get(part) != before.get(part):
            out.pop(part, None)
            if now.get(part) is not None:
                out[part] = now[part]
    return out


def _reweighed(before: Item, after: Item | None, there: Item) -> bool:
    """Its priority or order was set to one thing here and to another since."""
    return after is not None and any(
        after.get(p) != before.get(p) and there.get(p) not in (before.get(p), after.get(p))
        for p in kb.OWN
    )


def _placed(item: Item, there: dict[str, Item]) -> bool:
    """Its place is there. The shared part of a module and that of the whole dự án are made
    when something is put in them."""
    parent = item.get("parent")
    if parent is None or parent in there or parent.split("/")[0] == kb.COMMON_KEY:
        return True
    module, _, last = str(parent).rpartition("/")
    return last == kb.SHARED and module in there


def apply(items: list[Item], steps: Steps) -> Applied:
    """The knowledge after the change set. Conflict when an item it changes was changed or
    removed since, when a key it adds is taken, or when a place it removes holds something new."""
    known = kb.by_key(items)
    names: dict[str, str] = {}
    for step in steps:
        before = step["before"]
        if before is None:
            continue
        there = known.get(before["key"])
        if there is None or not _same(there, before) or _reweighed(before, step["after"], there):
            names[before["key"]] = before["title"]
    leaving = {s["before"]["key"] for s in steps if s["before"]}
    left = {k: i for k, i in known.items() if k not in leaving}
    for step in steps:
        after = step["after"]
        if after is None:
            continue
        if after["key"] in left:
            names[after["key"]] = after["title"]
            continue
        try:
            _free(list(left.values()), after, but=set())
        except kb.Taken:
            names[after["key"]] = after["title"]
        left[after["key"]] = _kept(step["before"], after, known)
    for step in steps:
        after = step["after"]
        if after is not None and not _placed(after, left):
            names[after["key"]] = after["title"]
    out = Applied(items=[])
    for step in steps:
        before, after = step["before"], step["after"]
        if before is None:
            continue
        if after is None:
            out.removed.append(before)
        elif after["key"] != before["key"]:
            out.moved[before["key"]] = after["key"]
        inside = before["key"] + "/"
        if before["key"] not in left and any(k.startswith(inside) for k in left):
            names[before["key"]] = before["title"]
    if names:
        raise Conflict(names)
    out.items = kb.ordered(list(left.values()))
    return out


def counts(steps: Steps) -> tuple[int, int, int]:
    """(added, changed, removed)."""
    added = sum(1 for s in steps if s["before"] is None)
    removed = sum(1 for s in steps if s["after"] is None)
    return added, len(steps) - added - removed, removed


def summary(steps: Steps) -> str:
    """ "+5 / ~2 / -1", the note a version gets."""
    added, changed, removed = counts(steps)
    return f"+{added} / ~{changed} / -{removed}"
