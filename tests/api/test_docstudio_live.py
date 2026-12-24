"""DocStudio work that waits, goes on or lost its worker (docs/specs/35 §11)."""

import threading
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from app.docstudio import jobs, live
from app.docstudio import push as push_module
from app.models import BizDoc, BizImport, BizSource, BizSourceVersion, ProjectGrant
from app.review.providers.fake import FakeLLMProvider
from tests.api.conftest import World, grant
from tests.api.test_docstudio import give, items_answer

pytestmark = pytest.mark.integration
API = "/api/v1/docstudio"


def looks(state: str) -> live.Looker:
    def one(ids: Iterable[str]) -> dict[str, live.Look]:
        return {i: live.Look(state) for i in ids}

    return one


@pytest.fixture
def bp(world: World, db_session: Session) -> int:
    bp_id = world.project.business_project_id
    assert bp_id is not None
    grant(db_session, world.an, bp_id)
    give(db_session, world.an, {"docstudio.use": "all", "docstudio.source_add": "all"})
    db_session.commit()
    return bp_id


def test_lost_work_is_ended_and_live_work_left_alone(
    client: TestClient, world: World, as_user: Any, db_session: Session, bp: int
) -> None:
    then = datetime.now(UTC) - timedelta(minutes=5)
    row = BizImport(
        business_project_id=bp,
        status="writing",
        input={},
        requested_by=world.an.id,
        requested_at=then,
        started_at=then,
        progress={"step": "ai", "done": 1, "total": 3, "names": ["BRD"], "items": 7},
    )
    fresh = BizImport(
        business_project_id=bp,
        status="queued",
        input={},
        requested_by=world.an.id,
        requested_at=datetime.now(UTC),
    )
    doc = BizDoc(
        business_project_id=bp,
        kind="brd",
        title="BRD",
        status="queued",
        requested_by=world.an.id,
        requested_at=then,
    )
    source = BizSource(
        business_project_id=bp,
        place="inbox",
        type="web",
        name="Trang",
        suggestion={"status": "queued"},
        updated_at=then,
    )
    db_session.add_all([row, fresh, doc, source])
    db_session.flush()
    version = BizSourceVersion(
        source_id=source.id, number=1, state="queued", meta={}, chars=0, created_at=then
    )
    db_session.add(version)
    db_session.commit()

    an = as_user(world.an)
    seen = client.get(f"{API}/{bp}/work", headers=an)
    assert seen.status_code == 200, seen.text
    work = {(w["kind"], w["id"]): w for w in seen.json()["work"]}
    assert set(work) == {
        ("import", row.id),
        ("import", fresh.id),
        ("doc", doc.id),
        ("source", source.id),
    }
    going = work["import", row.id]
    assert (going["step"], going["done"], going["total"], going["items"]) == ("ai", 1, 3, 7)
    assert going["state"] == "unknown"  # the tests' queue is not Redis

    for state in ("working", "waiting", "unknown"):
        assert not any(live.sweep(db_session, looks(state)).values())

    def broken(ids: Iterable[str]) -> dict[str, live.Look]:
        raise ConnectionError

    assert not any(live.sweep(db_session, broken).values())

    def run_again(ids: Iterable[str]) -> dict[str, live.Look]:
        """Somebody pressed "Chạy lại" between the rows and Redis: another run, not lost."""
        db_session.execute(
            update(BizImport).where(BizImport.id == row.id).values(requested_at=then + step)
        )
        db_session.commit()
        return {i: live.Look("lost" if "import" in i else "working") for i in ids}

    step = timedelta(seconds=1)
    assert not any(live.sweep(db_session, run_again).values())

    def taken(ids: Iterable[str]) -> dict[str, live.Look]:
        """In no queue at first, then started: it was only being taken."""
        states.append(1)
        return {i: live.Look("waiting", stray=len(states) == 1) for i in ids}

    states: list[int] = []
    assert not any(live.sweep(db_session, taken, pause=lambda s: None).values())
    assert len(states) == 2
    done = live.sweep(db_session, looks("lost"))
    assert done == {"imports": 1, "docs": 1, "sources": 1, "suggestions": 1}
    db_session.expire_all()
    assert row.status == doc.status == version.state == "failed" and fresh.status == "queued"
    assert row.error and "1/3 phần" in row.error and "Chạy lại" in row.error
    assert source.suggestion == {"status": "skipped"}
    left = client.get(f"{API}/{bp}/work", headers=an).json()["work"]
    assert [(w["kind"], w["id"]) for w in left] == [("import", fresh.id)]
    db_session.execute(delete(ProjectGrant).where(ProjectGrant.user_id == world.outsider.id))
    db_session.commit()
    assert client.get(f"{API}/{bp}/work", headers=as_user(world.outsider)).status_code == 404


