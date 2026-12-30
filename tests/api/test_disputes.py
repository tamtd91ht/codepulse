from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AuditLog,
    FindingDispute,
    FindingDisputeEvent,
    MetricsUserPeriod,
    ReviewFinding,
    UserNotification,
)
from tests.api.conftest import WEEK, World

pytestmark = pytest.mark.integration


def dispute(client: TestClient, world: World, headers: dict[str, str]) -> Any:
    return client.post(
        f"/api/v1/findings/{world.an_finding.id}/dispute",
        headers=headers,
        json={"reason": "The input is validated by the caller."},
    )


def test_accepted_dispute_clears_the_finding_and_rescores(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    raised = dispute(client, world, as_user(world.an))
    assert raised.status_code == 201
    db_session.refresh(world.an_finding)
    assert world.an_finding.status == "disputed"

    pending = client.get("/api/v1/disputes", headers=as_user(world.lead)).json()
    assert [d["id"] for d in pending] == [raised.json()["id"]]

    decided = client.post(
        f"/api/v1/disputes/{raised.json()['id']}/decide",
        headers=as_user(world.lead),
        json={"decision": "accepted"},
    )
    assert decided.status_code == 200
    db_session.refresh(world.an_finding)
    db_session.refresh(world.an_review)
    assert world.an_finding.status == "false_positive"
    assert world.an_review.score == Decimal("100.00")  # was 50 with the critical
    week = db_session.scalars(
        select(MetricsUserPeriod).filter_by(
            user_id=world.an.id, period_type="week", period_start=WEEK
        )
    ).one()
    assert (week.critical, week.avg_score) == (0, Decimal("100.00"))
    actions = set(db_session.scalars(select(AuditLog.action)))
    assert {"dispute.raise", "dispute.decide"} <= actions


def test_rejected_dispute_reopens_the_finding(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    raised = dispute(client, world, as_user(world.an)).json()
    client.post(
        f"/api/v1/disputes/{raised['id']}/decide",
        headers=as_user(world.admin),
        json={"decision": "rejected", "note": "Finding vẫn đúng: chưa kiểm tra đầu vào."},
    )
    db_session.refresh(world.an_finding)
    assert world.an_finding.status == "open"


def test_dispute_permissions(client: TestClient, world: World, as_user: Any) -> None:
    assert dispute(client, world, as_user(world.binh)).status_code == 403  # not the author
    raised = dispute(client, world, as_user(world.an)).json()
    assert dispute(client, world, as_user(world.an)).status_code == 409  # already disputed
    url = f"/api/v1/disputes/{raised['id']}/decide"
    body = {"decision": "accepted"}
    assert client.post(url, headers=as_user(world.an), json=body).status_code == 403  # own
    assert client.post(url, headers=as_user(world.binh), json=body).status_code == 403  # peer
    assert client.post(url, headers=as_user(world.manager), json=body).status_code == 403
    assert client.post(url, headers=as_user(world.lead), json=body).status_code == 200
    assert client.post(url, headers=as_user(world.lead), json=body).status_code == 409


def test_dispute_list_names_the_finding_and_person(
    client: TestClient, world: World, as_user: Any
) -> None:
    dispute(client, world, as_user(world.an))
    (item,) = client.get("/api/v1/disputes", headers=as_user(world.lead)).json()
    assert (item["finding_title"], item["finding_severity"], item["raised_by_name"]) == (
        "SQL injection",
        "critical",
        "An",
    )
    assert item["review_id"] == world.an_review.id


def test_member_dispute_log(client: TestClient, world: World, as_user: Any) -> None:
    """The member page lists every dispute a person raised, decided ones too."""
    made = dispute(client, world, as_user(world.an)).json()
    res = client.post(
        f"/api/v1/disputes/{made['id']}/decide",
        headers=as_user(world.lead),
        json={"decision": "rejected", "note": "Finding vẫn đúng: chưa kiểm tra đầu vào."},
    )
    assert res.status_code == 200, res.text
    path = f"/api/v1/disputes?pending=false&user_id={world.an.id}"
    (item,) = client.get(path, headers=as_user(world.lead)).json()
    assert item["decision"] == "rejected" and item["decided_by_name"] == "Lead"
    assert item["reason"] == "The input is validated by the caller."
    assert (item["finding_category"], item["finding_file_path"], item["finding_line_start"]) == (
        "security",
        "app/a.py",
        3,
    )
    assert item["finding_status"] == "open" and item["created_at"]
    # Only the person asked for; pending-only still hides the decided one.
    assert (
        client.get(
            f"/api/v1/disputes?pending=false&user_id={world.binh.id}", headers=as_user(world.lead)
        ).json()
        == []
    )
    assert (
        client.get(f"/api/v1/disputes?user_id={world.an.id}", headers=as_user(world.lead)).json()
        == []
    )
    # Someone who may not see An's work sees nothing of it.
    assert client.get(path, headers=as_user(world.outsider)).json() == []
    assert len(client.get(path, headers=as_user(world.an)).json()) == 1


def test_the_developer_sees_the_outcome_and_the_lead_s_answer(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """2026-12-18: the developer's Khiếu nại page shows status, decision and the answer."""
    made = dispute(client, world, as_user(world.an)).json()
    an = as_user(world.an)
    (waiting,) = client.get("/api/v1/disputes?mine=true", headers=an).json()
    assert waiting["decision"] is None and waiting["decision_note"] is None
    assert waiting["can_decide"] is False and waiting["ai_status"] is None  # never their own
    (for_lead,) = client.get("/api/v1/disputes", headers=as_user(world.lead)).json()
    assert for_lead["can_decide"] is True
    res = client.post(
        f"/api/v1/disputes/{made['id']}/decide",
        headers=as_user(world.lead),
        json={"decision": "rejected", "note": "  Caller does not validate: see api/q.py.  "},
    )
    assert res.status_code == 200, res.text
    assert client.get("/api/v1/disputes?mine=true", headers=an).json() == []  # none pending
    (item,) = client.get("/api/v1/disputes?pending=false&mine=true", headers=an).json()
    assert (item["decision"], item["decided_by_name"], item["finding_status"]) == (
        "rejected",
        "Lead",
        "open",
    )
    assert item["decision_note"] == "Caller does not validate: see api/q.py."
    # The lead's own list (mine) has none: they raised nothing.
    lead_own = "/api/v1/disputes?pending=false&mine=true"
    assert client.get(lead_own, headers=as_user(world.lead)).json() == []
    # The notification carries the answer.
    body = db_session.scalar(
        select(UserNotification.body).where(
            UserNotification.user_id == world.an.id, UserNotification.kind == "dispute_decided"
        )
    )
    assert body is not None and "Caller does not validate" in body


def test_a_decision_note_is_capped(client: TestClient, world: World, as_user: Any) -> None:
    made = dispute(client, world, as_user(world.an)).json()
    res = client.post(
        f"/api/v1/disputes/{made['id']}/decide",
        headers=as_user(world.lead),
        json={"decision": "accepted", "note": "x" * 2001},
    )
    assert res.status_code == 422


def test_a_rejection_needs_a_reason(client: TestClient, world: World, as_user: Any) -> None:
    """Feedback #5: the developer always learns why it was rejected."""
    made = dispute(client, world, as_user(world.an)).json()
    url = f"/api/v1/disputes/{made['id']}/decide"
    lead = as_user(world.lead)
    for note in (None, "   ", "ngắn"):
        res = client.post(url, headers=lead, json={"decision": "rejected", "note": note})
        assert res.status_code == 422, note
    ok = client.post(url, headers=lead, json={"decision": "accepted"})
    assert ok.status_code == 200  # accepting needs none


def test_the_raiser_edits_and_adds_to_a_pending_dispute(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    made = dispute(client, world, as_user(world.an)).json()
    an, lead = as_user(world.an), as_user(world.lead)
    url = f"/api/v1/disputes/{made['id']}"
    assert client.patch(url, headers=an, json={}).status_code == 422  # one of the two
    blank = client.patch(url, headers=an, json={"reason": "        "})
    assert blank.status_code == 422  # whitespace is not an argument
    assert client.patch(url, headers=lead, json={"add": "Not mine to add."}).status_code == 403
    edited = client.patch(url, headers=an, json={"reason": "The caller checks the id first."})
    assert edited.status_code == 200, edited.text
    added = client.patch(url, headers=an, json={"add": "See api/q.py line 12."}).json()
    assert added["reason"].startswith("The caller checks the id first.")
    assert "See api/q.py line 12." in added["reason"] and added["reason_edited_at"]
    kinds = [(e["kind"], e["body"]) for e in added["history"]]
    assert kinds == [
        ("raised", None),
        ("edited", "The input is validated by the caller."),  # the text it replaced
        ("added", "See api/q.py line 12."),
    ]
    # The decider sees the new text and was told.
    (for_lead,) = client.get("/api/v1/disputes", headers=lead).json()
    assert "See api/q.py line 12." in for_lead["reason"]
    told = db_session.scalars(
        select(UserNotification.user_id).where(UserNotification.kind == "dispute_update")
    ).all()
    assert world.lead.id in told and world.an.id not in told
    assert db_session.scalar(select(FindingDisputeEvent.id)) is not None
    actions = set(db_session.scalars(select(AuditLog.action)))
    assert {"dispute.edited", "dispute.added"} <= actions
    # Deciding on the text read before the last edit is refused; on the latest it goes.
    note = "Caller does not check it: see api/q.py."
    stale = client.post(f"{url}/decide", headers=lead, json={"decision": "rejected", "note": note})
    assert stale.status_code == 409
    decided = client.post(
        f"{url}/decide",
        headers=lead,
        json={"decision": "rejected", "note": note, "seen_edited_at": for_lead["reason_edited_at"]},
    )
    assert decided.status_code == 200, decided.text
    assert client.patch(url, headers=an, json={"add": "One more thing."}).status_code == 409
    (mine,) = client.get("/api/v1/disputes?pending=false&mine=true", headers=an).json()
    assert mine["can_edit"] is False and mine["can_withdraw"] is False
    assert mine["history"][-1]["kind"] == "rejected"
    assert mine["history"][-1]["body"] == "Caller does not check it: see api/q.py."


def test_the_raiser_withdraws_a_pending_dispute(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    made = dispute(client, world, as_user(world.an)).json()
    an, lead = as_user(world.an), as_user(world.lead)
    url = f"/api/v1/disputes/{made['id']}/withdraw"
    (waiting,) = client.get("/api/v1/disputes?mine=true", headers=an).json()
    assert waiting["can_withdraw"] is True and "Lead" in waiting["deciders"]
    assert client.post(url, headers=lead).status_code == 403  # only its raiser
    res = client.post(url, headers=an)
    assert res.status_code == 200, res.text
    assert (
        res.json()["decision"] == "withdrawn" and res.json()["history"][-1]["kind"] == "withdrawn"
    )
    db_session.refresh(world.an_finding)
    assert world.an_finding.status == "open"
    # Out of the deciders' queue; deciding or withdrawing again is refused.
    assert client.get("/api/v1/disputes", headers=lead).json() == []
    decide = client.post(
        f"/api/v1/disputes/{made['id']}/decide", headers=lead, json={"decision": "accepted"}
    )
    assert decide.status_code == 409
    assert client.post(url, headers=an).status_code == 409
    assert "dispute.withdraw" in set(db_session.scalars(select(AuditLog.action)))
    # A new dispute of the same finding shows the earlier one.
    again = dispute(client, world, an)
    assert again.status_code == 201, again.text
    (latest,) = client.get("/api/v1/disputes?mine=true", headers=an).json()
    assert [e["decision"] for e in latest["earlier"]] == ["withdrawn"]


def test_a_dispute_of_the_severity_is_answered_by_lowering_the_finding(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    an, lead = as_user(world.an), as_user(world.lead)
    url = f"/api/v1/findings/{world.an_finding.id}/dispute"
    severity = world.an_finding.severity
    lower = "medium" if severity in ("critical", "high") else "low"
    reason = "Only the dev profile is affected."
    # Too severe needs the level proposed, lower than the finding's.
    bare = client.post(url, headers=an, json={"reason": reason, "kind": "severity"})
    assert bare.status_code == 422
    db_session.commit()
    made = client.post(
        url, headers=an, json={"reason": reason, "kind": "severity", "proposed_severity": lower}
    )
    assert made.status_code == 201, made.text
    assert (made.json()["kind"], made.json()["proposed_severity"]) == ("severity", lower)
    decide = f"/api/v1/disputes/{made.json()['id']}/decide"
    assert client.post(decide, headers=lead, json={"decision": "lowered"}).status_code == 422
    up = client.post(decide, headers=lead, json={"decision": "lowered", "severity": severity})
    assert up.status_code == 422  # not lower
    db_session.commit()
    done = client.post(decide, headers=lead, json={"decision": "lowered", "severity": lower})
    assert done.status_code == 200, done.text
    assert (done.json()["severity_before"], done.json()["severity_after"]) == (severity, lower)
    finding = db_session.get(ReviewFinding, world.an_finding.id)
    assert finding is not None
    db_session.refresh(finding)
    assert (finding.status, finding.severity) == ("open", lower)  # still to fix, counted lower
    (mine,) = client.get("/api/v1/disputes?pending=false&mine=true", headers=an).json()
    assert mine["history"][-1]["kind"] == "lowered"
    audited = db_session.scalars(select(AuditLog).where(AuditLog.action == "dispute.decide")).all()
    assert (audited[-1].details or {})["severity_after"] == lower


def test_several_disputes_take_one_decision_and_one_refused_does_not_stop_the_rest(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    made = dispute(client, world, as_user(world.an))
    assert made.status_code == 201, made.text
    url, lead = "/api/v1/disputes/decide", as_user(world.lead)
    items = [{"id": made.json()["id"]}, {"id": 987654321}]
    no_reason = client.post(url, headers=lead, json={"decision": "rejected", "items": items})
    assert no_reason.status_code == 422  # as for one: a rejection says why
    assert (
        client.post(
            url, headers=as_user(world.an), json={"decision": "accepted", "items": items}
        ).status_code
        == 403
    )
    done = client.post(
        url,
        headers=lead,
        json={"decision": "accepted", "note": "Đúng, caller đã kiểm.", "items": items},
    )
    assert done.status_code == 200, done.text
    assert done.json()["decided"] == [made.json()["id"]]
    assert [f["id"] for f in done.json()["failed"]] == [987654321]
    db_session.expire_all()
    assert db_session.get(ReviewFinding, world.an_finding.id).status == "false_positive"  # type: ignore[union-attr]
    again = client.post(url, headers=lead, json={"decision": "accepted", "items": items[:1]})
    assert again.json()["decided"] == [] and len(again.json()["failed"]) == 1  # decided already


def test_a_review_with_a_finding_under_dispute_says_its_score_is_provisional(
    client: TestClient, world: World, as_user: Any
) -> None:
    an, url = as_user(world.an), f"/api/v1/reviews/{world.an_review.id}"
    assert client.get(url, headers=an).json()["pending_decisions"] is None
    made = dispute(client, world, an)
    assert made.status_code == 201, made.text
    assert client.get(url, headers=an).json()["pending_decisions"] == {"disputed": 1, "closing": 0}
    decided = client.post(
        f"/api/v1/disputes/{made.json()['id']}/decide",
        headers=as_user(world.lead),
        json={"decision": "accepted"},
    )
    assert decided.status_code == 200, decided.text
    assert client.get(url, headers=an).json()["pending_decisions"] is None


def test_the_request_form_is_told_what_a_review_cost_lately(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    url, an = "/api/v1/reviews/cost-estimate", as_user(world.an)
    before = client.get(url, headers=an)
    assert before.status_code == 200, before.text
    world.an_review.cost_usd = Decimal("0.4000")
    world.an_review.status = "done"
    world.an_review.finished_at = datetime.now(UTC)
    db_session.commit()
    after = client.get(url, headers=an).json()
    assert after["sample"] == before.json()["sample"] + 1 and after["per_review_usd"] > 0


def test_a_dispute_that_claims_an_adr_names_it(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """docs/specs/37 §5: "there is an ADR" can only be checked when it says which one."""
    an, lead = as_user(world.an), as_user(world.lead)
    url = f"/api/v1/findings/{world.an_finding.id}/dispute"
    vague = client.post(url, headers=an, json={"reason": "Đã có ADR cho việc này rồi."})
    assert vague.status_code == 422 and "ADR-0049" in vague.json()["detail"]
    named = client.post(url, headers=an, json={"reason": "Đã có ADR-0049 cho việc này."})
    assert named.status_code == 201, named.text
    listed = client.get("/api/v1/disputes", headers=lead).json()
    assert listed[0]["missing_reference"] is False
    # An edit may not start making the claim without naming the decision either.
    edit = f"/api/v1/disputes/{named.json()['id']}"
    assert client.patch(edit, headers=an, json={"reason": "Đã có ADR, xem lại."}).status_code == 422
    assert client.patch(edit, headers=an, json={"add": "Xem thêm SEC-12."}).status_code == 200
    # One raised before the rule is only labelled, for the lead to ask.
    row = db_session.get(FindingDispute, named.json()["id"])
    assert row is not None
    row.reason = "Rủi ro đã được chấp nhận."
    db_session.commit()
    assert client.get("/api/v1/disputes", headers=lead).json()[0]["missing_reference"] is True


def test_evidence_puts_a_rejected_dispute_back_in_the_queue_a_few_times(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    an, lead = as_user(world.an), as_user(world.lead)
    raised = dispute(client, world, an).json()
    url = f"/api/v1/disputes/{raised['id']}"
    more = {"add": "Bộ lọc ở app/filters.py dòng 12 đã chặn giá trị này."}
    assert client.post(f"{url}/evidence", json=more, headers=an).status_code == 409  # pending
    db_session.rollback()
    (own,) = client.get("/api/v1/disputes", headers=an).json()
    assert own["last_review"] is None and not own["can_add_evidence"]

    def reject(note: str) -> None:
        (row,) = client.get("/api/v1/disputes", headers=lead).json()
        done = client.post(
            f"{url}/decide",
            json={
                "decision": "rejected",
                "note": note,
                "needed_evidence": "Chỉ ra chỗ gọi đã kiểm tra",
                "seen_edited_at": row["reason_edited_at"],
            },
            headers=lead,
        )
        assert done.status_code == 200, done.text

    reject("Chưa thấy chỗ nào kiểm tra đầu vào.")
    (own,) = client.get("/api/v1/disputes?pending=false", headers=an).json()
    assert own["can_add_evidence"] and own["rounds_left"] == 2
    assert own["needed_evidence"] and own["last_review"]["by"] == "person"
    assert client.post(f"{url}/evidence", json=more, headers=lead).status_code == 404  # not theirs
    db_session.rollback()
    back = client.post(f"{url}/evidence", json=more, headers=an)
    assert back.status_code == 200, back.text
    assert back.json()["decision"] is None and more["add"] in back.json()["reason"]
    assert [e["kind"] for e in back.json()["history"]] == ["raised", "rejected", "reopened"]
    assert "Chỉ ra chỗ gọi" in back.json()["history"][1]["body"]
    db_session.refresh(world.an_finding)
    assert world.an_finding.status == "disputed"
    told = db_session.scalars(
        select(UserNotification).where(
            UserNotification.user_id == world.lead.id, UserNotification.kind == "dispute_update"
        )
    ).all()
    assert any("bổ sung dẫn chứng" in n.title for n in told)

    reject("Bộ lọc đó không chạy ở luồng này.")
    assert client.post(f"{url}/evidence", json=more, headers=an).status_code == 200
    reject("Vẫn chưa đúng luồng đang nói.")
    # Three rejections: neither more evidence nor a new dispute of the same finding.
    assert client.post(f"{url}/evidence", json=more, headers=an).status_code == 409
    db_session.rollback()
    assert dispute(client, world, an).status_code == 409


def test_a_bulk_rejection_says_what_is_missing_and_the_review_shows_it(
    client: TestClient, world: World, as_user: Any
) -> None:
    an, lead = as_user(world.an), as_user(world.lead)
    made = dispute(client, world, an)
    assert made.status_code == 201, made.text
    done = client.post(
        "/api/v1/disputes/decide",
        headers=lead,
        json={
            "decision": "rejected",
            "note": "Chưa thấy chỗ nào kiểm tra đầu vào.",
            "needed_evidence": "Chỉ ra dòng kiểm tra đầu vào",
            "items": [{"id": made.json()["id"]}],
        },
    )
    assert done.json()["decided"] == [made.json()["id"]], done.text
    # Where the notification leads: the review's page reads the outcome of its findings.
    url = f"/api/v1/disputes?pending=false&review_id={world.an_review.id}"
    (own,) = client.get(url, headers=an).json()
    assert own["finding_id"] == world.an_finding.id and own["decision"] == "rejected"
    assert own["needed_evidence"] == "Chỉ ra dòng kiểm tra đầu vào"
    assert own["can_add_evidence"] and own["rounds_left"] == 2
    (seen,) = client.get(url, headers=lead).json()
    assert not seen["can_add_evidence"]  # the raiser's only
    assert client.get(url, headers=as_user(world.outsider)).json() == []
    other = f"/api/v1/disputes?pending=false&review_id={world.an_review.id + 100_000}"
    assert client.get(other, headers=an).json() == []
