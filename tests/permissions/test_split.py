"""docs/specs/21 §18 step 1: each right split off an older one is read as the older one, and the
split (migration a1c5e7f9b3d2) leaves every set holding the new right wherever it held the old."""

import importlib.util
import pathlib
from types import ModuleType

from app.permissions.catalog import (
    BY_KEY,
    NOTES,
    PROJECT_ASSIGNABLE,
    PROJECT_TEAM_KEYS,
    SPLIT_FROM,
)

SPLIT = pathlib.Path(__file__).parents[2] / "migrations/versions"


def _migration() -> ModuleType:
    path = next(SPLIT.glob("*_a1c5e7f9b3d2_permission_split.py"))
    spec = importlib.util.spec_from_file_location("permission_split", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_split_right_is_read_as_the_one_it_came_from() -> None:
    for key, parent in SPLIT_FROM.items():
        new, old = BY_KEY[key], BY_KEY[parent]
        assert new.group == old.group or parent == "docs.view", key
        # The same scopes, so whoever held the old one at a scope can hold the new one there.
        assert new.scopes == old.scopes, key
        assert new.managed_team == old.managed_team, key
        assert (key in PROJECT_TEAM_KEYS) == (parent in PROJECT_TEAM_KEYS), key
        assert (key in PROJECT_ASSIGNABLE) == (parent in PROJECT_ASSIGNABLE), key
        assert key not in SPLIT_FROM.values()  # one level: no right split off a new one


def test_notes_name_known_rights() -> None:
    assert set(NOTES) <= set(BY_KEY)
    assert {"tests.ai", "tests.mr_ai", "docs.ai", "docstudio.generate"} <= set(NOTES)


def test_the_migration_copies_the_catalog_and_its_builtin_sets_hold_both() -> None:
    module = _migration()
    assert dict(module.SPLIT) == SPLIT_FROM
    for role, items in module.BUILTIN.items():
        for key, parent in SPLIT_FROM.items():
            assert items.get(key) == items.get(parent), (role, key)


def test_step_two_changes_only_what_was_approved() -> None:
    """§18.5 (user 2026-12-21): the built-in sets after the split, changed on purpose."""
    from app.permissions.catalog import BUILTIN_SETS

    split = {r: dict(i) for r, i in _migration().BUILTIN.items()}
    now = {b.auto_role: dict(b.items) for b in BUILTIN_SETS}
    changes = {
        (role, key, split[role].get(key), now[role].get(key))
        for role in now
        for key in set(split[role]) | set(now[role])
        if split[role].get(key) != now[role].get(key)
    }
    assert changes == {
        ("member", "tasks.export", "all", None),
        ("member", "tests.export", "all", None),
        ("member", "tests.export_audit", "all", None),
        *(
            ("project_manager", k, None, "project")
            for k in (
                "dispute.decide",
                "dispute.ai_check",
                "finding.close_decide",
                "finding.close_manual",
                "tasks.export",
                "tests.export",
                "tests.export_audit",
            )
        ),
        *(
            ("manage_all", k, None, "all")
            for k in (
                "dispute.decide",
                "dispute.ai_check",
                "finding.close_decide",
                "finding.close_manual",
                "tasks.export",
                "tests.export",
                "tests.export_audit",
            )
        ),
        ("tester", "tests.manage", None, "all"),
        ("tester", "tests.milestones", None, "all"),
        ("tester", "tests.export", None, "all"),
        ("tester", "tasks.delete", None, "own"),
    }