def test_a_push_says_how_far_it_is(
    client: TestClient,
    world: World,
    as_user: Any,
    db_session: Session,
    bp: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    an = as_user(world.an)
    for name in ("A", "B"):
        body = {"place": "common", "type": "doc", "name": name, "text": name}
        assert client.post(f"{API}/{bp}/sources", json=body, headers=an).status_code == 201
    pushed = client.post(f"{API}/{bp}/push", json={"place": "common", "ai": True}, headers=an)
    assert pushed.status_code == 201, pushed.text
    row = db_session.get(BizImport, pushed.json()["import_id"])
    assert row is not None
    whole = push_module.batches
    monkeypatch.setattr(
        push_module, "batches", lambda items: [[p] for c in whole(items) for p in c]
    )
    seen: list[tuple[Any, ...]] = []
    together = threading.Barrier(2, timeout=20)  # each call waits for the other: both at once
    moved = jobs.move

    def move(session: Session, table: Any, row_id: int, *args: Any, **values: Any) -> bool:
        said = values.get("progress") or {}
        if said.get("step") == "ai":
            seen.append((said["done"], said["total"], said["names"]))
        return moved(session, table, row_id, *args, **values)

    monkeypatch.setattr(jobs, "move", move)

    def answer(prompt: Any) -> dict[str, Any]:
        together.wait()
        return items_answer()

    costs: list[float] = []

    def run() -> str:
        return jobs.run_import(
            db_session,
            row.id,
            row.requested_at,
            web=lambda url: ("", ""),
            gitlab=lambda conn: None,  # type: ignore[arg-type,return-value]
            provider=lambda: FakeLLMProvider(responder=answer),
            over_budget=lambda: False,
            audit_cost=lambda cost, model: costs.append(cost),
        )

    assert run() == "review"
    assert seen[:2] == [(0, 2, ["A"]), (0, 2, ["A", "B"])]
    assert len(costs) == 2


def test_a_failed_part_ends_the_push_and_the_other_is_still_paid(
    client: TestClient,
    world: World,
    as_user: Any,
    db_session: Session,
    bp: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    an = as_user(world.an)
    for name in ("A", "B", "C"):
        body = {"place": "common", "type": "doc", "name": name, "text": name}
        assert client.post(f"{API}/{bp}/sources", json=body, headers=an).status_code == 201
    pushed = client.post(f"{API}/{bp}/push", json={"place": "common", "ai": True}, headers=an)
    row = db_session.get(BizImport, pushed.json()["import_id"])
    assert row is not None
    whole = push_module.batches
    monkeypatch.setattr(
        push_module, "batches", lambda items: [[p] for c in whole(items) for p in c]
    )
    together = threading.Barrier(2, timeout=20)
    asked: list[str] = []
    failed = threading.Event()
    moved = jobs.move

    def move(session: Session, table: Any, row_id: int, token: Any, status: str, *a: Any, **v: Any):  # type: ignore[no-untyped-def]
        done = moved(session, table, row_id, token, status, *a, **v)
        if status == "failed":
            failed.set()
        return done

    monkeypatch.setattr(jobs, "move", move)

    def answer(prompt: Any) -> dict[str, Any]:
        name = next(n for n in "ABC" if f'name="{n}"' in prompt.user)
        asked.append(name)
        together.wait()
        if name == "A":
            raise RuntimeError("down")
        assert failed.wait(20)  # B ends only after the import has failed
        return items_answer()

    costs: list[float] = []
    status = jobs.run_import(
        db_session,
        row.id,
        row.requested_at,
        web=lambda url: ("", ""),
        gitlab=lambda conn: None,  # type: ignore[arg-type,return-value]
        provider=lambda: FakeLLMProvider(responder=answer),
        over_budget=lambda: False,
        audit_cost=lambda cost, model: costs.append(cost),
    )
    assert status == "failed" and len(costs) == 1
    db_session.expire_all()
    assert row.cost_usd and float(row.cost_usd) == costs[0]
    assert sorted(asked) == ["A", "B"]  # C was never asked
