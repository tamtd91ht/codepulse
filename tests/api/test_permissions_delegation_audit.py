"""2026-12-18 permission audit: the keys that replaced admin-by-role (admin.access,
admin.system, usage.view, admin.commands in /auth/me) and the §8.8 guards a delegated admin.*
right must not get around (docs/specs/21 §3, §8.8, §11)."""

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import (
    PermissionSet,
    PermissionSetItem,
    TeamMember,
    TeamPermissionSet,
    UserPermissionSet,
)
from app.models import User as UserModel
from tests.api.conftest import World

pytestmark = pytest.mark.integration

API = "/api/v1"
SETS = f"{API}/admin/permission-sets"


def give(session: Session, user: UserModel, items: dict[str, str]) -> PermissionSet:
    """A custom set holding `items`, given to `user` by hand."""
    custom = PermissionSet(name=f"Bộ {sorted(items)} {user.id}", builtin=False)
    session.add(custom)
    session.flush()
    session.add_all(
        [PermissionSetItem(set_id=custom.id, permission=k, scope=v) for k, v in items.items()]
        + [UserPermissionSet(user_id=user.id, set_id=custom.id)]
    )
    session.flush()
    return custom


def custom_set(session: Session, name: str, items: dict[str, str]) -> PermissionSet:
    row = PermissionSet(name=name, builtin=False)
    session.add(row)
    session.flush()
    session.add_all(
        PermissionSetItem(set_id=row.id, permission=k, scope=v) for k, v in items.items()
    )
    session.flush()
    return row


def privileged(session: Session, user: UserModel) -> None:
    """Make `user` a Quản lý tổng: someone a delegated admin right must leave alone."""
    user.manage_all = True
    session.flush()


def items_of(row: dict[str, str]) -> list[dict[str, str]]:
    return [{"permission": k, "scope": v} for k, v in row.items()]


# -- Admin > Phân quyền: holders of the set (§8.8) -------------------------------------------------


def test_editing_a_set_takes_away_only_what_one_holds(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world.binh, {"admin.permissions": "flag", "insights.view": "flag"})
    target = custom_set(db_session, "Hai quyền", {"insights.view": "flag", "dpi.admin": "flag"})
    db_session.add(UserPermissionSet(user_id=world.an.id, set_id=target.id))
    db_session.flush()
    binh = as_user(world.binh)
    url = f"{SETS}/{target.id}"
    # Removing dpi.admin, which binh does not hold, is handing it out the other way: refused.
    res = client.patch(url, json={"items": items_of({"insights.view": "flag"})}, headers=binh)
    assert res.status_code == 403, res.text
    # Removing what binh holds (insights.view), dpi.admin left as it was, is fine.
    res = client.patch(url, json={"items": items_of({"dpi.admin": "flag"})}, headers=binh)
    assert res.status_code == 200, res.text
    # Emptying it would take dpi.admin away: refused, until an admin does it.
    assert client.patch(url, json={"items": []}, headers=binh).status_code == 403
    assert client.patch(url, json={"items": []}, headers=as_user(world.admin)).status_code == 200


def test_a_set_held_by_someone_with_power_is_the_admins(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world.binh, {"admin.permissions": "flag", "insights.view": "flag"})
    given = custom_set(db_session, "Cho người mạnh", {"insights.view": "flag"})
    by_team = custom_set(db_session, "Cho team Mobile", {"insights.view": "flag"})
    db_session.add_all(
        [
            UserPermissionSet(user_id=world.outsider.id, set_id=given.id),
            TeamPermissionSet(team_id=world.mobile.id, set_id=by_team.id),
        ]
    )
    privileged(db_session, world.outsider)  # outsider is in Mobile
    binh = as_user(world.binh)
    for row in (given, by_team):
        res = client.patch(f"{SETS}/{row.id}", json={"items": []}, headers=binh)
        assert res.status_code == 403, row.name
        assert client.delete(f"{SETS}/{row.id}", headers=binh).status_code == 403
    # Renaming changes nobody's rights.
    res = client.patch(f"{SETS}/{given.id}", json={"name": "Đổi tên"}, headers=binh)
    assert res.status_code == 200
    admin = as_user(world.admin)
    assert client.patch(f"{SETS}/{given.id}", json={"items": []}, headers=admin).status_code == 200
    assert client.delete(f"{SETS}/{by_team.id}", headers=admin).status_code == 204


