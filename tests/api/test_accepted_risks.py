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
        "max_severity": "high",
        "reason": "Kiểm tra thu hồi token là lỗ hổng chung của nền tảng, xử lý ở gateway.",
    }
    for missing in ("category", "keyword", "reference", "max_severity"):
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


def test_a_du_an_names_its_documents_repo_and_declares_its_facts(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """docs/specs/37 §5, §6: the ADR repo is one of the dự án's own repos and is then opened
    beside any finding's repo; the facts are what its analyses are told."""
    from app.models import BusinessProject, Project
    from app.review.open_source import siblings
    from app.review.project_context import for_analysis

    bp_id = world.project.business_project_id
    docs = Project(
        connection_id=world.project.connection_id,
        external_id=2002,
        path_with_namespace="demo/platform-docs",
        business_project_id=bp_id,
        tracked=True,
        deep_review=False,
    )
    stranger = Project(
        connection_id=world.project.connection_id,
        external_id=2003,
        path_with_namespace="other/docs",
        tracked=True,
    )
    db_session.add_all([docs, stranger])
    db_session.commit()
    admin = as_user(world.admin)
    url = f"/api/v1/business-projects/{bp_id}"
    name = db_session.get(BusinessProject, bp_id).name  # type: ignore[union-attr]
    outside = client.patch(url, headers=admin, json={"name": name, "docs_project_id": stranger.id})
    assert outside.status_code == 422
    facts = [{"key": "Access token TTL (tenant)", "value": "3600 giây", "source": "ADR-0012"}]
    set_ = client.patch(
        url, headers=admin, json={"name": name, "docs_project_id": docs.id, "review_facts": facts}
    )
    assert set_.status_code == 200, set_.text
    assert set_.json()["docs_project_id"] == docs.id and set_.json()["review_facts"] == facts
    db_session.expire_all()
    # Opened whatever the argument names, and though its own deep review is off.
    found = siblings(db_session, world.project, "không nhắc repo nào")
    assert [(s.path, s.docs) for s in found] == [("demo/platform-docs", True)]
    assert siblings(db_session, docs, "") == []  # the finding's own repo is not beside itself
    told = for_analysis(db_session, world.project, datetime.now(UTC).date())
    assert told is not None and "Access token TTL (tenant) = 3600 giây (nguồn: ADR-0012)" in told
    # Omitted keeps both; null clears.
    kept = client.patch(url, headers=admin, json={"name": name})
    assert kept.json()["docs_project_id"] == docs.id and kept.json()["review_facts"] == facts
    cleared = client.patch(
        url, headers=admin, json={"name": name, "docs_project_id": None, "review_facts": []}
    )
    assert cleared.json()["docs_project_id"] is None and cleared.json()["review_facts"] is None
