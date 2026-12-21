"""docs/specs/21 §18 step 1, Testcase: each right split off tests.edit / tests.manage / tests.export
gates its own endpoints, and the projects list names the rights held there."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.models import PermissionSet, PermissionSetItem, TestCase, TestSuite, UserPermissionSet
from app.permissions.catalog import SPLIT_FROM
from tests.api.conftest import World, grant

API = "/api/v1"


def _give(db: Session, user_id: int, items: dict[str, str]) -> None:
    row = PermissionSet(name=f"split {user_id} {'-'.join(sorted(items))}", builtin=False)
    db.add(row)
    db.flush()
    db.add_all(
        [PermissionSetItem(set_id=row.id, permission=k, scope=v) for k, v in items.items()]
        + [UserPermissionSet(user_id=user_id, set_id=row.id)]
    )
    # Committed (to the test's savepoint): a refused request that rolls its session back must
    # not take the grant with it.
    db.commit()


def _rights(client: TestClient, headers: dict[str, str], bp: int) -> set[str]:
    rows = client.get(f"{API}/testcases/projects", headers=headers).json()
    return set(next(r for r in rows if r["id"] == bp)["rights"])


def test_every_set_holds_the_split_rights_where_it_held_the_old(migrated_engine: Engine) -> None:
    """Custom, personal and dự án sets: the new right at the old one's scope. Built-in sets were
    changed on purpose afterwards (§18.5), so they are left to tests/permissions/test_catalog."""
    with migrated_engine.connect() as conn:
        for key, parent in SPLIT_FROM.items():
            missing = conn.execute(
                text(
                    "SELECT s.id FROM permission_set_items old "
                    "JOIN permission_sets s ON s.id = old.set_id AND s.auto_role IS NULL "
                    "LEFT JOIN permission_set_items new ON new.set_id = old.set_id "
                    "AND new.permission = :key AND new.scope = old.scope "
                    "WHERE old.permission = :parent AND new.set_id IS NULL"
                ),
                {"key": key, "parent": parent},
            ).all()
            assert missing == [], key


def test_each_split_right_gates_its_part(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    suite = TestSuite(business_project_id=bp, name="Tách quyền", position=1)
    db_session.add(suite)
    db_session.flush()
    db_session.add(TestCase(suite_id=suite.id, title="Đăng nhập đúng", position=1))
    admin = as_user(world.admin)
    for person in (world.an, world.binh):
        grant(db_session, person, bp, "view")
    db_session.commit()
    made = client.post(
        f"{API}/testcases/runs",
        json={"business_project_id": bp, "selection": {"suite_id": suite.id}},
        headers=admin,
    )
    assert made.status_code == 201, made.text
    run = made.json()

    # tests.edit alone: cases, but no folders, imports, AI.
    _give(db_session, world.an.id, {"tests.edit": "all"})
    an = as_user(world.an)
    assert _rights(client, an, bp) >= {"tests.edit"}
    assert not _rights(client, an, bp) & {"tests.sections", "tests.import", "tests.ai"}
    section = {"suite_id": suite.id, "name": "Đăng nhập"}
    created = client.post(f"{API}/testcases/sections", json=section, headers=an)
    assert created.status_code == 403 and "tests.sections" in created.text
    read = client.post(
        f"{API}/testcases/import/read",
        json={"business_project_id": bp, "url": "https://docs.google.com/x"},
        headers=an,
    )
    assert read.status_code == 403 and "tests.import" in read.text
    ai = client.post(
        f"{API}/testcases/ai",
        json={"business_project_id": bp, "kind": "audit", "suite_id": suite.id},
        headers=an,
    )
    assert ai.status_code == 403 and "tests.ai" in ai.text

    _give(db_session, world.an.id, {"tests.sections": "all"})
    assert "tests.sections" in _rights(client, an, bp)
    assert client.post(f"{API}/testcases/sections", json=section, headers=an).status_code == 201

    # tests.manage alone: closes a run, but does not delete it or touch the configuration.
    _give(db_session, world.binh.id, {"tests.manage": "all"})
    binh = as_user(world.binh)
    runs = client.get(
        f"{API}/testcases/runs", params={"business_project_id": bp}, headers=binh
    ).json()
    mine = next(r for r in runs if r["id"] == run["id"])
    assert mine["can_edit"] is True and mine["can_delete"] is False
    status = {"business_project_id": bp, "name": "Chờ môi trường"}
    added = client.post(f"{API}/testcases/statuses", json=status, headers=binh)
    assert added.status_code == 403 and "tests.config" in added.text
    gone = client.delete(f"{API}/testcases/runs/{run['id']}", headers=binh)
    assert gone.status_code == 403 and "tests.run_delete" in gone.text

    _give(db_session, world.binh.id, {"tests.run_delete": "all", "tests.config": "all"})
    assert client.post(f"{API}/testcases/statuses", json=status, headers=binh).status_code == 201
    assert client.delete(f"{API}/testcases/runs/{run['id']}", headers=binh).status_code == 204


def test_a_bot_gets_no_member_set_and_marking_one_takes_it(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """§18.5: a bot account is not a person."""
    from sqlalchemy import select

    from app.models import User

    def member_sets(user_id: int) -> int:
        return len(
            db_session.scalars(
                select(UserPermissionSet.set_id)
                .join(PermissionSet, PermissionSet.id == UserPermissionSet.set_id)
                .where(UserPermissionSet.user_id == user_id, PermissionSet.auto_role == "member")
            ).all()
        )

    bot = User(full_name="project_232_bot", active=False, is_bot=True)
    person = User(full_name="Người mới", primary_email="moi@x.vn")
    db_session.add_all([bot, person])
    db_session.flush()
    assert member_sets(bot.id) == 0 and member_sets(person.id) == 1

    # Only an admin marks a bot; marking takes the "Thành viên" set away, and is audited.
    _give(db_session, world.binh.id, {"admin.people": "flag"})
    refused = client.patch(
        f"{API}/users/{person.id}", json={"is_bot": True}, headers=as_user(world.binh)
    )
    assert refused.status_code == 403
    marked = client.patch(
        f"{API}/users/{person.id}", json={"is_bot": True}, headers=as_user(world.admin)
    )
    assert marked.status_code == 200 and marked.json()["is_bot"] is True
    db_session.expire_all()
    assert member_sets(person.id) == 0


def test_preview_answers_what_auth_me_answers_that_person(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """§18.6 "Xem thử như người này": the person's own /auth/me, for admin.permissions only,
    audited; the catalog names what granting a right costs."""
    admin = as_user(world.admin)
    own = client.get(f"{API}/auth/me", headers=as_user(world.an)).json()
    seen = client.get(f"{API}/admin/users/{world.an.id}/preview", headers=admin)
    assert seen.status_code == 200, seen.text
    assert seen.json()["permissions"] == own["permissions"] and seen.json()["id"] == world.an.id
    assert seen.json()["is_admin"] is False
    refused = client.get(f"{API}/admin/users/{world.an.id}/preview", headers=as_user(world.binh))
    assert refused.status_code == 403

    catalog = client.get(f"{API}/admin/permissions/catalog", headers=admin).json()
    perms = {p["key"]: p for g in catalog["groups"] for p in g["permissions"]}
    assert perms["tests.ai"]["notes"] == ["llm"] and perms["tests.ai"]["split_from"] == "tests.edit"
    assert perms["tests.run_delete"]["notes"] == ["irreversible"]


def test_each_part_of_the_task_setup_has_its_own_right(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """§18, Task: tasks.config turns Task on and sets it up; versions, automation and the Jira
    import each need their own right, and tasks.manage alone holds none of them."""
    bp = world.project.business_project_id
    assert bp is not None
    grant(db_session, world.an, bp, "view")
    grant(db_session, world.binh, bp, "view")
    db_session.commit()
    _give(db_session, world.an.id, {"tasks.config": "all"})
    an = as_user(world.an)
    on = client.put(f"{API}/tasks/spaces/{bp}", json={"key": "SPL"}, headers=an)
    assert on.status_code == 200, on.text
    row = next(
        s
        for s in client.get(f"{API}/tasks/spaces", headers=an).json()
        if s["business_project_id"] == bp
    )
    assert row["rights"] == ["tasks.config"] and row["can_manage"] is False

    version = client.post(f"{API}/tasks/spaces/{bp}/versions", json={"name": "1.0"}, headers=an)
    assert version.status_code == 403 and "tasks.versions" in version.text
    rules = client.put(f"{API}/tasks/spaces/{bp}/automation", json={}, headers=an)
    assert rules.status_code == 403 and "tasks.automation" in rules.text
    jira = client.get(f"{API}/tasks/spaces/{bp}/import/jira", headers=an)
    assert jira.status_code == 403 and "tasks.import" in jira.text

    _give(db_session, world.an.id, {"tasks.versions": "all"})
    version = client.post(f"{API}/tasks/spaces/{bp}/versions", json={"name": "1.0"}, headers=an)
    assert version.status_code == 201, version.text

    # tasks.manage no longer sets the dự án up.
    _give(db_session, world.binh.id, {"tasks.manage": "all"})
    binh = as_user(world.binh)
    refused = client.put(f"{API}/tasks/spaces/{bp}", json={"key": "SPL"}, headers=binh)
    assert refused.status_code == 403 and "tasks.config" in refused.text


def test_a_finished_review_and_one_past_the_line_limit_need_their_own_rights(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """§18, Review: review.rerun runs a failed one again; a finished one as a new round needs
    review.new_round, one skipped as too large review.oversize."""
    bp = world.project.business_project_id
    assert bp is not None
    grant(db_session, world.an, bp, "view")
    db_session.commit()
    _give(db_session, world.an.id, {"review.view": "all", "review.rerun": "all"})
    an = as_user(world.an)
    review = world.binh_review
    url = f"{API}/reviews/{review.id}"

    assert client.get(url, headers=an).json()["can_rerun"] is True  # failed
    assert client.post(f"{url}/rerun", headers=an).status_code == 202

    review.status, review.error = "skipped", "MR quá lớn: 9000 dòng"
    db_session.commit()
    detail = client.get(url, headers=an).json()
    assert detail["can_rerun"] is True and detail["can_oversize"] is False
    big = client.post(f"{url}/rerun", json={"ignore_loc_limit": True}, headers=an)
    assert big.status_code == 403 and "review.oversize" in big.text

    review.status, review.error = "done", None
    db_session.commit()
    assert client.get(url, headers=an).json()["can_rerun"] is False
    again = client.post(f"{url}/rerun", json={"force": True}, headers=an)
    assert again.status_code == 403 and "review.new_round" in again.text

    _give(db_session, world.an.id, {"review.new_round": "all"})
    assert client.get(url, headers=an).json()["can_rerun"] is True
    assert client.post(f"{url}/rerun", json={"force": True}, headers=an).status_code == 202


def test_dpi_suggest_finalize_and_runs_need_their_own_rights(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """§18, DPI: asking the AI for points and closing the month are split off dpi.assess;
    recomputing the data and locking a scorecard off dpi.admin."""
    from sqlalchemy import delete

    lead_set = db_session.scalars(
        select(PermissionSet).where(PermissionSet.auto_role == "lead")
    ).one()
    db_session.execute(
        delete(PermissionSetItem).where(
            PermissionSetItem.set_id == lead_set.id,
            PermissionSetItem.permission.in_(("dpi.suggest", "dpi.finalize")),
        )
    )
    db_session.commit()
    lead = as_user(world.lead)
    base = f"{API}/dpi/people/{world.an.id}/months/2026-10"
    card = client.get(f"{API}/dpi/people/{world.an.id}?month=2026-10", headers=lead)
    assert card.status_code == 200
    # Still the person's assessor (dpi.assess over an): only the split-off parts are gone.
    assert card.json()["can"]["suggest"] is False and card.json()["can"]["finalize"] is False
    assert card.json()["can"]["assess"] is True
    asked = client.post(f"{base}/suggest", headers=lead)
    assert asked.status_code == 403 and "dpi.suggest" in asked.text
    plan = {"one_on_one_at": "2026-11-03", "action_plan": "Viết test cho phần thanh toán."}
    closed = client.post(f"{base}/finalize", json=plan, headers=lead)
    assert closed.status_code == 403 and "dpi.finalize" in closed.text

    _give(db_session, world.binh.id, {"dpi.admin": "flag"})
    binh = as_user(world.binh)
    rebuilt = client.post(f"{API}/dpi/rebuild", json={}, headers=binh)
    assert rebuilt.status_code == 403 and "dpi.run" in rebuilt.text
    locked = client.post(f"{base}/lock", headers=binh)
    assert locked.status_code == 403 and "dpi.lock" in locked.text
    settings = client.get(f"{API}/dpi/settings", headers=binh)
    assert settings.status_code == 200 and settings.json()["can_admin"] is True


def test_evidence_close_and_ai_draft_need_their_own_rights(
    client: TestClient,
    world: World,
    as_user: Any,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§18, Hồ sơ tháng: sending back / closing / sharing a pack and the AI's draft of the
    lead's note are split off evidence.lead."""
    from datetime import date

    from sqlalchemy import delete

    monkeypatch.setattr("app.api.routers.evidence.today", lambda settings: date(2026, 11, 3))

    lead_set = db_session.scalars(
        select(PermissionSet).where(PermissionSet.auto_role == "lead")
    ).one()
    db_session.execute(
        delete(PermissionSetItem).where(
            PermissionSetItem.set_id == lead_set.id,
            PermissionSetItem.permission.in_(("evidence.close", "evidence.ai_draft")),
        )
    )
    db_session.commit()
    lead = as_user(world.lead)
    path = f"{API}/evidence/{world.an.id}/2026-10"
    assert client.post(f"{path}/submit", headers=as_user(world.an)).status_code == 200
    pack = client.get(path, headers=lead)
    assert pack.status_code == 200
    can = pack.json()["can"]
    # Still the lead (evidence.lead): only the split-off parts are gone.
    assert can["edit_lead_notes"] is True
    assert can["review"] is False and can["return"] is False and can["ai_draft"] is False
    for action in ("return", "review", "share"):
        res = client.post(f"{path}/{action}", headers=lead)
        assert res.status_code == 403 and "evidence.close" in res.text, action
    drafted = client.post(f"{path}/ai-draft", headers=lead)
    assert drafted.status_code == 403 and "evidence.ai_draft" in drafted.text
