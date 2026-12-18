"""docs/specs/21 §17: the shared checks read the permission sets, never the roles. A role whose
set was taken away gives nothing; a custom or a dự án's own set gives its rights without the
role. Covers the helpers rebuilt in the 2026-12-18 audit (`review_scope`, `sees_team`, GET
/people, close-decided, the closings list, peer feedback, the review author form)."""

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    PermissionSet,
    PermissionSetItem,
    User,
    UserPermissionSet,
)
from tests.api.conftest import World

pytestmark = pytest.mark.integration
ROLES_GIVE_SETS = False  # conftest: a role here gives nothing
API = "/api/v1"
WEEK = date(2026, 10, 5)


def builtin(session: Session, role: str) -> PermissionSet:
    return session.scalars(select(PermissionSet).where(PermissionSet.auto_role == role)).one()


def take_set(session: Session, user: User, role: str) -> None:
    session.execute(
        delete(UserPermissionSet).where(
            UserPermissionSet.user_id == user.id,
            UserPermissionSet.set_id == builtin(session, role).id,
        )
    )
    session.flush()


def give_custom(
    session: Session, user: User, items: dict[str, str], bp_id: int | None = None
) -> PermissionSet:
    row = PermissionSet(name=f"Riêng {user.id}-{len(items)}-{bp_id}", business_project_id=bp_id)
    session.add(row)
    session.flush()
    session.add_all(
        [PermissionSetItem(set_id=row.id, permission=k, scope=s) for k, s in items.items()]
    )
    session.add(UserPermissionSet(user_id=user.id, set_id=row.id))
    session.flush()
    return row


def people(client: TestClient, headers: dict[str, str]) -> set[int]:
    res = client.get(f"{API}/people", headers=headers)
    assert res.status_code == 200, res.text
    return {p["id"] for p in res.json()}


def test_a_lead_without_the_lead_set_no_longer_sees_their_members(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    lead = as_user(world.lead)
    assert world.an.id in people(client, lead)
    assert client.get(f"{API}/reviews/{world.an_review.id}", headers=lead).status_code == 200
    take_set(db_session, world.lead, "lead")
    # Still the lead of Backend: the role alone opens nothing of An's.
    assert people(client, lead) == {world.lead.id}
    assert client.get(f"{API}/reviews/{world.an_review.id}", headers=lead).status_code == 403
    evaluation = client.get(f"{API}/members/{world.an.id}/evaluation", headers=lead)
    assert evaluation.status_code == 403


def test_a_custom_set_opens_what_the_role_never_gave(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    binh = as_user(world.binh)  # a plain member, no role
    assert world.an.id not in people(client, binh)
    give_custom(db_session, world.binh, {"review.view": "all"})
    assert world.an.id in people(client, binh)
    assert client.get(f"{API}/reviews/{world.an_review.id}", headers=binh).status_code == 200


def test_team_numbers_follow_metrics_team_not_membership(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    manager = as_user(world.manager)
    url = f"{API}/metrics/teams/{world.backend.id}?period=week&from={WEEK}&to={WEEK}"
    assert client.get(url, headers=manager).status_code == 200
    take_set(db_session, world.manager, "manager")
    # Still the manager of Engineering (and Backend under it): Thành viên's "own" only.
    assert client.get(url, headers=manager).status_code == 403
    visible = client.get(f"{API}/teams/visible", headers=manager).json()
    assert world.backend.id not in {t["id"] for t in visible}
    # Without even Thành viên: no team at all, not even one's own.
    an = as_user(world.an)
    assert client.get(url, headers=an).status_code == 200  # their own team
    take_set(db_session, world.an, "member")
    assert client.get(url, headers=an).status_code == 403
    # The team picker list is empty rather than a 403: seven screens use it as a picker.
    res = client.get(f"{API}/teams/visible", headers=an)
    assert res.status_code == 200 and res.json() == []


def test_a_decider_without_review_view_reaches_close_decided(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """The built-in Manager set decides close requests (finding.close_decide "team") without
    review.view: it must not stop at the review's 403."""
    world.an_finding.status = "false_positive"
    db_session.flush()
    manager = as_user(world.manager)
    res = client.post(
        f"{API}/findings/{world.an_finding.id}/close-decided", json={"note": ""}, headers=manager
    )
    assert res.status_code in (200, 201), res.text
    # Its closings list shows the closing it just made.
    listed = client.get(f"{API}/close-requests", headers=manager)
    assert listed.status_code == 200, listed.text
    assert res.json()["id"] in {row["id"] for row in listed.json()["items"]}


def test_close_decided_stays_not_found_outside_the_dự_án(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    world.an_finding.status = "false_positive"
    db_session.flush()
    from app.models import ProjectGrant

    db_session.execute(
        delete(ProjectGrant).where(
            ProjectGrant.user_id == world.manager.id,
            ProjectGrant.business_project_id == world.project.business_project_id,
        )
    )
    db_session.flush()
    res = client.post(
        f"{API}/findings/{world.an_finding.id}/close-decided",
        json={"note": ""},
        headers=as_user(world.manager),
    )
    assert res.status_code == 404


def test_peer_feedback_is_a_right_of_its_own(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    an = as_user(world.an)
    assert client.get(f"{API}/dpi/peer-feedback", headers=an).status_code == 200
    take_set(db_session, world.an, "member")
    assert client.get(f"{API}/dpi/peer-feedback", headers=an).status_code == 403


def test_review_detail_names_its_dự_án(client: TestClient, world: World, as_user: Any) -> None:
    body = client.get(f"{API}/reviews/{world.an_review.id}", headers=as_user(world.an)).json()
    assert body["business_project_id"] == world.project.business_project_id
