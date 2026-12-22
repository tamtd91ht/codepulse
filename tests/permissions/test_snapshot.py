from app.permissions.snapshot import diff


def person(perms: dict[str, str], local: dict[str, list[str]] | None = None) -> dict[str, object]:
    return {
        "email": "an@x.vn",
        "admin": False,
        "permissions": perms,
        "project_permissions": local or {},
    }


def test_a_narrower_scope_or_a_missing_key_is_a_loss() -> None:
    before = {"7": person({"review.view": "team", "docs.edit": "project", "tasks.view": "flag"})}
    after = {"7": person({"review.view": "own", "tasks.view": "flag", "docs.archive": "project"})}
    found = diff(before, after)
    assert found["lost"] == [
        "#7 an@x.vn: docs.edit project → —",
        "#7 an@x.vn: review.view team → own",
    ]
    assert found["gained"] == ["#7 an@x.vn: docs.archive — → project"]


def test_wider_scopes_new_people_and_project_rights() -> None:
    before = {"7": person({"review.view": "own"}, {"3": ["docs.edit", "tests.run"]})}
    after = {
        "7": person({"review.view": "all"}, {"3": ["docs.edit", "docs.archive"]}),
        "8": person({}),
    }
    found = diff(before, after)
    assert found["lost"] == ["#7 an@x.vn: dự án 3: tests.run không còn"]
    assert found["gained"] == [
        "#7 an@x.vn: review.view own → all",
        "#7 an@x.vn: dự án 3: docs.archive mới",
        "#8 an@x.vn: mới",
    ]
    assert diff(after, after) == {"lost": [], "gained": []}


def test_roles_list_what_each_built_in_set_is_made_for() -> None:
    from app.api.security import Principal
    from app.permissions.checkup import roles_of as _roles

    plain = Principal(user_id=1, email=None, is_admin=False)
    assert _roles(plain) == ["member"]
    lead_pm = Principal(
        user_id=2,
        email=None,
        is_admin=False,
        lead_teams={4},
        project_roles={9: "manage"},
        project_admin={9: "manager"},
        is_tester=True,
    )
    assert _roles(lead_pm) == ["member", "lead", "project_manager", "project_admin", "tester"]
    boss = Principal(
        user_id=3, email=None, is_admin=False, manages_all=True, project_roles={9: "manage"}
    )
    assert _roles(boss) == ["member", "manage_all"]  # not also a project manager
