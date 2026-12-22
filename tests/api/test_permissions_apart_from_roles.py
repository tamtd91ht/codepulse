"""docs/specs/21 §16: a role gives no permission set. Built-in sets are given and taken like any
other; a new account starts with the "Thành viên" set; a role change changes no permission."""

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    PermissionSet,
    PermissionSetItem,
    ProjectGrant,
    TeamMember,
    User,
    UserPermissionSet,
)
from tests.api.conftest import World

pytestmark = pytest.mark.integration
ROLES_GIVE_SETS = False  # conftest: here a role must give nothing


def builtin(session: Session, role: str) -> PermissionSet:
    return session.scalars(select(PermissionSet).where(PermissionSet.auto_role == role)).one()


def held(client: TestClient, as_user: Any, who: User) -> dict[str, str]:
    return dict(client.get("/api/v1/auth/me", headers=as_user(who)).json()["permissions"])


def test_a_new_account_starts_with_the_member_set(db_session: Session) -> None:
    user = User(full_name="Mới", primary_email="moi@x.vn")
    db_session.add(user)
    db_session.flush()
    given = set(
        db_session.scalars(
            select(UserPermissionSet.set_id).where(UserPermissionSet.user_id == user.id)
        )
    )
    assert given == {builtin(db_session, "member").id}