def test_deleting_a_set_of_plain_people_within_own_rights(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world.binh, {"admin.permissions": "flag", "insights.view": "flag"})
    plain = custom_set(db_session, "Thường", {"insights.view": "flag"})
    db_session.add(UserPermissionSet(user_id=world.an.id, set_id=plain.id))
    db_session.flush()
    assert client.delete(f"{SETS}/{plain.id}", headers=as_user(world.binh)).status_code == 204


def test_a_set_reaches_no_team_with_someone_holding_power(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world.binh, {"admin.permissions": "flag", "insights.view": "flag"})
    row = custom_set(db_session, "Xem luồng", {"insights.view": "flag"})
    privileged(db_session, world.outsider)  # in Mobile
    binh = as_user(world.binh)
    url = f"{SETS}/{row.id}/teams"
    assert client.put(url, json={"team_ids": [world.mobile.id]}, headers=binh).status_code == 403
    # Engineering (the manager): nobody there holds power.
    res = client.put(url, json={"team_ids": [world.engineering.id]}, headers=binh)
    assert res.status_code == 200, res.text
    # Taken away from Mobile is refused as well, once an admin gave it.
    admin = as_user(world.admin)
    assert client.put(url, json={"team_ids": [world.mobile.id]}, headers=admin).status_code == 200
    assert client.put(url, json={"team_ids": []}, headers=binh).status_code == 403


def test_own_permissions_of_someone_with_power_are_the_admins(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world.binh, {"admin.permissions": "flag", "insights.view": "flag"})
    privileged(db_session, world.outsider)
    binh = as_user(world.binh)
    body = {"items": {"insights.view": "flag"}}
    theirs = f"{API}/admin/users/{world.outsider.id}/own-permissions"
    assert client.put(theirs, json=body, headers=binh).status_code == 403
    plain = f"{API}/admin/users/{world.an.id}/own-permissions"
    assert client.put(plain, json=body, headers=binh).status_code == 200
    assert client.put(theirs, json=body, headers=as_user(world.admin)).status_code == 200


# -- Admin > Người: teams carrying sets (§11), removing a person -----------------------------------


def test_joining_a_team_never_hands_out_its_sets_beyond_ones_rights(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world.binh, {"admin.people": "flag", "insights.view": "flag"})
    strong = custom_set(db_session, "Xoá dữ liệu", {"admin.purge": "flag"})
    db_session.add(TeamPermissionSet(team_id=world.mobile.id, set_id=strong.id))
    db_session.flush()
    binh = as_user(world.binh)
    body = {"user_id": world.an.id, "role": "member", "joined_at": "2025-02-01"}
    url = f"{API}/teams/{world.mobile.id}/members"
    assert client.put(url, json=body, headers=binh).status_code == 403
    # Nor take them away from someone in it.
    db_session.add(
        TeamMember(team_id=world.mobile.id, user_id=world.an.id, joined_at=date(2025, 3, 1))
    )
    db_session.flush()
    leave = {**body, "joined_at": "2025-03-01", "left_at": "2025-04-01"}
    assert client.put(url, json=leave, headers=binh).status_code == 403
    assert client.put(url, json=body, headers=as_user(world.admin)).status_code == 204


def test_a_team_whose_sets_one_holds_is_changed_freely(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world.binh, {"admin.people": "flag", "insights.view": "flag"})
    soft = custom_set(db_session, "Xem luồng team", {"insights.view": "flag"})
    db_session.add(TeamPermissionSet(team_id=world.engineering.id, set_id=soft.id))
    db_session.flush()
    body = {"user_id": world.an.id, "role": "member", "joined_at": "2025-02-01"}
    res = client.put(
        f"{API}/teams/{world.engineering.id}/members", json=body, headers=as_user(world.binh)
    )
    assert res.status_code == 204, res.text


def test_a_delegated_people_admin_removes_no_one_holding_power(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world.binh, {"admin.people": "flag"})
    privileged(db_session, world.outsider)
    res = client.delete(f"{API}/users/{world.outsider.id}", headers=as_user(world.binh))
    assert res.status_code == 403
    give(db_session, world.an, {"admin.purge": "flag"})  # an admin.* holder
    res = client.delete(f"{API}/users/{world.an.id}", headers=as_user(world.binh))
    assert res.status_code == 403


