"""The register of accepted risks: who writes it, and what a confirmed acceptance adds."""

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AcceptedRisk
from app.review.risk_register import in_force
from tests.api.conftest import World

pytestmark = pytest.mark.integration

ENTRY = {
    "paths": ["deploy/kafka/*"],
    "category": "security",
    "reason": "Kafka chỉ chạy trong mạng nội bộ, đã ghi ở ADR-12.",
    "exit_condition": "Khi mở Kafka ra ngoài cluster.",
}


def test_an_admin_adds_extends_and_revokes_and_others_cannot(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp_id = world.project.business_project_id
    url = f"/api/v1/business-projects/{bp_id}/accepted-risks"
    assert client.post(url, json=ENTRY, headers=as_user(world.an)).status_code in (403, 404)
    everything = client.post(url, json={**ENTRY, "paths": ["*"]}, headers=as_user(world.admin))
    assert everything.status_code == 422  # never the whole dự án
    made = client.post(url, json=ENTRY, headers=as_user(world.admin))
    assert made.status_code == 201, made.text
    body = made.json()
    assert body["in_force"] is True and body["paths"] == ["deploy/kafka/*"]
    today = datetime.now(UTC).date()
    assert [r.id for r in in_force(db_session, world.project, today)] == [body["id"]]

    listed = client.get(url, headers=as_user(world.admin)).json()
    assert [r["id"] for r in listed] == [body["id"]]
    longer = client.post(
        f"/api/v1/accepted-risks/{body['id']}/extend",
        json={"review_in_days": 180},
        headers=as_user(world.admin),
    )
    assert longer.status_code == 200 and longer.json()["review_at"] > body["review_at"]
    gone = client.post(f"/api/v1/accepted-risks/{body['id']}/revoke", headers=as_user(world.admin))
    assert gone.status_code == 200 and gone.json()["in_force"] is False
    db_session.expire_all()
    assert in_force(db_session, world.project, today) == []
    assert db_session.scalars(select(AcceptedRisk)).one().revoked_at is not None  # kept, revoked
