"""docs/specs/21 §18.3.8: in every module, each content is added, edited and deleted, and deleting
is a right of its own."""

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import FeedbackItem, TestCase, TestSection, TestSuite
from tests.api.conftest import World, grant
from tests.api.test_permission_sets_api import give
from tests.api.test_tasks import bp_of, create, enable

API = "/api/v1"
TC = f"{API}/testcases"

pytestmark = pytest.mark.integration


def test_suites_and_sections_with_cases_also_need_the_right_to_delete_cases(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = bp_of(world)
    grant(db_session, world.an, bp, "view")
    give(db_session, world, world.an, {"tests.view": "flag", "tests.edit": "all"})
    db_session.commit()
    an = as_user(world.an)
    new = {"business_project_id": bp, "name": "Đăng nhập"}
    refused = client.post(f"{TC}/suites", json=new, headers=an)
    assert refused.status_code == 403 and "tests.suites" in refused.text

    give(db_session, world, world.an, {"tests.suites": "all"})
    db_session.commit()
    suite = client.post(f"{TC}/suites", json=new, headers=an).json()
    assert suite["can_edit_suite"] is True and suite["can_delete"] is False
    refused = client.delete(f"{TC}/suites/{suite['id']}", headers=an)
    assert refused.status_code == 403 and "tests.suite_delete" in refused.text

    section = TestSection(suite_id=suite["id"], name="Có testcase", position=1)
    empty = TestSection(suite_id=suite["id"], name="Trống", position=2)
    db_session.add_all([section, empty])
    db_session.flush()
    case = TestCase(suite_id=suite["id"], section_id=section.id, title="Đúng", position=1)
    db_session.add(case)
    give(db_session, world, world.an, {"tests.suite_delete": "all", "tests.section_delete": "all"})
    db_session.commit()
    case_id, section_id = case.id, section.id
    assert client.delete(f"{TC}/sections/{empty.id}", headers=an).status_code == 200
    # A case goes with its section and its suite: that takes tests.delete.
    for url in (f"{TC}/sections/{section_id}", f"{TC}/suites/{suite['id']}"):
        refused = client.delete(url, headers=an)
        assert refused.status_code == 403 and "tests.delete" in refused.text
    db_session.expire_all()
    assert db_session.get(TestCase, case_id) and db_session.get(TestSection, section_id)

    give(db_session, world, world.an, {"tests.delete": "all"})
    db_session.commit()
    assert client.delete(f"{TC}/suites/{suite['id']}", headers=an).status_code == 204


def test_runs_side_contents_each_need_their_own_delete(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = bp_of(world)
    grant(db_session, world.an, bp, "view")
    suite = TestSuite(business_project_id=bp, name="Auth", position=1)
    db_session.add(suite)
    db_session.flush()
    db_session.add(TestCase(suite_id=suite.id, title="Đúng", position=1))
    give(
        db_session,
        world,
        world.an,
        {
            "tests.view": "flag",
            "tests.manage": "all",
            "tests.milestones": "all",
            "tests.shared_steps": "all",
            "tests.baselines": "all",
        },
    )
    db_session.commit()
    an = as_user(world.an)
    home = {"business_project_id": bp}
    stone = client.post(f"{TC}/milestones", json={**home, "name": "R1"}, headers=an).json()
    assert stone["can_edit"] is True and stone["can_delete"] is False
    steps = {**home, "title": "Đăng nhập", "steps": [{"content": "a", "expected": "b"}]}
    shared = client.post(f"{TC}/shared-steps", json=steps, headers=an).json()
    base = client.post(
        f"{TC}/baselines", json={"suite_id": suite.id, "name": "1.0"}, headers=an
    ).json()
    entry = {"name": "Vòng 1", "selection": {"suite_id": suite.id, "all": True}}
    plan = client.post(
        f"{TC}/plans", json={**home, "name": "Kế hoạch", "entries": [entry]}, headers=an
    ).json()

    # A baseline is renamed; the cases in it stay.
    url = f"{TC}/baselines/{base['id']}"
    body = {"name": "1.0.1", "description": "Bản vá", "milestone_id": stone["id"]}
    saved = client.patch(url, json=body, headers=an)
    assert saved.status_code == 200, saved.text
    assert (saved.json()["name"], saved.json()["milestone_name"]) == ("1.0.1", "R1")
    assert saved.json()["case_count"] == base["case_count"] == 1
    assert client.patch(url, json={"milestone_id": 0}, headers=an).status_code == 422

    gates = {
        url: "tests.baseline_delete",
        f"{TC}/milestones/{stone['id']}": "tests.milestone_delete",
        f"{TC}/shared-steps/{shared['id']}": "tests.shared_step_delete",
        f"{TC}/plans/{plan['id']}": "tests.plan_delete",
    }
    for path, key in gates.items():
        refused = client.delete(path, headers=an)
        assert refused.status_code == 403 and key in refused.text, path
    give(db_session, world, world.an, dict.fromkeys(gates.values(), "all"))
    db_session.commit()
    # The plan still holds a run.
    refused = client.delete(f"{TC}/plans/{plan['id']}", headers=an)
    assert refused.status_code == 403 and "tests.run_delete" in refused.text
    give(db_session, world, world.an, {"tests.run_delete": "all"})
    db_session.commit()
    for path in gates:
        assert client.delete(path, headers=an).status_code == 204, path


def test_task_sprints_versions_worklogs_and_templates(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    enable(client, world, as_user)
    bp = bp_of(world)
    give(
        db_session,
        world,
        world.an,
        {"tasks.sprint": "all", "tasks.versions": "all", "tasks.config": "all"},
    )
    db_session.commit()
    an, admin = as_user(world.an), as_user(world.admin)
    space = f"{API}/tasks/spaces/{bp}"
    sprint = client.post(f"{space}/sprints", json={"name": "S1"}, headers=an).json()
    version = client.post(f"{space}/versions", json={"name": "1.0"}, headers=an).json()
    gates = {
        f"{API}/tasks/sprints/{sprint['id']}": "tasks.sprint_delete",
        f"{API}/tasks/versions/{version['id']}": "tasks.version_delete",
    }
    for path, key in gates.items():
        refused = client.delete(path, headers=an)
        assert refused.status_code == 403 and key in refused.text
    give(db_session, world, world.an, dict.fromkeys(gates.values(), "all"))
    db_session.commit()
    for path in gates:
        assert client.delete(path, headers=an).status_code == 204

    # Hours: their author corrects them and the task's total follows.
    task = create(client, an, world)
    logs = f"{API}/tasks/{task['key']}/worklogs"
    first = client.post(logs, json={"minutes": 30}, headers=an).json()
    client.post(logs, json={"minutes": 10}, headers=an)
    got = client.patch(f"{logs}/{first['id']}", json={"minutes": 50, "note": " họp "}, headers=an)
    assert got.status_code == 200 and got.json()["spent_min"] == 60
    detail = client.get(f"{API}/tasks/{task['key']}", headers=an).json()
    row = next(w for w in detail["worklogs"] if w["id"] == first["id"])
    assert (row["minutes"], row["note"]) == (50, "họp") and detail["spent_min"] == 60
    other = client.patch(f"{logs}/{first['id']}", json={"minutes": 1}, headers=as_user(world.binh))
    assert other.status_code == 403

    # A saved template: its author renames it, never onto a name in use.
    made = client.post(f"{space}/save-template", json={"name": "Mẫu A"}, headers=an).json()
    client.post(f"{space}/save-template", json={"name": "Mẫu B"}, headers=admin)
    url = f"{API}/tasks/templates/{made['id']}"
    renamed = client.patch(url, json={"name": "Mẫu A2", "description": "Cho CRM"}, headers=an)
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["name"], renamed.json()["key"]) == ("Mẫu A2", made["key"])
    assert client.patch(url, json={"name": "mẫu b"}, headers=an).status_code == 409
    assert client.patch(url, json={"name": "X"}, headers=as_user(world.binh)).status_code == 403


def test_deleting_others_feedback_is_apart_from_managing_it(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    item = FeedbackItem(
        author_id=world.an.id,
        kind="bug",
        title="Lỗi",
        body="Không mở được",
        requested_at=datetime.now(UTC),
    )
    db_session.add(item)
    give(db_session, world, world.binh, {"feedback.manage": "flag"})
    db_session.commit()
    url = f"{API}/feedback/{item.id}"
    binh = as_user(world.binh)
    seen = client.get(url, headers=binh).json()
    assert seen["can_manage"] is True and seen["can_delete"] is False
    refused = client.delete(url, headers=binh)
    assert refused.status_code == 403 and "feedback.delete" in refused.text
    give(db_session, world, world.binh, {"feedback.delete": "flag"})
    db_session.commit()
    assert client.delete(url, headers=binh).status_code == 204
