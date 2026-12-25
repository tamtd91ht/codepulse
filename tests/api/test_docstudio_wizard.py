"""Choices of a test case set, templates, several documents at once, the repo check (38 §10)."""

import io
import json
import zipfile
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.collector.gitlab.client import GitLabError
from app.commands import catalog
from app.docstudio import templates
from app.models import BizDoc, ProjectGrant
from tests.api.conftest import World

pytestmark = pytest.mark.integration
API = "/api/v1/docstudio"
CASES = [{"id": 1, "title": "Vào được", "category": "functional", "steps": [], "refs": ["m/r-r1"]}]


def doc(db: Session, bp: int, **given: Any) -> BizDoc:
    row = BizDoc(
        business_project_id=bp,
        requested_at=datetime.now(UTC),
        **{"kind": "brd", "title": "BRD", "status": "draft", "body": "# BRD", **given},
    )
    db.add(row)
    db.flush()
    return row


def test_templates_of_every_kind(client: TestClient, world: World, as_user: Any) -> None:
    bp, admin = world.project.business_project_id, as_user(world.admin)
    at = f"{API}/templates/testcases"
    own = {"business_project_id": bp}
    first = client.get(at, params=own, headers=admin).json()
    assert first["source"] == "default" and json.loads(first["body"]) == templates.CASE_DEFAULT
    mine = {**templates.CASE_DEFAULT, "prefix": "dn", "columns": ["title", "id"]}
    saved = client.put(at, json={"body": json.dumps(mine), **own}, headers=admin)
    assert saved.status_code == 200, saved.text
    assert (
        json.loads(saved.json()["body"])["prefix"] == "DN" and saved.json()["source"] == "project"
    )
    assert (
        client.put(at, json={"body": "không phải JSON, dài", **own}, headers=admin).status_code
        == 422
    )
    report = f"{API}/templates/acceptance"
    bad = client.put(report, json={"body": "## Thiếu chỗ điền kết quả", **own}, headers=admin)
    assert bad.status_code == 422 and "pham_vi" in bad.json()["detail"]
    good = client.put(report, json={"body": templates.ACCEPTANCE, **own}, headers=admin)
    assert good.status_code == 200, good.text


def test_several_documents_in_one_file(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = world.project.business_project_id
    assert bp is not None
    brd = doc(db_session, bp)
    cases = doc(db_session, bp, kind="testcases", title="Bộ", body=None, result={"cases": CASES})
    script = doc(db_session, bp, kind="automation", title="Script", result={"files": []})
    db_session.execute(delete(ProjectGrant).where(ProjectGrant.user_id == world.outsider.id))
    db_session.commit()
    admin, at = as_user(world.admin), f"{API}/{bp}/docs/export"
    got = client.get(at, params={"ids": f"{brd.id},{cases.id}"}, headers=admin)
    assert got.status_code == 200, got.text
    names = zipfile.ZipFile(io.BytesIO(got.content)).namelist()
    assert names == [f"{brd.id}-brd.docx", f"{cases.id}-bo.xlsx"]
    assert client.get(at, params={"ids": str(script.id)}, headers=admin).status_code == 409
    many = ",".join(str(n) for n in range(1, 40))
    assert client.get(at, params={"ids": many}, headers=admin).status_code == 422
    refused = client.get(at, params={"ids": str(brd.id)}, headers=as_user(world.outsider))
    assert refused.status_code in (403, 404)


class Host:
    """A git host with one branch, or one that does not answer."""

    down = False

    def __init__(self, *_: Any, **__: Any) -> None: ...

    def __enter__(self) -> "Host":
        return self

    def __exit__(self, *_: Any) -> None: ...

    def project(self, _id: int) -> dict[str, Any]:
        if Host.down:
            raise GitLabError("no", 401)
        return {"default_branch": "main"}

    def branch_exists(self, _id: int, name: str) -> bool:
        return name == "main"


def test_the_repo_check_says_what_is_wrong(
    client: TestClient,
    world: World,
    as_user: Any,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routers import docstudio

    monkeypatch.setattr(docstudio, "make_client", Host)
    monkeypatch.setattr(catalog, "safe_listing", lambda *_: ([], None))
    body = {
        "business_project_id": world.project.business_project_id,
        "project_id": world.project.id,
        "target_branch": "main",
        "command": "automation:generate",
        "command_source": "repo",
    }
    admin, at = as_user(world.admin), f"{API}/targets/check"
    outsider = as_user(world.outsider)
    db_session.commit()  # the check lets go of its transaction before it asks the host

    def said(**given: Any) -> list[tuple[bool, str]]:
        got = client.post(at, json={**body, **given}, headers=admin)
        assert got.status_code == 200, got.text
        return [(s["ok"], s["text"]) for s in got.json()]

    assert (True, "Có nhánh main") in said()
    assert (False, "Không có command /automation:generate trong repo") in said()
    assert said(target_branch="nope")[-1] == (False, "Không có nhánh nope")
    monkeypatch.setattr(Host, "down", True)
    assert "token hết hạn" in said()[-1][1]
    assert client.post(at, json=body, headers=outsider).status_code in (403, 404)
