"""docs/specs/21 phase C: the permission sets API (Admin > Phân quyền)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    AuditLog,
    PermissionSet,
    PermissionSetItem,
    ProjectGrant,
    TeamPermissionSet,
    UserPermissionSet,
)
from app.permissions.catalog import BUILTIN_SETS, BY_KEY, CATALOG
from tests.api.conftest import World

pytestmark = pytest.mark.integration

BASE = "/api/v1/admin/permission-sets"


def sets(client: TestClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    response = client.get(BASE, headers=headers)
    assert response.status_code == 200, response.text
    return list(response.json())


def by_role(rows: list[dict[str, Any]], role: str) -> dict[str, Any]:
    return next(r for r in rows if r["auto_role"] == role)


def actions(db: Session) -> list[str]:
    return [
        a
        for a in db.scalars(select(AuditLog.action).order_by(AuditLog.id))
        if a.startswith("permission_set.")
    ]


def give(db: Session, world: World, user: Any, items: dict[str, str]) -> PermissionSet:
    # A second set for the same person gets a number: set names are unique.
    name = f"Bộ của {user.full_name}"
    taken = db.scalar(
        select(func.count()).select_from(PermissionSet).where(PermissionSet.name.like(f"{name}%"))
    )
    row = PermissionSet(name=f"{name} #{taken + 1}" if taken else name, builtin=False)
    db.add(row)
    db.flush()
    db.add_all(PermissionSetItem(set_id=row.id, permission=k, scope=v) for k, v in items.items())
    db.add(UserPermissionSet(user_id=user.id, set_id=row.id))
    db.flush()
    return row


def test_only_admins_by_default(client: TestClient, world: World, as_user: Any) -> None:
    for who in (world.an, world.lead, world.manager):
        assert client.get(BASE, headers=as_user(who)).status_code == 403
        assert (
            client.get("/api/v1/admin/permissions/catalog", headers=as_user(who)).status_code == 403
        )
        assert client.post(BASE, json={"name": "x"}, headers=as_user(who)).status_code == 403
    assert client.get(BASE).status_code == 401


def test_catalog_groups_every_permission(client: TestClient, world: World, as_user: Any) -> None:
    body = client.get("/api/v1/admin/permissions/catalog", headers=as_user(world.admin)).json()
    keys = [p["key"] for g in body["groups"] for p in g["permissions"]]
    assert keys == [p.key for p in CATALOG]
    flat = {p["key"]: p for g in body["groups"] for p in g["permissions"]}
    assert flat["overview.view"]["flag"] is True and flat["overview.view"]["scopes"] == []
    assert flat["evaluation.view"]["sensitive"] is True
    assert flat["review.request"]["scopes"] == ["own", "project", "all"]
    # §18.6: over a whole dự án, or over people's work.
    assert flat["docstudio.use"]["project_only"] and flat["tests.edit"]["project_only"]
    assert flat["dpi.defects"]["project_only"] and not flat["dispute.decide"]["project_only"]
    assert not flat["review.request"]["project_only"] and not flat["overview.view"]["project_only"]
    # "Dự án mình quản lý", never just "Dự án": it reaches the dự án one manages only.
    assert [s["label"] for s in body["scopes"]] == [
        "Của mình",
        "Team",
        "Dự án mình quản lý",
        "Tất cả",
    ]


def test_set_names_who_its_project_scope_does_not_reach(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """docs/specs/21 §18.6: a right at "project" reaches only the dự án one manages; the set
    lists the people holding it who manage none (a view grant: the right does nothing for them)."""
    admin = as_user(world.admin)

    def unreached() -> set[int]:
        mine = next(r for r in sets(client, admin) if r["id"] == row.id)
        return {p["id"] for p in mine["no_manage"]}

    row = give(db_session, world, world.an, {"docstudio.use": "project"})  # An: a view grant
    db_session.add(UserPermissionSet(user_id=world.admin.id, set_id=row.id))  # admins hold all
    db_session.commit()
    assert unreached() == {world.an.id}

    # Whatever the set holds: the screen warns the moment a right is put at "project", unsaved.
    saved = client.patch(
        f"{BASE}/{row.id}",
        json={"items": [{"permission": "docstudio.use", "scope": "all"}]},
        headers=admin,
    )
    assert saved.status_code == 200, saved.text
    assert [p["id"] for p in saved.json()["no_manage"]] == [world.an.id]

    # Not someone inactive (they hold nothing), nor Quản lý tổng (manages every dự án).
    db_session.add_all(
        UserPermissionSet(user_id=u.id, set_id=row.id) for u in (world.binh, world.lead)
    )
    world.binh.active = False
    world.lead.manage_all = True
    db_session.commit()
    assert unreached() == {world.an.id}

    # Those holding it through a team as well (outsider is in Mobile).
    db_session.add(TeamPermissionSet(team_id=world.mobile.id, set_id=row.id))
    db_session.commit()
    assert unreached() == {world.an.id, world.outsider.id}

    # With a manage grant on a dự án: reached.
    grant = db_session.scalar(select(ProjectGrant).where(ProjectGrant.user_id == world.an.id))
    assert grant is not None
    grant.role = "manage"
    db_session.commit()
    assert unreached() == {world.outsider.id}


def test_one_person_says_whether_the_project_scope_reaches_anything(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """docs/specs/21 §18.6: for the warning beside the rights ticked for one person."""
    admin = as_user(world.admin)

    def no_manage(user: Any) -> bool:
        res = client.get(f"/api/v1/admin/users/{user.id}/permissions", headers=admin)
        assert res.status_code == 200, res.text
        return bool(res.json()["no_manage"])

    assert no_manage(world.an) is True  # a view grant
    assert no_manage(world.admin) is False
    grant = db_session.scalar(select(ProjectGrant).where(ProjectGrant.user_id == world.an.id))
    assert grant is not None
    grant.role = "manage"
    world.binh.manage_all = True
    db_session.commit()
    assert no_manage(world.an) is False
    assert no_manage(world.binh) is False


def test_builtin_sets_count_the_people_given_them(
    client: TestClient, world: World, as_user: Any
) -> None:
    rows = sets(client, as_user(world.admin))
    assert [r["auto_role"] for r in rows[: len(BUILTIN_SETS)]] == [
        b.auto_role for b in BUILTIN_SETS
    ]
    lead = by_role(rows, "lead")
    assert lead["builtin"] is True and lead["member_count"] == 1
    assert {i["permission"]: i["scope"] for i in lead["items"]} == next(
        b.items for b in BUILTIN_SETS if b.auto_role == "lead"
    )
    assert by_role(rows, "manager")["member_count"] == 1
    # docs/specs/21 §16: everyone given "Thành viên" (the admin too: harmless, they hold all).
    assert by_role(rows, "member")["member_count"] == 6
    assert {m["id"] for m in lead["members"]} == {world.lead.id}
    assert by_role(rows, "project_manager")["member_count"] == 0


def test_create_assign_preview_and_delete(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    admin = as_user(world.admin)
    created = client.post(
        BASE,
        json={
            "name": "Kiểm toán review",
            "description": "Xem mọi review",
            "items": [
                {"permission": "review.view", "scope": "all"},
                {"permission": "insights.view", "scope": "flag"},
            ],
            "confirm_sensitive": True,  # other people's reviews (docs/specs/21 §14)
        },
        headers=admin,
    )
    assert created.status_code == 201, created.text
    sid = created.json()["id"]
    assert created.json()["builtin"] is False and created.json()["member_count"] == 0

    assigned = client.put(
        f"{BASE}/{sid}/users",
        json={"user_ids": [world.an.id], "confirm_sensitive": True},
        headers=admin,
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["member_count"] == 1
    assert [m["id"] for m in assigned.json()["members"]] == [world.an.id]

    preview = client.get(f"/api/v1/admin/users/{world.an.id}/permissions", headers=admin).json()
    held = {p["key"]: p for p in preview["permissions"]}
    assert held["review.view"]["scope"] == "all"
    assert [s["name"] for s in held["review.view"]["sources"]] == ["Kiểm toán review", "Thành viên"]
    assert held["dispute.raise"]["sources"][0]["name"] == "Thành viên"
    assert {s["via"] for s in preview["sets"]} == {"given"}  # docs/specs/21 §16: no "role"
    me = client.get("/api/v1/auth/me", headers=as_user(world.an)).json()["permissions"]
    assert me["review.view"] == "all"

    patched = client.patch(
        f"{BASE}/{sid}",
        json={"name": "Kiểm toán", "items": [{"permission": "review.view", "scope": "team"}]},
        headers=admin,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Kiểm toán"
    assert patched.json()["items"] == [{"permission": "review.view", "scope": "team"}]

    assert client.delete(f"{BASE}/{sid}", headers=admin).status_code == 204
    assert db_session.get(PermissionSet, sid) is None
    assert actions(db_session) == [
        "permission_set.create",
        "permission_set.assign",
        "permission_set.update",
        "permission_set.delete",
    ]
    me = client.get("/api/v1/auth/me", headers=as_user(world.an)).json()["permissions"]
    assert me["review.view"] == "own"


def test_clone_copies_the_items(client: TestClient, world: World, as_user: Any) -> None:
    admin = as_user(world.admin)
    lead = by_role(sets(client, admin), "lead")
    clone = client.post(
        BASE, json={"name": "Lead mở rộng", "from_set_id": lead["id"]}, headers=admin
    )
    # The lead set holds sensitive permissions, but a copy grants nobody anything new.
    assert clone.status_code == 201, clone.text
    assert clone.json()["items"] == lead["items"]
    assert clone.json()["auto_role"] is None and clone.json()["builtin"] is False
    assert clone.json()["description"] == lead["description"]
    again = client.post(BASE, json={"name": "lead mở rộng"}, headers=admin)
    assert again.status_code == 409  # names are unique, whatever the case


def test_items_are_validated(client: TestClient, world: World, as_user: Any) -> None:
    admin = as_user(world.admin)
    for items in (
        [{"permission": "no.such", "scope": "all"}],
        [{"permission": "overview.view", "scope": "all"}],  # a flag
        [{"permission": "review.request", "scope": "team"}],  # not one of its scopes
        [
            {"permission": "review.view", "scope": "own"},
            {"permission": "review.view", "scope": "all"},
        ],
    ):
        response = client.post(BASE, json={"name": "x", "items": items}, headers=admin)
        assert response.status_code == 422, items


def test_sensitive_permissions_need_confirmation(
    client: TestClient, world: World, as_user: Any
) -> None:
    admin = as_user(world.admin)
    body = {"name": "Đánh giá", "items": [{"permission": "evaluation.view", "scope": "all"}]}
    refused = client.post(BASE, json=body, headers=admin)
    assert refused.status_code == 422
    assert refused.json()["detail"]["sensitive"] == ["evaluation.view"]
    created = client.post(BASE, json={**body, "confirm_sensitive": True}, headers=admin)
    assert created.status_code == 201
    sid = created.json()["id"]
    # Giving it to someone grants it too.
    users = {"user_ids": [world.an.id]}
    assert client.put(f"{BASE}/{sid}/users", json=users, headers=admin).status_code == 422
    ok = client.put(f"{BASE}/{sid}/users", json={**users, "confirm_sensitive": True}, headers=admin)
    assert ok.status_code == 200
    # Narrowing or keeping it does not ask again; widening an existing one in a built-in does.
    lead = by_role(sets(client, admin), "lead")
    wider = [
        {**i, "scope": "all"} if i["permission"] == "evidence.view" else i for i in lead["items"]
    ]
    assert (
        client.patch(f"{BASE}/{lead['id']}", json={"items": wider}, headers=admin).status_code
        == 422
    )
    same = client.patch(f"{BASE}/{lead['id']}", json={"items": lead["items"]}, headers=admin)
    assert same.status_code == 200


def test_builtin_sets_keep_their_name_and_are_given_like_any_set(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    admin = as_user(world.admin)
    lead = by_role(sets(client, admin), "lead")
    url = f"{BASE}/{lead['id']}"
    assert client.delete(url, headers=admin).status_code == 409
    # §16: given by hand like any set (here: an instead of the lead).
    given = client.put(
        f"{url}/users", json={"user_ids": [world.an.id], "confirm_sensitive": True}, headers=admin
    )
    assert given.status_code == 200, given.text
    assert client.patch(url, json={"name": "Trưởng nhóm"}, headers=admin).status_code == 409
    assert client.patch(url, json={"auto_role": "member"}, headers=admin).status_code == 422
    items = [*lead["items"], {"permission": "knowledge.edit", "scope": "all"}]
    edited = client.patch(url, json={"items": items, "description": "Mới"}, headers=admin)
    assert edited.status_code == 200, edited.text
    assert edited.json()["description"] == "Mới" and edited.json()["auto_role"] == "lead"
    me = client.get("/api/v1/auth/me", headers=as_user(world.an)).json()["permissions"]
    assert me["knowledge.edit"] == "all"


def test_nothing_makes_an_admin(client: TestClient, world: World, as_user: Any) -> None:
    admin = as_user(world.admin)
    for extra in ({"auto_role": "member"}, {"builtin": True}, {"is_admin": True}):
        response = client.post(BASE, json={"name": "Siêu", **extra}, headers=admin)
        assert response.status_code == 422, extra


def test_a_non_admin_permission_manager_cannot_raise_themselves(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world, world.lead, {"admin.permissions": "flag"})
    lead = as_user(world.lead)
    rows = sets(client, lead)  # holds admin.permissions now
    member_set = by_role(rows, "member")
    # A set they hold (member) cannot gain anything.
    items = [*member_set["items"], {"permission": "insights.view", "scope": "flag"}]
    assert (
        client.patch(f"{BASE}/{member_set['id']}", json={"items": items}, headers=lead).status_code
        == 403
    )
    # Nothing they do not hold, nor the right to hand out rights.
    beyond = {"name": "Rộng", "items": [{"permission": "review.view", "scope": "all"}]}
    assert client.post(BASE, json=beyond, headers=lead).status_code == 403
    meta = {"name": "Meta", "items": [{"permission": "admin.permissions", "scope": "flag"}]}
    assert client.post(BASE, json=meta, headers=lead).status_code == 403
    # Within what they hold: allowed, for others, never for themselves.
    fine = client.post(
        BASE,
        json={
            "name": "Team",
            "items": [{"permission": "review.view", "scope": "team"}],
            "confirm_sensitive": True,
        },
        headers=lead,
    )
    assert fine.status_code == 201, fine.text
    sid = fine.json()["id"]
    assert (
        client.put(
            f"{BASE}/{sid}/users", json={"user_ids": [world.lead.id]}, headers=lead
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"{BASE}/{sid}/users",
            json={"user_ids": [world.an.id], "confirm_sensitive": True},
            headers=lead,
        ).status_code
        == 200
    )


def test_preview_of_an_admin_and_unknown_user(
    client: TestClient, world: World, as_user: Any
) -> None:
    admin = as_user(world.admin)
    body = client.get(f"/api/v1/admin/users/{world.admin.id}/permissions", headers=admin).json()
    assert body["is_admin"] is True and {p["key"] for p in body["permissions"]} == set(BY_KEY)
    assert client.get("/api/v1/admin/users/999999/permissions", headers=admin).status_code == 404
    assert client.get(f"{BASE}/999999", headers=admin).status_code in (404, 405)
    assert client.delete(f"{BASE}/999999", headers=admin).status_code == 404
