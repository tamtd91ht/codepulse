"""Dự án grants and permission sets on Principal (docs/specs/09 "Phân quyền theo dự án",
docs/specs/21 §16-§17): pure rules, no database. Roles only shape what a scope reaches; the
rights themselves come from the sets (`perms`, `project_perms`)."""

from typing import Any

from sqlalchemy.dialects import postgresql

from app.api.access import may_request_review, may_rerun, review_scope, sees_work, whole_projects
from app.api.personal import covers_team, sees_team, team_scope, visible_team_ids
from app.api.security import Principal
from app.permissions.catalog import BUILTIN_SETS

OMI, CALL = 1, 2  # two dự án
SETS = {s.auto_role: s.items for s in BUILTIN_SETS}


def person(**kw: object) -> Principal:
    base: dict[str, object] = {"user_id": 10, "email": "a@x.vn", "is_admin": False}
    return Principal(**(base | kw))  # type: ignore[arg-type]


def merged(*roles: str) -> dict[str, str]:
    """The union of built-in sets, each key at its widest scope (as load_principal does)."""
    rank = {"own": 0, "team": 1, "project": 2, "all": 3, "flag": 4}
    out: dict[str, str] = {}
    for role in roles:
        for key, scope in SETS[role].items():  # type: ignore[index]
            if key not in out or rank[scope] > rank[out[key]]:
                out[key] = scope
    return out


def sql(p: Principal) -> str:
    scope: Any = review_scope(p)
    assert scope is not None
    return str(scope.compile(dialect=postgresql.dialect()))  # type: ignore[no-untyped-call]


def test_admin_sees_and_manages_every_dự_án_and_the_unassigned_repos() -> None:
    admin = person(is_admin=True)
    assert admin.visible_projects() is None and admin.managed_projects() is None
    assert admin.can_view_project(None) and admin.can_manage_project(OMI)
    assert sees_work(admin, 99, None)
    assert review_scope(admin) is None
    assert visible_team_ids(admin) is None


def test_without_a_grant_a_dự_án_and_repos_outside_one_are_hidden() -> None:
    dev = person(perms=merged("member"))
    assert dev.visible_projects() == set()
    assert not dev.can_view_project(OMI) and not dev.can_view_project(None)
    assert not sees_work(dev, 99, OMI)
    assert not may_request_review(dev, dev.user_id, OMI)  # not even your own commit there
    assert sees_work(dev, dev.user_id, OMI)  # but your own review stays yours


def test_lead_set_keeps_the_team_rules_inside_the_dự_án() -> None:
    lead = person(
        lead_teams={5},
        lead_members={10, 11},
        project_roles={OMI: "view"},
        perms=merged("member", "lead"),
    )
    assert lead.can_view_project(OMI) and not lead.can_manage_project(OMI)
    assert sees_work(lead, 11, OMI)  # a member of the team they lead
    assert not sees_work(lead, 12, OMI)  # someone else in the same dự án
    assert not sees_work(lead, 11, CALL)  # their member, but in a dự án they lack
    assert not sees_work(lead, None, OMI)  # unmapped author: managers only
    # Reviews (2026-11-02): leading a team gives no review right; your own work only.
    assert may_request_review(lead, 10, OMI)
    assert not may_request_review(lead, 11, OMI)
    assert not may_request_review(lead, None, OMI)
    assert not may_rerun(lead, None, OMI)


def test_project_manager_set_covers_everyone_in_that_dự_án_only() -> None:
    dev = person(
        project_roles={OMI: "manage", CALL: "view"}, perms=merged("member", "project_manager")
    )
    assert dev.managed_projects() == {OMI}
    assert sees_work(dev, 12, OMI) and sees_work(dev, None, OMI)
    assert may_request_review(dev, 12, OMI) and may_request_review(dev, None, OMI)
    assert may_rerun(dev, None, OMI) and not may_rerun(dev, None, CALL)
    assert not sees_work(dev, 12, CALL) and not may_request_review(dev, 12, CALL)
    assert may_request_review(dev, 10, CALL)  # own work in a dự án they view
    assert whole_projects(dev, "review.request") == {OMI}


# -- docs/specs/21 §17: a role without the set gives nothing; a set without the role works ----


def test_a_role_without_its_set_gives_no_right() -> None:
    """A lead / dự án manager whose set was removed (or never given after §16)."""
    lead = person(lead_teams={5}, lead_members={10, 11}, project_roles={OMI: "manage"})
    assert not sees_work(lead, 11, OMI) and not sees_work(lead, 12, OMI)
    assert not may_request_review(lead, 12, OMI) and not may_rerun(lead, None, OMI)
    assert not may_request_review(lead, 10, OMI)  # not even their own: no review.request
    assert "false" in sql(lead)  # nothing counted, not even their own work
    assert not sees_team(lead, 5) and team_scope(lead, "metrics.team") == set()


def test_a_custom_set_grants_without_the_role() -> None:
    """Someone with no role, given review.view / review.rerun at "all" by a custom set."""
    dev = person(
        project_roles={OMI: "view"},
        perms={"review.view": "all", "review.rerun": "all", "review.request": "all"},
    )
    assert sees_work(dev, 12, OMI) and sees_work(dev, None, OMI)
    assert may_rerun(dev, None, OMI) and may_request_review(dev, 12, OMI)
    assert "EXISTS" in sql(dev)


def test_a_dự_án_set_grants_inside_that_dự_án_only() -> None:
    dev = person(
        project_roles={OMI: "view", CALL: "view"},
        perms=merged("member"),
        project_perms={OMI: frozenset({"review.view", "review.rerun", "evaluation.view"})},
    )
    assert sees_work(dev, 12, OMI) and not sees_work(dev, 12, CALL)
    assert may_rerun(dev, None, OMI) and not may_rerun(dev, None, CALL)
    assert "EXISTS" in sql(dev)


def test_review_scope_counts_dự_án_whose_sets_give_evaluation_view() -> None:
    dev = person(
        project_roles={OMI: "view"},
        perms=merged("member"),
        project_perms={OMI: frozenset({"evaluation.view"})},
    )
    text = sql(dev)
    assert "reviews.author_user_id = " in text and "EXISTS" in text


def test_review_scope_reads_review_view_scopes() -> None:
    alone = sql(person(perms=merged("member")))
    assert "reviews.author_user_id = " in alone and "merge_requests" not in alone
    # A lead set with view only: their members, restricted to the dự án they see.
    led = sql(
        person(lead_members={10, 11}, project_roles={OMI: "view"}, perms=merged("member", "lead"))
    )
    assert "EXISTS" in led and "reviews.author_user_id IN" in led
    # The Quản lý dự án set: the dự án's reviews whoever wrote them.
    managed = sql(person(project_roles={OMI: "manage"}, perms=merged("member", "project_manager")))
    assert "EXISTS" in managed and "reviews.author_user_id IN" not in managed


def test_team_metrics_follow_metrics_team() -> None:
    member = person(own_teams={1}, perms=merged("member"))
    assert sees_team(member, 1) and not sees_team(member, 2)
    lead = person(own_teams={1}, lead_teams={2}, managed_teams={3}, perms=merged("member", "lead"))
    # "team" keeps the team they are a plain member of, and adds those they lead / manage.
    assert visible_team_ids(lead) == {1, 2, 3}
    assert covers_team(lead, "metrics.team", 3) and not covers_team(lead, "metrics.team", 4)
    everyone = person(perms={"metrics.team": "all"})
    assert visible_team_ids(everyone) is None
    nothing = person(own_teams={1})
    assert not sees_team(nothing, 1)
