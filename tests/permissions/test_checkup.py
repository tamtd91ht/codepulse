"""Rà soát phân quyền (docs/specs/21 §19): the rights at "project" that reach nothing."""

from app.api.security import Principal
from app.permissions.checkup import unreached


def person(**kw: object) -> Principal:
    return Principal(user_id=1, email=None, is_admin=False, **kw)  # type: ignore[arg-type]


def test_a_viewer_holding_rights_at_project() -> None:
    p = person(
        project_roles={3: "view"},
        perms={
            "docstudio.use": "project",  # over a whole dự án: nothing
            "tests.edit": "project",
            "review.view": "project",  # over people's work: their own is left
            "docstudio.generate": "all",  # reaches every dự án they see
            "overview.view": "flag",
        },
    )
    assert unreached(p) == (["docstudio.use", "tests.edit"], ["review.view"])


def test_a_manager_of_some_project_is_reached() -> None:
    p = person(project_roles={3: "manage", 4: "view"}, perms={"docstudio.use": "project"})
    assert unreached(p) == ([], [])
    boss = person(manages_all=True, project_roles={3: "manage"}, perms={"docstudio.use": "project"})
    assert unreached(boss) == ([], [])


def test_a_right_also_given_at_team_keeps_the_teams_projects() -> None:
    p = person(
        project_roles={3: "view"},
        perms={"tests.edit": "project", "tests.manage": "project"},
        team_granted={"tests.edit"},
        lead_member_projects={3},
    )
    assert unreached(p) == (["tests.manage"], [])
    # Given at "team" too, but leading nobody: no dự án of a team to keep.
    alone = person(
        project_roles={3: "view"}, perms={"tests.edit": "project"}, team_granted={"tests.edit"}
    )
    assert unreached(alone) == (["tests.edit"], [])


def test_quan_ly_tong_manages_every_project_even_while_there_is_none() -> None:
    boss = person(manages_all=True, perms={"docstudio.use": "project"})
    assert unreached(boss) == ([], [])


def test_an_admin_is_never_listed() -> None:
    admin = Principal(user_id=1, email=None, is_admin=True, perms={"docstudio.use": "project"})
    assert unreached(admin) == ([], [])
