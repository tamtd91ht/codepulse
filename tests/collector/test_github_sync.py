"""A GitHub repo synced into the domain layer (docs/specs/34 §2, §2.3)."""

from datetime import UTC, datetime

import pytest
import respx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector.clients import make_client
from app.collector.github.client import decode_id
from app.collector.gitlab.client import GitLabClient
from app.collector.sync import sync_project
from app.models import Account, Commit, Connection, MergeRequest, MrNote, Pipeline, Project, User
from tests.collector.test_github_client import HEAD, PATCH, REPO, SHA, TIMELINE, gh_commit, pull

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def github_project(session: Session) -> Project:
    connection = Connection(
        name="gh", kind="github", base_url="https://github.com", token_encrypted="x"
    )
    session.add(connection)
    session.flush()
    project = Project(connection_id=connection.id, external_id=42, path_with_namespace="acme/api")
    session.add(project)
    session.flush()
    return project


def factory(connection: Connection) -> GitLabClient:
    return make_client(connection.kind, connection.base_url, "t", max_per_second=1000)


def mount_github(router: respx.MockRouter) -> None:
    router.get(REPO).respond(
        json={"id": 42, "full_name": "acme/api", "default_branch": "main", "owner": {}}
    )
    router.get(f"{REPO}/commits").respond(json=[gh_commit(SHA)])
    router.get(f"{REPO}/commits/{SHA}").respond(
        json=gh_commit(SHA, files=[{"filename": "a.py", "status": "modified", "patch": PATCH}])
    )
    router.get(f"{REPO}/pulls").respond(json=[pull(7, "2026-12-02T00:00:00Z")])
    router.get(f"{REPO}/pulls/7/commits").respond(json=[gh_commit(HEAD)])
    router.get(f"{REPO}/issues/7/timeline").respond(json=TIMELINE)
    router.get(f"{REPO}/pulls/7/files").respond(
        json=[{"filename": "a.py", "status": "modified", "patch": PATCH}]
    )
    router.get(f"{REPO}/actions/runs").respond(
        json={
            "total_count": 1,
            "workflow_runs": [
                {
                    "id": 3001,
                    "head_sha": HEAD,
                    "head_branch": "feature/x",
                    "status": "completed",
                    "conclusion": "success",
                    "event": "push",
                    "created_at": "2026-12-01T09:00:00Z",
                    "run_started_at": "2026-12-01T09:00:00Z",
                    "updated_at": "2026-12-01T09:02:00Z",
                }
            ],
        }
    )
    router.get(f"{REPO}/environments").respond(json={"total_count": 0, "environments": []})
    router.get(f"{REPO}/deployments").respond(json=[])
    router.get(f"{REPO}/issues").respond(json=[])
    router.get("https://api.github.com/user/1").respond(json={"id": 1, "login": "alice"})
    router.get("https://api.github.com/user/2").respond(
        json={"id": 2, "login": "bob", "email": "bob@acme.io"}
    )
    router.get("https://api.github.com/user/0").respond(404)


def test_github_repo_syncs_into_the_same_tables(db_session: Session) -> None:
    project = github_project(db_session)
    bob = User(full_name="Bob", primary_email="bob@acme.io")
    db_session.add(bob)
    db_session.flush()
    with respx.mock(assert_all_called=False) as router:
        mount_github(router)
        result = sync_project(
            db_session, project, factory, backfill_days=30, ignore_paths=[], now=NOW
        )

    assert not result.skipped
    commit = db_session.get(Commit, SHA)
    assert commit is not None and commit.project_id == project.id
    mr = db_session.scalar(select(MergeRequest).where(MergeRequest.project_id == project.id))
    assert mr is not None and (mr.iid, mr.state, mr.head_sha) == (7, "opened", HEAD)
    assert mr.review_rounds == 1
    notes = db_session.scalars(select(MrNote).where(MrNote.mr_id == mr.id)).all()
    assert len(notes) == 5
    run = db_session.scalar(select(Pipeline).where(Pipeline.project_id == project.id))
    assert run is not None and decode_id(run.id) == (0, 3001) and run.status == "success"
    accounts = {
        a.display_name: a
        for a in db_session.scalars(select(Account).where(Account.kind == "github_user"))
    }
    # Pushed commits are system notes by "ghost" (the timeline names no pusher): a bot.
    assert set(accounts) == {"alice", "bob", "ghost"}
    assert not db_session.scalars(select(Account).where(Account.kind == "gitlab_user")).all()
    # bob's public GitHub email is a person's primary email: linked.
    assert accounts["bob"].user_id == bob.id