def test_a_delegated_people_admin_keeps_off_the_avatar_of_someone_with_power(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world.binh, {"admin.people": "flag"})
    binh = as_user(world.binh)
    privileged(db_session, world.outsider)
    assert client.delete(f"{API}/users/{world.outsider.id}/avatar", headers=binh).status_code == 403
    # A plain person's avatar, and one's own, stay theirs to change.
    assert client.delete(f"{API}/users/{world.lead.id}/avatar", headers=binh).status_code == 200
    assert client.delete(f"{API}/users/{world.binh.id}/avatar", headers=binh).status_code == 200


def test_only_an_admin_links_a_telegram_account(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """The bot knows its sender by the Telegram account: linking one to someone else would let
    its owner act as them (docs/specs/21 §17)."""
    from app.models import Account

    give(db_session, world.binh, {"admin.people": "flag"})
    tg = Account(kind="telegram", external_key="424242", user_id=None)
    db_session.add(tg)
    db_session.flush()
    url = f"{API}/accounts/{tg.id}/user"
    binh = as_user(world.binh)
    assert client.put(url, json={"user_id": world.lead.id}, headers=binh).status_code == 403
    res = client.put(url, json={"user_id": world.lead.id}, headers=as_user(world.admin))
    assert res.status_code == 200, res.text
    # Unlinking stays open to the delegate.
    assert client.put(url, json={"user_id": None}, headers=binh).status_code == 200


# -- the keys that replaced admin-by-role ----------------------------------------------------------


def test_admin_system_opens_the_db_watch(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    for path in ("/admin/db/transactions", "/admin/db/slow"):
        assert client.get(f"{API}{path}", headers=as_user(world.an)).status_code == 403
    give(db_session, world.an, {"admin.system": "flag"})
    for path in ("/admin/db/transactions", "/admin/db/slow"):
        assert client.get(f"{API}{path}", headers=as_user(world.an)).status_code == 200, path


def test_usage_view_opens_the_usage_summary(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    assert client.get(f"{API}/usage/summary", headers=as_user(world.an)).status_code == 403
    give(db_session, world.an, {"usage.view": "flag"})
    assert client.get(f"{API}/usage/summary", headers=as_user(world.an)).status_code == 200


def test_llm_health_is_read_with_either_llm_right(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    url = f"{API}/admin/llm-health"
    assert client.get(url, headers=as_user(world.an)).status_code == 403
    give(db_session, world.an, {"admin.llm": "flag"})
    assert client.get(url, headers=as_user(world.an)).status_code == 200
    give(db_session, world.binh, {"admin.review_settings": "flag"})
    assert client.get(url, headers=as_user(world.binh)).status_code == 200


def test_command_runs_on_auth_me_follows_admin_commands(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    me = f"{API}/auth/me"
    assert client.get(me, headers=as_user(world.an)).json()["command_runs"] is False
    give(db_session, world.an, {"admin.commands": "flag"})
    assert client.get(me, headers=as_user(world.an)).json()["command_runs"] is True


def test_close_quota_of_someone_with_power_is_the_admins(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    give(db_session, world.binh, {"admin.review_settings": "flag"})
    privileged(db_session, world.outsider)
    binh = as_user(world.binh)
    body = {"own": 3}
    res = client.put(f"{API}/admin/users/{world.outsider.id}/close-quota", json=body, headers=binh)
    assert res.status_code == 403
    res = client.put(f"{API}/admin/users/{world.an.id}/close-quota", json=body, headers=binh)
    assert res.status_code == 200, res.text


def test_admin_access_lists_and_revokes_tokens_of_plain_people_only(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    def make(user: UserModel) -> int:
        res = client.post(f"{API}/me/tokens", headers=as_user(user), json={"name": "laptop"})
        assert res.status_code == 201, res.text
        return int(res.json()["id"])

    an_token, outsider_token = make(world.an), make(world.outsider)
    binh = as_user(world.binh)
    assert client.get(f"{API}/admin/users/{world.an.id}/tokens", headers=binh).status_code == 403
    give(db_session, world.binh, {"admin.access": "flag"})
    assert client.get(f"{API}/admin/users/{world.an.id}/tokens", headers=binh).status_code == 200
    revoked = client.post(f"{API}/admin/tokens/{an_token}/revoke", headers=binh)
    assert revoked.status_code == 200 and revoked.json()["active"] is False
    privileged(db_session, world.outsider)
    url = f"{API}/admin/users/{world.outsider.id}/tokens"
    assert client.get(url, headers=binh).status_code == 403
    revoke = f"{API}/admin/tokens/{outsider_token}/revoke"
    assert client.post(revoke, headers=binh).status_code == 403
    assert client.post(revoke, headers=as_user(world.admin)).status_code == 200
