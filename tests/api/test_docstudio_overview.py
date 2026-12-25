"""What waits for whom, the overview and the matrix (docs/specs/38 §7)."""

from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import BizDoc, BizQuestion
from tests.api.conftest import World
from tests.api.test_docstudio_review import API, OTHER, RULE, made, pytestmark

__all__ = ["made", "pytestmark"]


def test_what_waits_for_whom(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an, binh = as_user(world.an), as_user(world.binh)
    at = f"{API}/docs/{made.id}"

    def work(who: dict[str, str]) -> list[tuple[str, int]]:
        found = client.get(f"{API}/my-work", headers=who).json()
        return [(w["kind"], w["id"]) for w in found]

    assert work(an) == work(binh) == []
    assert client.post(f"{at}/submit", json={}, headers=an).status_code == 200
    assert work(binh) == [("doc", made.id)] and work(an) == []  # never one's own
    sent = client.post(f"{at}/return", json={"note": "Thiếu ca"}, headers=binh)
    assert sent.status_code == 200, sent.text
    assert work(an) == [("returned", made.id)] and work(binh) == []

    result = dict(made.result or {})
    result["cases"] = [{**result["cases"][0], "test_data": "<cần bổ sung: mấy lần?>"}]
    db_session.refresh(made)
    made.result = result
    asked = {"doc_id": made.id, "case_id": 1, "assignee_id": world.binh.id}
    now = datetime.now(UTC)
    db_session.add(BizQuestion(**asked, text="mấy lần?", asked_by=world.an.id, asked_at=now))
    db_session.add(BizQuestion(**asked, text="đã bỏ", asked_by=world.an.id, asked_at=now))
    db_session.commit()
    assert work(binh) == [("question", made.id)]


def test_the_overview_counts_what_the_lists_show(
    client: TestClient, world: World, as_user: Any, db_session: Session, made: BizDoc
) -> None:
    an, bp = as_user(world.an), made.business_project_id
    said = client.get(f"{API}/{bp}/overview", headers=an)
    assert said.status_code == 200, said.text
    seen = said.json()
    matrix = client.get(f"{API}/{bp}/trace", headers=an).json()
    assert (seen["totals"]["covered"], seen["totals"]["rules"]) == (1, 2)
    assert (matrix["covered"], matrix["rules"]) == (1, 2)
    assert [r["cases"] for r in matrix["rows"]] == [1, 1, 1, 0]
    assert seen["stale"] == [] and seen["incomplete"] == 0

    made.refs = {RULE: "cu"}
    made.result = {"cases": [{"id": 1, "title": "Khoá", "steps": [], "refs": [RULE]}]}
    db_session.commit()
    seen = client.get(f"{API}/{bp}/overview?module=tai-khoan", headers=an).json()
    assert seen["stale"] == seen["incomplete_docs"] == [made.id]
    ids = ",".join(str(i) for i in seen["stale"])
    listed = client.get(f"{API}/{bp}/docs?ids={ids}", headers=an).json()
    assert [d["id"] for d in listed] == [made.id] and listed[0]["stale"]
    other = client.get(f"{API}/{bp}/overview?person={world.binh.id}", headers=an).json()
    assert other["stale"] == [] and other["totals"]["rules"] == 2
    assert client.get(f"{API}/{bp}/docs?ids=1;2", headers=an).status_code == 422


def test_the_cases_of_a_row_and_the_file(
    client: TestClient, world: World, as_user: Any, made: BizDoc
) -> None:
    an, bp = as_user(world.an), made.business_project_id
    row = client.get(f"{API}/{bp}/trace/item", params={"key": "tai-khoan"}, headers=an).json()
    assert [(c["doc_id"], c["id"]) for c in row["cases"]] == [(made.id, 1)]
    none = client.get(f"{API}/{bp}/trace/item", params={"key": OTHER}, headers=an).json()
    assert none["cases"] == []
    gone = client.get(f"{API}/{bp}/trace/item", params={"key": "khac"}, headers=an)
    assert gone.status_code == 404
    file = client.get(f"{API}/{bp}/trace/export?format=csv&show=gaps", headers=an)
    lines = file.content.decode("utf-8-sig").strip().splitlines()
    assert file.status_code == 200 and len(lines) == 2 and "R2" in lines[1]
    assert client.get(f"{API}/{bp}/trace/export", headers=an).content.startswith(b"PK")
    out = as_user(world.outsider)
    for path in ("overview", "trace", "trace/export"):
        assert client.get(f"{API}/{bp}/{path}", headers=out).status_code == 404
    assert client.get(f"{API}/my-work", headers=out).json() == []
