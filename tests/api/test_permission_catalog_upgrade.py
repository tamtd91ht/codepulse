"""docs/specs/21 §14: the catalog upgrade. The "project" scope where it was missing, the rights
that had no key of their own, sensitive-from-a-scope, archived sets and the audit log screen."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.audit import audit
from app.api.security import load_principal
from app.config import Settings
from app.docs import service as docs
from app.jira import tasks as jira_tasks
from app.models import (
    BusinessProject,
    PermissionSet,
    PermissionSetItem,
    ProjectGrant,
    User,
    UserPermissionSet,
)
from app.permissions.catalog import BY_KEY, PROJECT_ASSIGNABLE
from tests.api.conftest import World, grant

pytestmark = pytest.mark.integration

API = "/api/v1"
SETS = f"{API}/admin/permission-sets"


def demo(world: World) -> int:
    bp = world.project.business_project_id
    assert bp is not None
    return bp


def give(db: Session, user: User, items: dict[str, str]) -> PermissionSet:
    row = PermissionSet(name=f"Bộ riêng {user.full_name} {len(items)}", builtin=False)
    db.add(row)
    db.flush()
    db.add_all(PermissionSetItem(set_id=row.id, permission=k, scope=v) for k, v in items.items())
    db.add(UserPermissionSet(user_id=user.id, set_id=row.id))
    db.flush()
    return row


def drop(db: Session, role: str, key: str) -> None:
    """Take `key` out of a built-in set, as an admin would."""
    set_id = db.scalars(select(PermissionSet.id).where(PermissionSet.auto_role == role)).one()
    db.execute(
        delete(PermissionSetItem).where(
            PermissionSetItem.set_id == set_id, PermissionSetItem.permission == key
        )
    )
    db.flush()


def stranger(db: Session) -> User:
    """Someone who is in no dự án and no team of the world."""
    user = User(full_name="Xa", primary_email="xa@x.vn")
    db.add(user)
    db.flush()
    return user


# -- the catalog -------------------------------------------------------------------------------


def test_sensitive_from_a_scope() -> None:
    review, hours = BY_KEY["review.view"], BY_KEY["tasks.worklog"]
    assert not review.sensitive_at("own") and review.sensitive_at("team")
    assert review.sensitive_at("project") and review.sensitive_at("all")
    assert not hours.sensitive_at("own") and hours.sensitive_at("team")
    assert BY_KEY["report.export"].sensitive_at("flag")
    assert BY_KEY["audit.view"].sensitive_at("project")
    assert not BY_KEY["tasks.export"].sensitive_at("all")
    for key in ("metrics.person", "evidence.view", "evidence.lead", "presence.view"):
        assert "project" in BY_KEY[key].scopes, key
    assert BY_KEY["finding.close_manual"].scopes == ("project", "all")
    assert {"docs.archive", "jira.sync", "tests.export", "tasks.export"} <= PROJECT_ASSIGNABLE
    assert not {"audit.view", "project.members", "mcp.self", "jira.view"} & PROJECT_ASSIGNABLE


def test_ones_own_reviews_need_no_confirmation_a_teams_do(
    client: TestClient, world: World, as_user: Any
) -> None:
    admin = as_user(world.admin)
    own = {"name": "Của mình", "items": [{"permission": "review.view", "scope": "own"}]}
    assert client.post(SETS, json=own, headers=admin).status_code == 201
    team = {"name": "Của team", "items": [{"permission": "review.view", "scope": "team"}]}
    refused = client.post(SETS, json=team, headers=admin)
    assert refused.status_code == 422 and refused.json()["detail"]["sensitive"] == ["review.view"]
    assert (
        client.post(SETS, json={**team, "confirm_sensitive": True}, headers=admin).status_code
        == 201
    )
    catalog = client.get(f"{API}/admin/permissions/catalog", headers=admin).json()
    flat = {p["key"]: p for g in catalog["groups"] for p in g["permissions"]}
    assert flat["review.view"]["sensitive_from"] == "team"
    assert flat["evaluation.view"]["sensitive_from"] is None


# -- "project" where it was missing ------------------------------------------------------------


def test_a_project_manager_given_the_project_scope_sees_only_their_people(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """Bình manages Demo and leads nobody: `evidence.view` / `presence.view` at "project" open
    the people of Demo, and nobody else."""
    grant(db_session, world.binh, demo(world), "manage")
    far = stranger(db_session)
    binh = as_user(world.binh)
    # The built-in Quản lý dự án set does not hold them: the old defaults stand.
    assert client.get(f"{API}/evidence/{world.an.id}/2026-10", headers=binh).status_code == 403
    give(db_session, world.binh, {"evidence.view": "project", "presence.view": "project"})
    assert client.get(f"{API}/evidence/{world.an.id}/2026-10", headers=binh).status_code == 200
    assert client.get(f"{API}/evidence/{far.id}/2026-10", headers=binh).status_code == 403
    seen = client.get(f"{API}/presence/users/{world.an.id}", headers=binh)
    assert seen.status_code == 200, seen.text
    assert client.get(f"{API}/presence/users/{far.id}", headers=binh).status_code == 404
    # A viewer of the dự án holding the same scope reaches nobody through it.
    give(db_session, world.outsider, {"presence.view": "project"})
    assert (
        client.get(
            f"{API}/presence/users/{world.an.id}", headers=as_user(world.outsider)
        ).status_code
        == 404
    )


def test_closing_by_hand_over_ones_own_du_an(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    url = f"{API}/findings/{world.an_finding.id}/reopen"
    give(db_session, world.binh, {"finding.close_manual": "project"})
    binh = as_user(world.binh)
    # Bình only views Demo: the right covers no dự án yet.
    assert client.post(url, json={"note": "mở lại"}, headers=binh).status_code == 403
    grant(db_session, world.binh, demo(world), "manage")
    # Past the permission: the finding is open, so there is nothing to reopen.
    assert client.post(url, json={"note": "mở lại"}, headers=binh).status_code == 409
    assert (
        client.post(url, json={"note": "mở lại"}, headers=as_user(world.admin)).status_code == 409
    )
    # Never one's own finding (docs/specs/21 §3 rule 1), whatever the scope.
    give(db_session, world.an, {"finding.close_manual": "all"})
    assert client.post(url, json={"note": "mở lại"}, headers=as_user(world.an)).status_code == 403


# -- rights that had no key of their own -------------------------------------------------------


def test_archiving_documents_is_apart_from_editing(
    world: World, db_session: Session, settings: Settings
) -> None:
    bp = demo(world)
    give(db_session, world.an, {"docs.archive": "all"})
    an = load_principal(db_session, world.an.id, settings)
    assert docs.may_archive(an, bp) and not docs.may_edit(an, bp)
    give(db_session, world.binh, {"docs.edit": "all"})
    binh = load_principal(db_session, world.binh.id, settings)
    assert docs.may_edit(binh, bp) and not docs.may_archive(binh, bp)
    # Whoever edited through the built-in set keeps archiving (the migration gave it).
    grant(db_session, world.lead, bp, "manage")
    lead = load_principal(db_session, world.lead.id, settings)
    assert docs.may_edit(lead, bp) and docs.may_archive(lead, bp)


def test_task_jira_needs_jira_view_and_moving_needs_jira_sync(
    client: TestClient, world: World, as_user: Any, db_session: Session, settings: Settings
) -> None:
    an = as_user(world.an)
    assert client.get(f"{API}/jira/tasks/options", headers=an).status_code == 200
    bp = demo(world)
    viewer = load_principal(db_session, world.an.id, settings)
    assert not jira_tasks.may_move(viewer, {bp})
    grant(db_session, world.binh, bp, "manage")  # the built-in Quản lý dự án set: jira.sync
    assert jira_tasks.may_move(load_principal(db_session, world.binh.id, settings), {bp})
    give(db_session, world.an, {"jira.sync": "all"})
    assert jira_tasks.may_move(load_principal(db_session, world.an.id, settings), {bp})
    drop(db_session, "member", "jira.view")
    assert client.get(f"{API}/jira/tasks/options", headers=an).status_code == 403
    assert client.get(f"{API}/jira/tasks", headers=an).status_code == 403
    assert client.get(f"{API}/auth/me", headers=an).json()["jira_tasks"] is False


def test_making_a_token_needs_mcp_self(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    an = as_user(world.an)
    body = {"name": "laptop", "scopes": ["findings:read"]}
    made = client.post(f"{API}/me/tokens", json=body, headers=an)
    assert made.status_code == 201, made.text
    drop(db_session, "member", "mcp.self")
    assert client.post(f"{API}/me/tokens", json=body, headers=an).status_code == 403
    # What one already has stays listed, and can always be revoked.
    assert len(client.get(f"{API}/me/tokens", headers=an).json()) == 1
    token_id = made.json()["id"]
    assert client.post(f"{API}/me/tokens/{token_id}/revoke", headers=an).status_code == 200


def test_exports_need_their_own_right(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = demo(world)
    an = as_user(world.an)
    tasks_csv = f"{API}/tasks/search/export.csv"
    cases = f"{API}/testcases/export"
    assert client.get(tasks_csv, headers=an).status_code == 200
    assert client.get(cases, params={"business_project_id": bp}, headers=an).status_code == 200
    drop(db_session, "member", "tasks.export")
    drop(db_session, "member", "tests.export")
    assert client.get(tasks_csv, headers=an).status_code == 403
    assert client.get(cases, params={"business_project_id": bp}, headers=an).status_code == 403
    assert (
        client.get(
            f"{API}/testcases/reports/summary/export",
            params={"business_project_id": bp},
            headers=an,
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"{API}/testcases/traceability/export", params={"business_project_id": bp}, headers=an
        ).status_code
        == 403
    )
    # "project" covers the dự án one manages only.
    give(db_session, world.an, {"tests.export": "project"})
    assert client.get(cases, params={"business_project_id": bp}, headers=an).status_code == 403
    grant(db_session, world.an, bp, "manage")
    assert client.get(cases, params={"business_project_id": bp}, headers=an).status_code == 200


def test_project_members_is_what_lets_a_manager_du_an_staff(
    world: World, db_session: Session, settings: Settings
) -> None:
    bp = demo(world)
    row = db_session.get(ProjectGrant, (bp, world.an.id))
    assert row is not None
    row.role, row.admin_role = "manage", "manager"
    lead_row = db_session.get(ProjectGrant, (bp, world.lead.id))
    assert lead_row is not None
    lead_row.role, lead_row.admin_role = "manage", "lead"
    db_session.flush()
    assert load_principal(db_session, world.an.id, settings).can_staff_project(bp)
    # A Lead dự án holds the same built-in set, but "project" reaches the Manager's dự án only.
    assert not load_principal(db_session, world.lead.id, settings).can_staff_project(bp)
    give(db_session, world.lead, {"project.members": "all"})
    assert load_principal(db_session, world.lead.id, settings).can_staff_project(bp)
    drop(db_session, "project_admin", "project.members")
    assert not load_principal(db_session, world.an.id, settings).can_staff_project(bp)


# -- archived sets -----------------------------------------------------------------------------


def test_an_archived_set_is_kept_but_given_to_nobody_new(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    admin = as_user(world.admin)
    made = client.post(
        SETS,
        json={"name": "Cũ", "items": [{"permission": "insights.view", "scope": "flag"}]},
        headers=admin,
    ).json()
    sid = made["id"]
    assert made["archived"] is False
    users = f"{SETS}/{sid}/users"
    assert client.put(users, json={"user_ids": [world.an.id]}, headers=admin).status_code == 200
    put_away = client.post(f"{SETS}/{sid}/archive", json={"archived": True}, headers=admin)
    assert put_away.status_code == 200 and put_away.json()["archived"] is True
    # Its holder keeps it; nobody new gets it, by any of the three ways.
    assert (
        client.get(f"{API}/auth/me", headers=as_user(world.an))
        .json()["permissions"]
        .get("insights.view")
        == "flag"
    )
    more = {"user_ids": [world.an.id, world.binh.id]}
    assert client.put(users, json=more, headers=admin).status_code == 409
    teams = client.put(f"{SETS}/{sid}/teams", json={"team_ids": [world.mobile.id]}, headers=admin)
    assert teams.status_code == 409
    by_person = client.put(
        f"{API}/admin/users/{world.binh.id}/permission-sets", json={"set_ids": [sid]}, headers=admin
    )
    assert by_person.status_code == 409
    assert client.put(users, json={"user_ids": []}, headers=admin).status_code == 200  # taking away
    back = client.post(f"{SETS}/{sid}/archive", json={"archived": False}, headers=admin)
    assert back.json()["archived"] is False
    assert client.put(users, json=more, headers=admin).status_code == 200
    builtin = db_session.scalars(
        select(PermissionSet.id).where(PermissionSet.auto_role == "lead")
    ).one()
    assert (
        client.post(f"{SETS}/{builtin}/archive", json={"archived": True}, headers=admin).status_code
        == 409
    )


# -- the audit log -----------------------------------------------------------------------------


def test_the_audit_log_by_scope(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = demo(world)
    other = BusinessProject(name="Khác")
    db_session.add(other)
    db_session.flush()
    audit(db_session, world.admin.id, "project.update", "project:1", business_project_id=bp)
    audit(db_session, world.admin.id, "project.update", "project:2", business_project_id=other.id)
    audit(db_session, world.admin.id, "permission_set.update", "permission_set:1", name="Lead")
    # Tied to Demo, but about who holds which rights / tokens: scope "all" only.
    audit(
        db_session,
        world.admin.id,
        "permission_set.assign",
        "permission_set:9",
        business_project_id=bp,
    )
    audit(db_session, world.an.id, "api_token.create", "api_token:3", business_project_id=bp)
    db_session.flush()
    url = f"{API}/audit-log"
    assert client.get(url, headers=as_user(world.an)).status_code == 403
    everything = client.get(url, headers=as_user(world.admin))
    assert everything.status_code == 200, everything.text
    body = everything.json()
    assert body["scope"] == "all" and body["total"] >= 3
    assert {"project:1", "project:2", "permission_set:1"} <= {r["target"] for r in body["items"]}
    by_action = client.get(url, params={"action": "permission_set"}, headers=as_user(world.admin))
    assert {r["action"] for r in by_action.json()["items"]} == {
        "permission_set.update",
        "permission_set.assign",
    }
    # Bình manages Demo: its rows only, never the system-wide ones nor another dự án's.
    grant(db_session, world.binh, bp, "manage")
    give(db_session, world.binh, {"audit.view": "project"})
    mine = client.get(url, headers=as_user(world.binh)).json()
    assert mine["scope"] == "project" and [p["id"] for p in mine["projects"]] == [bp]
    assert {r["target"] for r in mine["items"]} == {"project:1"}
    assert (
        client.get(
            url, params={"business_project_id": other.id}, headers=as_user(world.binh)
        ).status_code
        == 404
    )
    assert (
        client.get(
            url, params={"from": "2026-12-31", "to": "2026-01-01"}, headers=as_user(world.admin)
        ).status_code
        == 422
    )