def test_a_built_in_set_is_taken_away_from_the_profile(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    admin = as_user(world.admin)
    lead_set = builtin(db_session, "lead")
    member_set = builtin(db_session, "member")
    out = client.get(f"/api/v1/admin/users/{world.lead.id}/permissions", headers=admin).json()
    assert {s["id"]: s["via"] for s in out["sets"]} == {
        member_set.id: "given",
        lead_set.id: "given",
    }
    assert "lead" in out["roles"]
    assert "dispute.decide" in held(client, as_user, world.lead)
    # Untick "Lead" on their profile: still a lead of Backend, no longer the Lead set's rights.
    res = client.put(
        f"/api/v1/admin/users/{world.lead.id}/permission-sets",
        json={"set_ids": [member_set.id]},
        headers=admin,
    )
    assert res.status_code == 200, res.text
    assert [s["id"] for s in res.json()["sets"]] == [member_set.id]
    assert "lead" in res.json()["roles"]
    assert "dispute.decide" not in held(client, as_user, world.lead)
    # Even "Thành viên" goes: nothing left.
    res = client.put(
        f"/api/v1/admin/users/{world.lead.id}/permission-sets",
        json={"set_ids": []},
        headers=admin,
    )
    assert res.status_code == 200, res.text
    assert res.json()["sets"] == [] and res.json()["permissions"] == []


def test_a_role_change_changes_no_permission(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    # "an" becomes a lead: the role alone gives no Lead set.
    db_session.add(
        TeamMember(
            team_id=world.mobile.id, user_id=world.an.id, role="lead", joined_at=date(2025, 1, 1)
        )
    )
    db_session.flush()
    assert "dispute.decide" not in held(client, as_user, world.an)
    admin = as_user(world.admin)
    lead_set = builtin(db_session, "lead")
    # Given by hand, from the set's side: built-in sets are given like any other.
    res = client.put(
        f"/api/v1/admin/permission-sets/{lead_set.id}/users",
        json={"user_ids": [world.lead.id, world.an.id], "confirm_sensitive": True},
        headers=admin,
    )
    assert res.status_code == 200, res.text
    assert {m["id"] for m in res.json()["members"]} == {world.lead.id, world.an.id}
    assert res.json()["member_count"] == 2
    assert "dispute.decide" in held(client, as_user, world.an)


def test_a_built_in_set_given_to_a_team_names_the_team(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    admin = as_user(world.admin)
    tester = builtin(db_session, "tester")
    res = client.put(
        f"/api/v1/admin/permission-sets/{tester.id}/teams",
        json={"team_ids": [world.backend.id], "confirm_sensitive": True},
        headers=admin,
    )
    assert res.status_code == 200, res.text
    out = client.get(f"/api/v1/admin/users/{world.an.id}/permissions", headers=admin).json()
    via = {s["id"]: s for s in out["sets"]}
    assert via[tester.id]["via"] == "team" and via[tester.id]["teams"] == ["Backend"]
    assert "tests.edit" in held(client, as_user, world.an)


def test_built_in_sets_still_keep_their_name_and_cannot_go(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    admin = as_user(world.admin)
    lead_set = builtin(db_session, "lead")
    url = f"/api/v1/admin/permission-sets/{lead_set.id}"
    assert client.patch(url, json={"name": "Trưởng nhóm"}, headers=admin).status_code == 409
    assert client.delete(url, headers=admin).status_code == 409
    assert client.post(f"{url}/archive", json={"archived": True}, headers=admin).status_code == 409


def delegate(session: Session, user: User) -> None:
    """`user` holds admin.permissions by a set given to them (not an admin)."""
    custom = PermissionSet(name=f"Uỷ quyền {user.id}", builtin=False)
    session.add(custom)
    session.flush()
    session.add_all(
        [
            PermissionSetItem(set_id=custom.id, permission="admin.permissions", scope="flag"),
            UserPermissionSet(user_id=user.id, set_id=custom.id),
        ]
    )
    session.flush()


def test_a_delegate_stays_within_what_they_hold(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    delegate(db_session, world.binh)
    binh = as_user(world.binh)
    member_set, lead_set = builtin(db_session, "member"), builtin(db_session, "lead")
    # Not to oneself.
    res = client.put(
        f"/api/v1/admin/users/{world.binh.id}/permission-sets",
        json={"set_ids": [member_set.id, lead_set.id]},
        headers=binh,
    )
    assert res.status_code == 403 and "cho mình" in res.json()["detail"]
    # Not a built-in set beyond what one holds (binh holds no Lead item), neither way.
    for ids in ([member_set.id, lead_set.id], [member_set.id]):
        target = world.an if lead_set.id in ids else world.lead
        res = client.put(
            f"/api/v1/admin/users/{target.id}/permission-sets",
            json={"set_ids": ids, "confirm_sensitive": True},
            headers=binh,
        )
        assert res.status_code == 403, res.text
        assert "không có" in res.json()["detail"]
    # "Thành viên" (held by binh too) can be taken from a plain member...
    res = client.put(
        f"/api/v1/admin/users/{world.an.id}/permission-sets", json={"set_ids": []}, headers=binh
    )
    assert res.status_code == 200, res.text
    # ...never from a Quản lý tổng (§8), by either path.
    world.outsider.manage_all = True
    db_session.flush()
    res = client.put(
        f"/api/v1/admin/users/{world.outsider.id}/permission-sets",
        json={"set_ids": []},
        headers=binh,
    )
    assert res.status_code == 403
    keep = [
        m["id"]
        for m in client.get("/api/v1/admin/permission-sets", headers=binh).json()
        if m["id"] == member_set.id
    ]
    assert keep
    holders = {
        u
        for u in db_session.scalars(
            select(UserPermissionSet.user_id).where(UserPermissionSet.set_id == member_set.id)
        )
    }
    res = client.put(
        f"/api/v1/admin/permission-sets/{member_set.id}/users",
        json={"user_ids": sorted(holders - {world.outsider.id})},
        headers=binh,
    )
    assert res.status_code == 403


def test_a_delegate_holding_a_built_in_set_does_not_widen_it(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    delegate(db_session, world.binh)
    member_set = builtin(db_session, "member")
    items = client.get(
        f"/api/v1/admin/permission-sets/{member_set.id}", headers=as_user(world.admin)
    )
    current = (
        items.json()["items"]
        if items.status_code == 200
        else next(
            s
            for s in client.get(
                "/api/v1/admin/permission-sets", headers=as_user(world.admin)
            ).json()
            if s["id"] == member_set.id
        )["items"]
    )
    res = client.patch(
        f"/api/v1/admin/permission-sets/{member_set.id}",
        json={"items": [*current, {"permission": "insights.view", "scope": "flag"}]},
        headers=as_user(world.binh),
    )
    assert res.status_code == 403


def test_review_lists_people_whose_rights_do_not_work(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """docs/specs/21 §19: Rà soát phân quyền, one list for each way a grant fails."""
    url = "/api/v1/admin/permissions/review"
    assert client.get(url, headers=as_user(world.an)).status_code == 403
    admin = as_user(world.admin)

    def listed(name: str) -> dict[int, dict[str, Any]]:
        res = client.get(url, headers=admin)
        assert res.status_code == 200, res.text
        return {row["user"]["id"]: row for row in res.json()[name]}

    everyone = {
        u for name in ("role_gaps", "unreached", "no_project", "no_set") for u in listed(name)
    }
    assert world.admin.id not in everyone  # admins hold everything

    # A right at "project" for someone with a view grant.
    custom = PermissionSet(name="DocStudio ở dự án", builtin=False)
    db_session.add(custom)
    db_session.flush()
    db_session.add_all(
        [
            PermissionSetItem(set_id=custom.id, permission="docstudio.use", scope="project"),
            PermissionSetItem(set_id=custom.id, permission="review.view", scope="project"),
            UserPermissionSet(user_id=world.an.id, set_id=custom.id),
        ]
    )
    db_session.commit()
    row = listed("unreached")[world.an.id]
    assert row["dead"] == ["docstudio.use"] and row["narrowed"] == ["review.view"]

    # A role without its set: the lead loses the Lead set.
    lead_set = builtin(db_session, "lead")
    db_session.execute(
        delete(UserPermissionSet).where(
            UserPermissionSet.user_id == world.lead.id, UserPermissionSet.set_id == lead_set.id
        )
    )
    db_session.commit()
    gap = listed("role_gaps")[world.lead.id]
    assert [(m["role"], m["id"]) for m in gap["missing"]] == [("lead", lead_set.id)]

    # No set at all; then rights but no dự án.
    db_session.execute(delete(UserPermissionSet).where(UserPermissionSet.user_id == world.binh.id))
    db_session.execute(delete(ProjectGrant).where(ProjectGrant.user_id == world.outsider.id))
    db_session.commit()
    assert world.binh.id in listed("no_set")
    assert world.outsider.id in listed("no_project")
    assert world.outsider.id not in listed("no_set")

    # A bot holds no "Thành viên" set on purpose.
    world.binh.is_bot = True
    db_session.commit()
    assert world.binh.id not in listed("no_set")
    assert world.binh.id not in listed("role_gaps")

    # Fixed: with a manage grant the scope reaches a dự án.
    grant = db_session.scalar(select(ProjectGrant).where(ProjectGrant.user_id == world.an.id))
    assert grant is not None
    grant.role = "manage"
    db_session.commit()
    assert world.an.id not in listed("unreached")
