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
    split_root,
)

SPLIT = pathlib.Path(__file__).parents[2] / "migrations/versions"


def _migration(revision: str = "a1c5e7f9b3d2") -> ModuleType:
    path = next(SPLIT.glob(f"*_{revision}_*.py"))
    spec = importlib.util.spec_from_file_location(f"permission_{revision}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The migrations that split rights, oldest first (each copies its part of SPLIT_FROM).
SPLITS = (
    "a1c5e7f9b3d2",
    "e8f0a2c4b6d1",
    "fc9bc693eb89",
    "feac6c2bf144",
    "ffe32e6aeef5",
    "ffebf49b0943",
    "b70ec6b7c618",
    "c4a7e19d52f8",
    "d9e3b5a71c64",
)


def test_a_split_right_is_read_as_the_one_it_came_from() -> None:
    for key, parent in SPLIT_FROM.items():
        new, old = BY_KEY[key], BY_KEY[parent]
        assert new.group == old.group or parent == "docs.view", key
        # The same scopes, so whoever held the old one at a scope can hold the new one there.
        assert new.scopes == old.scopes, key
        assert new.managed_team == old.managed_team, key
        assert (key in PROJECT_TEAM_KEYS) == (parent in PROJECT_TEAM_KEYS), key
        assert (key in PROJECT_ASSIGNABLE) == (parent in PROJECT_ASSIGNABLE), key
        assert split_root(key) not in SPLIT_FROM  # the chain ends at a right never split


def test_notes_name_known_rights() -> None:
    assert set(NOTES) <= set(BY_KEY)
    assert {"tests.ai", "tests.mr_ai", "docs.ai", "docstudio.generate"} <= set(NOTES)


def test_the_migrations_copy_the_catalog_and_their_builtin_sets_hold_both() -> None:
    copied: dict[str, str] = {}
    for revision in SPLITS:
        module = _migration(revision)
        assert not set(dict(module.SPLIT)) & set(copied), revision
        copied |= dict(module.SPLIT)
        for role, items in module.BUILTIN.items():
            for key, parent in module.SPLIT:
                assert items.get(key) == items.get(parent), (role, key)
    assert copied == SPLIT_FROM


def test_the_task_split_changes_no_builtin_set_but_adds_the_parts() -> None:
    """e8f0a2c4b6d1: each set holding tasks.manage gets its four parts, nothing else moves."""
    before = _migration("b2d4f6a8c0e3").BUILTIN
    after = _migration("e8f0a2c4b6d1").BUILTIN
    parts = {k for k, _ in _migration("e8f0a2c4b6d1").SPLIT}
    for role, items in after.items():
        assert {k: v for k, v in items.items() if k not in parts} == before[role], role
        assert {k: items[k] for k in parts if k in items} == (
            {k: before[role]["tasks.manage"] for k in parts}
            if "tasks.manage" in before[role]
            else {}
        ), role


def test_step_two_changes_only_what_was_approved() -> None:
    """§18.5 (user 2026-12-21): the built-in sets after the split, changed on purpose."""
    split = {r: dict(i) for r, i in _migration().BUILTIN.items()}
    now = {r: dict(i) for r, i in _migration("b2d4f6a8c0e3").BUILTIN.items()}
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


def test_the_review_split_changes_no_builtin_set_but_adds_the_parts() -> None:
    """fc9bc693eb89: each set holding review.rerun gets review.new_round and review.oversize."""
    before = _migration("e8f0a2c4b6d1").BUILTIN
    after = _migration("fc9bc693eb89").BUILTIN
    parts = {k for k, _ in _migration("fc9bc693eb89").SPLIT}
    for role, items in after.items():
        assert {k: v for k, v in items.items() if k not in parts} == before[role], role
        assert {k: items[k] for k in parts if k in items} == (
            {k: before[role]["review.rerun"] for k in parts}
            if "review.rerun" in before[role]
            else {}
        ), role


def test_the_finding_close_split_changes_no_builtin_set_but_adds_the_parts() -> None:
    """feac6c2bf144: each set holding finding.close_decide gets close_check and close_override."""
    before = _migration("fc9bc693eb89").BUILTIN
    after = _migration("feac6c2bf144").BUILTIN
    parts = {k for k, _ in _migration("feac6c2bf144").SPLIT}
    for role, items in after.items():
        assert {k: v for k, v in items.items() if k not in parts} == before[role], role
        assert {k: items[k] for k in parts if k in items} == (
            {k: before[role]["finding.close_decide"] for k in parts}
            if "finding.close_decide" in before[role]
            else {}
        ), role


def test_the_dpi_split_changes_no_builtin_set_but_adds_the_parts() -> None:
    """ffe32e6aeef5: dpi.suggest, dpi.finalize wherever dpi.assess was; dpi.run, dpi.lock wherever
    dpi.admin was (no built-in set holds it)."""
    before = _migration("feac6c2bf144").BUILTIN
    after = _migration("ffe32e6aeef5").BUILTIN
    split = dict(_migration("ffe32e6aeef5").SPLIT)
    for role, items in after.items():
        assert {k: v for k, v in items.items() if k not in split} == before[role], role
        assert {k: items[k] for k in split if k in items} == {
            k: before[role][parent] for k, parent in split.items() if parent in before[role]
        }, role


def test_the_evidence_split_changes_no_builtin_set_but_adds_the_parts() -> None:
    """ffebf49b0943: evidence.close, evidence.ai_draft wherever evidence.lead was."""
    before = _migration("ffe32e6aeef5").BUILTIN
    after = _migration("ffebf49b0943").BUILTIN
    split = dict(_migration("ffebf49b0943").SPLIT)
    for role, items in after.items():
        assert {k: v for k, v in items.items() if k not in split} == before[role], role
        assert {k: items[k] for k in split if k in items} == {
            k: before[role][parent] for k, parent in split.items() if parent in before[role]
        }, role


def test_the_docstudio_split_changes_no_builtin_set_but_adds_the_parts() -> None:
    """b70ec6b7c618: each content's rights wherever the one they were part of was."""
    before = _migration("ffebf49b0943").BUILTIN
    after = _migration("b70ec6b7c618").BUILTIN
    split = dict(_migration("b70ec6b7c618").SPLIT)
    for role, items in after.items():
        assert {k: v for k, v in items.items() if k not in split} == before[role], role
        assert {k: items[k] for k in split if k in items} == {
            k: before[role][parent] for k, parent in split.items() if parent in before[role]
        }, role
    assert (
        "docstudio.kb_delete" not in after["tester"]
        and "docstudio.source_delete" in after["tester"]
    )


def test_the_content_split_changes_no_builtin_set_but_adds_the_parts() -> None:
    """c4a7e19d52f8: deleting apart, in every module, wherever the older right was."""
    before = _migration("b70ec6b7c618").BUILTIN
    after = _migration("c4a7e19d52f8").BUILTIN
    split = dict(_migration("c4a7e19d52f8").SPLIT)
    for role, items in after.items():
        assert {k: v for k, v in items.items() if k not in split} == before[role], role
        assert {k: items[k] for k in split if k in items} == {
            k: before[role][parent] for k, parent in split.items() if parent in before[role]
        }, role
    tester = after["tester"]
    assert "tests.suites" in tester and "tests.milestone_delete" in tester
    assert not {"tests.suite_delete", "tests.section_delete", "tests.plan_delete"} & set(tester)


def test_adding_rules_by_hand_goes_to_whoever_approves_them() -> None:
    """d9e3b5a71c64: a rule typed in skips the approval, so only approvers get the right."""
    before = _migration("c4a7e19d52f8").BUILTIN
    after = _migration("d9e3b5a71c64").BUILTIN
    for role, items in after.items():
        added = {k: v for k, v in items.items() if k not in before[role]}
        scope = before[role].get("docstudio.approve")
        assert added == ({"docstudio.kb_add": scope} if scope else {}), role
