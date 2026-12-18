import io
import tarfile
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import gitlab_repo_path
from app.models import AuditLog, BusinessProject
from tests.api.conftest import World

API = "https://gitlab.example.com/api/v4"


def archive(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"claude-config-abc/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def business(db_session: Session, world: World) -> BusinessProject:
    bp = BusinessProject(name="Thu phí")
    db_session.add(bp)
    db_session.commit()
    return bp


def test_admin_sets_checks_and_clears_the_shared_claude_repo(
    client: TestClient, world: World, as_user: Any, business: BusinessProject, db_session: Session
) -> None:
    admin = as_user(world.admin)
    path = f"/api/v1/business-projects/{business.id}/claude-repo"
    body = {
        "connection_id": world.project.connection_id,
        "path": "demo/claude-config",
        "ref": "main",
        "include": "skills/java/SKILL.md",
    }
    with respx.mock(assert_all_called=False) as router:
        router.route(host="testserver").pass_through()
        router.get(f"{API}/projects/demo%2Fclaude-config").respond(
            json={"id": 2002, "path_with_namespace": "demo/claude-config", "default_branch": "main"}
        )
        router.get(f"{API}/projects/demo%2Fnope").respond(404)
        router.get(f"{API}/projects/2002/repository/branches/main").respond(json={"name": "main"})
        router.get(f"{API}/projects/2002/repository/branches/dev").respond(404)
        router.get(f"{API}/projects/2002/repository/commits/main").respond(json={"id": "d" * 40})
        router.get(f"{API}/projects/2002/repository/archive.tar.gz").mock(
            return_value=httpx.Response(
                200,
                content=archive(
                    {
                        "skills/code-review/SKILL.md": "review",
                        "skills/java/SKILL.md": "java",
                        "skills/deploy/SKILL.md": "deploy",
                        "commands/review-mr.md": "---\ndescription: Review MR\n---\nsteps",
                    }
                ),
            )
        )

        missing = client.put(path, headers=admin, json={**body, "path": "demo/nope"})
        assert missing.status_code == 422
        bad_branch = client.put(path, headers=admin, json={**body, "ref": "dev"})
        assert bad_branch.status_code == 422
        # The repo's web link, as pasted from the browser, works like the bare path.
        link = {**body, "path": "https://gitlab.example.com/demo/claude-config/-/tree/main"}
        assert client.put(path, headers=admin, json=link).status_code == 204
        assert client.put(path, headers=admin, json=body).status_code == 204

        listed = client.get("/api/v1/business-projects", headers=admin).json()
        (row,) = [b for b in listed if b["id"] == business.id]
        assert (row["claude_repo_path"], row["claude_repo_ref"]) == ("demo/claude-config", "main")
        assert row["claude_repo_include"] == "skills/java/SKILL.md"

        preview = client.post(f"{path}/preview", headers=admin)
    assert preview.status_code == 200
    out = preview.json()
    assert out["info"]["status"] == "used" and out["info"]["sha"] == "d" * 12
    # Always quoted: the review command, the pinned skill, a skill named for review.
    assert [(d["path"], d["procedure"]) for d in out["loaded"]] == [
        ("commands/review-mr.md", True),
        ("skills/java/SKILL.md", False),
        ("skills/code-review/SKILL.md", False),
    ]
    assert out["loaded"][0]["name"] == "/review-mr"
    assert out["loaded"][0]["description"] == "Review MR"
    # The rest is chosen per commit, or Read by the agent from the index.
    assert [(d["path"], d["reason"]) for d in out["not_loaded"]] == [
        ("skills/deploy/SKILL.md", "by_commit")
    ]

    assert client.delete(path, headers=admin).status_code == 204
    db_session.refresh(business)
    assert business.claude_repo_path is None and business.claude_repo_external_id is None
    assert client.post(f"{path}/preview", headers=admin).status_code == 404
    actions = db_session.scalars(
        select(AuditLog.action).where(AuditLog.action == "business_project.claude_repo")
    ).all()
    assert len(actions) == 3


@pytest.mark.parametrize(
    ("pasted", "path"),
    [
        ("omicrm/claude-config", "omicrm/claude-config"),
        (
            "https://gitlab.vihatgroup.com/vihat-saas/omicx/service/cloud-saas-omicx-claude-ai",
            "vihat-saas/omicx/service/cloud-saas-omicx-claude-ai",
        ),
        ("https://gitlab.example.com/a/b/-/tree/develop/skills?ref_type=heads", "a/b"),
        ("https://gitlab.example.com/a/b.git", "a/b"),
        ("git@gitlab.example.com:a/b/c.git", "a/b/c"),
        ("  /a/b/  ", "a/b"),
    ],
)
def test_the_repo_path_is_taken_from_a_link_or_clone_url(pasted: str, path: str) -> None:
    assert gitlab_repo_path(pasted) == path


@pytest.mark.parametrize("pasted", ["claude-config", "https://gitlab.example.com/", "a b/c", ""])
def test_a_value_without_group_and_repo_is_refused(pasted: str) -> None:
    with pytest.raises(ValueError, match="nhóm/repo"):
        gitlab_repo_path(pasted)


def test_shared_claude_repo_is_admin_only(
    client: TestClient, world: World, as_user: Any, business: BusinessProject
) -> None:
    path = f"/api/v1/business-projects/{business.id}/claude-repo"
    body = {"connection_id": world.project.connection_id, "path": "demo/claude-config"}
    assert client.put(path, headers=as_user(world.lead), json=body).status_code == 403
    assert client.delete(path, headers=as_user(world.lead)).status_code == 403


def _give(session: Session, user: Any, key: str, scope: str = "flag") -> None:
    from app.models import PermissionSet, PermissionSetItem, UserPermissionSet

    row = PermissionSet(name=f"{key} {user.id}", builtin=False)
    session.add(row)
    session.flush()
    session.add_all(
        [
            PermissionSetItem(set_id=row.id, permission=key, scope=scope),
            UserPermissionSet(user_id=user.id, set_id=row.id),
        ]
    )
    session.flush()


def test_knowledge_shared_reaches_only_the_du_an_one_sees(
    client: TestClient, world: World, as_user: Any, business: BusinessProject, db_session: Session
) -> None:
    """2026-12-18 audit: knowledge.shared is no way into a dự án one has no grant on."""
    _give(db_session, world.an, "knowledge.shared")
    an = as_user(world.an)
    hidden = f"/api/v1/business-projects/{business.id}/claude-repo"
    assert client.delete(hidden, headers=an).status_code == 404
    seen = f"/api/v1/business-projects/{world.project.business_project_id}/claude-repo"
    assert client.delete(seen, headers=an).status_code == 204


def test_project_setup_picks_only_a_connection_the_du_an_uses(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    """2026-12-18 audit: through project.setup alone, the shared .claude repo is read with a
    GitLab connection (and token) a repo of the dự án already uses, never another one."""
    from app.models import Connection
    from tests.api.conftest import BOX

    other = Connection(
        name="khác", base_url="https://other.example.com", token_encrypted=BOX.encrypt("t")
    )
    db_session.add(other)
    db_session.flush()
    _give(db_session, world.an, "project.setup", "all")
    an = as_user(world.an)
    path = f"/api/v1/business-projects/{world.project.business_project_id}/claude-repo"
    foreign = {"connection_id": other.id, "path": "demo/claude-config"}
    assert client.put(path, headers=an, json=foreign).status_code == 403
    own = {"connection_id": world.project.connection_id, "path": "demo/nope"}
    with respx.mock(assert_all_called=False) as router:
        router.route(host="testserver").pass_through()
        router.get(f"{API}/projects/demo%2Fnope").respond(404)
        assert client.put(path, headers=an, json=own).status_code == 422  # past the guard


def test_a_pasted_claude_folder_link_sets_the_branch(
    client: TestClient, world: World, as_user: Any, business: BusinessProject, db_session: Session
) -> None:
    admin = as_user(world.admin)
    path = f"/api/v1/business-projects/{business.id}/claude-repo"
    web = "https://gitlab.example.com/demo/claude-config/-/tree"
    with respx.mock(assert_all_called=False) as router:
        router.route(host="testserver").pass_through()
        router.get(f"{API}/projects/demo%2Fclaude-config").respond(
            json={"id": 2002, "path_with_namespace": "demo/claude-config", "default_branch": "main"}
        )
        router.get(f"{API}/projects/2002/repository/branches/dev").respond(json={"name": "dev"})
        router.get(f"{API}/projects/2002/repository/branches/feature%2Fx").respond(
            json={"name": "feature/x"}
        )
        router.get(url__regex=r".*/repository/branches/.*").respond(404)

        def put(link: str) -> Any:
            body = {"connection_id": world.project.connection_id, "path": link}
            return client.put(path, headers=admin, json=body)

        assert put(f"{web}/dev/.claude?ref_type=heads").status_code == 204
        db_session.refresh(business)
        assert (business.claude_repo_path, business.claude_repo_ref) == (
            "demo/claude-config",
            "dev",
        )
        # A branch name with "/" is found by asking GitLab, longest first.
        assert put(f"{web}/feature/x/.claude").status_code == 204
        db_session.refresh(business)
        assert business.claude_repo_ref == "feature/x"
        wrong_folder = put(f"{web}/dev/docs")
        assert wrong_folder.status_code == 422 and "docs" in wrong_folder.text
        assert put(f"{web}/nope/.claude").status_code == 422
