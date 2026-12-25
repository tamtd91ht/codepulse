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


def test_an_entry_for_the_whole_du_an_needs_its_category_keyword_and_reference(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """docs/specs/37 §4: a platform gap has no path; then nothing but the finding's words and
    the decision behind the entry tell it apart."""
    url = f"/api/v1/business-projects/{world.project.business_project_id}/accepted-risks"
    wide = {
        "paths": [],
        "category": "security",
        "keyword": "requireNotRevoked",
        "reference": "ADR-0049",
        "reason": "Kiểm tra thu hồi token là lỗ hổng chung của nền tảng, xử lý ở gateway.",
    }
    for missing in ("category", "keyword", "reference"):
        refused = client.post(
            url, json={k: v for k, v in wide.items() if k != missing}, headers=as_user(world.admin)
        )
        assert refused.status_code == 422, missing
    short = client.post(url, json={**wide, "keyword": "jwt"}, headers=as_user(world.admin))
    assert short.status_code == 422
    made = client.post(url, json=wide, headers=as_user(world.admin))
    assert made.status_code == 201, made.text
    assert made.json()["paths"] == [] and made.json()["reference"] == "ADR-0049"
    # An entry with a place may name its decision too, and need not.
    placed = client.post(url, json={**ENTRY, "reference": "OPS-12"}, headers=as_user(world.admin))
    assert placed.status_code == 201 and placed.json()["reference"] == "OPS-12"
